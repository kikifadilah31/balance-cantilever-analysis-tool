"""Gambar SVG model di satu construction stage: elemen, node, link, boundary, dan beban, tanpa bentuk betonnya. Tanpa NiceGUI.

Tampak samping menurut stasiun. Yang letaknya di kiri atau kanan as jembatan digeser serong, supaya bearing dan kolom yang
bersebelahan tidak berhimpit."""

from __future__ import annotations

import html
import math
from collections.abc import Callable, Mapping, Sequence

from bcat.fem import stage_marks as sm
from bcat.fem.model import BridgeModel, Node
from bcat.fem.stage_items import Change
from bcat.fem.stage_marks import StageMark
from bcat.project.model import MainPier, Project
from bcat.segmentation.alignment import place
from bcat.segmentation.issues import num
from bcat.segmentation.layout import TOL, Layout
from bcat.ui.drawings import (_HALO, CARD_TEXT, CHANGE_COLOR, LOAD_CODE, PAD, W, _card_rows, _cards, _cross, _force, _glyph, _line_load, _mark_tip, _pinned,
                              _restraint, _roller, _text, line_level)

INK = "var(--tinta)"
#: Elemen: warna dan tebal garis.
ELEMENT: dict[Change, tuple[str, float]] = {"keep": (INK, 3.0), "on": (CHANGE_COLOR["on"], 5.0)}


def pier_region(project: Project, layout: Layout, pier: int) -> tuple[float, float]:
    """Stasiun yang digambar untuk satu pier: kedua lengannya, atau SGCW dan closure di pier transisi."""
    at = project.piers[pier].station
    if isinstance(project.piers[pier], MainPier):
        near = [b for b in layout.blocks if b.pier == pier or b.kind == "closure" and pier in (b.span, (b.span or 0) + 1)]
    else:
        near = [b for b in layout.blocks if b.pier is None and b.span == min(pier, len(project.spans) - 1)]
    return min([at, *(b.start for b in near)]) - 3, max([at, *(b.end for b in near)]) + 3


def _double(a: tuple[float, float], b: tuple[float, float], color: str, off: bool) -> str:
    """Rigid link: garis ganda."""
    path = f"M{a[0]:.1f},{a[1]:.1f}L{b[0]:.1f},{b[1]:.1f}"
    return _glyph(path, color, 5.5, off) + _glyph(path, "var(--permukaan)", 2.2)


def _prop(x: float, y: float, color: str, off: bool = False) -> str:
    """Pegas tekan di bawah dek, dengan alasnya."""
    return _glyph(f"M{x:.1f},{y + 4:.1f}v4l4,2.5l-8,5l8,5l-8,5l4,2.5v4m-6,0h12", color, 1.4, off)


def _fixed(a: tuple[float, float], b: tuple[float, float], color: str, off: bool) -> str:
    x, y = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    return _glyph(f"M{a[0]:.1f},{a[1]:.1f}L{b[0]:.1f},{b[1]:.1f}", color, 1.6, off) + f'<path d="M{x - 9:.1f},{y - 3.5:.1f}h18v7h-18z" fill="{color}"/>'


def model_symbols(kinds: set[str]) -> list[tuple[str, str]]:
    """Nama dan gambar setiap simbol yang dipakai :func:`model_view`."""
    node = f'<circle cx="16" cy="12" r="3.2" fill="var(--permukaan)" stroke="{INK}" stroke-width="1.6"/>'
    drawn = ((None, "Elemen", _glyph("M3,12h26", *ELEMENT["keep"])), (None, "Node", node),
             (sm.RIGID_PIER, "Rigid link", _double((4, 12), (28, 12), INK, False)),
             (sm.BEARING, "Elastic link bearing", _glyph("M16,1v22", INK, 1.4) + _roller(16, 12, INK)),
             (sm.TEMP_FIX, "Elastic link fiksasi sementara", _fixed((16, 1), (16, 23), INK, False)),
             (sm.RESTRAIN, "Dasar pier", _restraint(16, 8, INK)), (sm.STABILIZER, "Penahan ujung dek", _pinned(22, 12, -1, INK)),
             (sm.SHORING, "Perancah, pegas tekan", _prop(16, -6, INK)),
             (sm.TRAVELLER, "Beban ke bawah: TR traveller, WC beton basah, PL beban terpusat", _force(16, 2, 16, 21, INK)),
             (sm.LINE, "Beban merata: SDL barrier dan aspal", _line_load(4, 28, 4, 21, INK, 3)),
             (sm.PRESTRESS, "Prategang", _force(4, 12, 28, 12, INK)))
    return [(name, f'<svg viewBox="0 0 32 24" width="32" height="24" xmlns="http://www.w3.org/2000/svg">{picture}</svg>')
            for kind, name, picture in drawn if kind is None or kind in kinds]


