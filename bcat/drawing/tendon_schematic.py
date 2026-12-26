"""
bcat/drawing/tendon_schematic.py
======================================
The **tendon schematic**: the standard PT layout drawing that shows, at a glance,
which tendon runs from which node to which node.

Each tendon becomes a horizontal **extent bar** drawn against the bridge
chainage — TOP tendons above the girder outline, BOTTOM and EXTERNAL tendons
below it, exactly as a drawing office lays it out.

Two collapses keep it readable:

* tendons sharing a **node range** (typically an L/R mirrored pair) become ONE
  bar whose label carries the count;
* bars sharing a **name** share a ROW, so the same tendon lines up across the
  bridge — SGPT over pier P01 is drawn level with SGPT over P02, and B01 in one
  span is level with B01 in the others. A row therefore holds one bar per pier
  or span.

A 104-tendon balanced-cantilever design ends up as 46 bars on 24 rows.

The girder outline is derived from the node table alone — deck top at Y=0 (the
section datum) and the soffit at each node's ``z_bottom_slab`` — so the same
function serves the Tendon Generator page and the CAD Plotter without needing
the coordinate DataFrame.

Input is just ``list[Tendon]`` + ``list[TendonNode]``, so this works for every
input method: both Generator presets and the Direct-Input table.

Pure logic (no UI) so it is unit-testable; the DXF/SCR writers reuse
``bcat.drawing.cad_drawing``'s layers and script primitives so the two formats cannot
drift apart.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

import ezdxf

from bcat.tendon.models import POSITION_TOP
from bcat.drawing.cad_drawing import (LAYER_TDN_ELEV, LAYER_TDN_BAR, LAYER_TDN_TEXT,
                           _LAYER_COLORS, scr_layer, scr_polyline,
                           scr_open_line, scr_text)


@dataclass
class TendonBar:
    """One row of the schematic: the extent shared by one or more tendons."""
    label: str                          # "SGPT ×4" — group name + how many
    names: list[str]                    # the tendons collapsed onto this bar
    position: str                       # TOP | BOTTOM | EXTERNAL
    node_start: int
    node_end: int
    x1: float                           # station of node_start
    x2: float                           # station of node_end
    y: float                            # row position (drawing coords)

    @property
    def count(self) -> int:
        return len(self.names)


@dataclass
class Schematic:
    bars: list[TendonBar] = field(default_factory=list)
    deck: list = field(default_factory=list)     # girder top outline [(x, y), ...]
    soffit: list = field(default_factory=list)   # girder bottom outline
    rows: int = 0                                # distinct levels (one per name)
    note: str = ""
    note_xy: tuple = (0.0, 0.0)
    tick: float = 0.0                            # half-height of a bar end tick


def _group_key(t):
    return (int(t.node_start), int(t.node_end), str(t.position))


def _short_name(name: str) -> str:
    """Last meaningful token of a generated name, e.g.

    ``B1_P01_T03_L_SG01 -> SG01``. Generated names encode pier/side/segment, and
    the segment is what identifies the row; a hand-typed name has no such
    structure and is kept whole.
    """
    parts = [p for p in str(name).split("_") if p]
    if len(parts) >= 2 and parts[-1] not in ("L", "R"):
        return parts[-1]
    return parts[-2] if len(parts) >= 2 else str(name)


def compute_schematic(tendons, nodes, *, row_gap: float = 0.6,
                      text_h: float = 0.4, decimals: int = 4):
    """Build the schematic geometry. Returns ``(Schematic, issues)``.

    ``nodes`` is the ``TendonNode`` list (or dict) the tendons are numbered
    against. A tendon whose node range falls outside that table is **reported**
    in ``issues`` and skipped, rather than raising — the same "report, don't
    raise" contract the rest of the tendon module follows, so one stale tendon
    cannot blank the whole drawing.

    One row per tendon NAME, so the same tendon lines up across every pier or
    span it appears at. Rows are laid out in first-appearance order, which for
    the generated presets already reads outward from the pier (SGPT→SG15,
    B01→B08): the first TOP row sits highest, the first BOTTOM row nearest the
    soffit.
    """
    by_id = nodes if isinstance(nodes, dict) else {n.node_id: n for n in nodes}
    issues: list[str] = []
    sch = Schematic(tick=round(row_gap * 0.25, decimals))
    if not by_id:
        return sch, ["No node table: generate the box coordinates first."]

    # --- girder outline from the node table ---------------------------------
    ordered = sorted(by_id.values(), key=lambda n: n.sta)
    sch.deck = [(round(n.sta, decimals), 0.0) for n in ordered]
    sch.soffit = [(round(n.sta, decimals), round(float(n.z_bottom_slab), decimals))
                  for n in ordered]
    soffit_min = min((z for _x, z in sch.soffit), default=0.0)

    # --- collapse tendons sharing a node range into one bar ------------------
    # (an L/R mirrored pair runs between the same nodes, so it is one extent)
    groups: dict[tuple, dict] = {}
    order: list[tuple] = []
    for t in tendons or []:
        ns, ne = int(t.node_start), int(t.node_end)
        missing = [n for n in (ns, ne) if n not in by_id]
        if missing:
            issues.append(f"{t.name}: node(s) {missing} are not in the node table "
                          "— tendon left off the schematic.")
            continue
        key = _group_key(t)
        if key not in groups:
            groups[key] = {"names": [], "short": _short_name(t.name)}
            order.append(key)
        groups[key]["names"].append(t.name)

    # --- one ROW per tendon name --------------------------------------------
    # Same-named tendons line up on one level even though they sit at different
    # places along the bridge: SGPT over pier P01 is drawn level with SGPT over
    # P02, and B01 in one span level with B01 in the others. So a row can carry
    # several bars — one per pier / span.
    rows: dict[tuple, int] = {}
    row_order: list[tuple] = []
    for key in order:
        row_key = (groups[key]["short"], key[2])       # (short name, position)
        if row_key not in rows:
            rows[row_key] = len(row_order)
            row_order.append(row_key)

    top_rows = [r for r in row_order if r[1] == POSITION_TOP]
    bottom_rows = [r for r in row_order if r[1] != POSITION_TOP]

    def _row_y(row_key):
        # TOP: first row highest, descending towards the deck.
        if row_key in top_rows:
            return (len(top_rows) - top_rows.index(row_key)) * row_gap
        # BOTTOM/EXTERNAL: first row nearest the soffit, descending away from it.
        return soffit_min - (bottom_rows.index(row_key) + 1) * row_gap

    for key in order:
        ns, ne, pos = key
        g = groups[key]
        label = g["short"] if len(g["names"]) == 1 else f"{g['short']} x{len(g['names'])}"
        sch.bars.append(TendonBar(
            label=label, names=list(g["names"]), position=pos,
            node_start=ns, node_end=ne,
            x1=round(by_id[ns].sta, decimals), x2=round(by_id[ne].sta, decimals),
            y=round(_row_y((g["short"], pos)), decimals)))

    # Two bars sharing a row must not share chainage, or they would be drawn as
    # one misleading line — report it rather than silently overlapping.
    for row_key in row_order:
        same = sorted((b for b in sch.bars if (_short_of(b), b.position) == row_key),
                      key=lambda b: b.x1)
        for a, b in zip(same, same[1:]):
            if b.x1 < a.x2:
                issues.append(
                    f"{row_key[0]}: two groups on this row overlap between STA "
                    f"{b.x1:g} and {a.x2:g} — they are drawn on the same line.")

    sch.rows = len(row_order)
    n_t = sum(len(groups[k]["names"]) for k in order)
    sch.note = (f"TENDON SCHEMATIC — {n_t} tendon(s), {len(order)} extent group(s) "
                f"on {len(row_order)} row(s); bars span node_start to node_end")
    lowest = soffit_min - (len(bottom_rows) + 1) * row_gap
    sch.note_xy = (round(ordered[0].sta, decimals), round(lowest - 2.0 * text_h, decimals))
    return sch, issues


def _short_of(bar: TendonBar) -> str:
    """The row name behind a bar's label ('SGPT x2' -> 'SGPT')."""
    return bar.label.rsplit(" x", 1)[0]


