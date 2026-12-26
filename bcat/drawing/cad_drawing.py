"""bcat/drawing/cad_drawing.py
===================
Assemble a full CAD **drawing sheet** from the generated coordinate DataFrame:
the cross-sections (row, labelled with their station), the **plan** (denah,
following the horizontal alignment when curved) and the **longitudinal section**
(potongan memanjang, following the vertical alignment / grade line).

Both the plan and the longitudinal view can draw a line for **any** polygon node
(outer N1..N29, inner N1..N13) — plus the alignment centreline in the plan — and
the two views are chosen INDEPENDENTLY by the user. :func:`compute_views`
computes every node's line once; the renderers draw whichever keys are passed
(``plan_lines`` / ``long_lines``), defaulting to the box outline.

The geometry of all three views is computed ONCE (:func:`compute_views`) into a
:class:`DrawingSheet` of plain point lists, already stacked vertically with gaps.
Both renderers — :func:`build_drawing_dxf` (ezdxf) and :func:`build_drawing_scr`
(AutoCAD script text) — consume that same sheet, so the DXF and the .scr never
drift apart.

Pure logic (no UI) so it is unit-testable and reusable headless.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field

import ezdxf

from bcat.box.section_model import LEGACY_ROLES
from bcat.box.schema import POLYGON_OUTER, POLYGON_INNER
from bcat.box.bridge_3d import station_placement

# --- layer palette (AutoCAD Color Index) ------------------------------------
LAYER_OUTER = "BG_OUTER"
LAYER_INNER = "BG_INNER"
LAYER_PLAN = "BG_PLAN"
LAYER_PLAN_CL = "BG_PLAN_CL"
LAYER_LONG = "BG_LONG"                  # outer profile lines (deck top / soffit / edges)
LAYER_LONG_INNER = "BG_LONG_INNER"      # inner profile lines (slab undersides)
LAYER_PLAN_INNER = "BG_PLAN_INNER"      # inner node lines in the plan
LAYER_PLAN_SEG = "BG_PLAN_SEG"          # plan segment-boundary connectors (transverse)
LAYER_LONG_SEG = "BG_LONG_SEG"          # longitudinal segment-boundary connectors (vertical)
LAYER_GRID = "BG_GRID"
LAYER_TEXT = "BG_TEXT"
# Tendon schematic (bcat/drawing/tendon_schematic.py) — its own drawing, own layers.
LAYER_TDN_ELEV = "BG_TDN_ELEV"          # girder outline drawn as context
LAYER_TDN_BAR = "BG_TDN_BAR"            # one extent bar per tendon group
LAYER_TDN_TEXT = "BG_TDN_TEXT"          # tendon labels + end node numbers

_LAYER_COLORS = {                       # ACI: 1 red, 2 yellow, 3 green, 4 cyan, 5 blue, 8 grey
    LAYER_OUTER: 5, LAYER_INNER: 1, LAYER_PLAN: 5, LAYER_PLAN_CL: 2,
    LAYER_PLAN_INNER: 4, LAYER_LONG: 5, LAYER_LONG_INNER: 4,
    LAYER_PLAN_SEG: 6, LAYER_LONG_SEG: 6, LAYER_GRID: 8, LAYER_TEXT: 3,
    LAYER_TDN_ELEV: 8, LAYER_TDN_BAR: 1, LAYER_TDN_TEXT: 3,
}

# Both the plan and the longitudinal section can draw a line for ANY polygon
# node — outer N1..N29, inner N1..N13 — chosen independently by the user. A line
# is identified by a compact key: "O{n}" for an outer node, "I{n}" for an inner
# node, and the special "centre" (the alignment centreline, plan only).


def _nkey(polygon: str, node) -> str:
    return (f"O{int(node)}" if polygon == POLYGON_OUTER else f"I{int(node)}")


def node_label(key: str) -> str:
    """Human label for a line key, e.g. ``"O6" -> "Outer N6"``, ``"centre"``."""
    if key == "centre":
        return "Centreline (alignment)"
    return f"{'Outer' if key.startswith('O') else 'Inner'} N{key[1:]}"


def _plan_layer(key: str) -> str:
    if key == "centre":
        return LAYER_PLAN_CL
    return LAYER_PLAN if key.startswith("O") else LAYER_PLAN_INNER


def _long_layer(key: str) -> str:
    return LAYER_LONG if key.startswith("O") else LAYER_LONG_INNER


def available_nodes(coord_df):
    """(outer_nodes, inner_nodes): sorted node numbers present in ``coord_df``."""
    def nums(pol):
        s = coord_df[coord_df["Polygon"] == pol]["Node"]
        return sorted(int(n) for n in s.astype(int).unique())
    return nums(POLYGON_OUTER), nums(POLYGON_INNER)


def default_plan_lines(roles=LEGACY_ROLES) -> list[str]:
    """Plan lines drawn by default: both deck edges + the alignment centreline.

    ``roles`` names the nodes; the default legacy map keeps today's O1/O11. A
    PSC-1CELL section numbers its deck edges differently (see
    :mod:`bcat.box.section_model`).
    """
    return [f"O{roles.outer_top_left}", f"O{roles.outer_top_right}", "centre"]


def default_long_lines(roles=LEGACY_ROLES) -> list[str]:
    """Longitudinal lines drawn by default: the box outline at the centreline —
    deck top & soffit, plus the top-slab and bottom-slab undersides.

    The two inner lines are looked up by geometry rather than by number, because
    the inner ring is where the two section models differ most: legacy I3/I9 are
    the void crown and floor at the centreline, and the PSC void has its own
    node count. See ``roles`` on :func:`default_plan_lines`.
    """
    return [f"O{roles.outer_top_center}", f"O{roles.ref_outer}", "I3", "I9"]


def default_plan_links(roles=LEGACY_ROLES) -> list[tuple]:
    """Segment-boundary connectors drawn by default in the plan: the deck-width
    line (left tip ↔ right tip) at every station."""
    return [(f"O{roles.outer_top_left}", f"O{roles.outer_top_right}")]


def default_long_links(roles=LEGACY_ROLES) -> list[tuple]:
    """Segment-boundary connectors drawn by default in the longitudinal: the full
    section-depth line (deck top ↔ soffit) at every station."""
    return [(f"O{roles.outer_top_center}", f"O{roles.ref_outer}")]


def segment_links(lines: dict, pairs) -> list[tuple]:
    """Per-station connector segments joining node pairs, one line per station.

    ``lines`` is a view's ``{key: [pt, ...]}`` map (plan or longitudinal); ``pairs``
    is an iterable of ``(key_a, key_b)``. Returns ``[((x1, y1), (x2, y2)), ...]``.
    A pair whose endpoints aren't both present in ``lines`` is skipped; because the
    per-node point lists share station order, ``zip`` pairs same-station points.
    """
    segs = []
    for pair in pairs or []:
        if not pair or len(pair) != 2:
            continue
        a, b = pair
        la, lb = lines.get(a), lines.get(b)
        if not la or not lb:
            continue
        for pa, pb in zip(la, lb):
            segs.append((pa, pb))
    return segs


def node_map(coord_df, *, label_offset: float = 0.4) -> dict:
    """Node-number map of the reference (first) section, to guide line picking.

    Returns ``{"station": s, "polygons": {POLYGON: {...}}}`` where each polygon
    carries its ``outline`` (closed point list for the line), the distinct
    ``nodes`` with their ``points``, and a radially-offset ``labels`` position for
    each number — outer numbers pushed outward, inner numbers inward — so the map
    reads cleanly. Numbering is the same across all stations (fixed topology), so
    the first section is representative.
    """
    ref = coord_df[coord_df["NO"] == coord_df["NO"].iloc[0]]
    out = {"station": float(ref["Station"].iloc[0]), "polygons": {}}
    for pol, sign in ((POLYGON_OUTER, 1.0), (POLYGON_INNER, -1.0)):
        r = ref[ref["Polygon"] == pol].sort_values("Node")
        nodes = [int(n) for n in r["Node"]]
        xs = [float(x) for x in r["X"]]
        ys = [float(y) for y in r["Y"]]
        if not xs:
            continue
        outline = list(zip(xs, ys))                      # keep closing point closed
        if len(outline) > 1 and math.isclose(xs[0], xs[-1]) and math.isclose(ys[0], ys[-1]):
            nodes, xs, ys = nodes[:-1], xs[:-1], ys[:-1]  # don't double-label the closing node
        cx = sum(xs) / len(xs)
        cy = sum(ys) / len(ys)
        pts, labels = [], []
        for x, y in zip(xs, ys):
            dx, dy = x - cx, y - cy
            d = math.hypot(dx, dy) or 1.0
            pts.append((x, y))
            labels.append((x + sign * label_offset * dx / d,
                           y + sign * label_offset * dy / d))
        out["polygons"][pol] = {"nodes": nodes, "points": pts,
                                "labels": labels, "outline": outline}
    return out


# ---------------------------------------------------------------------------
# STATION FORMAT
# ---------------------------------------------------------------------------

def format_sta(station: float) -> str:
    """Chainage in the Bina Marga style: ``STA 0+000.00`` / ``STA 1+286.40``."""
    km = int(station // 1000)
    m = station - km * 1000.0
    return f"STA {km}+{m:06.2f}"


# ---------------------------------------------------------------------------
# SHEET MODEL
# ---------------------------------------------------------------------------

@dataclass
class Tick:
    """One station gridline/label: a short mark plus its STA text."""
    line: tuple                       # ((x1, y1), (x2, y2))
    label: str
    label_xy: tuple                   # (x, y) insertion point
    rotation: float = 0.0             # text rotation (deg)


@dataclass
class DrawingSheet:
    cross_sections: list = field(default_factory=list)   # {station,label,label_xy,outer,inner}
    plan: dict = field(default_factory=dict)             # {lines:{key:pts},ticks,outer_nodes,inner_nodes}
    longitudinal: dict = field(default_factory=dict)     # {lines:{key:pts},ticks,outer_nodes,inner_nodes,note,note_xy}


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------

def _round_pts(pts, d):
    return [(round(x, d), round(y, d)) for x, y in pts]


def _station_groups(coord_df):
    """Ordered list of (station, group_df) by first appearance of NO."""
    out = []
    for _no, g in coord_df.groupby("NO", sort=False):
        out.append((float(g["Station"].iloc[0]), g))
    return out


def _outer_ring(g):
    return g[g["Polygon"] == POLYGON_OUTER].sort_values("Node")[["X", "Y"]].to_numpy(float)


def _inner_ring(g):
    return g[g["Polygon"] == POLYGON_INNER].sort_values("Node")[["X", "Y"]].to_numpy(float)


def _node_maps(g):
    """``{line_key: (x, y)}`` for one section — every outer and inner node."""
    out = {}
    for pol in (POLYGON_OUTER, POLYGON_INNER):
        sub = g[g["Polygon"] == pol]
        for node, x, y in zip(sub["Node"].astype(int), sub["X"], sub["Y"]):
            out[_nkey(pol, node)] = (float(x), float(y))
    return out


def _drop_closing(pts):
    if len(pts) > 1 and math.isclose(pts[0][0], pts[-1][0]) and math.isclose(pts[0][1], pts[-1][1]):
        return pts[:-1]
    return pts


# ---------------------------------------------------------------------------
# VIEW GEOMETRY
# ---------------------------------------------------------------------------

def compute_views(coord_df, stations, *, spacing: float = 20.0, decimals: int = 4,
                  close: bool = True, align_data=None, vpis=None,
                  gap: float | None = None, roles=LEGACY_ROLES) -> DrawingSheet:
    """Build the stacked drawing sheet.

    ``stations`` selects which cross-sections to draw (side-by-side). The plan
    and longitudinal always span the FULL bridge (every station in ``coord_df``)
    so they read as a continuous profile. ``align_data`` (horizontal alignment
    rows) curves the plan; ``vpis`` (vertical VPIs) grades the longitudinal —
    both optional; absent → straight plan / flat longitudinal.

    ``roles`` names the soffit node the station ticks hang off. The legacy
    default is O20; a PSC-1CELL section numbers it differently.
    """
    sheet = DrawingSheet()

    # === 1. CROSS-SECTIONS (selected stations, in a row) ====================
    sel = sorted(float(s) for s in stations)
    by_sta = {round(s, 4): g for s, g in _station_groups(coord_df)}
    xsec_min_y = 0.0
    for idx, s in enumerate(sel):
        g = by_sta.get(round(s, 4))
        if g is None:
            continue
        dx = idx * spacing
        outer = [(x + dx, y) for x, y in _outer_ring(g)]
        inner = [(x + dx, y) for x, y in _inner_ring(g)]
        if close:
            outer, inner = _drop_closing(outer), _drop_closing(inner)
        ys = [y for _, y in outer] or [0.0]
        xs = [x for x, _ in outer] or [dx]
        xsec_min_y = min(xsec_min_y, min(ys))
        sheet.cross_sections.append({
            "station": s,
            "outer": _round_pts(outer, decimals),
            "inner": _round_pts(inner, decimals),
            "label": format_sta(s),
            "label_xy": (round((min(xs) + max(xs)) / 2.0, decimals),
                         round(min(ys), decimals)),   # centred under the section; nudged below later
        })

    # vertical rhythm of the sheet
    if gap is None:
        gap = 6.0
    text_h = 0.5

    # === 2 & 3 need the full bridge stations ================================
    groups = _station_groups(coord_df)
    all_sta = [s for s, _ in groups]
    placement = station_placement(all_sta, align_data if align_data else None)
    elev = _elevations(all_sta, vpis)
    maps = [_node_maps(g) for _s, g in groups]          # per-station {key:(x,y)}
    outer_nodes = sorted({int(k[1:]) for m in maps for k in m if k.startswith("O")})
    inner_nodes = sorted({int(k[1:]) for m in maps for k in m if k.startswith("I")})

    # --- 2. PLAN (denah): one line per node + the alignment centreline -------
    # Each node's transverse offset (its section X) is placed on the alignment;
    # "centre" is the alignment centreline itself. The user picks which to draw.
    plan_raw = {}
    centre = []
    for m, (px, py, t) in zip(maps, placement):
        ct, stt = math.cos(t), math.sin(t)
        centre.append((px, py))
        for key, (x, _y) in m.items():
            plan_raw.setdefault(key, []).append((px + x * ct, py - x * stt))

    plan_all_y = [y for pts in plan_raw.values() for _, y in pts] + [y for _, y in centre]
    plan_top = max(plan_all_y) if plan_all_y else 0.0
    plan_dy = (xsec_min_y - 2.0 * text_h - gap) - plan_top
    plan_lines = {k: _round_pts([(x, y + plan_dy) for x, y in pts], decimals)
                  for k, pts in plan_raw.items()}
    plan_lines["centre"] = _round_pts([(x, y + plan_dy) for x, y in centre], decimals)
    plan_bottom = min((y for pts in plan_lines.values() for _, y in pts), default=0.0)

    plan_ticks = _station_ticks(all_sta, plan_lines["centre"], along="plan",
                                decimals=decimals, text_h=text_h)
    sheet.plan = {
        "lines": plan_lines,
        "ticks": plan_ticks,
        "outer_nodes": outer_nodes,
        "inner_nodes": inner_nodes,
    }

    # --- 3. LONGITUDINAL (potongan memanjang): one profile line per node -----
    # Each node's elevation profile is E(station) + its local Y along the chainage.
    long_raw = {}
    for (s, _g), m, e in zip(groups, maps, elev):
        for key, (_x, y) in m.items():
            long_raw.setdefault(key, []).append((s, e + y))

    # shift every profile together so the topmost sits just below the plan block
    all_long_y = [y for pts in long_raw.values() for _, y in pts]
    long_top = max(all_long_y) if all_long_y else 0.0
    long_dy = (plan_bottom - gap) - long_top
    long_lines = {k: _round_pts([(x, y + long_dy) for x, y in pts], decimals)
                  for k, pts in long_raw.items()}

    # station ticks + datum note hang off the soffit (outer bottom-centreline)
    _soffit = f"O{roles.ref_outer}"
    base_key = _soffit if _soffit in long_lines else (next(iter(long_lines), None))
    baseline = long_lines.get(base_key, []) if base_key else []
    long_ticks = _station_ticks(all_sta, baseline, along="long",
                                decimals=decimals, text_h=text_h)
    real_lo = min(all_long_y) if all_long_y else 0.0
    real_hi = long_top
    sheet.longitudinal = {
        "lines": long_lines,
        "ticks": long_ticks,
        "outer_nodes": outer_nodes,
        "inner_nodes": inner_nodes,
        "note": f"LONGITUDINAL — elevation {real_lo:.3f} to {real_hi:.3f} m "
                f"(drawn to scale, datum shifted for layout)",
        "note_xy": (round(all_sta[0] if all_sta else 0.0, decimals),
                    round((min(y for _, y in baseline) if baseline else 0.0)
                          - 3.0 * text_h, decimals)),
    }

    # nudge cross-section labels just under each section
    for cs in sheet.cross_sections:
        x, y = cs["label_xy"]
        cs["label_xy"] = (x, round(y - 1.5 * text_h, decimals))

    return sheet


def _elevations(stations, vpis):
    if not vpis:
        return [0.0] * len(stations)
    from bcat.box.vertical_alignment import VerticalAlignment
    return list(VerticalAlignment.from_rows(vpis).elevation(stations))


def _station_ticks(stations, baseline_pts, *, along, decimals, text_h):
    """A Tick per station: a short mark on the baseline + its STA label."""
    ticks = []
    tick_len = max(1.0, 4.0 * text_h)
    for s, (bx, by) in zip(stations, baseline_pts):
        if along == "long":
            line = ((bx, by), (bx, by - tick_len))
            label_xy = (bx, by - tick_len - 0.3 * text_h)
            rot = 90.0                     # vertical text so labels don't collide
        else:  # plan
            line = ((bx, by - tick_len / 2.0), (bx, by + tick_len / 2.0))
            label_xy = (bx, by - tick_len / 2.0 - 0.3 * text_h)
            rot = 90.0
        ticks.append(Tick(line=((round(line[0][0], decimals), round(line[0][1], decimals)),
                                (round(line[1][0], decimals), round(line[1][1], decimals))),
                          label=format_sta(s),
                          label_xy=(round(label_xy[0], decimals), round(label_xy[1], decimals)),
                          rotation=rot))
    return ticks


# ---------------------------------------------------------------------------
# DXF RENDERER
# ---------------------------------------------------------------------------

def build_drawing_dxf(sheet: DrawingSheet, *, close: bool = True,
                      outer_layer: str = LAYER_OUTER, inner_layer: str = LAYER_INNER,
                      plan_lines=None, long_lines=None,
                      plan_links=None, long_links=None, text_height: float = 0.5) -> bytes:
    """Render a :class:`DrawingSheet` to a DXF (R2010) document, returned as bytes.

    ``plan_lines`` / ``long_lines`` are the line keys ("O6", "I3", "centre") to
    draw in the plan / longitudinal views; ``None`` uses the default sets.
    ``plan_links`` / ``long_links`` are node-key pairs joined by a per-station
    segment-boundary line; ``None`` uses the default connector.
    """
    from ezdxf.enums import TextEntityAlignment

    draw_plan = set(default_plan_lines() if plan_lines is None else plan_lines)
    draw_long = set(default_long_lines() if long_lines is None else long_lines)
    plan_links = default_plan_links() if plan_links is None else plan_links
    long_links = default_long_links() if long_links is None else long_links
    doc = ezdxf.new("R2010")
    for name in (outer_layer, inner_layer, LAYER_PLAN, LAYER_PLAN_INNER, LAYER_PLAN_CL,
                 LAYER_LONG, LAYER_LONG_INNER, LAYER_PLAN_SEG, LAYER_LONG_SEG,
                 LAYER_GRID, LAYER_TEXT):
        if name not in doc.layers:
            doc.layers.add(name, color=_LAYER_COLORS.get(name, 7))
    msp = doc.modelspace()

    def _text(s, xy, rot=0.0):
        msp.add_text(s, height=text_height, dxfattribs={"layer": LAYER_TEXT, "rotation": rot}
                     ).set_placement(xy, align=TextEntityAlignment.MIDDLE_CENTER)

    # cross-sections + station labels
    for cs in sheet.cross_sections:
        if len(cs["outer"]) >= 2:
            msp.add_lwpolyline(cs["outer"], close=close, dxfattribs={"layer": outer_layer})
        if len(cs["inner"]) >= 2:
            msp.add_lwpolyline(cs["inner"], close=close, dxfattribs={"layer": inner_layer})
        _text(cs["label"], cs["label_xy"])

    # plan — one polyline per selected node line (+ centreline)
    pl = sheet.plan
    for key, pts in pl.get("lines", {}).items():
        if key in draw_plan and len(pts) >= 2:
            msp.add_lwpolyline(pts, dxfattribs={"layer": _plan_layer(key)})
    for p1, p2 in segment_links(pl.get("lines", {}), plan_links):   # segment boundaries
        msp.add_line(p1, p2, dxfattribs={"layer": LAYER_PLAN_SEG})
    for tk in pl.get("ticks", []):
        msp.add_line(tk.line[0], tk.line[1], dxfattribs={"layer": LAYER_GRID})
        _text(tk.label, tk.label_xy, rot=tk.rotation)

    # longitudinal — one polyline per selected node profile
    lg = sheet.longitudinal
    for key, pts in lg.get("lines", {}).items():
        if key in draw_long and len(pts) >= 2:
            msp.add_lwpolyline(pts, dxfattribs={"layer": _long_layer(key)})
    for p1, p2 in segment_links(lg.get("lines", {}), long_links):   # segment boundaries
        msp.add_line(p1, p2, dxfattribs={"layer": LAYER_LONG_SEG})
    for tk in lg.get("ticks", []):
        msp.add_line(tk.line[0], tk.line[1], dxfattribs={"layer": LAYER_GRID})
        _text(tk.label, tk.label_xy, rot=tk.rotation)
    if lg.get("note"):
        _text(lg["note"], lg["note_xy"])

    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


# ---------------------------------------------------------------------------
# SCR RENDERER  (AutoCAD script, kept in sync with the DXF)
# ---------------------------------------------------------------------------
# The four primitives below are the whole AutoCAD-script vocabulary this project
# emits. They are module-level (not nested in the renderer) so other drawings —
# e.g. the tendon schematic in bcat/drawing/tendon_schematic.py — reuse the exact same
# writers instead of growing a second, quietly diverging .scr dialect.

def scr_layer(lines: list[str], name: str) -> None:
    """``-LAYER Make <name>`` — everything emitted after this lands on it."""
    lines.extend(["-LAYER", "M", name, ""])


def scr_polyline(lines: list[str], pts, *, fmt: str = "%.4f",
                 close: bool = False) -> None:
    """``PL`` through ``pts``; ``close`` appends the C (close) response."""
    lines.append("PL")
    for x, y in pts:
        lines.append(f"{fmt},{fmt}" % (x, y))
    lines.append("C" if close else "")
    lines.append("")


def scr_open_line(lines: list[str], p1, p2, *, fmt: str = "%.4f") -> None:
    """``LINE`` between two points."""
    lines.append("LINE")
    lines.append(f"{fmt},{fmt}" % (p1[0], p1[1]))
    lines.append(f"{fmt},{fmt}" % (p2[0], p2[1]))
    lines.append("")


def scr_text(lines: list[str], s: str, xy, *, fmt: str = "%.4f",
             text_height: float = 0.5, rotation: float = 0.0) -> None:
    """``TEXT``: start-point, height, rotation, contents (single line)."""
    lines.append("TEXT")
    lines.append(f"{fmt},{fmt}" % (xy[0], xy[1]))
    lines.append(f"{text_height}")
    lines.append(f"{rotation}")
    lines.append(s)

def build_drawing_scr(sheet: DrawingSheet, *, fmt: str = "%.4f", close: bool = True,
                      outer_layer: str = LAYER_OUTER, inner_layer: str = LAYER_INNER,
                      plan_lines=None, long_lines=None,
                      plan_links=None, long_links=None, text_height: float = 0.5) -> str:
    """Render the same sheet to an AutoCAD ``.scr`` script string.

    ``plan_lines`` / ``long_lines`` are the line keys ("O6", "I3", "centre") to
    draw in the plan / longitudinal views; ``None`` uses the default sets.
    ``plan_links`` / ``long_links`` are node-key pairs joined by a per-station
    segment-boundary line; ``None`` uses the default connector.
    """
    draw_plan = set(default_plan_lines() if plan_lines is None else plan_lines)
    draw_long = set(default_long_lines() if long_lines is None else long_lines)
    plan_links = default_plan_links() if plan_links is None else plan_links
    long_links = default_long_links() if long_links is None else long_links
    lines: list[str] = []

    # Thin wrappers binding the module-level SCR writers to this call's format
    # and text height, so the body below stays readable.
    def layer(name):
        scr_layer(lines, name)

    def polyline(pts):
        scr_polyline(lines, pts, fmt=fmt, close=close)

    def openline(p1, p2):
        scr_open_line(lines, p1, p2, fmt=fmt)

    def text(s, xy, rot=0.0):
        scr_text(lines, s, xy, fmt=fmt, text_height=text_height, rotation=rot)

    # cross-sections
    lines.append("; ===== CROSS SECTIONS =====")
    for cs in sheet.cross_sections:
        if len(cs["outer"]) >= 2:
            layer(outer_layer); polyline(cs["outer"])
        if len(cs["inner"]) >= 2:
            layer(inner_layer); polyline(cs["inner"])
        layer(LAYER_TEXT); text(cs["label"], cs["label_xy"])

    # plan — one open polyline per selected node line (+ centreline)
    lines.append("; ===== PLAN (DENAH) =====")
    pl = sheet.plan
    for key, pts in pl.get("lines", {}).items():
        if key in draw_plan and len(pts) >= 2:
            layer(_plan_layer(key))
            lines.append("PL")
            for x, y in pts:
                lines.append(f"{fmt},{fmt}" % (x, y))
            lines.append("")            # plan lines are open
    for p1, p2 in segment_links(pl.get("lines", {}), plan_links):   # segment boundaries
        layer(LAYER_PLAN_SEG); openline(p1, p2)
    for tk in pl.get("ticks", []):
        layer(LAYER_GRID); openline(*tk.line)
        layer(LAYER_TEXT); text(tk.label, tk.label_xy, rot=tk.rotation)

    # longitudinal — one open polyline per selected node profile
    lines.append("; ===== LONGITUDINAL (POTONGAN MEMANJANG) =====")
    lg = sheet.longitudinal
    for key, pts in lg.get("lines", {}).items():
        if key in draw_long and len(pts) >= 2:
            layer(_long_layer(key))
            lines.append("PL")
            for x, y in pts:
                lines.append(f"{fmt},{fmt}" % (x, y))
            lines.append("")
    for p1, p2 in segment_links(lg.get("lines", {}), long_links):   # segment boundaries
        layer(LAYER_LONG_SEG); openline(p1, p2)
    for tk in lg.get("ticks", []):
        layer(LAYER_GRID); openline(*tk.line)
        layer(LAYER_TEXT); text(tk.label, tk.label_xy, rot=tk.rotation)
    if lg.get("note"):
        layer(LAYER_TEXT); text(lg["note"], lg["note_xy"])

    return "\n".join(lines)