def model_view(project: Project, layout: Layout, model: BridgeModel, stage: int, active: Mapping[int, Change],
               every: Sequence[Sequence[StageMark]], region: tuple[float, float] | None = None) -> str:
    """Model di stage nomor ``stage``. ``active`` dari :func:`bcat.fem.stage_items.active_elements`, ``every`` notasi semua stage.
    ``region``: hanya stasiun itu, dengan nomor nodenya."""
    nodes = {n.id: n for n in model.nodes}
    axis = {p.station: p for p in place(project.alignment, sorted({n.station for n in model.nodes}), layout.deck_start)}

    def local(n: Node) -> tuple[float, float, float]:
        """Stasiun, jarak ke kiri as, dan tinggi."""
        p = axis[n.station]
        c, s, dx, dy = math.sin(p.heading), math.cos(p.heading), n.x - p.x, n.y - p.y
        return n.station + dx * c + dy * s, dy * c - dx * s, n.z

    spots = {i: local(n) for i, n in nodes.items()}
    low, high = region or (min(s for s, *_ in spots.values()), max(s for s, *_ in spots.values()))
    inside = {i for i, (s, *_) in spots.items() if low - TOL <= s <= high + TOL}
    marks = [m for m in every[stage] if not m.at or any(low - TOL <= s <= high + TOL for s in m.at)]
    shown = [[m for m in found if not m.at or any(low - TOL <= s <= high + TOL for s in m.at)] for found in every]
    scale = (W - 2 * PAD - 40) / (high - low)
    levels = [spots[i][2] for i in inside]
    tall = max(max(levels) - min(levels), 1.0)
    vertical = min(max(scale, min(300 / tall, 4 * scale)), 420 / tall)
    skew = min(max(0.9 * scale, 4.0), 9.0)        # px per meter ke samping

    def across(station: float) -> float:
        return PAD + 20 + (station - low) * scale

    def center(m: StageMark) -> float:
        if m.kind in (sm.RESTRAIN, sm.RIGID_PIER) and m.pier is not None:
            return across(project.piers[m.pier].station)
        at = [min(max(s, low), high) for s in m.at]
        return across((at[0] + at[-1]) / 2) if at else W / 2

    wide = 34 + 0.6 * CARD_TEXT * max((len(m.group) for found in shown for m in found), default=0)
    rows = [[_card_rows([m for m in found if m.is_load == loads], center, wide) for found in shown] for loads in (True, False)]
    above, below = (max((sum(max(card.height for card in row) + 6 for row in found) for found in side), default=0.0) for side in rows)
    top = 104.0 + above

    def spot(i: int) -> tuple[float, float]:
        s, t, z = spots[i]
        return across(s) + skew * t, top + (max(levels) - z) * vertical - 0.6 * skew * t

    foot = max(spot(i)[1] for i in inside) + 20
    change: dict[tuple[str, bool], StageMark] = {(m.group, m.is_load): m for m in marks}
    out, points, used = [], [], set()
    targets: dict[tuple[str, bool], list[tuple[float, float]]] = {key: [] for key in change}

    names = {e: g.name for g in model.groups for e in g.elements}
    sections = {s.id: s.name for s in (*model.sections, *model.prismatic)}
    materials = {m.id: m.name for m in model.materials}
    for e in model.elements:
        if e.start not in inside or e.end not in inside:
            continue
        (a, b), (c, d), state = spot(e.start), spot(e.end), active.get(e.id)
        path = f"M{a:.1f},{b:.1f}L{c:.1f},{d:.1f}"
        if state is None:
            out.insert(0, f'<path d="{path}" stroke="var(--redup)" stroke-width="1.4" stroke-dasharray="4 4" opacity="0.5" fill="none"/>')
            continue
        used |= {e.start, e.end}
        ends = [nodes[i] for i in (e.start, e.end)]
        length = math.dist(*((n.x, n.y, n.z) for n in ends))
        tip = (f"Elemen {e.id}{', baru aktif' if state == 'on' else ''}\n{names.get(e.id, '')}\nNode {e.start} – {e.end}, panjang {num(length)} m\n"
               f"{sections[e.section]}, {materials[e.material]}")
        out.append(f'<g data-tip="{html.escape(tip)}">{_glyph(path, *ELEMENT[state])}<path d="{path}" stroke="transparent" stroke-width="12"/></g>')

    def mark(group: str, picture: Callable[[str, bool], str], tip: str, at: Sequence[tuple[float, float]], ids: Sequence[int] = ()) -> None:
        """Satu boundary bila group-nya aktif, atau baru dilepas, di stage ini."""
        m = change.get((group, False))
        if m is None or any(i not in inside for i in ids):
            return
        if m.change != "off":
            used.update(ids)
        off = m.change == "off"
        points.append(f'<g class="notasi-{m.change}" data-tip="{html.escape(_mark_tip(m) + chr(10) + tip)}">'
                      f'{picture(CHANGE_COLOR[m.change] if m.change != "keep" else INK, off)}{"".join(_cross(x, y) for x, y in at) if off else ""}</g>')
        targets[group, False].extend(at)

    def between(i: int, j: int) -> tuple[float, float]:
        (a, b), (c, d) = spot(i), spot(j)
        return (a + c) / 2, (b + d) / 2

    for r in model.rigid_links:
        for s in r.slaves:
            mark(r.group, lambda color, off, r=r, s=s: _double(spot(r.master), spot(s), color, off), f"Master {r.master}, slave {s}",
                 [between(r.master, s)] if r.master in inside and s in inside else [], (r.master, s))
    for b in model.bearings:
        held = [name for name, on in (("memanjang", b.longitudinal), ("melintang", b.transverse)) if on]
        mark(b.group, lambda color, off, b=b: _glyph("M{:.1f},{:.1f}L{:.1f},{:.1f}".format(*spot(b.bottom), *spot(b.top)), color, 1.4, off)
             + _roller(*between(b.bottom, b.top), color), f"Node {b.bottom} – {b.top}, ditahan tegak{''.join(f' dan {h}' for h in held)}",
             [between(b.bottom, b.top)] if {b.bottom, b.top} <= inside else [], (b.bottom, b.top))
    for f in model.fixed_links:
        mark(f.group, lambda color, off, f=f: _fixed(spot(f.start), spot(f.end), color, off), f"Node {f.start} – {f.end}",
             [between(f.start, f.end)] if {f.start, f.end} <= inside else [], (f.start, f.end))
    middle = (layout.deck_start + layout.deck_end) / 2
    fixity = ("X", "Y", "Z", "RX", "RY", "RZ")
    for s in model.supports:
        if s.node in inside:
            x, y = spot(s.node)
            outward = 1 if spots[s.node][0] > middle else -1
            held = ", ".join(name for name, on in zip(fixity, s.fixed) if on)
            mark(s.group, (lambda color, off, x=x, y=y, w=outward: _pinned(x, y, w, color)) if s.group.endswith(sm.STABILIZER) else
                 (lambda color, off, x=x, y=y: _restraint(x, y + 3, color)), f"Node {s.node}, ditahan {held}", [(x, y + 12)], (s.node,))
    for s in model.springs:
        if s.node in inside:
            x, y = spot(s.node)
            mark(s.group, lambda color, off, x=x, y=y: _restraint(x, y + 2, color, True), f"Node {s.node}", [(x, y + 12)], (s.node,))
    for s in model.props:
        if s.node in inside:
            x, y = spot(s.node)
            mark(s.group, lambda color, off, x=x, y=y: _prop(x, y, color, off), f"Node {s.node}, {num(s.stiffness, 0)} kN/m", [(x, y + 18)], (s.node,))

    ends = {e.id: (e.start, e.end) for e in model.elements}
    for load in model.element_loads:
        m = change.get((load.group, True))
        a, b = ends[load.element]
        if m is None or a not in inside or b not in inside:
            continue
        (x0, y0), (x1, y1) = spot(a), spot(b)
        x, y, off = x0 + (x1 - x0) * load.position, y0 + (y1 - y0) * load.position, m.change == "off"
        side = {sm.WET: 1, sm.TRAVELLER: -1}.get(m.kind, 0)     # keduanya di node yang sama
        x, shift, anchor = x + 7 * side, -5 * side, {1: "start", -1: "end"}.get(side, "middle")
        color = CHANGE_COLOR[m.change] if m.change != "keep" else INK
        tip = f"{_mark_tip(m)}\nElemen {load.element}: {num(load.force, 0)} kN" + (f", momen {num(load.moment, 0)} kNm" if load.moment else "")
        points.append(f'<g class="notasi-{m.change}" data-tip="{html.escape(tip)}">{_force(x, y - 50, x, y - 7, color, 1.8 if m.change == "keep" else 2.4, off)}'
                      f'{_cross(x, y - 30) if off else ""}' + _text(x + shift, y - 54, LOAD_CODE[m.kind], 11, anchor, f'style="fill:{color}" font-weight="600"') + "</g>")
        targets[load.group, True].append((x, y - 66))
    on_deck = {n for e in model.elements if e.notional_size is not None for n in (e.start, e.end)} & inside
    deck = [(spots[i][0], spot(i)[1]) for i in on_deck]

    def level(station: float) -> float:
        return min(deck, key=lambda d: abs(d[0] - station))[1] if deck else top

    for m in marks:
        if m.kind == sm.LINE:
            at = [s for s in m.at if low - TOL <= s <= high + TOL]          # sepanjang elemen yang tergambar
            (up, down), y, a, b = line_level(m.group), min(map(level, at)), across(at[0]), across(at[-1])
            points.append(f'<g class="notasi-{m.change}" data-tip="{html.escape(_mark_tip(m))}">'
                          + _line_load(a, b, y - up, y - down, CHANGE_COLOR[m.change] if m.change != "keep" else INK) + "</g>")
            targets[m.group, True].append(((a + b) / 2, y - up))
        if m.kind != sm.PRESTRESS or m.change == "keep":
            continue
        half = (m.at[0] + m.at[-1]) / 2
        found = [(across(s), level(s), 1 if s < half else -1) for s in m.at if low <= s <= high]
        points.append(f'<g class="notasi-{m.change}" data-tip="{html.escape(_mark_tip(m))}">'
                      + "".join(_force(x - 26 * way, y - 7, x - 2 * way, y - 7, CHANGE_COLOR[m.change], off=m.change == "off") for x, y, way in found) + "</g>")
        targets[m.group, True].extend((x - 24 * way, y - 7) for x, y, way in (found[:1] + found[-1:]))

    for i in sorted(used):
        (x, y), n = spot(i), nodes[i]
        tip = f"Node {i}\nStasiun {num(spots[i][0])} m" + (f", {num(abs(spots[i][1]))} m di {'kiri' if spots[i][1] > 0 else 'kanan'} as" if abs(spots[i][1]) > 0.01 else "") \
            + f"\nX {num(n.x)}, Y {num(n.y)}, Z {num(n.z)} m"
        points.append(f'<g data-tip="{html.escape(tip)}"><circle cx="{x:.1f}" cy="{y:.1f}" r="7" fill="transparent"/>'
                      f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.8" fill="var(--permukaan)" stroke="{INK}" stroke-width="1.5"/></g>')
    if region:                                    # nomor node; yang tidak muat hanya di keterangannya
        taken: list[tuple[float, float]] = []
        base_nodes = {s.node for s in (*model.supports, *model.springs)}
        for i in sorted(used, key=lambda i: (abs(spots[i][1]) > 0.01, i)):
            x, y = spot(i)
            left = spots[i][0] < nodes[i].station - 0.01           # di sisi ujung awal pier
            at = (x, y + 15, "middle") if i in on_deck else (x + 18, y + 13, "start") if i in base_nodes \
                else (x - 7, y + 4, "end") if left else (x + 7, y + 4, "start")
            if all(abs(at[0] - a) > 27 or abs(at[1] - b) > 10 for a, b in taken):
                taken.append(at[:2])
                points.append(_text(at[0], at[1], str(i), 10, at[2], f'class="redup" pointer-events="none" {_HALO}'))
    for i, p in enumerate(project.piers):
        if low <= p.station <= high and (loads := [s for s in (*model.supports, *model.springs) if s.group.startswith(f"B{project.info.bridge_number}_{p.code}_")]):
            x = sum(spot(s.node)[0] for s in loads if s.node in inside) / max(sum(s.node in inside for s in loads), 1)
            points.append(_text(x, foot + 12, p.id, 13, extra=f'font-weight="600" {_HALO}'))
    for (_, load), at in targets.items():         # satu garis dari namanya, kecuali simbolnya berjauhan
        if not load and len(at) > 1:
            at.sort()
            at[:] = [at[0], at[-1]] if at[-1][0] - at[0][0] > 60 else [max(at, key=lambda t: t[1])]
    base = foot + 26
    for loads in (True, False):
        out += _cards(rows[0 if loads else 1][stage], loads, 8.0 + above if loads else base, targets, wide)
    end = base + below + 6
    self_weight = next((m for m in marks if m.kind == sm.SELF), None)
    note = ("Tampak samping" + ("" if abs(vertical / scale - 1) < 0.05 else f", tinggi digambar {num(vertical / scale, 1)} kali")
            + ". Yang di kiri dan kanan as digeser serong. Garis putus: elemen yang belum aktif."
            + (f" Berat sendiri ({self_weight.group}) bekerja di semua elemen yang aktif." if self_weight else ""))
    out.append(_text(PAD, end + 12, note, 11, "start", 'class="redup"'))
    return (f'<svg viewBox="0 0 {W:g} {end + 20:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Model di stage {html.escape(model.stages[stage].name)}">{"".join(out)}{"".join(points)}</svg>')