# ---------------------------------------------------------------------------
# RENDERERS
# ---------------------------------------------------------------------------

def _bar_geometry(bar: TendonBar, tick: float, text_h: float):
    """(bar line, end ticks, label placement, node-number placements)."""
    line = ((bar.x1, bar.y), (bar.x2, bar.y))
    ticks = [((bar.x1, bar.y - tick), (bar.x1, bar.y + tick)),
             ((bar.x2, bar.y - tick), (bar.x2, bar.y + tick))]
    label_xy = ((bar.x1 + bar.x2) / 2.0, bar.y + tick + 0.6 * text_h)
    nodes = [(str(bar.node_start), (bar.x1, bar.y - tick - 0.6 * text_h)),
             (str(bar.node_end), (bar.x2, bar.y - tick - 0.6 * text_h))]
    return line, ticks, label_xy, nodes


def build_schematic_dxf(sch: Schematic, *, text_height: float = 0.4) -> bytes:
    """Render the schematic to a DXF (R2010) document, returned as bytes."""
    from ezdxf.enums import TextEntityAlignment

    doc = ezdxf.new("R2010")
    for name in (LAYER_TDN_ELEV, LAYER_TDN_BAR, LAYER_TDN_TEXT):
        if name not in doc.layers:
            doc.layers.add(name, color=_LAYER_COLORS.get(name, 7))
    msp = doc.modelspace()

    def _text(s, xy):
        msp.add_text(s, height=text_height, dxfattribs={"layer": LAYER_TDN_TEXT}
                     ).set_placement(xy, align=TextEntityAlignment.MIDDLE_CENTER)

    for pts in (sch.deck, sch.soffit):
        if len(pts) >= 2:
            msp.add_lwpolyline(pts, dxfattribs={"layer": LAYER_TDN_ELEV})

    for bar in sch.bars:
        line, ticks, label_xy, nodes = _bar_geometry(bar, sch.tick, text_height)
        msp.add_line(line[0], line[1], dxfattribs={"layer": LAYER_TDN_BAR})
        for t0, t1 in ticks:
            msp.add_line(t0, t1, dxfattribs={"layer": LAYER_TDN_BAR})
        _text(bar.label, label_xy)
        for s, xy in nodes:
            _text(s, xy)

    if sch.note:
        _text(sch.note, sch.note_xy)

    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def build_schematic_scr(sch: Schematic, *, fmt: str = "%.4f",
                        text_height: float = 0.4) -> str:
    """Render the same schematic as an AutoCAD ``.scr`` script string."""
    lines: list[str] = ["; ===== TENDON SCHEMATIC ====="]

    for pts in (sch.deck, sch.soffit):
        if len(pts) >= 2:
            scr_layer(lines, LAYER_TDN_ELEV)
            scr_polyline(lines, pts, fmt=fmt, close=False)

    for bar in sch.bars:
        line, ticks, label_xy, nodes = _bar_geometry(bar, sch.tick, text_height)
        scr_layer(lines, LAYER_TDN_BAR)
        scr_open_line(lines, line[0], line[1], fmt=fmt)
        for t0, t1 in ticks:
            scr_open_line(lines, t0, t1, fmt=fmt)
        scr_layer(lines, LAYER_TDN_TEXT)
        scr_text(lines, bar.label, label_xy, fmt=fmt, text_height=text_height)
        for s, xy in nodes:
            scr_text(lines, s, xy, fmt=fmt, text_height=text_height)

    if sch.note:
        scr_layer(lines, LAYER_TDN_TEXT)
        scr_text(lines, sch.note, sch.note_xy, fmt=fmt, text_height=text_height)

    return "\n".join(lines)
