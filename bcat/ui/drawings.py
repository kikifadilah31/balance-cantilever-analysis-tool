"""Gambar SVG: tampak samping dan tampak atas dek, potongan melintang, letak tendon, dan pier. Fungsi murni, tanpa NiceGUI.

Warnanya dari variabel CSS di :mod:`bcat.ui.theme`, jadi mengikuti tema terang dan gelap.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import shapely

from bcat.fem import stage_marks as sm
from bcat.fem.stage_marks import StageMark
from bcat.loads.permanent import WORK_GROUP
from bcat.project.model import (DECK_END, BottomRules, CantileverRules, CantileverTendon, HorizontalElement, MainPier, Project,
                                TransitionPier, segment_index, segment_name)
from bcat.segmentation.alignment import covered, element_problem, trace, vertical_line
from bcat.segmentation.issues import num
from bcat.segmentation.layout import TOL, Block, Layout, bearing_station
from bcat.segmentation.profile import DeckSections, Section, web_face
from bcat.segmentation.sgcw import sgcw_blocks, sgcw_name
from bcat.stages.plan import Event, Schedule
from bcat.stages.state import StageState
from bcat.substructure.geometry import PierSide, on_bearings, pier_side, pierhead_points
from bcat.tendon.duct_check import DuctIssue
from bcat.tendon.plan import DeckSurface, DeckTendon
from bcat.tendon.propose_bottom import BottomProposal

W, PAD = 1200.0, 34.0

KIND_NAME = {"core": "Inti pier table", "end": "SGPT", "segment": "Segmen", "arm": "Kantilever belum dibagi",
             "closure": "Closure", "sgcw": "SGCW"}
KIND_FILL = {"core": "var(--beton-gelap)", "end": "var(--beton-gelap)", "segment": "var(--beton)", "arm": "var(--beton)",
             "closure": "var(--sambung)", "sgcw": "var(--perancah)"}

PIER_KINDS = {"twin_wall": "Double Pier", "single_column": "Kolom tunggal", "bearing": "Dengan bearing"}
#: Tinggi terbesar box beserta piernya di gambar yang menampilkan pier setinggi isiannya, dan kolom
#: paling pendek yang masih terlihat di gambar lain.
TALL, STUB = 320.0, 14.0

#: Batas atas rasio, warna isi, warna teks. Satu warna, makin tua makin mendekati kapasitas.
RATIO_STEPS = ((0.70, "#84b9f3", "#12213a"), (0.80, "#519ced", "#0b1729"),
               (0.90, "#257de0", "#ffffff"), (1.0 + 1e-9, "#1757ac", "#ffffff"))
OVER = ("#dc3c3d", "#ffffff")
#: Beton yang terpotong: pelat di tampak samping, web di tampak atas.
CUT = 'fill="var(--beton-tepi)" fill-opacity="0.5"'
#: Isi kotak keterangan untuk beton solid; di gambarnya digambar :func:`_hatched`.
SOLID_FILL = "repeating-linear-gradient(135deg,var(--beton-tepi) 0 1px,transparent 1px 5px)"
RATIO_LEGEND = (("sampai 70%", RATIO_STEPS[0][1]), ("70–80%", RATIO_STEPS[1][1]),
                ("80–90%", RATIO_STEPS[2][1]), ("90–100%", RATIO_STEPS[3][1]),
                ("lebih dari 100%", OVER[0]))


def ratio_colors(ratio: float) -> tuple[str, str]:
    for top, fill, ink in RATIO_STEPS:
        if ratio <= top:
            return fill, ink
    return OVER


def _text(x: float, y: float, text: str, size: float = 11, anchor: str = "middle", extra: str = "") -> str:
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size:g}" text-anchor="{anchor}" {extra}>'
            f"{html.escape(text)}</text>")


def _line(x1: float, y1: float, x2: float, y2: float, extra: str = "") -> str:
    return (f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="var(--redup)" stroke-width="0.8" {extra}/>')


def _span_dimension(x1: float, x2: float, y: float, text: str, size: float = 12, at: float | None = None) -> str:
    """``at``: letak tulisannya, bila tidak di tengah garis."""
    tick = "".join(_line(x - 3, y + 3, x + 3, y - 3, 'style="stroke-width:1.2"') for x in (x1, x2))
    return _line(x1, y, x2, y) + tick + _text((x1 + x2) / 2 if at is None else at, y - 5, text, size)


def _hatched(ring: Sequence[tuple[float, float]], step: float = 7.0) -> str:
    """Beton solid: isi dan arsiran miring di dalam ``ring``."""
    shape = shapely.Polygon(ring).buffer(0)
    if shape.is_empty:                            # seluruhnya di luar bagian yang digambar
        return ""
    x0, y0, x1, y1 = shape.bounds
    slants = [((v - y1, y1), (v - y0, y0)) for v in np.arange(np.ceil((x0 + y0) / step), (x1 + y1) / step) * step]
    cut = shapely.get_parts(shapely.intersection(shapely.MultiLineString(slants), shape)) if slants else []
    lines = "".join("M{:.1f},{:.1f}L{:.1f},{:.1f}".format(*p.coords[0], *p.coords[-1]) for p in cut if p.geom_type == "LineString")
    edge = "L".join(f"{a:.1f},{b:.1f}" for a, b in ring)
    return (f'<g class="solid" pointer-events="none" stroke="var(--beton-tepi)"><path d="M{edge}Z" fill="var(--beton-tepi)" '
            f'fill-opacity="0.2" stroke-width="0.9"/><path d="{lines}" fill="none" stroke-width="0.9" opacity="0.8"/></g>')


def _solid(stations: Sequence[float], one: Sequence[float], other: Sequence[float],
           x: Callable[[float], float], y: Callable[[float], float]) -> str:
    """Beton solid di antara dua garis."""
    return _hatched([*((x(s), y(v)) for s, v in zip(stations, one)),
                     *((x(s), y(v)) for s, v in zip(reversed(stations), reversed(other)))])


def _parts(sections: DeckSections, stations: Sequence[float]) -> list[tuple[bool, slice]]:
    """Bagian solid (``True``) dan berongga di sepanjang ``stations``, yang sudah memuat batasnya."""
    out: list[tuple[bool, slice]] = []
    for k, (a, b) in enumerate(zip(stations, stations[1:])):
        solid = sections.is_solid((a + b) / 2)
        if out and out[-1][0] == solid:
            out[-1] = solid, slice(out[-1][1].start, k + 2)
        else:
            out.append((solid, slice(k, k + 2)))
    return out


def _sgcw_labels(blocks: Iterable[Block], scale: float) -> list[tuple[float, str]]:
    """Stasiun dan tulisan SGCW: nama setiap segmen, atau satu nama untuk semuanya bila tidak muat."""
    found: dict[int, list[Block]] = {}
    for b in blocks:
        if b.kind == "sgcw":
            found.setdefault(b.span, []).append(b)
    out = []
    for parts in found.values():
        if any(b.length * scale <= 5.6 * len(sgcw_name(b.index)) for b in parts):
            lo, hi = min(b.start for b in parts), max(b.end for b in parts)
            out += [((lo + hi) / 2, "SGCW")] if (hi - lo) * scale > 5.6 * 4 else []
        else:
            out += [((b.start + b.end) / 2, sgcw_name(b.index)) for b in parts]
    return out


def elevation(project: Project, sections: DeckSections, *, pier: int | None = None,
              ratios: Mapping[int, float] | None = None, marker: float | None = None,
              parts: bool = False, slabs: bool = False, span: int | None = None, tall: bool = False,
              between: int | None = None) -> str:
    """Tampak samping terhadap muka atas dek. ``pier`` membatasi gambar ke dua lengan satu
    pier; ``ratios`` (nomor segmen ke berat/kapasitas) mengganti warna jenis ruas; ``parts``
    menambah ukuran SGCW, closure, dan setiap lengan; ``slabs`` menggambar pelat atas dan bawah
    penuh beserta tebalnya; ``span`` membatasi gambar ke sekitar SGCW bentang itu; ``tall``
    menggambar pier setinggi isiannya beserta ukurannya, bukan hanya bagian atasnya; ``between``
    membatasi gambar ke satu bentang tengah, dari pier ke pier."""
    layout = sections.layout
    view = _view(project, layout, pier, span) if between is None else _between_piers(project, layout, between)
    if view is None:
        return ""
    blocks, s0, s1 = view.blocks, view.lo, view.hi
    seats = [bearing_station(project, i) for i in range(len(project.piers))]
    sides = {i: pier_side(project, i) for i, at in enumerate(seats) if pier in (None, i) and s0 - TOL <= at <= s1 + TOL}
    left, right = view.edges
    scale = (W - 2 * PAD) / (right - left)
    thick = {name: _breaks(project, sections, view, name) for name in ("top", "bottom")} if slabs else {}
    kinks = [b.station for found in thick.values() for b in found]
    shapes = [(b, _block_shape(sections, b, kinks, s0, s1)) for b in blocks]
    deepest = max(d for _, (_, depth, _, _) in shapes for d in depth)
    # Tinggi diperbesar supaya profilnya terbaca, paling sedikit skala sebenarnya.
    zoom = max(1.0, round((105 if pier is None else 130) / (deepest * scale), 1))
    if span is not None:                          # dirapatkan, supaya isiannya tetap terlihat di bawahnya
        zoom = max(0.1, round(95 / (deepest * scale), 1))
    soffit = {i: _soffit(shapes, seats[i]) for i in sides}
    if tall and sides:                            # pier yang tinggi mengecilkan pembesarannya
        whole = max(soffit[i] + side.height for i, side in sides.items())
        zoom = max(0.1, min(zoom, round(TALL / (whole * scale), 1)))
    top, vertical = 52.0 if span is None else 82.0, scale * zoom

    def x(station: float) -> float:
        return PAD + (station - left) * scale

    out: list[str] = []
    foot = top + deepest * vertical + (34 if span is None else 42)      # di SGCW bearingnya perlu terlihat
    lowest = foot
    for i, side in sides.items():
        at, y0 = x(side.pier.station), top + soffit[i] * vertical
        drawn, end = _pier(side, lambda v, at=at: at + v * scale, y0, vertical, None if tall else foot)
        out += drawn
        if tall:
            sized, low = _pier_sizes(side, lambda v, at=at: at + v * scale, y0 + side.parts[-1].drop[0] * vertical, end,
                                     -1 if i and i == len(project.piers) - 1 else 1)
            out += sized
            foot, lowest = max(foot, end), max(lowest, low)
        out.append(_line(at, 30, at, end + 6, 'stroke-dasharray="8 3 2 3" pointer-events="none"'))
        out.append(f'<rect x="{at - 20:.1f}" y="6" width="40" height="22" rx="11" '
                   f'fill="var(--permukaan)" stroke="var(--redup)"/>')
        out.append(_text(at, 21.5, side.pier.id, 13, extra='font-weight="600"'))
        if span is not None and isinstance(side.pier, TransitionPier):
            out += _end_sizes(x, side.pier, view.origin, seats[i], 1 if i == 0 else -1, top, foot)

    for b, (stations, depth, upper, lower) in shapes:
        ratio = None if ratios is None or b.kind != "segment" else ratios.get(b.index)
        fill, ink = (KIND_FILL[b.kind], "var(--tinta)") if ratio is None else ratio_colors(ratio)
        if ratios is not None and ratio is None:
            fill = "var(--beton)"
        edge = [(x(s), top) for s in (stations[0], stations[-1])]
        edge += [(x(s), top + d * vertical) for s, d in zip(reversed(stations), reversed(depth))]
        tip = f"{b.name}\nPanjang {num(b.length)} m, stasiun {num(b.start)}–{num(b.end)}"
        tip += f"\nTinggi {num(depth[0])}–{num(depth[-1])} m"
        runs = _parts(sections, stations)
        if solid := sum(stations[at][-1] - stations[at][0] for on, at in runs if on):
            tip += f"\nSolid {num(solid)} m"
        if ratio is not None:
            tip += f"\nBerat basah {num(ratio * 100, 1)}% kapasitas"
        points = " ".join(f"{a:.1f},{c:.1f}" for a, c in edge)
        out.append(f'<polygon points="{points}" fill="{fill}" stroke="var(--beton-tepi)" '
                   f'stroke-width="1" data-tip="{html.escape(tip)}"/>')
        for on, at in runs:
            part, zero = stations[at], [0.0] * len(stations[at])
            if on:
                out.append(_solid(part, zero, depth[at], x, lambda v: top + v * vertical))
            elif slabs:
                for one, other in ((zero, upper[at]), (lower[at], depth[at])):
                    out.append(_band(part, one, other, x, lambda v: top + v * vertical))
            for values in () if slabs or on else (upper[at], lower[at]):
                path = " ".join(f"{x(s):.1f},{top + v * vertical:.1f}" for s, v in zip(part, values))
                out.append(f'<polyline points="{path}" fill="none" stroke="{ink}" stroke-width="0.7" '
                           f'stroke-dasharray="3 2" opacity="0.45" pointer-events="none"/>')
        long = stations[-1] - stations[0]
        wide, middle = long * scale, x((stations[0] + stations[-1]) / 2)
        label = {"segment": f"{b.index}", "arm": f"Kantilever {num(long)} m", "closure": "CL"}.get(b.kind, "")
        if b.kind == "segment" and wide > 27:
            label = f"SG{b.index:02d}"
        ink_style = f'style="fill:{ink}" pointer-events="none"'
        middle_y = top + min(depth) * vertical / 2
        if label and wide > 5.2 * len(label):
            out.append(_text(middle, middle_y + (0 if ratio is not None and wide > 24 else 4), label,
                             10, extra=ink_style))
        if ratio is not None and wide > 24:
            out.append(_text(middle, middle_y + 13, num(ratio * 100, 1), 10,
                             extra=ink_style + ' font-weight="600"'))
    for station, label in _sgcw_labels(blocks, scale):
        level = next(min(depth) for b, (_, depth, _, _) in shapes if b.start - TOL <= station <= b.end + TOL)
        out.append(_text(x(station), top + level * vertical / 2 + 4, label, 10, extra=_ON_SGCW))

    if slabs:
        def inside(station: float, offset: float, lower: bool) -> float:
            hit = next(v for b, v in shapes if v[0][0] - TOL <= station <= v[0][-1] + TOL)
            return top + float(np.interp(station, hit[0], hit[3] if lower else hit[2])) * vertical + offset
        _values(out, thick["top"], x, lambda s: inside(s, 12, False), sections)
        _values(out, thick["bottom"], x, lambda s: inside(s, -5, True), sections)

    y = (lowest if tall else foot) + 26
    if span is not None:
        y = _marks(out, view, [b.station for found in thick.values() for b in found], x,
                   lambda s: top, foot) - 6
    elif parts and pier is None:
        joints = {round(s, 6) for b in blocks if b.span is not None for s in (b.start, b.end)}
        counterweight = [b for b in blocks if b.kind == "sgcw"]          # panjang tiap segmennya di halaman Segmentasi
        joints -= {round(b.start, 6) for b in counterweight} & {round(b.end, 6) for b in counterweight}
        joints |= {p.station for p in project.piers} | {s0, s1}
        ordered = sorted({round(s, 6) for s in joints})
        pieces = list(zip(ordered, ordered[1:]))
        for (a, b), at in zip(pieces, _spread([x((a + b) / 2) for a, b in pieces], 21)):
            out.append(_span_dimension(x(a), x(b), y, num(b - a), 11, at))
        y += 24
    if span is not None:
        pass
    elif between is not None:
        start, end = (p.station for p in project.piers[between:between + 2])
        joints = [start, *(s for b in blocks if b.span == between for s in (b.start, b.end)), end]
        for a, b in zip(joints, joints[1:]):
            out.append(_span_dimension(x(a), x(b), y, f"{num(b - a)} m", 11))
        y += 24
        out.append(_span_dimension(x(start), x(end), y, f"{num(end - start)} m"))
    elif pier is None:
        for a, b in zip(project.piers, project.piers[1:]):
            out.append(_span_dimension(x(a.station), x(b.station), y, f"{num(b.station - a.station)} m"))
    else:
        main = project.piers[pier]
        out.append(_span_dimension(x(s0), x(main.station), y, f"DS {num(main.station - s0)} m"))
        out.append(_span_dimension(x(main.station), x(s1), y, f"US {num(s1 - main.station)} m"))
    if marker is not None and s0 <= marker <= s1:
        out.append(f'<line x1="{x(marker):.1f}" y1="{top - 14}" x2="{x(marker):.1f}" y2="{foot:.1f}" '
                   f'stroke="var(--bahaya)" stroke-width="2"/>')
    note = "Skala tegak sama dengan mendatar" if zoom == 1 else f"Tinggi digambar {num(zoom, 1)} kali"
    if span is not None:
        note = f"Tampak samping. {note}"
    out.append(_text(PAD, y + 20, f"{note}. Arah kanan = stasiun naik (US).", 11, "start",
                     'class="redup"'))
    return (f'<svg viewBox="0 0 {W:g} {y + 28:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Tampak samping dek">{"".join(out)}</svg>')


def silhouette(project: Project, sections: DeckSections, wide: float = 400.0, tall: float = 100.0) -> str:
    """Tampak samping kecil tanpa tulisan, untuk daftar proyek. Tingginya paling banyak tiga kali skala mendatar."""
    view = _view(project, sections.layout, None, None)
    if view is None:
        return ""
    sides = {i: pier_side(project, i) for i in range(len(project.piers))}
    left, right = view.edges
    scale = (wide - 8) / (right - left)
    shapes = [(b, _block_shape(sections, b, (), view.lo, view.hi)) for b in view.blocks]
    soffit = {i: _soffit(shapes, bearing_station(project, i)) for i in sides}
    vertical = min(3 * scale, (tall - 8) / max(soffit[i] + side.height for i, side in sides.items()))

    def x(station: float) -> float:
        return 4 + (station - left) * scale

    out: list[str] = []
    for i, side in sides.items():
        out += _pier(side, lambda v, at=x(side.pier.station): at + v * scale, 4 + soffit[i] * vertical, vertical)[0]
    for b, (stations, depth, _, _) in shapes:
        points = [f"{x(s):.1f},4" for s in (stations[0], stations[-1])]
        points += [f"{x(s):.1f},{4 + d * vertical:.1f}" for s, d in zip(reversed(stations), reversed(depth))]
        out.append(f'<polygon points="{" ".join(points)}" fill="{KIND_FILL[b.kind]}" stroke="var(--beton-tepi)" stroke-width="0.6"/>')
    return (f'<svg viewBox="0 0 {wide:g} {tall:g}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Tampak samping {len(project.spans)} bentang">{"".join(out)}</svg>')


def _with_piers(left: float, right: float, sides: Iterable[PierSide]) -> tuple[float, float]:
    """Tepi gambar yang diperlebar sampai as pier, kolom, dan pierhead."""
    reach = [side.pier.station + v for side in sides for v in (0.0, *(v for part in side.parts for v in part.along))]
    return min([left, *reach]), max([right, *reach])


def _end_sizes(x: Callable[[float], float], pier: TransitionPier, edge: float, seat: float, inward: int, top: float,
               foot: float) -> list[str]:
    """Jarak as pier ke ujung box dan ke garis bearing, di atas dek. ``inward``: arah dek di gambar."""
    at, out = x(pier.station), []
    clear = max(0.0, *(inward * (x(v) - at) for v in (edge, seat))) + 9            # tulisannya sesudah ukuran terpanjang
    for level, station, low, name, size in ((top - 32, seat, foot, "bearing", pier.bearing_offset),
                                            (top - 11, edge, top, "ujung box", pier.box_gap)):
        out += [_line(x(station), level - 5, x(station), low, 'stroke-dasharray="4 3" pointer-events="none"'),
                _named(at, x(station), level, ""),
                _text(at + inward * clear, level + 4, f"as pier ke {name} {num(size)} m", 12, "start" if inward > 0 else "end")]
    return out


def _soffit(shapes: Iterable[tuple[Block, tuple]], station: float) -> float:
    """Sisi bawah box di satu stasiun, m dari muka atas dek."""
    return max((float(np.interp(station, stations, depth)) for b, (stations, depth, _, _) in shapes
                if b.start - TOL <= station <= b.end + TOL), default=0.0)


def _pier_words(side: PierSide) -> list[str]:
    """Tipe dan ukuran pier, untuk ditulis di gambarnya."""
    pier, column, out = side.pier, side.pier.column, []
    if side.missing != "ukuran belum diisi":
        out.append(f"{'2 kaki' if len(side.columns) == 2 else 'Kolom'} {num(column.length)} × {num(column.width)} m")
        if column.wall:
            out.append(f"dinding {num(column.wall)} m")
        if len(side.columns) == 2 and not side.missing:
            out.append(f"as ke as {num(side.axes[1] - side.axes[0])} m")
    kind = PIER_KINDS[pier.kind] if isinstance(pier, MainPier) else "Side Pier"
    return [kind, *out, *([side.missing] if side.missing else [])]


def _pier(side: PierSide, x: Callable[[float], float], y0: float, vertical: float, foot: float | None = None,
          on: bool = True, concrete: str = "var(--beton)") -> tuple[list[str], float]:
    """Satu pier tampak samping, mulai sisi bawah box di ``y0``; ``x`` dari jarak ke stasiun pier.

    Tanpa ``foot`` tingginya menurut isian. Dengan ``foot`` kolomnya dipotong di sana, dan bagian di
    atas kolom dipendekkan bila perlu. Garis putus: ukuran belum diisi, atau ``on`` salah karena
    piernya belum ada. Mengembalikan gambarnya dan letak dasarnya."""
    head = side.parts[-1].drop[0]
    if foot is not None and head > 0:
        vertical = min(vertical, max(foot - y0 - STUB, 0.0) / head)
    end = y0 + side.height * vertical if foot is None else foot
    dashed = 'stroke-dasharray="4 3"' if side.missing or not on else ""
    shapes = []
    for part in side.parts:
        a, b = map(x, part.along)
        middle, half = (a + b) / 2, max(b - a, 5.0) / 2             # yang tipis tetap terlihat
        a, b, top = middle - half, middle + half, y0 + part.drop[0] * vertical
        low = end if part.kind == "column" else y0 + part.drop[1] * vertical
        fill = "none" if not on else "var(--seri-2)" if part.kind == "bearing" else concrete
        edge = f"M{a:.1f},{low:.1f}V{top:.1f}H{b:.1f}V{low:.1f}"    # sisi bawah kolom yang dipotong terbuka
        shapes.append(f'<path class="pier-{part.kind}" d="{edge}{"" if part.kind == "column" and foot is not None else "Z"}" '
                      f'fill="{fill}" fill-opacity="{0.35 if side.missing else 1}" '
                      f'stroke="var({"--beton-tepi" if on else "--redup"})" stroke-width="0.9" {dashed}/>')
    pier, known = side.pier, side.missing != "ukuran belum diisi"
    tip = [f"{pier.id}, {_pier_words(side)[0]}", *_pier_words(side)[1:]]
    if known:
        tip.append(f"tinggi {num(pier.column.height)} m")
        if isinstance(pier, TransitionPier) and pier.pierhead:
            tip.append(f"pierhead {num(pier.pierhead.length)} × {num(pier.pierhead.depth)} m")
        if on_bearings(pier):
            tip.append(f"{len(pier.bearings)} bearing, tinggi {num(pier.bearing_height)} m")
    return [f'<g data-tip="{html.escape(chr(10).join(tip))}">{"".join(shapes)}</g>'], end


def _pier_sizes(side: PierSide, x: Callable[[float], float], head: float, foot: float,
                toward: int) -> tuple[list[str], float]:
    """Dasar, tinggi kolom, dan tulisan ukuran di bawah satu pier. ``toward``: sisi garis tingginya.
    Mengembalikan gambarnya dan tepi bawah tulisannya."""
    a, b = x(min(c.along[0] for c in side.columns)), x(max(c.along[1] for c in side.columns))
    spring, words = side.pier.base is not None, _pier_words(side)
    wide = max(0.0, 26 - (b - a)) / 2 if spring else 0.0            # gelombangnya perlu tempat
    out = [_ground(a - wide, b + wide, foot, spring)]
    if side.missing != "ukuran belum diisi":
        at = b + 12 if toward > 0 else a - 12
        out += [_line(at, head, at, foot), _line(at - 4, head, at + 4, head), _line(at - 4, foot, at + 4, foot),
                _text(at + 6 * toward, (head + foot) / 2 + 4, num(side.pier.column.height), 12,
                      "start" if toward > 0 else "end")]
    half, middle = max(map(len, words)) * 2.9, (a + b) / 2
    middle = min(max(middle, half + 4), W - half - 4)              # pier ujung tetap di dalam gambar
    for n, text in enumerate(words):
        out.append(_text(middle, foot + 24 + 14 * n, text, 11, extra='font-weight="600"' if n == 0 else 'class="redup"'))
    return out, foot + 24 + 14 * (len(words) - 1)


def pier_table_view(project: Project, sections: DeckSections, pier: int) -> str:
    """Notasi pier table: letak inti, kedua SGPT, kantilever, dan lengan dari as, dengan ukurannya."""
    main, layout = project.piers[pier], sections.layout
    if not isinstance(main, MainPier) or pier not in layout.arms:
        return ""
    root, arm = main.root_length, layout.arms[pier]
    half = root + min(max(0.8 * root, 4.0), arm - root)          # sebagian kantilever, lalu garis putus
    cut, center = half < arm - TOL, main.station
    scale, top, high = (W - 2 * PAD) / (2 * half), 112.0, 110.0

    def x(offset: float) -> float:
        return W / 2 + offset * scale

    here = [b for b in layout.blocks if b.pier == pier and b.start < center + half - TOL and b.end > center - half + TOL]
    joints = [center + sign * root for sign in (-1, 1)]
    shapes = [(b, _block_shape(sections, b, joints, center - half, center + half)) for b in here]
    deepest = max(d for _, (_, depth, _, _) in shapes for d in depth)
    side = pier_side(project, pier)
    foot = top + high + 62
    out, _ = _pier(side, x, top + high, high / deepest, foot)
    colors = {"core": "var(--seri-1)", "end": "var(--seri-2)"}
    for b, (stations, depth, upper, lower) in shapes:
        edge = [(x(s - center), top) for s in (stations[0], stations[-1])]
        edge += [(x(s - center), top + d / deepest * high) for s, d in zip(reversed(stations), reversed(depth))]
        points = " ".join(f"{p:.1f},{q:.1f}" for p, q in edge)
        out.append(f'<polygon points="{points}" fill="{colors.get(b.kind, KIND_FILL[b.kind])}" stroke="var(--beton-tepi)" '
                   f'stroke-width="1" fill-opacity="{0.45 if b.kind in colors else 1}" data-tip="{html.escape(KIND_NAME[b.kind])}"/>')
        for solid, at in _parts(sections, stations):
            part = [s - center for s in stations[at]]
            if solid:
                out.append(_solid(part, [0.0] * len(part), depth[at], x, lambda d: top + d / deepest * high))
                long = part[-1] - part[0]
                name, size = "Solid", f"{num(long)} m"                               # satu baris, atau dua bila sempit
                words = [f"{name} {size}"] if long * scale > 7.5 * len(f"{name} {size}") else [name, size]
                if long * scale > 7.5 * max(map(len, words)):
                    out += [_text(x((part[0] + part[-1]) / 2), top + high * 0.72 + 16 * k, word, 13,
                                  extra=f'font-weight="600" {_HALO}') for k, word in enumerate(words)]
                continue
            for values in (upper, lower):         # rongganya berhenti di batas solid
                path = " ".join(f"{x(s):.1f},{top + v / deepest * high:.1f}" for s, v in zip(part, values[at]))
                out.append(f'<polyline points="{path}" fill="none" stroke="var(--tinta)" stroke-width="0.8" '
                           'stroke-dasharray="4 3" opacity="0.55" pointer-events="none"/>')
    if cut:
        for sign in (-1, 1):                      # garis putus: kantilevernya masih berlanjut
            a, low = x(sign * half), top + high * 0.95
            out.append(f'<path d="M{a:.1f},{top - 8:.1f}V{top + 34:.1f}l-7,7l14,10l-7,7V{low + 8:.1f}" fill="none" '
                       'stroke="var(--permukaan)" stroke-width="7"/>'
                       f'<path d="M{a - sign * 4:.1f},{top - 8:.1f}V{top + 34:.1f}l-7,7l14,10l-7,7V{low + 8:.1f}" fill="none" '
                       'stroke="var(--beton-tepi)" stroke-width="1"/>')
    out.append(_line(W / 2, top, W / 2, foot + 46, 'stroke-dasharray="8 3 2 3"'))
    out.append(f'<rect x="{W / 2 - 20:.1f}" y="6" width="40" height="22" rx="11" fill="var(--permukaan)" stroke="var(--redup)"/>')
    out.append(_text(W / 2, 21.5, main.id, 13, extra='font-weight="600"'))

    core, bold = main.core_length / 2, 'font-weight="600" pointer-events="none"'
    out += [_line(x(s), top - 4, x(s), top - (62 if abs(s) == root else 30), 'opacity="0.6"')
            for s in (-root, -core, core, root)]
    out.append(_span_dimension(x(-root), x(root), top - 58, f"Pier table {num(2 * root)} m", 13))
    out.append(_span_dimension(x(-core), x(core), top - 24, f"Inti pier table {num(2 * core)} m", 13))
    ends = [(-root, -core), (core, root)] if main.end_length > TOL else []
    for a, b in ends:
        text = f"SGPT {num(b - a)} m" if (b - a) * scale > 80 else f"{num(b - a)} m"
        out.append(_span_dimension(x(a), x(b), top - 24, text, 13))
        if (b - a) * scale > 46:
            out.append(_text(x((a + b) / 2), top + high * 0.45, "SGPT", 13, extra=bold))
    cuts = sections.cuts(center - core, center)   # tulisannya di bagian berongga, bila ada
    a, b = max(zip(cuts, cuts[1:]), key=lambda p: (not sections.is_solid(sum(p) / 2), p[1] - p[0]))
    out.append(_text(x((a + b) / 2 - center if core * scale > 60 else 0), top + high * 0.45, "Inti", 13, extra=bold))
    if arm - root > TOL:
        for b, (stations, *_) in shapes:
            a, z = x(stations[0] - center), x(stations[-1] - center)
            if b.kind in ("arm", "segment") and z - a > 46:
                name = "Kantilever" if b.kind == "arm" else f"SG{b.index:02d}"
                out.append(_text((a + z) / 2, top + high * 0.45, name, 13, extra=bold))
        end = x(half) - (8 if cut else 0)
        for start, y, text in ((root, foot + 4, f"Kantilever {num(arm - root)} m, dibagi menjadi segmen"),
                               (0.0, foot + 40, f"Lengan dari as {num(arm)} m")):
            out.append(_line(x(start), top + high + 6 if start else foot + 30, x(start), y + 6, 'opacity="0.6"'))
            if cut:                               # masih berlanjut: panah, bukan garis batas
                out += [_line(x(start), y, end, y), _line(x(start) - 3, y + 3, x(start) + 3, y - 3, 'style="stroke-width:1.2"'),
                        f'<path d="M{end:.1f},{y - 4:.1f}l10,4l-10,4z" fill="var(--redup)"/>',
                        _text((x(start) + end) / 2, y - 5, text, 13)]
            else:
                out.append(_span_dimension(x(start), end, y, text, 13))
    for n, text in enumerate((*_pier_words(side), "Tinggi tidak berskala")):
        out.append(_text(PAD, foot - 14 + 16 * n, text, 12, "start", 'font-weight="600"' if n == 0 else 'class="redup"'))
    return (f'<svg viewBox="0 0 {W:g} {foot + 62:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Notasi pier table">{"".join(out)}</svg>')


def _block_shape(sections: DeckSections, block: Block, extra: Iterable[float] = (),
                 lo: float = -np.inf, hi: float = np.inf):
    """Stasiun, tinggi, dan tepi atas serta bawah rongga di sepanjang satu ruas, dibatasi
    ``lo`` sampai ``hi``. ``extra``: stasiun yang harus ikut, misalnya titik perubahan tebal.
    Batas solid selalu ikut; tepi rongganya di sana dibuang oleh :func:`_parts`."""
    a, z = max(block.start, lo), min(block.end, hi)
    count = 2 if block.kind in ("core", "closure") else max(2, int(z - a) + 1)
    stations = [float(s) for s in np.linspace(a, z, count)]
    if inside := {float(s) for s in (*extra, *sections.cuts(a, z)) if a + TOL < s < z - TOL}:
        stations = sorted({*stations, *inside})
    dims = [sections.dims_in_block(block, s) for s in stations]
    return (stations, [d.depth for d in dims], [d.top for d in dims], [d.depth - d.bottom for d in dims])


# --- tebal web dan pelat ----------------------------------------------------------------

@dataclass(frozen=True)
class _View:
    """Bagian dek yang digambar, dan asal ukur jaraknya."""
    blocks: list[Block]
    lo: float
    hi: float
    origin: float | None = None   # as pier atau ujung dek
    legend: str = ""
    joints: tuple[float, ...] = ()               # sambungan yang selalu diberi jarak
    reach: tuple[float, float] | None = None     # tepi gambar bila piernya menonjol dari ujung dek

    @property
    def edges(self) -> tuple[float, float]:
        return self.reach or (self.lo, self.hi)


@dataclass(frozen=True)
class _Break:
    """Titik perubahan tebal; nilainya berbeda di kedua sisi bila tebalnya melompat."""
    station: float
    before: float
    after: float


#: Panjang ujung lengan yang ikut digambar di sekitar SGCW, dan panjang gambar paling sedikit, m.
TIP, AROUND = 8.0, 25.0


def _view(project: Project, layout: Layout, pier: int | None, span: int | None) -> _View | None:
    if span is not None:
        return _around_sgcw(project, layout, span)
    blocks = [b for b in layout.blocks if pier is None or b.pier == pier]
    if not blocks:
        return None
    lo, hi = min(b.start for b in blocks), max(b.end for b in blocks)
    if pier is None:
        return _View(blocks, lo, hi, reach=_with_piers(lo, hi, (pier_side(project, i) for i in range(len(project.piers)))))
    return _View(blocks, lo, hi, project.piers[pier].station,
                 "Angka di titik perubahan tebal: jarak dari as pier, lalu stasiun, dalam m")


def _between_piers(project: Project, layout: Layout, span: int) -> _View | None:
    """Satu bentang tengah: kedua lengan dan closure-nya, sampai sisi luar kedua inti pier table."""
    ends = [b for b in layout.blocks if b.kind == "core" and b.pier in (span, span + 1)]
    if len(ends) < 2:
        return None
    lo, hi = min(b.start for b in ends), max(b.end for b in ends)
    blocks = sorted((b for b in layout.blocks if b.start > lo - TOL and b.end < hi + TOL), key=lambda b: b.start)
    return _View(blocks, lo, hi, reach=_with_piers(lo, hi, [pier_side(project, i) for i in (span, span + 1)]))


def _around_sgcw(project: Project, layout: Layout, span: int) -> _View | None:
    """SGCW, closure, dan ujung lengan di bentang samping, sampai sambungan segmen terdekat."""
    here = [b for b in layout.blocks if b.span == span]
    if not any(b.kind == "sgcw" for b in here):
        return None
    lo, hi = min(b.start for b in here), max(b.end for b in here)
    first = isinstance(project.piers[span + 1], MainPier)       # SGCW di kiri, lengannya di kanan
    pier, side = (span + 1, "DS") if first else (span, "US")
    arm = sorted((b for b in layout.blocks if b.pier == pier and b.side == side),
                 key=lambda b: b.start, reverse=not first)
    reach, long = max(TIP, AROUND - (hi - lo)), 0.0
    for b in arm:
        if long < reach - TOL:
            here.append(b)
            long += min(b.length, reach - long) if b.kind == "arm" else b.length
    origin = layout.deck_start if first else layout.deck_end
    lo, hi = (lo, hi + long) if first else (lo - long, hi)
    joints = tuple(s for b in here if b.span == span for s in (b.start, b.end))
    return _View(sorted(here, key=lambda b: b.start), lo, hi, origin,
                 "Angka di bawah gambar: jarak dari ujung dek, lalu stasiun, dalam m", joints,
                 _with_piers(lo, hi, [pier_side(project, span if first else span + 1)]))


def _typed(project: Project, layout: Layout, name: str) -> list[float]:
    """Stasiun semua titik yang diisi untuk tebal ``name``, di kedua lengan setiap pier dan di SGCW."""
    out: list[float] = []
    for i, pier in enumerate(project.piers):
        if not isinstance(pier, MainPier) or i not in layout.arms:
            continue
        if name == "bottom":
            own = pier.profile.constant_length
            distances = [pier.core_length / 2 if own is None else own]
        else:
            rule = getattr(pier.profile, name)
            distances = [p.distance for p in rule.points] if rule.kind == "distance" else []
        out += [pier.station + sign * d for d in distances if d <= layout.arms[i] + TOL for sign in (-1, 1)]
    for i, span in enumerate(project.spans):
        rule, blocks = getattr(span, f"sgcw_{name}"), sgcw_blocks(layout, i)
        if rule is not None and blocks:
            first, long = isinstance(project.piers[i + 1], MainPier), sum(b.length for b in blocks)
            out += [layout.deck_start + p.distance if first else layout.deck_end - p.distance
                    for p in rule.points if p.distance <= long + TOL]
    return out


def _breaks(project: Project, sections: DeckSections, view: _View, name: str) -> list[_Break]:
    """Ujung gambar, titik yang diisi, batas solid, dan sambungan yang tebalnya memang berubah.

    Nilainya dari penampang yang dipakai menghitung, jadi berlaku sama untuk tebal per segmen,
    per jarak, dan peralihan di closure. Pelat bawah lengan melengkung, jadi hanya kedua ujungnya."""
    typed = [*_typed(project, sections.layout, name), *(s for z in sections.solids for s in (z.start, z.end))]
    pieces: list[tuple[float, float, float, float, bool]] = []
    for b in view.blocks:
        a, z = max(b.start, view.lo), min(b.end, view.hi)
        cuts = [a, *sorted({round(s, 9) for s in typed if a + TOL < s < z - TOL}), z]
        values = [getattr(sections.dims_in_block(b, s), name) for s in cuts]
        curved = name == "bottom" and b.pier is not None
        pieces += [(*p, curved) for p in zip(cuts, cuts[1:], values, values[1:])]
    out = [_Break(pieces[0][0], pieces[0][2], pieces[0][2])]
    for (a, joint, u, v, bent), (start, end, p, q, bent_too) in zip(pieces, pieces[1:]):
        slopes = (v - u) / (joint - a), (q - p) / (end - start)
        if (abs(v - p) > 1e-9 or (abs(slopes[0] - slopes[1]) > 1e-9 and not (bent and bent_too))
                or start - joint > TOL or any(abs(joint - s) <= TOL for s in typed)):
            out.append(_Break(joint, v, p))
    return [*out, _Break(pieces[-1][1], pieces[-1][3], pieces[-1][3])]


def _band(stations: Sequence[float], one: Sequence[float], other: Sequence[float],
          x: Callable[[float], float], y: Callable[[float], float]) -> str:
    """Beton terpotong di antara dua garis."""
    points = [(x(s), y(v)) for s, v in zip(stations, one)]
    points += [(x(s), y(v)) for s, v in zip(reversed(stations), reversed(other))]
    return (f'<path d="M{"L".join(f"{a:.1f},{b:.1f}" for a, b in points)}Z" {CUT} stroke="var(--beton-tepi)" '
            'stroke-width="0.8" pointer-events="none"/>')


def _values(out: list[str], breaks: Sequence[_Break], x: Callable[[float], float],
            y: Callable[[float], float], sections: DeckSections) -> None:
    """Tulis tebal di setiap bagian yang tetap, lalu di ujung bagian yang berubah selama ada tempat.
    Bagian solid tidak punya tebal pelat atau web."""
    flat: list[list[float]] = []
    ends: list[tuple[float, float, str]] = []
    for p, q in zip(breaks, breaks[1:]):
        if q.station - p.station < 0.02 or sections.is_solid((p.station + q.station) / 2):       # peralihan 1 cm, atau solid
            continue
        if abs(p.after - q.before) > 1e-9:
            if ends and abs(ends[-1][0] - p.station) < 0.02 and abs(ends[-1][1] - p.after) < 1e-9:
                ends[-1] = (p.station, p.after, "middle")            # puncak atau patahan: satu angka
            else:
                ends.append((p.station, p.after, "start"))
            ends.append((q.station, q.before, "end"))
        elif flat and abs(flat[-1][1] - p.station) < 0.02 and abs(flat[-1][2] - p.after) < 1e-9:
            flat[-1][1] = q.station
        else:
            flat.append([p.station, q.station, p.after])
    known = [(s, v) for a, z, v in flat for s in (a, z)]
    ends = [e for e in ends if not any(abs(e[0] - s) < 0.02 and abs(e[1] - v) < 1e-9 for s, v in known)]
    spots = [((a + z) / 2, v, "middle") for a, z, v in sorted(flat, key=lambda f: f[0] - f[1])] + ends
    taken: list[tuple[float, float]] = []
    for station, value, anchor in spots:
        text = num(value)
        wide, at = 6.2 * len(text) + 4, x(station)
        left = {"middle": at - wide / 2, "start": at + 2, "end": at - 2 - wide}[anchor]
        if any(left < b and a < left + wide for a, b in taken):
            continue
        taken.append((left, left + wide))
        out.append(_text(left + wide / 2, y(station), text, 11, extra=_HALO))


#: Tulisan di atas garis tetap terbaca, dan tidak menghalangi keterangan di bawah penunjuk.
_HALO = ('pointer-events="none" style="paint-order:stroke;stroke:var(--permukaan);stroke-width:2.5px;'
         'stroke-linejoin:round"')


#: Tulisan di atas isi ruas SGCW; garis tepinya menutup sambungan yang dilewatinya.
_ON_SGCW = ('pointer-events="none" style="paint-order:stroke;stroke:var(--perancah);stroke-width:3px;'
            'stroke-linejoin:round"')


def _spread(places: Sequence[float], gap: float) -> list[float]:
    """Geser angka yang terlalu dekat seperlunya, tanpa mengubah urutannya."""
    groups: list[list[float]] = []
    for i, place in enumerate(places):
        groups.append([place - i * gap, 1])
        while len(groups) > 1 and groups[-2][0] / groups[-2][1] > groups[-1][0] / groups[-1][1]:
            total, n = groups.pop()
            groups[-1][0] += total
            groups[-1][1] += n
    centers = [total / n for total, n in groups for _ in range(int(n))]
    return [center + i * gap for i, center in enumerate(centers)]


def _within(places: Sequence[float], gap: float, low: float, high: float) -> list[float]:
    """Seperti :func:`_spread`, dan tidak keluar dari ``low`` sampai ``high`` selama semuanya muat."""
    at = [max(v, low + k * gap) for k, v in enumerate(_spread(places, gap))]
    return [min(v, high - (len(at) - 1 - k) * gap) for k, v in enumerate(at)]


def _marks(out: list[str], view: _View, stations: Iterable[float], x: Callable[[float], float],
           start: Callable[[float], float], foot: float) -> float:
    """Jarak dan stasiun di setiap titik, di bawah ``foot``, dengan garis penunjuk dari ``start``.
    Mengembalikan tepi bawahnya."""
    kept: list[float] = []
    wanted = {round(s, 6) for s in (*stations, *view.joints, view.origin)}
    for s in sorted(s for s in wanted if view.lo - TOL <= s <= view.hi + TOL):
        if kept and s - kept[-1] < 0.02:          # lompatan 1 cm: satu angka, yang lebih dekat ke asal ukur
            kept[-1] = min(kept[-1], s, key=lambda v: abs(v - view.origin))
        else:
            kept.append(s)
    texts = [(num(abs(s - view.origin)), num(s)) for s in kept]
    gap = max(6.2 * len(t) for pair in texts for t in pair) + 7
    if len(kept) > 1:
        gap = min(gap, (W - 24) / (len(kept) - 1))
    places = _spread([x(s) for s in kept], gap)
    shift = max(0.0, 18 - places[0]) or min(0.0, W - 18 - places[-1])
    for s, place, (distance, station) in zip(kept, places, texts):
        a, b = x(s), place + shift
        from_y = foot if abs(s - view.origin) < TOL else start(s)       # garis as tidak menembus angkanya
        out.append(f'<path d="M{a:.1f},{from_y:.1f}V{foot + 4:.1f}L{b:.1f},{foot + 13:.1f}" fill="none" '
                   'stroke="var(--redup)" stroke-width="0.7" stroke-dasharray="2 2" pointer-events="none"/>')
        out.append(_text(b, foot + 25, distance, 11, extra='font-weight="600"'))
        out.append(_text(b, foot + 38, station, 11, extra='class="redup"'))
    return foot + 42


def plan_view(project: Project, sections: DeckSections, *, pier: int | None = None, span: int | None = None,
              marker: float | None = None) -> str:
    """Tampak atas dengan kedua web, dipotong di tengah tinggi rongga box. Untuk satu ``pier``
    ditambah potongan pelat atasnya; ``span`` membatasi gambar ke sekitar SGCW bentang itu."""
    view = _view(project, sections.layout, pier, span)
    if view is None:
        return ""
    lo, hi = view.lo, view.hi
    left_edge, right_edge = view.edges            # sama dengan tampak sampingnya, supaya stasiunnya segaris
    scale = (W - 2 * PAD) / (right_edge - left_edge)

    def x(station: float) -> float:
        return PAD + (station - left_edge) * scale

    out: list[str] = []
    web, top = (_breaks(project, sections, view, name) for name in ("web", "top"))
    head = 18.0
    if pier is not None:
        head = _slab_strip(out, view, top, x, scale, head, sections) + 26

    shapes = [(b, *_web_shape(sections, b, [p.station for p in web], lo, hi)) for b in view.blocks]
    left = max(float(edges[5].max()) for _, _, edges, _ in shapes)
    right = min(float(edges[0].min()) for _, _, edges, _ in shapes)
    across = (120.0 if view.origin is None else 190.0 if span is None else 180.0) / (left - right)
    plan = head + 10

    def y(v: float) -> float:                     # atas = sisi kiri bila melihat ke stasiun naik
        return plan + (left - v) * across

    zoom = num(across / scale, 1)
    out.append(_text(PAD, head, "Tampak atas, dipotong di tengah tinggi rongga. "
                     + ("Skala melintang sama dengan memanjang." if zoom == "1" else f"Lebar digambar {zoom} kali."),
                     11, "start", 'class="redup"'))
    for b, stations, edges, dims in shapes:
        a, z = x(stations[0]), x(stations[-1])
        tip = f"{b.name}\nPanjang {num(b.length)} m, stasiun {num(b.start)}–{num(b.end)}"
        for name, values in (("Web", [d.web for d in dims]), ("Pelat atas", [d.top for d in dims]),
                             ("Bersih antar web", list(edges[3] - edges[2]))):
            u, v = num(values[0]), num(values[-1])
            tip += f"\n{name} {u if u == v else f'{u}–{v}'} m"
        outline = [(x(s), y(v)) for s, v in zip(stations, edges[5])]
        outline += [(x(s), y(v)) for s, v in zip(reversed(stations), edges[0][::-1])]
        out.append(f'<polygon points="{" ".join(f"{p:.1f},{q:.1f}" for p, q in outline)}" fill="{KIND_FILL[b.kind]}" '
                   f'fill-opacity="0.55" stroke="var(--beton-tepi)" stroke-width="0.8" data-tip="{html.escape(tip)}"/>')
        for solid, at in _parts(sections, stations):
            out += [_solid(stations[at], edges[1][at], edges[4][at], x, y)] if solid else [
                _band(stations[at], edges[k][at], edges[k + 1][at], x, y) for k in (1, 3)]
        label = {"segment": f"SG{b.index:02d}", "arm": f"Kantilever {num(stations[-1] - stations[0])} m",
                 "closure": "CL", "core": "" if pier is None else project.piers[pier].id}.get(b.kind, "")
        if label and z - a > 5.6 * len(label) and view.origin is not None:
            out.append(_text((a + z) / 2, y(0) + 3.5, label, 10, extra=_HALO))
    if view.origin is not None:
        out += [_text(x(station), y(0) + 3.5, label, 10, extra=_HALO) for station, label in _sgcw_labels(view.blocks, scale)]
    out.append(_line(x(lo), y(0), x(hi), y(0), 'stroke-dasharray="10 3 2 3" opacity="0.6" pointer-events="none"'))

    def inner(k: int, offset: float) -> Callable[[float], float]:
        def at(station: float) -> float:
            _, stations, edges, _ = next(s for s in shapes if s[1][0] - TOL <= station <= s[1][-1] + TOL)
            return y(float(np.interp(station, stations, edges[k]))) + offset
        return at

    _values(out, web, x, inner(3, 12), sections)
    _values(out, web, x, inner(2, -4), sections)
    bottom = y(right)
    if view.origin is not None:
        bottom = _marks(out, view, [p.station for p in web], x, lambda s: plan, bottom)
        out.append(_text(PAD, bottom + 14, f"{view.legend}. Tebal web dalam m.", 11, "start", 'class="redup"'))
        bottom += 16
    if marker is not None and lo <= marker <= hi:
        out.append(f'<line x1="{x(marker):.1f}" y1="{plan - 6:.1f}" x2="{x(marker):.1f}" y2="{y(right) + 6:.1f}" '
                   'stroke="var(--bahaya)" stroke-width="2"/>')
    return (f'<svg viewBox="0 0 {W:g} {bottom + 10:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Tampak atas dek">{"".join(out)}</svg>')


def _slab_strip(out: list[str], view: _View, top: Sequence[_Break], x: Callable[[float], float], scale: float,
                head: float, sections: DeckSections) -> float:
    """Potongan memanjang pelat atas dengan tebal diperbesar; mengembalikan tepi bawahnya."""
    tall = 34.0 / max(v for p in top for v in (p.before, p.after))
    y0 = head + 10
    out.append(_text(PAD, head, f"Potongan pelat atas, tebal digambar {num(tall / scale, 1)} kali.", 11, "start",
                     'class="redup"'))
    line = [(p.station, v) for p in top for v in ((p.before,) if p.before == p.after else (p.before, p.after))]
    runs: list[tuple[bool, list[tuple[float, float]]]] = []
    for p, q in zip(top, top[1:]):
        solid, ends = sections.is_solid((p.station + q.station) / 2), [(p.station, p.after), (q.station, q.before)]
        if runs and runs[-1][0] == solid:
            runs[-1][1].extend(ends)
        else:
            runs.append((solid, ends))
    for solid, ends in runs:
        out.append((_solid if solid else _band)([s for s, _ in ends], [0.0] * len(ends), [v for _, v in ends], x,
                                                lambda v: y0 + v * tall))
    for b in view.blocks[1:]:
        thick = float(np.interp(b.start, [s for s, _ in line], [v for _, v in line]))
        out.append(_line(x(b.start), y0, x(b.start), y0 + thick * tall, 'opacity="0.6" pointer-events="none"'))
    _values(out, top, x, lambda s: y0 + 34 + 12, sections)
    return _marks(out, view, [p.station for p in top], x, lambda s: y0, y0 + 48)


def _web_shape(sections: DeckSections, block: Block, extra: Iterable[float], lo: float, hi: float):
    """Stasiun, letak melintang keenam tepi (dek, web, web, dek), dan dimensinya di satu ruas.
    ``ValueError`` bila bentuknya tidak sah."""
    a, z = max(block.start, lo), min(block.end, hi)
    stations = sorted({*(float(s) for s in np.linspace(a, z, max(2, int((z - a) / 2) + 1))),
                       *(float(s) for s in extra if a + TOL < s < z - TOL)})
    dims = [sections.dims_in_block(block, s) for s in stations]
    edges = []
    for d in dims:
        section = sections.builder.flat(d)
        if problems := section.problems():        # web yang bersilangan tetap punya tepi, tapi salah
            raise ValueError(f"{block.name}: {problems[0]}")
        level = -(d.depth - d.bottom + d.top) / 2
        outer, inner = (sorted(float(v) for v, _ in _crossings(ring, level)) for ring in (section.outer, section.inner))
        edges.append((float(section.outer[:, 0].min()), outer[0], inner[0], inner[-1], outer[-1],
                      float(section.outer[:, 0].max())))
    return stations, np.array(edges).T, dims


def cross_section(section: Section, max_depth: float | None = None,
                  ducts: Sequence[tuple[float, float, float, str, str]] = ()) -> str:
    """Potongan melintang dengan tinggi, lebar, tebal, dan garis beratnya. ``ducts``: y, z,
    diameter, warna, dan keterangan setiap ducting."""
    outer, inner, d, p = section.outer, section.inner, section.dims, section.props
    left, right = float(outer[:, 0].min()), float(outer[:, 0].max())
    high, low = float(outer[:, 1].max()), min(float(outer[:, 1].min()), -(max_depth or d.depth))
    margin_x, margin_top, width = 74.0, 40.0, 720.0
    scale = (width - 2 * margin_x) / (right - left)

    def x(v: float) -> float:
        return margin_x + (v - left) * scale

    def y(v: float) -> float:
        return margin_top + (high - v) * scale

    def ring(points) -> str:
        return "M" + "L".join(f"{x(a):.1f},{y(b):.1f}" for a, b in points) + "Z"

    height = y(low) + 26
    out = [f'<path d="{"".join(map(ring, section.rings))}" fill="var(--beton)" fill-rule="evenodd" '
           f'stroke="var(--beton-tepi)" stroke-width="2" stroke-linejoin="round"/>']
    if section.solid:
        out.append(_hatched([(x(a), y(b)) for a, b in outer[:-1]], 12.0))
    out.append(_span_dimension(x(left), x(right), 20, f"{num(right - left)} m"))
    xd = x(right) + 26
    out += [_line(xd, y(0), xd, y(-d.depth)), _line(xd - 5, y(0), xd + 5, y(0)),
            _line(xd - 5, y(-d.depth), xd + 5, y(-d.depth)),
            _text(xd + 7, (y(0) + y(-d.depth)) / 2 + 4, num(d.depth), 13, "start")]
    yc = y(-p.ct)
    out.append(f'<line x1="{x(left):.1f}" y1="{yc:.1f}" x2="{x(right):.1f}" y2="{yc:.1f}" '
               f'stroke="var(--seri-1)" stroke-width="1.6" stroke-dasharray="10 4 3 4"/>')
    out.append(_text(x(left) - 6, yc - 4, "garis berat", 11, "end", 'class="redup"'))
    out.append(_text(x(left) - 6, yc + 11, num(p.ct), 12, "end"))
    for a, b, size, color, tip in ducts:
        out.append(f'<circle cx="{x(a):.1f}" cy="{y(b):.1f}" r="{max(size / 2 * scale, 2.4):.1f}" fill="{color}" '
                   f'fill-opacity="0.45" stroke="{color}" stroke-width="1.4" data-tip="{html.escape(tip)}"/>')
    middle = -(d.depth - d.bottom + d.top) / 2
    if abs(middle + p.ct) * scale < 16:           # jangan menimpa garis berat
        middle = -p.ct - 20 / scale
    if section.solid:
        out.append(_text(x(0), y(middle) + 4, "solid", 13, extra=f'font-weight="600" {_HALO}'))
    else:                                         # tebal di as box: teksnya di dalam rongga
        out.append(_text(x(0), y(-d.top) + 17, f"pelat atas {num(d.top)}", 12))
        out.append(_text(x(0), y(-d.depth + d.bottom) - 8, f"pelat bawah {num(d.bottom)}", 12))
        face = min((float(a) for a, b in _crossings(inner, middle)), default=0.0)
        out.append(_text(x(face) + 6, y(middle) + 4, f"web {num(d.web)}", 12, "start"))
    return (f'<svg viewBox="0 0 {width:g} {height:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Potongan melintang">{"".join(out)}</svg>')


def _crossings(ring, level: float):
    for (x0, y0), (x1, y1) in zip(ring, ring[1:]):
        if (y0 - level) * (y1 - level) < 0:
            yield x0 + (x1 - x0) * (level - y0) / (y1 - y0), level


# --- tendon ----------------------------------------------------------------------------

#: Web di denah tendon; lebih muda dari potongan di denah dek supaya tendon di dalamnya terbaca.
WEB_FILL = "var(--beton-gelap)"
TENDON_COLOR = {"cantilever": "var(--seri-1)", "bottom": "var(--seri-2)", "top": "var(--seri-3)"}
TENDON_NAME = {"cantilever": "Kantilever", "bottom": "Bentang, pelat bawah", "top": "Bentang, pelat atas"}


def _short(t: DeckTendon) -> str:
    """``T07`` dari ``P2 T07 SG05``."""
    return t.label.split()[1]


#: Batas bagian flens yang boleh diisi ducting.
LIMIT = 'style="stroke:var(--bahaya)" stroke-dasharray="6 4" pointer-events="none"'
LEVEL_COLOR = {"error": "var(--bahaya)", "warning": "var(--awas)"}


def _badge(x: float, y: float, number: int, issue: DuctIssue) -> str:
    """Nomor temuan di dalam lingkaran, sama dengan nomornya di daftar Cek ducting."""
    return (f'<circle cx="{x:.1f}" cy="{y:.1f}" r="8.5" fill="var(--permukaan)" stroke="{LEVEL_COLOR[issue.level]}" '
            f'stroke-width="1.8"/>' + _text(x, y + 3.8, str(number), 11, extra='font-weight="600"'))


def _web_plan(sections: DeckSections, block: Block, lo: float, hi: float, low: bool):
    """Stasiun, jarak kedua muka web kiri dari as box di sisi bawah pelat atas (``low``: di sisi atas
    pelat bawah), dan tebalnya. ``None`` bila bentuk penampangnya tidak sah."""
    a, z = max(block.start, lo), min(block.end, hi)
    stations = sorted({*(float(s) for s in np.linspace(a, z, max(2, int((z - a) / 3) + 1))), *sections.cuts(a, z),
                       *(s for s in _typed(sections.project, sections.layout, "web") if a + TOL < s < z - TOL)})
    faces, webs = [], []
    for s in stations:
        dims = sections.dims_in_block(block, s)
        section = sections.builder.flat(dims)
        if section.problems():
            return None
        depth = dims.depth - dims.bottom if low else dims.top
        faces.append([web_face(ring * (-1.0, 1.0), depth) for ring in (section.inner, section.outer)])
        webs.append(dims.web)
    return stations, np.array(faces).T, webs


def tendon_layout(sections: DeckSections, tendons: Sequence[DeckTendon], paths: Mapping[str, np.ndarray],
                  surface: DeckSurface, region: tuple[float, float], focus: Collection[str],
                  zone: tuple[float, float] | None = None, clashes: Sequence[DuctIssue] = ()) -> str:
    """Tampak samping dan tampak atas separuh kiri dek beserta webnya di ``region``. Tendon yang
    labelnya tidak ada di ``focus`` digambar tipis sebagai latar. ``zone``: jarak dari as box yang
    boleh diisi ducting, digambar sebagai dua garis putus. ``clashes``: temuan cek ducting; yang di
    ``region`` dilingkari di kedua tampak dan diberi nomor urutnya."""
    s0, s1 = region
    blocks = [b for b in sections.layout.blocks if b.end > s0 + TOL and b.start < s1 - TOL]
    if not blocks:
        return ""
    scale, top, high, wide = (W - 2 * PAD) / (s1 - s0), 40.0, 170.0, 190.0
    shapes = [_block_shape(sections, b) for b in blocks]
    deepest = max(d for _, depth, _, _ in shapes for d in depth)
    outer = sections.at((s0 + s1) / 2).outer
    half, up, plan = float(outer[:, 0].max()), high / deepest, top + high + 62

    def x(station: float) -> float:
        return PAD + (min(max(station, s0), s1) - s0) * scale

    def across(y: float) -> float:
        return plan + y / half * wide

    here = [t for t in tendons if t.side == "L" and t.end > s0 + TOL and t.start < s1 - TOL]
    tendon_kind = {t.name: t.kind for t in tendons}
    low = {t.kind for t in here if t.label in focus} == {"bottom"}      # webnya di pelat yang dilewati tendon
    out = [_text(PAD, top - 24, f"Tampak samping, tinggi digambar {num(up / scale, 1)} kali", 11, "start", 'class="redup"'),
           _text(PAD, plan - 12, f"Tampak atas, as box di garis atas, lebar digambar {num(wide / half / scale, 1)} kali. "
                                 f"Sisi kanan cerminannya. Web di sisi {'atas pelat bawah' if low else 'bawah pelat atas'}.", 11, "start", 'class="redup"')]
    for b, (stations, depth, upper, lower) in zip(blocks, shapes):
        edge = [(x(stations[0]), top), (x(stations[-1]), top)]
        edge += [(x(s), top + d * up) for s, d in zip(reversed(stations), reversed(depth))]
        out.append(f'<polygon points="{" ".join(f"{a:.1f},{c:.1f}" for a, c in edge)}" fill="var(--beton)" '
                   f'fill-opacity="0.45" stroke="var(--beton-tepi)" stroke-width="0.7"/>')
        for solid, at in _parts(sections, stations):
            if solid:
                out.append(_solid(stations[at], [0.0] * len(stations[at]), depth[at], x, lambda v: top + v * up))
            for values in () if solid else (upper, lower):
                path = " ".join(f"{x(s):.1f},{top + v * up:.1f}" for s, v in zip(stations[at], values[at]))
                out.append(f'<polyline points="{path}" fill="none" stroke="var(--redup)" stroke-width="0.7" '
                           'stroke-dasharray="3 2" opacity="0.7"/>')
        a, z = x(b.start), x(b.end)
        out.append(f'<rect x="{a:.1f}" y="{plan:.1f}" width="{z - a:.1f}" height="{wide:.1f}" fill="var(--beton)" '
                   f'fill-opacity="0.45" stroke="var(--beton-tepi)" stroke-width="0.7"/>')
        if web := _web_plan(sections, b, s0, s1, low):
            stations, (inner, outer), thick = web
            ring = [(x(s), across(v)) for s, v in zip(stations, outer)]
            ring += [(x(s), across(v)) for s, v in zip(reversed(stations), inner[::-1])]
            u, v = num(thick[0]), num(thick[-1])
            tip = (f"{b.name}\nWeb {u if u == v else f'{u}–{v}'} m\n"
                   f"y {num(inner.min())}–{num(outer.max())} m dari as box")
            out.append(f'<path d="M{"L".join(f"{p:.1f},{q:.1f}" for p, q in ring)}Z" fill="{WEB_FILL}" '
                       f'fill-opacity="0.8" stroke="var(--beton-tepi)" stroke-width="0.8" data-tip="{html.escape(tip)}"/>')
            out += [_solid(stations[at], [0.0] * len(stations[at]), inner[at], x, across)
                    for solid, at in _parts(sections, stations) if solid]
        label = {"segment": f"SG{b.index:02d}", "closure": "CL", "core": "PT"}.get(b.kind, "")
        if label and z - a > 5.6 * len(label):
            out.append(_text((a + z) / 2, top + high + 16, label, 10, extra='class="redup"'))
    out += [_text(x(station), top + high + 16, label, 10, extra='class="redup"')
            for station, label in _sgcw_labels(blocks, scale) if s0 < station < s1]

    for limit in zone or ():
        if 0 < limit < half:
            out.append(_line(PAD, across(limit), W - PAD, across(limit), LIMIT))
    names: list[tuple[float, float, str, str]] = []           # x, y, nama, dan sisi tulisannya

    def draw(t: DeckTendon, strong: bool) -> None:
        path = paths[t.name]
        flat = path[:, 2] - (surface.level("top", path[:, 0], path[:, 1]) if t.kind != "bottom" else 0.0)
        color = TENDON_COLOR[t.kind] if strong else "var(--redup)"
        tip = (f"{t.name}\nStasiun {num(t.start)}–{num(t.end)}\nDucting y {num(abs(t.y))} m, "
               f"{num(t.depth)} m dari {'sisi bawah' if t.kind == 'bottom' else 'muka atas'}")
        inside = (path[:, 0] >= s0 - TOL) & (path[:, 0] <= s1 + TOL)
        for level in ([top - v * up for v in flat], [across(abs(v)) for v in path[:, 1]]):
            points = " ".join(f"{x(s):.1f},{v:.1f}" for s, v, on in zip(path[:, 0], level, inside) if on)
            out.append(f'<polyline points="{points}" fill="none" stroke="{color}" '
                       f'stroke-width="{1.8 if strong else 0.8}" opacity="{1 if strong else 0.45}"/>')
            if strong:                            # jalur lebar tak terlihat, supaya mudah ditunjuk
                out.append(f'<polyline points="{points}" fill="none" stroke="transparent" stroke-width="8" '
                           f'pointer-events="stroke" data-tip="{html.escape(tip)}"/>')
                for end in (0, -1):
                    if inside[end]:
                        out.append(f'<circle cx="{x(path[end, 0]):.1f}" cy="{level[end]:.1f}" r="2.8" fill="{color}" '
                                   'stroke="var(--permukaan)" stroke-width="0.8"/>')
        if strong:
            end = 0 if t.start > s0 + TOL or t.end >= s1 - TOL else -1
            shift, anchor = (-5, "end") if end == 0 and t.start > s0 + TOL else (5, "start")
            names.append((x(path[end, 0]) + shift, across(abs(path[end, 1])) + 3.5, _short(t), anchor))

    for strong in (False, True):
        for t in here:
            if (t.label in focus) == strong:
                draw(t, strong)
    placed: list[tuple[float, float]] = []        # tepi kiri tulisan
    for a, b, name, anchor in names:              # nama di atas semua garis, dan tidak bertumpuk
        edge = a - 20 if anchor == "end" else a
        while any(abs(edge - p) < 21 and abs(b - q) < 9.5 for p, q in placed):
            b += 9.5
        placed.append((edge, b))
        out.append(_text(a, b, name, 10, anchor, 'pointer-events="none" style="paint-order:stroke;'
                                                 'stroke:var(--permukaan);stroke-width:3px;stroke-linejoin:round"'))
    height = plan + wide + 14
    marks = sorted(((i.station, n, i) for n, i in enumerate(clashes, 1) if s0 - TOL <= i.station <= s1 + TOL),
                   key=lambda m: m[:2])
    if marks:
        height += 24
        foot = _spread([x(s) for s, *_ in marks], min(20.0, (W - 2 * PAD) / len(marks)))
        shift = max(0.0, 12 - foot[0]) or min(0.0, W - 12 - foot[-1])
        for place, (station, number, issue) in zip(foot, marks):
            at, color = [], LEVEL_COLOR[issue.level]
            for name in issue.tendons:
                y, z = (float(np.interp(station, paths[name][:, 0], paths[name][:, k])) for k in (1, 2))
                level = 0.0 if tendon_kind[name] == "bottom" else float(surface.level("top", station, y))
                at.append((across(abs(y)), top - (z - level) * up))
            in_plan, in_side = (sum(v) / len(at) for v in zip(*at))
            a, b, end = x(station), place + shift, plan + wide
            out.append(f'<g data-temuan="{number}" data-tip="{html.escape(f"{number}. {issue.where}")}\n{html.escape(issue.message)}" '
                       f'style="cursor:pointer"><path d="M{a:.1f},{in_side:.1f}V{end + 3:.1f}L{b:.1f},{end + 12:.1f}" fill="none" '
                       f'stroke="{color}" stroke-width="1" stroke-dasharray="3 3" opacity="0.75"/>'
                       + "".join(f'<circle cx="{a:.1f}" cy="{v:.1f}" r="8" fill="transparent" stroke="{color}" stroke-width="2.2"/>'
                                 for v in (in_side, in_plan))
                       + _badge(b, end + 21, number, issue) + "</g>")
    return (f'<svg viewBox="0 0 {W:g} {height:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Letak tendon, tampak samping dan tampak atas">{"".join(out)}</svg>')


#: Ujung tarik, untuk keterangan.
STRESSED = {"both": "kedua ujung", "start": "ujung awal", "end": "ujung akhir"}


def _schematic_rows(project: Project, tendons: Sequence[DeckTendon]) -> dict[str, list[tuple[str, list[list[tuple[str, DeckTendon]]]]]]:
    """Isi skematik menurut jenis tendon: (nama kelompok, garisnya), dan setiap garis berisi (tulisan, tendon).

    Satu garis untuk satu tendon di satu web. Kelompok tendon kantilever adalah segmen angkurnya, jadi
    segmen yang sama tetap sebaris di semua pier walaupun nomor tendonnya berbeda."""
    out: dict[str, dict[str, list[list[tuple[str, DeckTendon]]]]] = {k: {} for k in TENDON_NAME}
    spans = {(f"S{i + 1:02d}", kind): [r for r in span.tendons if r.slab == kind]
             for i, span in enumerate(project.spans) for kind in ("bottom", "top")}
    used: dict[tuple[str, str], int] = {}         # garis yang sudah terisi di satu pier dan segmen
    for t in tendons:
        if t.side != "L":
            continue
        place, name, *segment = t.label.split()
        if t.kind == "cantilever":
            group, text = segment[0], name
        else:
            row = spans[place, t.kind][int(name[1:]) - 1]
            edge = f"{num(row.offset)} m dari ujung dek" if row.offset else "ujung dek"
            group, text = name, " – ".join(edge if e == DECK_END else "PT" if e == segment_name(0) else e
                                           for e in (row.start, row.end))
        lines = out[t.kind].setdefault(group, [])
        k = used[place, group] = used.get((place, group), -1) + 1
        if k == len(lines):
            lines.append([])
        lines[k].append((text, t))
    arms = sorted(out["cantilever"].items(), key=lambda item: segment_index(item[0]))
    return {k: list(v.items()) for k, v in out.items()} | {
        "cantilever": [("SGPT" if name == segment_name(0) else name, lines) for name, lines in arms]}


def tendon_schematic(project: Project, sections: DeckSections, tendons: Sequence[DeckTendon],
                     focus: Collection[str], span: int | None = None) -> str:
    """Skematik seluruh jembatan: satu garis dari angkur ke angkur untuk setiap tendon di satu web.
    Web lainnya sama.

    Tendon atas di atas girder, tendon bawah di bawahnya, dan nama yang sama di satu baris.
    Tendon yang labelnya tidak ada di ``focus`` digambar pudar. ``span``: hanya bentang itu, dengan nama segmennya."""
    blocks, piers = sections.layout.blocks, project.piers
    if span is not None:
        piers = piers[span:span + 2]
        blocks = [b for b in blocks if b.end > piers[0].station + TOL and b.start < piers[1].station - TOL]
    if not blocks:
        return ""
    left, right, row, tall = 62.0, W - 24.0, 13.0, 64.0
    ends = [blocks[0].start, blocks[-1].end, *(p.station for p in piers)] if span is None else [p.station for p in piers]
    start, end = min(ends), max(ends)
    scale = (right - left) / (end - start)
    content, out, bars = _schematic_rows(project, tendons), [], []

    def x(station: float) -> float:
        return left + (station - start) * scale

    def bar(t: DeckTendon, text: str, y: float) -> str:
        a, b, strong, half = x(t.start), x(t.end), t.label in focus, 2.7 * len(text) + 5
        # Tulisannya di tengah garis. Bila garisnya pendek: di kanannya, atau di kirinya di tepi gambar.
        inside, centre = b - a > 2 * half + 14, (a + b) / 2
        at = ((centre, "middle") if inside else (b + 6, "start") if b + 2 * half < W else (a - 6, "end"))
        line = f"H{centre - half:.1f}M{centre + half:.1f},{y:.1f}H{b:.1f}" if inside else f"H{b:.1f}"
        tip = (f"{t.label}\nSatu di web kiri, satu di web kanan\nStasiun {num(t.start)}–{num(t.end)}, "
               f"{num(t.end - t.start)} m\nDitarik dari {STRESSED[t.stressing]}")
        color, faint = TENDON_COLOR[t.kind], 1 if strong else 0.45
        pulled = "".join(f"M{at:.1f},{y - 4.5:.1f}V{y + 4.5:.1f}l{7 * way},-4.5z" for at, way, end in ((a, 1, "start"), (b, -1, "end"))
                         if t.stressing in ("both", end))
        return (f'<g data-tip="{html.escape(tip)}"><path d="M{a:.1f},{y:.1f}{line}M{a:.1f},{y - 4:.1f}V{y + 4:.1f}'
                f'M{b:.1f},{y - 4:.1f}V{y + 4:.1f}" fill="none" stroke="{color}" stroke-width="2" '
                f'opacity="{faint}"/><path d="{pulled}" fill="{color}" opacity="{faint}"/>'
                f'<rect x="{a:.1f}" y="{y - row / 2:.1f}" width="{b - a:.1f}" height="{row:g}" fill="transparent"/>'
                + _text(at[0], y + 3.5, text, 10, at[1],
                        _HALO + ("" if strong else ' class="redup"')) + "</g>")

    def rows(kind: str, y: float) -> float:
        """Judul dan garis satu jenis tendon mulai dari ``y``; mengembalikan tepi bawahnya."""
        if not content[kind]:
            return y
        out.append(_text(left, y + 10, TENDON_NAME[kind] + (", menurut segmen angkur" if kind == "cantilever" else ""),
                         11, "start", 'class="redup"'))
        y += 16
        for name, lines in content[kind]:
            # Garis tipis memisahkan kelompok; namanya sekali, di tengah semua garisnya.
            out.append(_line(left - 50, y, right, y, 'opacity="0.35" pointer-events="none"'))
            out.append(_text(left - 8, y + len(lines) * row / 2 + 3.5, name, 10, "end"))
            for line in lines:
                bars.extend(bar(t, text, y + row / 2) for text, t in line)
                y += row
        out.append(_line(left - 50, y, right, y, 'opacity="0.35" pointer-events="none"'))
        return y + 8

    top = rows("top", rows("cantilever", 4.0)) + 4
    shapes = [_block_shape(sections, b) for b in blocks]
    up = tall / max(d for _, depth, _, _ in shapes for d in depth)
    for b, (stations, depth, _, _) in zip(blocks, shapes):
        edge = [(x(stations[0]), top), (x(stations[-1]), top)]
        edge += [(x(s), top + d * up) for s, d in zip(reversed(stations), reversed(depth))]
        edge = [(min(max(p, left), right), q) for p, q in edge]
        out.append(f'<polygon points="{" ".join(f"{p:.1f},{q:.1f}" for p, q in edge)}" fill="{KIND_FILL[b.kind]}" '
                   'fill-opacity="0.6" stroke="var(--beton-tepi)" stroke-width="0.6"/>')
        low, high = edge[0][0], edge[1][0]
        if span is not None and high - low > 6.2 * len(name := b.name.rsplit("_", 1)[1]) + 3:
            out.append(_text((low + high) / 2, top + 12, name, 10, extra='class="redup"'))
    bottom = rows("bottom", top + tall + 22)
    for pier in piers:
        if start - TOL <= pier.station <= end + TOL:
            out.append(_line(x(pier.station), 4, x(pier.station), bottom, 'stroke-dasharray="8 3 2 3" opacity="0.6" '
                                                                          'pointer-events="none"'))
            out.append(_text(x(pier.station), top + tall + 14, pier.id, 11, extra=_HALO))
    return (f'<svg viewBox="0 0 {W:g} {bottom:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Skematik tendon">{"".join(out)}{"".join(bars)}</svg>')


def duct_section(section: Section, station: float, tendons: Sequence[DeckTendon], paths: Mapping[str, np.ndarray],
                 duct: float, zone: tuple[float, float] | None = None, clash: Mapping[str, str] | None = None) -> str:
    """Separuh kiri penampang dengan semua ducting di ``station`` menurut skala. Bila tidak ada
    tendon bawah, bagian bawah box dipotong supaya ductingnya terbaca. ``zone``: jarak dari as box
    yang boleh diisi ducting. ``clash``: label tendon yang punya temuan di sini, dan warnanya."""
    here = [t for t in tendons if t.side == "L" and t.start - TOL <= station <= t.end + TOL]
    spots = [tuple(float(np.interp(station, paths[t.name][:, 0], paths[t.name][:, k])) for k in (1, 2)) for t in here]
    left, right = float(section.outer[:, 0].min()), 0.35
    high, low = float(section.outer[:, 1].max()) + 0.1, float(section.outer[:, 1].min()) - 0.1
    if here and all(t.kind != "bottom" for t in here):
        low = max(low, min(z for _, z in spots) - 0.7)
    margin, width = 12.0, 760.0
    scale = min((width - 2 * margin) / (right - left), 640 / (high - low))
    width, height = (right - left) * scale + 2 * margin, (high - low) * scale + 2 * margin

    def x(v: float) -> float:
        return margin + (v - left) * scale

    def y(v: float) -> float:
        return margin + (high - v) * scale

    shape = "".join("M" + "L".join(f"{x(a):.1f},{y(b):.1f}" for a, b in ring) + "Z" for ring in section.rings)
    out = [f'<clipPath id="separuh"><rect x="0" y="0" width="{x(right):.1f}" height="{height:.0f}"/></clipPath>',
           f'<path d="{shape}" clip-path="url(#separuh)" fill="var(--beton)" fill-rule="evenodd" '
           f'stroke="var(--beton-tepi)" stroke-width="1.6" stroke-linejoin="round"/>',
           _line(x(0), 4, x(0), height - 4, 'stroke-dasharray="8 3 2 3"')]
    for limit in zone or ():
        if 0 < limit < -left:
            out.append(_line(x(-limit), 4, x(-limit), margin + 0.8 * scale, LIMIT))
    radius = duct / 2 * scale
    for t, (a, b) in zip(here, spots):
        tip, color = f"{t.name}\ny {num(a)} m, z {num(b)} m", (clash or {}).get(t.label, TENDON_COLOR[t.kind])
        out.append(f'<circle cx="{x(a):.1f}" cy="{y(b):.1f}" r="{radius:.1f}" fill="{color}" '
                   f'fill-opacity="0.35" stroke="{color}" stroke-width="{2.6 if t.label in (clash or {}) else 1.6}" '
                   f'data-tip="{html.escape(tip)}"/>')
        # Nomornya di atas ducting, di bawahnya bila ada baris lain di atasnya, atau di kanan bila terjepit.
        near = [q - b for p, q in spots if abs(p - a) < duct and duct / 4 < abs(q - b) < 4 * duct]
        over, under = any(d > 0 for d in near), any(d < 0 for d in near)
        at = ((x(a) + radius + 1, y(b) + 3.6, "start") if over and under else
              (x(a), y(b) + radius + 9.5, "middle") if over else (x(a), y(b) - radius - 2.5, "middle"))
        out.append(_text(at[0], at[1], _short(t)[1:].lstrip("0"), 10, at[2], 'pointer-events="none"'))
    return (f'<svg viewBox="0 0 {width:.0f} {height:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Letak ducting di penampang" style="max-height:640px">{"".join(out)}</svg>')


def duct_detail(section: Section, issue: DuctIssue, tendons: Sequence[DeckTendon], paths: Mapping[str, np.ndarray],
                duct: float) -> str:
    """Satu temuan cek ducting dari dekat, menurut skala: jarak as kedua ducting, atau jarak tepi
    ducting ke muka beton."""
    width, height, radius = 600.0, 350.0, duct / 2
    spots = {t.name: (t, np.array([np.interp(issue.station, paths[t.name][:, 0], paths[t.name][:, k]) for k in (1, 2)]))
             for t in tendons if t.start - TOL <= issue.station <= t.end + TOL}
    chosen = [spots[name][1] for name in issue.tendons]
    concrete = shapely.Polygon(section.outer, section.rings[1:])
    if len(chosen) == 2:
        ends, middle = chosen, (chosen[0] + chosen[1]) / 2
    else:                                         # dari muka beton terdekat ke tepi ducting
        point = shapely.Point(chosen[0])
        face = np.array(concrete.boundary.interpolate(concrete.boundary.project(point)).coords[0])
        toward = (face - chosen[0]) / max(float(np.linalg.norm(face - chosen[0])), 1e-9)
        ends = [face, chosen[0] + toward * radius * (1 if concrete.contains(point) else -1)]
        middle = chosen[0]
    half = max(0.34, *(float(np.abs(p - middle).max()) + 1.5 * duct for p in (*chosen, *ends)))
    scale = height / 2 / half

    def at(p) -> tuple[float, float]:
        return width / 2 + (p[0] - middle[0]) * scale, height / 2 - (p[1] - middle[1]) * scale

    shape = "".join("M" + "L".join("{:.1f},{:.1f}".format(*at(p)) for p in ring) + "Z" for ring in section.rings)
    out = [f'<path d="{shape}" fill="var(--beton)" fill-rule="evenodd" stroke="var(--beton-tepi)" stroke-width="1.8"/>']
    red, notes = LEVEL_COLOR[issue.level], []
    order = sorted(spots.values(), key=lambda s: s[0].name in issue.tendons)      # yang bermasalah paling atas
    for t, p in order:
        (a, b), strong = at(p), t.name in issue.tendons
        if not (-20 < a < width + 20 and -20 < b < height + 20):
            continue
        color = red if strong else TENDON_COLOR[t.kind]
        out.append(f'<circle cx="{a:.1f}" cy="{b:.1f}" r="{radius * scale:.1f}" fill="{color}" fill-opacity="{0.3 if strong else 0.15}" '
                   f'stroke="{color}" stroke-width="{2.4 if strong else 1.2}" data-tip="{html.escape(t.name)}"/>')
        if not strong:
            notes.append(_text(a, b + 4, _short(t), 12, extra=_HALO))
    a, b = (np.array(at(p)) for p in ends)
    along = b - a if np.linalg.norm(b - a) > 1e-6 else np.array([1.0, 0.0])
    along = along / np.linalg.norm(along)
    for k, name in enumerate(issue.tendons):      # namanya di sisi yang menjauhi ducting lainnya
        t, p = spots[name]
        away = (along if k else -along) if len(chosen) == 2 else np.array([0.0, -1.0])
        q = np.array(at(p)) + away * (radius * scale + 8)
        side = "start" if away[0] > 0.35 else "end" if away[0] < -0.35 else "middle"
        notes.append(_text(q[0], q[1] + (4 if side != "middle" else 12 if away[1] > 0 else 0), " ".join(t.label.split()[:2]), 14, side,
                           _HALO + ' font-weight="600"'))
    if len(chosen) == 2:                          # garis ukuran di samping kedua ducting
        others = [np.array(at(p)) for t, p in order if t.name not in issue.tendons]
        # Di sisi yang lebih lapang, dan di atas bila keduanya sama.
        off = max((sign * np.array([along[1], -along[0]]) * (radius * scale + 16) for sign in (1, -1)), key=lambda v: (
            min([150.0, *(float(np.linalg.norm((a + b) / 2 + 2.5 * v - o)) for o in others)]), -v[1]))
        out += [f'<path d="M{p[0]:.1f},{p[1]:.1f}L{p[0] + off[0] * 1.2:.1f},{p[1] + off[1] * 1.2:.1f}" stroke="var(--tinta)" '
                'stroke-width="0.8" stroke-dasharray="3 2"/>' for p in (a, b)]
        c, d = a + off, b + off
        text = f"as ke as {num(float(np.linalg.norm(chosen[0] - chosen[1])) * 100, 1)} cm"
    else:
        c, d, off = a, b, np.array([1.0, 0.0]) * (radius * scale + 16)
        text = f"{num(float(np.linalg.norm(ends[0] - ends[1])) * 100, 1)} cm " + (
            "di luar beton" if issue.level == "error" else "ke muka beton")
    out.append(f'<path d="M{c[0]:.1f},{c[1]:.1f}L{d[0]:.1f},{d[1]:.1f}" stroke="var(--tinta)" stroke-width="2.4"/>')
    q = (c + d) / 2 + (off / np.linalg.norm(off) * 12 if len(chosen) == 2 else off)
    if len(chosen) == 1:
        out.append(f'<path d="M{(c[0] + d[0]) / 2:.1f},{(c[1] + d[1]) / 2:.1f}L{q[0] - 4:.1f},{q[1]:.1f}" stroke="var(--tinta)" stroke-width="0.8"/>')
    level = off / np.linalg.norm(off)
    notes.append(_text(q[0], q[1] + (4 if abs(level[0]) > 0.35 else 0), text, 14,
                       "start" if level[0] > 0.35 else "end" if level[0] < -0.35 else "middle", _HALO + ' font-weight="600"'))
    bar = 0.1 * scale
    notes += [f'<path d="M16,{height - 20:.0f}v6h{bar:.1f}v-6" fill="none" stroke="var(--tinta)" stroke-width="1.4"/>',
              _text(16 + bar / 2, height - 24, "10 cm", 12, extra=_HALO)]
    return (f'<svg viewBox="0 0 {width:g} {height:g}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Temuan ducting dari dekat" style="max-width:620px">{"".join(out)}{"".join(notes)}</svg>')


def duct_guide(section: Section, rules: CantileverRules, duct: float, zone: tuple[float, float],
               places: Mapping[str, Sequence[Sequence[tuple[float, float]]]], used: Iterable[CantileverTendon] = ()) -> str:
    """Arti isian Letak ducting, di separuh kiri penampang dekat pier menurut skala.

    ``section`` tanpa superelevasi. ``places``: tempat ducting di setiap sisi web, baris demi baris.
    Yang dipakai usulan (``used``) digambar penuh, sisanya lingkaran kosong."""
    width, margin, deck = 1000.0, 18.0, 92.0
    half, thick = float(section.outer[:, 0].max()), section.dims.top
    inner, outer = (web_face(ring, rules.depth) for ring in (section.inner, section.outer))
    scale = (width - 2 * margin) / (half + 0.35)
    radius, bottom = duct / 2 * scale, deck + (thick + 0.62) * scale

    def x(y: float) -> float:                     # y = jarak dari as box; sisi kiri digambar di kiri
        return margin + (half - y) * scale

    def z(depth: float) -> float:
        return deck + depth * scale

    shape = "".join("M" + "L".join(f"{margin + (a + half) * scale:.1f},{deck - b * scale:.1f}" for a, b in ring) + "Z"
                    for ring in (section.outer, section.inner))
    out = [f'<clipPath id="panduan-tepi"><rect x="0" y="0" width="{width:g}" height="{bottom:.1f}"/></clipPath>',
           f'<clipPath id="panduan-beton"><path d="{shape}" clip-rule="evenodd"/></clipPath>',
           f'<path d="{shape}" clip-path="url(#panduan-tepi)" fill="var(--beton)" fill-opacity="0.6" fill-rule="evenodd" '
           'stroke="var(--beton-tepi)" stroke-width="1.6"/>']
    low, high = zone
    for a, b in ((high, outer), (inner, low)):
        out.append(f'<rect x="{x(a):.1f}" y="{deck:.1f}" width="{max(x(b) - x(a), 0):.1f}" height="{thick * scale:.1f}" '
                   'clip-path="url(#panduan-beton)" fill="var(--seri-1)" fill-opacity="0.18"/>')
    out.append(_line(x(0), 14, x(0), bottom, 'stroke-dasharray="8 3 2 3"'))
    out.append(_text(x(0) + 5, bottom - 6, "as box", 12, "start", 'class="redup"'))
    out.append(_text(x((inner + outer) / 2), bottom - 8, "web", 12, extra='class="redup"'))
    spots = {(t.y, t.z) for t in used}
    for y, depth in sorted({p for rows in places.values() for row in rows for p in row} | spots):
        full = (y, depth) in spots
        out.append(f'<circle cx="{x(y):.1f}" cy="{z(depth):.1f}" r="{radius:.1f}" fill="{"var(--seri-1)" if full else "var(--permukaan)"}" '
                   f'fill-opacity="{0.55 if full else 0.7}" stroke="var(--seri-1)" stroke-width="{1.6 if full else 0.9}"/>')

    notes: list[str] = []

    def dimension(a: float, b: float, y: float) -> None:
        notes.append(f'<path d="M{a:.1f},{y:.1f}H{b:.1f}" stroke="var(--tinta)" stroke-width="1"/>')
        notes.extend(f'<path d="M{v - 3:.1f},{y + 3:.1f}l6,-6" stroke="var(--tinta)" stroke-width="1.4"/>' for v in (a, b))

    def upright(at: float, a: float, b: float, foot: float, text: str, anchor: str) -> None:
        """Ukuran tegak di dalam pelat, dengan garis penunjuk ke tulisannya di bawah pelat."""
        notes.append(f'<path d="M{at:.1f},{a:.1f}V{foot:.1f}" stroke="var(--tinta)" stroke-width="0.8" stroke-dasharray="3 2"/>'
                     f'<path d="M{at:.1f},{a:.1f}V{b:.1f}" stroke="var(--tinta)" stroke-width="2"/>'
                     + "".join(f'<path d="M{at - 5:.1f},{v:.1f}h10" stroke="var(--tinta)" stroke-width="1.4"/>' for v in (a, b)))
        notes.append(_text(at + (-5 if anchor == "end" else 5), foot + 1, text, 13, anchor, _HALO))

    def label(name: str, value: float | None, found: float | None = None) -> str:
        return f"{name} {num(value)} m" if value is not None else (
            f"{name} {num(found)} m (otomatis)" if found is not None else f"{name}: semua")

    middle = x((inner + outer) / 2)
    for name, given, a, b, side in (("Flens luar untuk ducting", rules.outer_width, high, outer, -1),
                                    ("Flens dalam untuk ducting", rules.inner_width, inner, low, 1)):
        limit = a if side < 0 else b
        if given is not None:
            out.append(_line(x(limit), deck - 58, x(limit), z(thick) + 10, LIMIT))
        dimension(x(a), x(b), deck - 50)
        text = label(name, given)
        room, centre = 3.6 * len(text) + 6, (x(a) + x(b)) / 2
        centre = min(centre, middle - room) if side < 0 else max(centre, middle + room)
        notes.append(_text(min(max(centre, room), width - room), deck - 58, text, 14, extra='font-weight="600"'))
    for face in (inner, outer):
        out.append(_line(x(face), deck - 56, x(face), z(thick), 'stroke-dasharray="3 3"'))

    first = {side: rows[0] for side, rows in places.items() if rows and rows[0]}
    row = first.get("outer") or first.get("inner")
    if row and len(row) > 1:                      # dua ducting pertama di sisi luar
        a, b = sorted((x(row[0][0]), x(row[1][0])))
        dimension(a, b, deck - 16)
        out += [_line(v, deck - 20, v, z(row[0][1]), 'stroke-dasharray="2 2"') for v in (a, b)]
        text = label("Jarak antar-ducting", rules.pitch, abs(row[1][0] - row[0][0]))
        notes.append(_text(a - 8, deck - 12, text, 13, "end") if "outer" in first else _text(b + 8, deck - 12, text, 13, "start"))
    if "inner" in first and "outer" in first:
        a, b = x(inner), x(first["inner"][0][0])
        dimension(a, b, deck - 16)
        out.append(_line(b, deck - 20, b, z(first["inner"][0][1]), 'stroke-dasharray="2 2"'))
        notes.append(_text(b + 8, deck - 12, label("Muka web ke as ducting", rules.web_gap), 13, "start"))

    def between(row: Sequence[tuple[float, float]], k: int) -> float:
        """Tengah celah ke-``k`` sesudah ducting pertama, supaya garisnya tidak menembus ducting."""
        k = min(k, len(row) - 2)
        return x((row[k][0] + row[k + 1][0]) / 2) if k >= 0 else x(row[0][0]) - radius - 6

    side = "inner" if "inner" in first else "outer"
    if side in first:
        upright(between(first[side], 2), deck, z(first[side][0][1]), z(thick) + 24,
                label("Kedalaman baris pertama", rules.depth), "start" if side == "inner" else "end")
    second = next((s for s in ("outer", "inner") if len(places.get(s, ())) > 1 and places[s][1]), None)
    if second:
        one, two = places[second][0], places[second][1]
        upright(between(two, 1), z(one[0][1]), z(two[0][1]), z(thick) + (24 if second == "outer" else 46),
                label("Jarak antar-baris", rules.row_pitch, two[0][1] - one[0][1]), "end" if second == "outer" else "start")
    elif first:
        notes.append(_text(x(outer) - 12, z(thick) + 24, "Baris kedua tidak muat di tebal pelat atas ini", 13, "end", _HALO))
    return (f'<svg viewBox="0 0 {width:g} {bottom + 4:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Arti isian letak ducting">{"".join(out)}{"".join(notes)}</svg>')


def _names(names: Sequence[str], most: int = 9) -> str:
    return ", ".join(names[:most]) + (f", dan {len(names) - most} lainnya" if len(names) > most else "")


def anchor_guide(section: Section, rules: CantileverRules, duct: float, tendons: Sequence[CantileverTendon]) -> str:
    """Letak Angkur 1 dan 2 di pelat atas dekat web kiri menurut skala, dan nomor tendon yang memakainya.

    ``section`` tanpa superelevasi. ``tendons`` menurut nomornya; yang di SGPT diangkur di dalam web, jadi tidak ikut."""
    width, deck, reach = 1000.0, 78.0, 1.35
    inner, outer = (web_face(ring, rules.depth) for ring in (section.inner, section.outer))
    thick, edge = section.dims.top, float(section.outer[:, 0].max())
    spots = {"outer": (outer + (rules.outer_anchor_gap or rules.web_gap), rules.outer_anchor_depth),
             "inner": (inner - (rules.inner_anchor_gap or rules.web_gap), rules.inner_anchor_depth)}
    far = min(max(outer + reach, spots["outer"][0] + 0.4), edge)
    near = max(min(inner - reach, spots["inner"][0] - 0.4), 0.0)
    scale = width / (far - near)
    bottom = deck + max(thick + 0.35, *(z + 0.3 for _, z in spots.values())) * scale

    def x(y: float) -> float:                     # sisi kiri box digambar di kiri
        return (far - y) * scale

    def z(depth: float) -> float:
        return deck + depth * scale

    shape = "".join("M" + "L".join(f"{x(-a):.1f},{deck - b * scale:.1f}" for a, b in ring) + "Z" for ring in (section.outer, section.inner))
    out = [f'<clipPath id="angkur-tepi"><rect x="0" y="0" width="{width:g}" height="{bottom:.1f}"/></clipPath>',
           f'<path d="{shape}" clip-path="url(#angkur-tepi)" fill="var(--beton)" fill-opacity="0.6" fill-rule="evenodd" '
           'stroke="var(--beton-tepi)" stroke-width="1.6"/>',
           _text(x((inner + outer) / 2), bottom - 8, "web", 13, extra='class="redup"'),
           _text(8, bottom - 8, "flens luar", 13, "start", 'class="redup"'),
           _text(width - 8, bottom - 8, "flens dalam", 13, "end", 'class="redup"')]
    laid = [(n, t) for n, t in enumerate(tendons, 1) if segment_index(t.segment)]
    for y, depth in sorted({(t.y, t.z) for _, t in laid if near < t.y < far}):
        out.append(f'<circle cx="{x(y):.1f}" cy="{z(depth):.1f}" r="{duct / 2 * scale:.1f}" fill="var(--seri-1)" fill-opacity="0.14" '
                   'stroke="var(--seri-1)" stroke-width="0.9" stroke-dasharray="3 2"/>')
    both, size = rules.anchor_places == 2, 0.6 * duct * scale + 5
    for number, side, face, way in ((1, "outer", outer, -1), (2, "inner", inner, 1)):
        (y, depth), odd = spots[side], rules.odd_side == side
        mine = [f"T{n:02d}" for n, t in laid if (t.anchor[0] > (inner + outer) / 2) == (side == "outer")]
        if not (both or odd or mine):
            out.append(_text(x(y), z(thick) + 24, f"Angkur {number} tidak dipakai", 14, extra=f'class="redup" {_HALO}'))
            continue
        at, level = x(y), z(depth)
        given = rules.outer_anchor_gap if side == "outer" else rules.inner_anchor_gap
        text = f"{num(given if given is not None else rules.web_gap)} m" + ("" if given is not None else " (otomatis)")
        out += [_line(x(face), deck - 26, x(face), z(thick), 'stroke-dasharray="3 3"'),
                _line(at, deck - 26, at, level, 'stroke-dasharray="3 3"'),
                *(f'<path d="M{v - 3:.1f},{deck - 17:.1f}l6,-6" stroke="var(--tinta)" stroke-width="1.4"/>' for v in (at, x(face))),
                f'<path d="M{at:.1f},{deck - 20:.1f}H{x(face):.1f}" stroke="var(--tinta)" stroke-width="1"/>',
                _text(at + 6 * way, deck - 32, f"Dari muka web {text}", 14, "end" if way < 0 else "start")]
        side_x = at + way * (size + 20)
        out += [f'<path d="M{side_x:.1f},{deck:.1f}V{level:.1f}m-5,0h10M{side_x - 5:.1f},{deck:.1f}h10" fill="none" stroke="var(--tinta)" stroke-width="1.2"/>',
                _text(side_x + 7 * way, (deck + level) / 2 + 5, f"Kedalaman {num(depth)} m", 14, "end" if way < 0 else "start", _HALO)]
        out += [f'<rect x="{at - size:.1f}" y="{level - size:.1f}" width="{2 * size:.1f}" height="{2 * size:.1f}" rx="3" '
                'fill="var(--seri-2)" fill-opacity="0.25" stroke="var(--seri-2)" stroke-width="2"/>',
                _text(at, level + 7, str(number), 20, extra=f'font-weight="700" {_HALO}')]
        which = ("nomor ganjil" if odd else "nomor genap") if both else "semua nomor" if odd else f"bila Angkur {3 - number} penuh"
        edge_x, anchor = (12.0, "start") if way < 0 else (width - 12, "end")
        out += [_text(edge_x, bottom + 22, f"Angkur {number}, {which}", 15, anchor, 'font-weight="600"'),
                _text(edge_x, bottom + 41, _names(mine) or "belum ada tendon", 13, anchor)]
    return (f'<svg viewBox="0 0 {width:g} {bottom + 52:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Letak angkur tendon kantilever">{"".join(out)}</svg>')


def bottom_guide(section: Section, rules: BottomRules, duct: float, found: BottomProposal) -> str:
    """Pelat bawah di dekat web kiri menurut skala, dengan ducting usulan dan letak kedua angkurnya.

    ``section`` di segmen angkur tendon terpendek, tanpa superelevasi. Angkur tendon lain mengikuti web di segmennya."""
    width, margin = 1000.0, 16.0
    depth, slab = section.dims.depth, section.dims.bottom
    inner, outer = (web_face(ring, depth - rules.height) for ring in (section.inner, section.outer))
    spots = {place: t.anchor for place, t in reversed(list(zip(found.places, found.tendons)))}
    high = max(z for _, z in spots.values()) + 0.5
    scale = (width - 2 * margin) / (outer + 0.12)
    top = 8.0
    soffit = top + high * scale

    def x(y: float) -> float:                     # sisi kiri box digambar di kiri
        return margin + (outer + 0.12 - y) * scale

    def z(height: float) -> float:
        return soffit - height * scale

    shape = "".join("M" + "L".join(f"{x(-a):.1f},{z(b + depth):.1f}" for a, b in ring) + "Z" for ring in (section.outer, section.inner))
    out = [f'<clipPath id="bawah-tepi"><rect x="0" y="{top:g}" width="{width:g}" height="{soffit - top + 3:.1f}"/></clipPath>',
           f'<path d="{shape}" clip-path="url(#bawah-tepi)" fill="var(--beton)" fill-opacity="0.6" fill-rule="evenodd" '
           'stroke="var(--beton-tepi)" stroke-width="1.6"/>',
           _line(x(0), top, x(0), soffit + 34, 'stroke-dasharray="8 3 2 3"'),
           _text(x(0) - 5, top + 14, "as box", 12, "end", 'class="redup"'),
           _text(x((inner + outer) / 2), top + 16, "web", 13, extra='class="redup"')]
    for number, t in enumerate(found.tendons, 1):
        out.append(f'<circle cx="{x(t.y):.1f}" cy="{z(t.z):.1f}" r="{duct / 2 * scale:.1f}" fill="var(--seri-2)" fill-opacity="0.3" '
                   'stroke="var(--seri-2)" stroke-width="1.2"/>' + _text(x(t.y), z(t.z) + 4, str(number), 11))

    def across(a: float, b: float, y: float, text: str, anchor: str = "middle") -> None:
        """Ukuran mendatar dengan tulisannya di atas garis, atau di sampingnya."""
        a, b = sorted((a, b))
        out.append(f'<path d="M{a:.1f},{y:.1f}H{b:.1f}M{a - 3:.1f},{y + 3:.1f}l6,-6M{b - 3:.1f},{y + 3:.1f}l6,-6" '
                   'stroke="var(--tinta)" stroke-width="1.2"/>')
        at = (a + b) / 2 if anchor == "middle" else b + 8
        out.append(_text(at, y - 7 if anchor == "middle" else y + 4.5, text, 13, anchor, _HALO))

    def shown(value: float, given: float | None) -> str:
        return f"{num(value)} m" + ("" if given is not None else " (otomatis)")

    below = soffit + 20
    near = max(found.tendons, key=lambda t: (t.y, -t.z))
    thickest = min(near.y + rules.web_gap, inner)      # jaraknya diukur dari web paling tebal di sepanjang tendonnya
    out += [_line(at, start, at, below + 5, 'stroke-dasharray="3 3"') for at, start in ((x(thickest), z(slab)), (x(near.y), z(near.z)))]
    across(x(thickest), x(near.y), below, "")
    out.append(_text(x(thickest), below + 21, f"Muka web{' paling tebal' if inner - thickest > 0.015 else ''} ke as ducting "
                                              f"{num(rules.web_gap)} m", 13, "start"))
    row = sorted((t.y for t in found.tendons if t.z == near.z), reverse=True)
    if len(row) > 1:
        out.append(_line(x(row[1]), z(near.z), x(row[1]), below + 5, 'stroke-dasharray="3 3"'))
        across(x(row[0]), x(row[1]), below, f"Jarak antar-ducting {shown(found.pitch, rules.pitch)}", "start")
    size = 0.6 * duct * scale + 5
    for place, (y, height) in sorted(spots.items()):
        given = (rules.first_gap, rules.first_height) if place == 1 else (rules.second_gap, rules.second_height)
        at, level = x(y), z(height)
        face = x(web_face(section.inner, depth - height))
        line = level - size - 16 - (24 if place == 2 else 0)
        out += [f'<rect x="{at - size:.1f}" y="{level - size:.1f}" width="{2 * size:.1f}" height="{2 * size:.1f}" rx="3" '
                'fill="var(--seri-1)" fill-opacity="0.2" stroke="var(--seri-1)" stroke-width="2"/>',
                _text(at, level + 7, str(place), 20, extra=f'font-weight="700" {_HALO}'),
                _line(at, line - 5, at, level - size, 'stroke-dasharray="3 3"')]
        across(face, at, line, f"Angkur {place}, dari muka web {shown(abs(at - face) / scale, given[0])}", "start")
    side = max(x(y) for y, _ in spots.values()) + size + 14
    for place, (y, height) in sorted(spots.items(), reverse=True):       # tinggi yang sama cukup sekali
        level, same = z(height), len(spots) > 1 and spots[1][1] == spots[2][1]
        if same and place == 2:
            continue
        given = rules.first_height if place == 1 else rules.second_height
        out.insert(2, _line(x(y), level, side, level, 'stroke-dasharray="3 3"'))
        out.append(f'<path d="M{side:.1f},{level:.1f}V{soffit:.1f}m-5,0h10M{side - 5:.1f},{level:.1f}h10" fill="none" stroke="var(--tinta)" '
                   'stroke-width="1.2"/>')
        out.append(_text(side + 7, level + 4.5, f"Tinggi angkur {'' if same or len(spots) == 1 else f'{place} '}{shown(height, given)}", 13,
                         "start", _HALO))
        side += 235
    foot = soffit + 70
    for place in sorted(spots):
        names = [f"B{n:02d}" for n, k in enumerate(found.places, 1) if k == place]
        out += [_text(margin, foot, f"Angkur {place}", 14, "start", 'font-weight="600"'), _text(margin + 74, foot, _names(names, 18), 13, "start")]
        foot += 20
    return (f'<svg viewBox="0 0 {width:g} {foot - 8:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Letak tendon bawah usulan">{"".join(out)}</svg>')


# --- pier ------------------------------------------------------------------------------

#: Tinggi kolom terbesar di gambar pier, px. Yang lebih tinggi dipotong, supaya bagian atasnya tetap besar.
COLUMN = 170.0


def pier_views(project: Project, sections: DeckSections, index: int) -> str:
    """Satu pier tampak melintang dan tampak samping dengan skala yang sama. Setiap isiannya punya garis
    ukuran, dengan nama yang sama seperti di isiannya. Tinggi dari muka dek di as."""
    pier, layout = project.piers[index], sections.layout
    column, seat_station = pier.column, bearing_station(project, index)
    if column is None or not layout.deck_start - TOL <= seat_station <= layout.deck_end + TOL:
        return ""
    main, shape = isinstance(pier, MainPier), pier_side(project, index)
    outward = -1 if index == 0 and not main else 1
    cap = None if main else pier.pierhead
    section = sections.at(seat_station)
    outer = section.outer
    crown, soffit = float(outer[:, 1].max()), float(outer[:, 1].min())
    seat = soffit - (pier.bearing_height if on_bearings(pier) else 0.0)
    head, foot = soffit - shape.columns[0].drop[0], soffit - shape.height
    across = 0.0 if main else pier.column_y
    face = across - column.width / 2, across + column.width / 2
    axes = shape.axes

    left = min(float(outer[:, 0].min()), face[0], cap.y_min if cap else 0.0)
    right = max(float(outer[:, 0].max()), face[1], cap.y_max if cap else 0.0)
    reach = max([abs(v) for part in shape.parts for v in part.along] + [pier.root_length if main else 0.0]) + 1.5
    s0 = -reach if main or outward < 0 else max(-reach, layout.deck_start - pier.station)
    s1 = reach if main or outward > 0 else min(reach, layout.deck_end - pier.station)
    width, margin, gap, top = 960.0, 34.0, 160.0, 66.0            # di antara kedua tampak: garis-garis tinggi
    scale = min((width - 2 * margin - gap) / (right - left + s1 - s0), 34.0)
    origin = margin + (right - left) * scale + gap
    shown = min(column.height * scale, COLUMN)

    def x(v: float) -> float:
        return margin + (v - left) * scale

    def u(v: float) -> float:
        return origin + (v - s0) * scale

    def y(v: float) -> float:
        above = top + (crown - max(v, head)) * scale
        return above if v >= head else above + (head - v) / column.height * shown

    def box(a: float, b: float, high: float, low: float, fill: str, tip: str = "") -> str:
        extra = f' data-tip="{html.escape(tip)}"' if tip else ""
        return (f'<rect x="{min(a, b):.1f}" y="{y(high):.1f}" width="{abs(b - a):.1f}" height="{y(low) - y(high):.1f}" '
                f'fill="{fill}" stroke="var(--beton-tepi)" stroke-width="1.4"{extra}/>')

    legs = [(u(a - column.length / 2), u(a + column.length / 2)) for a in axes]
    size = f"{num(column.length)} × {num(column.width)} × {num(column.height)} m"
    size += f", dinding {num(column.wall)} m" if column.wall else ""
    out = [box(x(face[0]), x(face[1]), head, foot, "var(--beton)", f"Kolom {size}")]
    beside = {"column": f"Kolom {size}", "bearing": "Bearing", "pierhead": ""}
    if cap:
        beside["pierhead"] = f"Pierhead {num(cap.length)} × {num(cap.depth)} m, panjang {num(cap.y_max - cap.y_min)} m"
    out += [box(u(part.along[0]), u(part.along[1]), soffit - part.drop[0], soffit - part.drop[1],
                "var(--seri-2)" if part.kind == "bearing" else "var(--beton)", beside[part.kind]) for part in shape.parts]
    if column.wall:                               # garis rongga
        for a, b in ((x(face[0]), x(face[1])), *legs):
            out += [_line(v, y(head), v, y(foot), 'stroke-dasharray="6 4" opacity="0.7"')
                    for v in (a + column.wall * scale, b - column.wall * scale)]
    if shown < column.height * scale - 1:
        out += [_column_break(a, b, y(head) + shown / 2) for a, b in ((x(face[0]), x(face[1])), *legs)]

    def ring(points) -> str:
        return "M" + "L".join(f"{x(a):.1f},{y(b):.1f}" for a, b in points) + "Z"

    out.append(f'<path d="{"".join(map(ring, section.rings))}" fill="var(--beton-gelap)" fill-rule="evenodd" '
               'stroke="var(--beton-tepi)" stroke-width="1.4"/>')
    if section.solid:
        out.append(_hatched([(x(a), y(b)) for a, b in outer[:-1]], 9.0))
    ends = [max(pier.station + s0, layout.deck_start), min(pier.station + s1, layout.deck_end)]
    stations = [float(s) for s in np.linspace(*ends, 25)]
    side = [(u(ends[0] - pier.station), y(0)), (u(ends[1] - pier.station), y(0))]
    side += [(u(s - pier.station), y(float(sections.at(s).outer[:, 1].min()))) for s in reversed(stations)]
    out.append(f'<polygon points="{" ".join(f"{a:.1f},{b:.1f}" for a, b in side)}" fill="var(--beton-gelap)" '
               'stroke="var(--beton-tepi)" stroke-width="1.4"/>')
    for z in sections.solids:
        if (a := max(z.start, ends[0])) < (b := min(z.end, ends[1])) - TOL:
            low = [y(float(sections.at(s, on).outer[:, 1].min())) for s, on in ((b, "before"), (a, "after"))]
            a, b = u(a - pier.station), u(b - pier.station)
            out.append(_hatched([(a, y(0)), (b, y(0)), (b, low[0]), (a, low[1])], 9.0))
            if b - a > 36:
                out.append(_text((a + b) / 2, (y(0) + low[0]) / 2 + 4, "Solid", 12, extra='font-weight="600"'))
    if cap:
        out.append(box(x(cap.y_min), x(cap.y_max), seat, head, "var(--beton)", beside["pierhead"]))
        out += [f'<circle cx="{x(v):.1f}" cy="{y(seat):.1f}" r="3" fill="var(--seri-1)" '
                f'data-tip="Node pierhead, y = {num(v)} m"/>' for v in pierhead_points(pier)]
    if on_bearings(pier):
        for b in pier.bearings:
            held = [w for w, on in (("memanjang", b.fixed_longitudinal), ("melintang", b.fixed_transverse)) if on]
            tip = f"Bearing y = {num(b.y)} m\nMenahan: tegak" + "".join(f", {w}" for w in held)
            out.append(box(x(b.y - 0.35), x(b.y + 0.35), soffit, seat, "var(--seri-2)", tip))
    for a, b in ((x(face[0]), x(face[1])), *legs):
        out.append(_ground(a, b, y(foot), pier.base is not None))

    # Garis as, lalu ukuran di bawah dasar pier: ukuran kolom, dan letak asnya.
    first, second = y(foot) + 40, y(foot) + 68
    placed = not main or len(axes) == 2
    low = second if placed else first
    out += [_line(v, 40, v, low + 6, 'stroke-dasharray="8 3 2 3"') for v in (x(0), u(0))]
    line = seat_station - pier.station            # garis bearing dari as pier, positif ke stasiun naik
    if not main:
        out += [_line(v, high, v, low + 6, 'stroke-dasharray="8 3 2 3"')
                for v, moved, high in ((x(across), across, y(head)), (u(line), line, y(soffit))) if abs(moved) > TOL]
    out.append(_named(x(face[0]), x(face[1]), first, f"Lebar Pier {num(column.width)}"))
    if len(axes) == 2:
        out += [_named(a, b, first, num(column.length)) for a, b in legs]
        out.append(_text(legs[0][0] - 8, first + 4, "Panjang Pier", 12, "end"))
        spacing = "belum diisi" if shape.missing else num(axes[1] - axes[0])
        out.append(_named(u(axes[0]), u(axes[1]), second, f"As ke as kaki {spacing}"))
    else:
        out.append(_named(*legs[0], first, f"Panjang Pier {num(column.length)}"))
    if not main:
        out.append(_named(x(0), x(across), second, f"Geser melintang {num(across)}"))
        edge, side_of = -outward * pier.box_gap, "start" if outward < 0 else "end"
        out.append(_named(u(0), u(line), second, ""))
        out.append(_text(max(u(0), u(line)) + 9 if outward < 0 else min(u(0), u(line)) - 9, second + 4,
                         f"As pier ke bearing {num(pier.bearing_offset)}", 12, side_of))
        out += [_named(u(0), u(edge), y(crown) - 12, ""), _line(u(edge), y(crown) - 17, u(edge), y(0))]
        out.append(_text(max(u(0), u(edge)) + 9 if outward < 0 else min(u(0), u(edge)) - 9, y(crown) - 8,
                         f"As pier ke ujung box {num(pier.box_gap)}", 12, side_of))
    if column.wall:
        level = y(head) + 0.8 * shown
        out.append(_named(x(face[0]), x(face[0] + column.wall), level, ""))
        out.append(_text(x(face[0]) - 8, level + 4, f"Dinding {num(column.wall)}", 12, "end"))

    if cap:                                       # tepat di bawah pierhead, melewati kolom
        level = y(head) + 16
        for end, name in ((cap.y_min, "Ujung y negatif"), (cap.y_max, "Ujung y positif")):
            sign = -1 if name.endswith("negatif") else 1
            beam, wide = x(face[0] if sign < 0 else face[1]), 45.0
            at = (x(end) + beam) / 2              # di antara kolom dan ujungnya, atau keluar bila tidak cukup
            at = min(at, beam - wide - 5) if sign < 0 else max(at, beam + wide + 5)
            out += [_named(x(0), x(end), level, ""), _text(at, level + 15, name, 12), _text(at, level + 29, num(end), 12)]
        a, b = (u(axes[0] + sign * cap.length / 2) for sign in (-1, 1))
        out.append(_named(a, b, level, ""))
        at, anchor = (b + 10, "start") if outward < 0 else (a - 10, "end")
        out += [_text(at, level + 2, "Pierhead searah", 12, anchor), _text(at, level + 16, f"jembatan {num(cap.length)}", 12, anchor)]
    if on_bearings(pier):                         # di rongga box, supaya tidak bertumpuk dengan pierhead
        floor = y(soffit + section.dims.bottom) - 12
        for sign in (-1, 1):
            for n, at in enumerate(sorted((b.y for b in pier.bearings if (b.y < 0) == (sign < 0)), key=abs)):
                level = floor - 18 * n
                out += [_line(x(at), y(soffit), x(at), level - 4, 'opacity="0.6"'), _named(x(0), x(at), level, ""),
                        _text(x(0) + 5 * sign, level - 4, f"y {num(at)}", 12, "end" if sign < 0 else "start")]

    # Garis tinggi di antara kedua tampak.
    levels = [("Tinggi bearing", soffit, seat)] if on_bearings(pier) else []
    levels += [("Tinggi pierhead", seat, head)] if cap else []
    levels.append(("Tinggi kolom", head, foot))
    chain = x(right) + 18
    marks = [levels[0][1], *(bottom for *_, bottom in levels)]
    out.append(_line(chain, y(marks[0]), chain, y(marks[-1])))
    for v in marks:
        start = x(cap.y_max if cap and foot < v < soffit else face[1]) + 6
        out += [_line(min(start, chain - 8), y(v), chain - 6, y(v), 'opacity="0.45" stroke-dasharray="2 3"'),
                _line(chain - 4, y(v), chain + 4, y(v), 'style="stroke-width:1.2"')]
    for at, (name, high, bottom) in zip(_spread([(y(high) + y(bottom)) / 2 for _, high, bottom in levels], 16), levels):
        out.append(_text(chain + 9, at + 4, f"{name} {num(high - bottom)}", 12, "start"))

    bold, muted = 'font-weight="600"', 'class="redup"'
    out += [_text((x(left) + x(right)) / 2, 16, "Tampak melintang", 13, extra=bold),
            _text((u(s0) + u(s1)) / 2, 16, "Tampak samping", 13, extra=bold),
            _text(x(0), 35, "As dek", 12), _text(u(0), 35, "As pier", 12),
            _text(x(left), 35, "← y negatif", 12, "start", muted), _text(x(right), 35, "y positif →", 12, "end", muted),
            _text(u(s0), 35, "← DS", 12, "start", muted), _text(u(s1), 35, "US →", 12, "end", muted)]
    notes = ["Kolomnya dipotong, bagian lain menurut skala."] if shown < column.height * scale - 1 else []
    notes += ["Titik biru = node pierhead di model."] if cap else []
    lines = ["Ukuran dalam m. Tampak melintang dilihat ke arah stasiun turun (DS).", *([" ".join(notes)] if notes else [])]
    out += [_text(margin, low + 32 + 16 * n, text, 12, "start", muted) for n, text in enumerate(lines)]
    # Tulisan di atas semua garis, dengan tepi sewarna latar supaya tidak tercoret garis as.
    shapes = "".join(out)
    words = "".join(re.findall(r"<text.*?</text>", shapes))
    return (f'<svg viewBox="0 0 {width:g} {low + 26 + 16 * len(lines):.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Tampak pier">{re.sub(r"<text.*?</text>", "", shapes)}'
            f'<g style="paint-order:stroke;stroke:var(--permukaan);stroke-width:4px;stroke-linejoin:round">{words}</g></svg>')


def _named(a: float, b: float, level: float, text: str) -> str:
    """Garis ukuran. Ukuran nol tetap terlihat, sebagai satu tanda di tempatnya."""
    if abs(b - a) >= 1:
        line = _span_dimension(a, b, level, text)
    else:
        line = _line(a - 3, level + 3, a + 3, level - 3, 'style="stroke-width:1.2"') + _text(a, level - 5, text, 12)
    return line if text else line.split("<text")[0]


def _column_break(a: float, b: float, level: float) -> str:
    """Tanda potong melintang di satu kolom."""
    def cut(at: float) -> str:
        return f"M{a - 6:.1f},{at:.1f}H{(a + b) / 2 - 6:.1f}l3,-6l6,12l3,-6H{b + 6:.1f}"

    return (f'<path d="{cut(level)}" fill="none" stroke="var(--permukaan)" stroke-width="7"/>' + "".join(
        f'<path d="{cut(level + d)}" fill="none" stroke="var(--beton-tepi)" stroke-width="1"/>' for d in (-3.5, 3.5)))


def _ground(a: float, b: float, level: float, spring: bool) -> str:
    """Dasar pier: garis arsir untuk jepit, garis bergelombang untuk pegas."""
    if spring:
        n = 8
        points = " ".join(f"{a + (b - a) * k / n:.1f},{level + (9 if k % 2 else 2):.1f}" for k in range(n + 1))
        return f'<polyline points="{points}" fill="none" stroke="var(--tinta)" stroke-width="1.4"/>'
    count = max(3, int((b - a + 16) / 9))
    step = (b - a + 16) / count
    return _line(a - 8, level, b + 8, level, 'style="stroke-width:2"') + "".join(
        _line(a - 8 + step * (k + 1), level, a - 8 + step * k, level + 8) for k in range(count))


# --- alinyemen --------------------------------------------------------------------------

#: Lebar gambar yang tulisannya perlu tetap terbaca di kartu selebar setengah layar.
NARROW = 960.0


def _radius(value: float) -> str:
    return num(abs(value)) if value else "∞"


def _line_elements(project: Project, lo: float, hi: float) -> list[tuple[float, float, str, str, str]]:
    """(awal, akhir, jenis, nama, ukuran) setiap elemen horizontal di dalam dek. Jenis ``""``: belum tercakup."""
    alignment, out = project.alignment, []
    start, end = covered(alignment, lo)
    if not alignment.horizontal:
        return [(lo, hi, "Straight", "Lurus", f"panjang {num(hi - lo)} m")]
    at = start
    for e in alignment.horizontal:
        a, b = max(at, lo), min(at + e.length, hi)
        at += e.length
        if b - a <= TOL:
            continue
        turn = next((r for r in (e.radius_start, e.radius_end) if r), 0.0) if e.kind != "Straight" else 0.0
        name = {"Straight": "Lurus", "Arc": "Busur", "Clothoid": "Clothoid", "Cubic Parabola": "Parabola kubik"}[e.kind]
        name += "" if not turn else " ke kiri" if turn < 0 else " ke kanan"
        size = f"panjang {num(e.length)} m"
        if element_problem(e):                    # digambar lurus dan putus-putus sampai radiusnya benar
            out.append((a, b, "", name, "radius belum benar"))
            continue
        if e.kind == "Arc":
            size = f"R {_radius(e.radius_start)} m, {size}"
        elif e.kind != "Straight":
            size = f"R {_radius(e.radius_start)} → {_radius(e.radius_end)} m, {size}"
        out.append((a, b, e.kind, name, size))
    gaps = [(lo, min(start, hi)), (max(end, lo), hi)]
    out += [(a, b, "", "Belum tercakup", f"kurang {num(b - a)} m") for a, b in gaps if b - a > TOL]
    return sorted(out)


@dataclass(frozen=True)
class _Plan:
    """Denah dek di layar, diputar supaya kedua ujungnya mendatar. Setiap baris milik satu stasiun."""
    stations: np.ndarray
    line: np.ndarray              # as dek
    upper: np.ndarray             # tepi kiri
    lower: np.ndarray             # tepi kanan
    ahead: np.ndarray             # arah stasiun naik
    normal: np.ndarray            # ke kiri, di layar ke atas
    ends: slice                   # bagian di dalam dek
    zoom: float                   # perbesaran simpangan as dek
    away: float                   # simpangan terbesar, m
    far: float                    # stasiunnya
    left: float                   # tepi kiri gambar
    bent: bool                    # simpangannya terlihat

    def index(self, station: float) -> int:
        return int(np.argmin(np.abs(self.stations - station)))

    @staticmethod
    def points(rows) -> str:
        return " ".join(f"{a:.1f},{b:.1f}" for a, b in rows)

    def deck(self, elements: Iterable[tuple[float, float, str, str, str]]) -> list[str]:
        """Dek per elemen alinyemen, garis lurus antara kedua ujungnya, dan as dek."""
        out = []
        for a, b, kind, name, size in elements:
            i, k = self.index(a), self.index(b) + 1
            fill = {"Straight": "var(--beton)", "": "none"}.get(kind, "var(--sambung)")
            dash = "" if kind else 'stroke-dasharray="4 3" '
            tip = f"{name}\n{size[0].upper()}{size[1:]}\nStasiun {num(a)}–{num(b)}"
            out.append(f'<polygon points="{self.points([*self.upper[i:k], *self.lower[i:k][::-1]])}" fill="{fill}" '
                       f'stroke="var(--beton-tepi)" stroke-width="1" {dash}data-tip="{html.escape(tip)}"/>')
        line = self.line
        if self.zoom > 1 or self.bent:
            out.append(_line(*line[self.ends][0], *line[self.ends][-1], 'stroke-dasharray="3 3" pointer-events="none"'))
        out.append(f'<polyline points="{self.points(line)}" fill="none" stroke="var(--tinta)" stroke-width="1" '
                   'stroke-dasharray="8 3 2 3" pointer-events="none"/>')
        return out

    def piers(self, piers: Iterable[MainPier | TransitionPier], below: Collection[str] = ()) -> list[str]:
        """As dan nama pier di sisi kiri dek, atau di sisi kanan untuk nama di ``below``."""
        out = []
        for pier in piers:
            i = self.index(pier.station)
            one, other, side = (self.lower, self.upper, -1) if pier.id in below else (self.upper, self.lower, 1)
            x, y = one[i] + side * self.normal[i] * 24
            out.append(_line(*(one[i] + side * self.normal[i] * 12), *other[i], 'style="stroke:var(--tinta);stroke-width:1.4"'))
            out.append(f'<rect x="{x - 20:.1f}" y="{y - 11:.1f}" width="40" height="22" rx="11" fill="var(--permukaan)" '
                       f'stroke="var(--redup)"/>' + _text(x, y + 4.5, pier.id, 13, extra='font-weight="600"'))
        return out

    def sides(self) -> list[str]:
        """Tulisan Kiri dan Kanan di depan ujung dek, supaya tidak menimpa stasiunnya saat dek menukik."""
        dx, dy = self.ahead[-1]
        return [_text(edge[-1][0] + (8 if dx > 0 else 24) * dx, edge[-1][1] + 4.5 + 16 * dy, name, 12,
                      "start" if dx > 0.5 else "middle", 'class="redup"')
                for edge, name in ((self.upper, "Kiri"), (self.lower, "Kanan"))]


def _plan(project: Project, sections: DeckSections, elements: Iterable[tuple], extra: Iterable[float] = (),
          high: float = 50.0, out: tuple[float, float] = (24.0, 19.0)) -> _Plan:
    """``high``: ruang di atas tepi kiri; ``out``: yang digambar di luar tepi kiri dan kanan, tegak lurus dek.

    Simpangan as dek dari garis lurus antara kedua ujungnya diperbesar bila terlalu kecil untuk terlihat; lebar dek tidak."""
    lo, hi = sections.layout.deck_start, sections.layout.deck_end
    # As pier ujung sedikit di luar dek; garisnya diteruskan lurus ke sana.
    stations = np.unique(np.round(np.concatenate([np.linspace(lo, hi, 181), [v for e in elements for v in e[:2]],
                                                  [p.station for p in project.piers], list(extra)]), 6))
    ends = slice(int(np.argmin(np.abs(stations - lo))), int(np.argmin(np.abs(stations - hi))) + 1)
    alignment = project.alignment.model_copy(update={"horizontal": [
        HorizontalElement(kind="Straight", length=e.length) if element_problem(e) else e
        for e in project.alignment.horizontal]})
    line = np.array([(p.x, p.y) for p in trace(alignment, [float(s) for s in stations], lo)])
    line -= line[ends][0]
    chord = float(np.hypot(*line[ends][-1]))
    c, s = line[ends][-1] / chord if chord > TOL else (1.0, 0.0)
    along, off = line[:, 0] * c + line[:, 1] * s, line[:, 1] * c - line[:, 0] * s      # off positif = kiri
    outer = sections.at(lo).outer
    sides = float(outer[:, 0].max()), float(-outer[:, 0].min())                        # kiri, kanan
    bend, right, left = float(np.abs(off[ends]).max()), 64.0, 34.0
    for _ in range(4):                            # ujung dek yang menukik mendorong nama pier dan angkanya keluar
        scale = min((NARROW - left - right) / float(np.ptp(along)), 380 / (float(np.ptp(off)) + sum(sides)))
        zoom = 1.0 if bend * scale < 0.3 else round(min(20.0, max(1.0, 48 / (bend * scale))), 1)
        line = np.column_stack([left + (along - along.min()) * scale, -off * scale * zoom])
        ahead = np.gradient(line, axis=0)
        ahead /= np.maximum(np.hypot(ahead[:, 0], ahead[:, 1]), 1e-9)[:, None]
        normal = np.column_stack([ahead[:, 1], -ahead[:, 0]])                           # ke kiri, di layar ke atas
        line[:, 1] += high - (line + normal * sides[0] * scale)[:, 1].min()
        upper, lower = line + normal * sides[0] * scale, line - normal * sides[1] * scale
        reach = np.concatenate([(upper + normal * out[0])[:, 0], (lower - normal * out[1])[:, 0]])
        before, after = 24 - float(reach.min()), float(reach.max()) - (NARROW - 24)
        if max(before, after) <= 0:
            break
        left, right = left + max(0.0, before), right + max(0.0, after)
    return _Plan(stations, line, upper, lower, ahead, normal, ends, zoom, bend,
                 float(stations[ends][int(np.abs(off[ends]).argmax())]), left, bend * scale >= 0.3)


def alignment_plan(project: Project, sections: DeckSections) -> str:
    """Denah dek menurut alinyemen horizontal, dengan nama dan ukuran setiap elemennya."""
    layout = sections.layout
    lo, hi = layout.deck_start, layout.deck_end
    if not layout.blocks or hi - lo <= TOL:
        return ""
    elements = _line_elements(project, lo, hi)
    f = _plan(project, sections, elements)
    index, upper, lower, normal, left = f.index, f.upper, f.lower, f.normal, f.left
    out = [*f.deck(elements), *f.piers(project.piers)]

    # Stasiun batas elemen tepat di bawah dek, lalu nama dan ukuran elemennya dalam satu baris.
    free = -1e9
    for station in sorted({round(v, 6) for e in elements for v in e[:2]}):
        i = index(station)
        x, y = lower[i] - normal[i] * 19
        out.append(_line(*upper[i], *(lower[i] - normal[i] * 7)))
        if x - free > 46:
            out.append(_text(x, y + 4, num(station, 3), 11, extra=f'class="redup" {_HALO}'))
            free = x
    row = float(lower[:, 1].max()) + 50
    middles = [index((e[0] + e[1]) / 2) for e in elements]
    room = (NARROW - 24) / len(elements)
    words = [(name, size) for *_, name, size in elements]
    if any(6.1 * len(size) + 12 > room for _, size in words):
        words = [(name, size.split(", ")[0]) for name, size in words]
    wide = min(max(6.1 * len(w) for pair in words for w in pair) + 12, room)
    if wide >= max(6.1 * len(w) for pair in words for w in pair):       # terlalu banyak elemen: cukup keterangannya
        half = wide / 2
        places = _spread([float(lower[i, 0]) for i in middles], wide)
        shift = max(0.0, half - places[0]) or min(0.0, NARROW - half - places[-1])
        for i, place, (name, size) in zip(middles, places, words):
            x, y = lower[i]
            out.append(f'<path d="M{x:.1f},{y + 2:.1f}V{row - 24:.1f}L{place + shift:.1f},{row - 13:.1f}" fill="none" '
                       'stroke="var(--redup)" stroke-width="0.7" stroke-dasharray="2 2" pointer-events="none"/>')
            out += [_text(place + shift, row, name, 12, extra='font-weight="600"'), _text(place + shift, row + 15, size, 12)]
    out += f.sides()

    notes = ["Kiri dan kanan bila melihat ke stasiun naik, ke arah kanan gambar."]
    if f.bent:
        notes.append(f"Garis putus = garis lurus antara kedua ujung dek. As dek menyimpang paling jauh {num(f.away, 2)} m di stasiun "
                     f"{num(f.far, 0)}" + (f", digambar {num(f.zoom, 1)} kali." if f.zoom > 1 else "."))
    level, turn = row + 42, project.alignment.start_heading
    if turn:                                      # arah awal terhadap sumbu X, menurut sudut sebenarnya
        dx, dy = 58 * np.cos(np.radians(turn)), 58 * np.sin(np.radians(turn))
        level += max(0.0, dy - 14)
        ox = left + max(0.0, -dx)
        out += [_line(ox, level, ox + 58, level, 'stroke-dasharray="3 3"'), _text(ox + 63, level - 3 if dy < 0 else level + 11, "X", 11, "start"),
                f'<g transform="translate({ox + dx:.1f},{level - dy:.1f}) rotate({-turn:.2f})"><path d="M-8,-4L0,0L-8,4z" '
                'fill="var(--seri-1)"/></g>',
                f'<line x1="{ox:.1f}" y1="{level:.1f}" x2="{ox + dx:.1f}" y2="{level - dy:.1f}" stroke="var(--seri-1)" stroke-width="2"/>',
                _text(ox + 82, level + 4, f"Arah awal {num(turn, 4)}° dari sumbu X model, positif ke kiri", 12, "start")]
        level += max(0.0, -dy) + 26
    out += [_text(left, level + 16 * n, text, 12, "start", 'class="redup"') for n, text in enumerate(notes)]
    return (f'<svg viewBox="0 0 {NARROW:g} {level + 16 * len(notes) - 6:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Denah alinyemen">{"".join(out)}</svg>')


#: Jarak di luar dek yang ikut digambar di alinyemen vertikal, terhadap panjang dek.
ROAD = 0.3


def grade_view(project: Project, sections: DeckSections) -> str:
    """Alinyemen vertikal: muka dek, kelandaian setiap bagian, dan lengkung di setiap titik. Tegaknya dilebihkan."""
    layout, points = sections.layout, sorted(project.alignment.vertical, key=lambda p: p.station)
    lo, hi = layout.deck_start, layout.deck_end
    if len(points) < 2 or not layout.blocks or hi - lo <= TOL:
        return ""
    line, reach = vertical_line(project.alignment), ROAD * (hi - lo)
    first, last = max(lo - reach, min(lo, points[0].station)), min(hi + reach, max(hi, points[-1].station))
    inside = [(k, p) for k, p in enumerate(points) if first - TOL <= p.station <= last + TOL]
    left, right = 34.0, 34.0
    scale = (NARROW - left - right) / (last - first)

    def level(stations: Sequence[float]) -> np.ndarray:
        return line.elevation(stations)

    road = np.unique(np.concatenate([np.linspace(first, last, 121), np.linspace(lo, hi, 121), [p.station for p in project.piers]]))
    height, deck = level(road), (road >= lo - TOL) & (road <= hi + TOL)
    every = np.concatenate([height, [p.elevation for _, p in inside]])
    bottom, peak = float(every.min()), float(every.max())
    zoom = min(130 / (peak - bottom), 40 * scale) if peak - bottom > TOL else scale
    base = 78 + (peak - bottom) * zoom

    def x(station: float) -> float:
        return left + (station - first) * scale

    def y(value: float) -> float:
        return base - (value - bottom) * zoom

    def path(stations: Sequence[float]) -> str:
        return " ".join(f"{x(s):.1f},{y(v):.1f}" for s, v in zip(stations, level(stations)))

    foot, bold = base + 40, f'font-weight="600" {_HALO}'
    out = [f'<polygon points="{path(road[deck])} {x(hi):.1f},{foot:.1f} {x(lo):.1f},{foot:.1f}" fill="var(--beton)" opacity="0.45"/>']
    ends = _within([x(p.station) for p in project.piers], 76, 38, NARROW - 38)
    for pier, place, value in zip(project.piers, ends, level([p.station for p in project.piers])):
        at = x(pier.station)
        out += [_line(at, y(value), at, foot, 'opacity="0.6"'),
                f'<path d="M{at:.1f},{foot:.1f}L{place:.1f},{foot + 10:.1f}" fill="none" stroke="var(--redup)" stroke-width="0.7"/>',
                _text(place, foot + 24, pier.id, 13, extra='font-weight="600"'),
                _text(place, foot + 40, f"El. {num(value, 3)}", 12)]

    # Garis singgung sebelum dilengkungkan, dan kelandaiannya.
    edge = [first, *(p.station for p in points if first < p.station < last), last]
    straight = [float(np.interp(s, [p.station for p in points], [p.elevation for p in points]))
                if points[0].station <= s <= points[-1].station else float(level([s])[0]) for s in edge]
    out.append(f'<polyline points="{" ".join(f"{x(s):.1f},{y(v):.1f}" for s, v in zip(edge, straight))}" fill="none" '
               'stroke="var(--redup)" stroke-width="1.2" stroke-dasharray="6 4"/>')
    out.append(f'<polyline points="{path(road)}" fill="none" stroke="var(--redup)" stroke-width="1.6"/>')
    out.append(f'<polyline points="{path(road[deck])}" fill="none" stroke="var(--seri-1)" stroke-width="3.4" stroke-linejoin="round"/>')
    for k, p in inside:
        a, b = max(first, p.station - p.curve_length / 2), min(last, p.station + p.curve_length / 2)
        if 0 < k < len(points) - 1 and b - a > TOL:
            out.append(f'<polyline points="{path(np.linspace(a, b, 41))}" fill="none" stroke="var(--seri-2)" stroke-width="3.4"/>')
            out += [f'<line x1="{x(s):.1f}" y1="{y(v) - 6:.1f}" x2="{x(s):.1f}" y2="{y(v) + 6:.1f}" stroke="var(--seri-2)" stroke-width="2"/>'
                    for s, v in zip((a, b), level([a, b]))]
    taken = [x(p.station) for _, p in inside]
    for (a, za), (b, zb) in zip(zip(edge, straight), zip(edge[1:], straight[1:])):
        if (b - a) * scale < 70:
            continue
        spot = next((s for s in (0.5, 0.35, 0.65) if all(abs(x(a + s * (b - a)) - v) > 74 for v in taken)), 0.5)
        value = (zb - za) / (b - a) * 100
        out.append(_text(x(a + spot * (b - a)), y(za + spot * (zb - za)) - 11, f"{'+' if value > 0 else ''}{num(value, 2)}%", 13, extra=bold))

    for (k, p), place in zip(inside, _within(taken, 92, 50, NARROW - 50)):
        at, top = x(p.station), y(p.elevation)
        curve = f"L {num(p.curve_length)} m" if 0 < k < len(points) - 1 and p.curve_length else "tanpa lengkung"
        tip = f"Titik {k + 1}\nStasiun {num(p.station, 3)}\nElevasi {num(p.elevation, 3)} m\n{curve}"
        out += [f'<path d="M{place:.1f},50L{at:.1f},{min(62, top - 6):.1f}V{top - 6:.1f}" fill="none" stroke="var(--redup)" '
                'stroke-width="0.7" stroke-dasharray="2 2" pointer-events="none"/>',
                f'<circle cx="{at:.1f}" cy="{top:.1f}" r="5" fill="var(--permukaan)" stroke="var(--tinta)" stroke-width="1.8" '
                f'data-tip="{html.escape(tip)}"/>',
                _text(place, 14, f"Titik {k + 1}", 13, extra='font-weight="600"'),
                _text(place, 29, f"Sta. {num(p.station)}", 12), _text(place, 44, f"El. {num(p.elevation, 3)}", 12)]
    above, low = (float(road[deck][pick(height[deck])]) for pick in (np.argmax, np.argmin))
    notes = [f"Muka dek tertinggi {num(float(height[deck].max()), 3)} m di stasiun {num(above, 1)}, terendah {num(float(height[deck].min()), 3)} m "
             f"di stasiun {num(low, 1)}." if height[deck].max() - height[deck].min() > TOL else f"Muka dek datar di elevasi {num(float(height[deck][0]), 3)} m.",
             "Biru = muka dek, oranye = lengkung, garis putus = kelandaian sebelum dilengkungkan."
             + (f" Tegak dilebihkan {num(zoom / scale, 0)} kali." if zoom > 1.5 * scale else "")]
    if outside := len(points) - len(inside):
        notes[1] += f" {outside} titik berada di luar gambar."
    out += [_text(left, foot + 66 + 17 * n, text, 12, "start", 'class="redup"') for n, text in enumerate(notes)]
    return (f'<svg viewBox="0 0 {NARROW:g} {foot + 92:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Alinyemen vertikal">{"".join(out)}</svg>')


#: Tepi dek di diagram superelevasi. Di data, "right" adalah sisi kiri bila melihat ke stasiun naik.
EDGES = (("Tepi kiri", "right", "var(--seri-1)"), ("Tepi kanan", "left", "var(--seri-2)"))


def crossfall_view(project: Project, sections: DeckSections) -> str:
    """Diagram superelevasi: kemiringan kedua tepi terhadap as dek di sepanjang dek, dan bentuk penampangnya."""
    layout, rows = sections.layout, sorted(project.alignment.crossfall, key=lambda p: p.station)
    lo, hi = layout.deck_start, layout.deck_end
    if not rows or not layout.blocks or hi - lo <= TOL:
        return ""
    inside = [p for p in rows if lo - TOL <= p.station <= hi + TOL]
    peak = max(max(abs(p.left), abs(p.right)) for p in rows) or 1.0
    left, right, high = 64.0, 88.0, 62.0
    above, below = (max(0.0, *(sign * v / peak * high for p in rows for v in (p.left, p.right))) for sign in (1, -1))
    zero = 106 + above

    def x(station: float) -> float:
        return left + (station - lo) * (NARROW - left - right) / (hi - lo)

    def y(value: float) -> float:
        return zero - value / peak * high

    def at(name: str, station: float) -> float:
        return float(np.interp(station, [p.station for p in rows], [getattr(p, name) for p in rows]))

    foot, out = zero + below + 32, []
    for pier in project.piers:
        out += [_line(x(pier.station), zero - above - 8, x(pier.station), foot + 22, 'opacity="0.35"'),
                _text(x(pier.station), foot + 35, pier.id, 12, extra='font-weight="600"')]
    out += [_line(x(lo), zero, x(hi), zero, 'style="stroke:var(--tinta);stroke-width:1"'), _text(x(lo) - 8, zero + 4, "As dek", 12, "end")]

    # Penampang di setiap titik, dilihat ke stasiun naik.
    shown = [p.station for p in inside] or [lo]
    room = (NARROW - 60) / len(shown)
    wide = min(74.0, room - 14)
    places = _spread([x(s) for s in shown], wide + 14)
    shift = max(0.0, wide / 2 + 4 - places[0]) or min(0.0, NARROW - wide / 2 - 4 - places[-1])
    for station, place in zip(shown, places):
        middle = place + shift
        if wide >= 24:
            ends = [(middle + sign * wide / 2, 38 - at(name, station) / peak * 13, color)
                    for sign, (_, name, color) in zip((-1, 1), EDGES)]
            web = wide * 0.24
            tops = [38 + (b - 38) * 0.48 for _, b, _ in ends]
            out.append(f'<path d="M{middle:.1f},38L{middle - web:.1f},{tops[0]:.1f}V58H{middle + web:.1f}V{tops[1]:.1f}z" fill="var(--beton)" '
                       'stroke="var(--beton-tepi)" stroke-width="1.4"/>'
                       f'<polyline points="{ends[0][0]:.1f},{ends[0][1]:.1f} {middle:.1f},38 {ends[1][0]:.1f},{ends[1][1]:.1f}" '
                       'fill="none" stroke="var(--tinta)" stroke-width="3" stroke-linejoin="round"/>')
            out += [f'<circle cx="{a:.1f}" cy="{b:.1f}" r="4" fill="{color}"/>' for a, b, color in ends]
        out.append(f'<path d="M{middle:.1f},60V66L{x(station):.1f},80V{foot - 4:.1f}" fill="none" stroke="var(--redup)" '
                   'stroke-width="0.7" stroke-dasharray="2 2" pointer-events="none"/>')

    track = [lo, *(p.station for p in inside), hi]
    for (_, name, color), dash in zip(EDGES, ("", 'stroke-dasharray="9 6"')):          # yang berimpit tetap terlihat keduanya
        path = " ".join(f"{x(s):.1f},{y(at(name, s)):.1f}" for s in track)
        out.append(f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="2.5" {dash} pointer-events="none"/>')
    gap = min(46.0, (NARROW - 60) / max(1, len(inside)))
    for p, place in zip(inside, _spread([x(p.station) for p in inside], gap)):
        tip = f"Stasiun {num(p.station, 4)}\nTepi kiri {num(p.right)}%\nTepi kanan {num(p.left)}%"
        out += [f'<circle cx="{x(p.station):.1f}" cy="{y(getattr(p, name)):.1f}" r="4.5" fill="{color}" stroke="var(--permukaan)" '
                f'stroke-width="1.5" data-tip="{html.escape(tip)}"/>' for _, name, color in EDGES]
        if gap >= 30:
            ups = sorted({p.left, p.right}, reverse=True)
            for value, offset in zip(ups, (-10, 19) if len(ups) == 2 else (-10,)):
                out.append(_text(place, y(value) + offset, f"{num(value)}%", 12, extra=f'font-weight="600" {_HALO}'))
            out.append(_text(place, foot + 8, num(p.station, 2 if gap >= 46 else 0), 11, extra=f'class="redup" {_HALO}'))
    names = sorted((y(at(name, hi)), text) for text, name, _ in EDGES)
    for place, (_, text) in zip(_spread([v for v, _ in names], 15), names):
        out.append(_text(x(hi) + 9, place + 4, text, 12, "start"))
    outside = len(rows) - len(inside)
    note = "Penampang kecil dilihat ke arah stasiun naik; kemiringannya dilebihkan."
    note += f" {outside} titik berada di luar dek." if outside else ""
    out.append(_text(left, foot + 58, note, 12, "start", 'class="redup"'))
    return (f'<svg viewBox="0 0 {NARROW:g} {foot + 68:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Diagram superelevasi">{"".join(out)}</svg>')


# --- keadaan di satu stage ----------------------------------------------------------------

STAGE_LEGEND = (("Aktif", "var(--beton)"), ("Baru aktif di stage ini", "var(--sambung)"),
                ("Beton basah", "repeating-linear-gradient(45deg,var(--seri-2) 0 2px,transparent 2px 5px)"),
                ("Belum ada", "transparent"), ("Traveller", "var(--tinta)"), ("Perancah", "var(--perancah)"))
_HATCH = ('<defs><pattern id="basah" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
          '<rect width="6" height="6" fill="var(--permukaan)"/><rect width="2.4" height="6" fill="var(--seri-2)"/>'
          '</pattern></defs>')


CHANGE_NAME = {"on": "Activate", "off": "Deactivate", "keep": "Tetap aktif"}
CHANGE_COLOR = {"on": "var(--baik)", "off": "var(--bahaya)", "keep": "var(--redup)"}
#: Tulisan di atas panah beban.
LOAD_CODE = {sm.TRAVELLER: "TR", sm.WET: "WC", sm.POINT: "PL", sm.LINE: "SDL"}
#: Ukuran tulisan nama group, dan tinggi satu barisnya.
CARD_TEXT, CARD_LINE = 15.0, 20.0


def _glyph(path: str, color: str, width: float = 2.0, off: bool = False, fill: str = "none") -> str:
    dashed = 'stroke-dasharray="3 3"' if off else ""
    return (f'<path d="{path}" fill="{fill}" stroke="{color}" stroke-width="{width:g}" stroke-linejoin="round" '
            f'stroke-linecap="round" {dashed}/>')


def _cross(x: float, y: float) -> str:
    """Tanda dilepas."""
    return _glyph(f"M{x - 5:.1f},{y - 5:.1f}l10,10m0,-10l-10,10", CHANGE_COLOR["off"], 2.4)


def _force(x0: float, y0: float, x1: float, y1: float, color: str, width: float = 2.4, off: bool = False) -> str:
    """Panah gaya dari titik pertama ke titik kedua."""
    size = float(np.hypot(x1 - x0, y1 - y0)) or 1.0
    dx, dy = float(x1 - x0) / size, float(y1 - y0) / size
    a, b = x1 - 7 * dx, y1 - 7 * dy
    head = f"M{x1:.1f},{y1:.1f}L{a + 4 * dy:.1f},{b - 4 * dx:.1f}L{a - 4 * dy:.1f},{b + 4 * dx:.1f}Z"
    return _glyph(f"M{x0:.1f},{y0:.1f}L{a:.1f},{b:.1f}", color, width, off) + _glyph(head, color, 1, fill=color)


def _line_load(x0: float, x1: float, high: float, low: float, color: str, count: int = 0, width: float = 1.4) -> str:
    """Beban merata: garis di atas dengan panah ke bawah, berjarak sama. ``count`` kosong = menurut panjangnya."""
    places = np.linspace(x0, x1, count or max(2, round((x1 - x0) / 26) + 1))
    return _glyph(f"M{x0:.1f},{high:.1f}H{x1:.1f}", color, width) + "".join(_force(v, high, v, low, color, width) for v in places)


def line_level(group: str) -> tuple[float, float]:
    """Sisi atas dan bawah beban merata di atas dek, px: aspal digambar di atas barrier supaya keduanya terbaca."""
    return (62.0, 42.0) if group.endswith(WORK_GROUP["asphalt"]) else (32.0, 12.0)


def _restraint(x: float, y: float, color: str, spring: bool = False) -> str:
    """Dasar pier: garis arsir untuk jepit, garis bergelombang untuk pegas."""
    if spring:
        return _glyph(f"M{x:.1f},{y:.1f}v3l6,2l-12,3l12,3l-12,3l6,2m-10,0h20", color)
    return _glyph(f"M{x - 14:.1f},{y:.1f}h28" + "".join(f"M{x - 8 + 7 * k:.1f},{y:.1f}l-6,7" for k in range(4)), color)


def _rigid(points: Sequence[tuple[float, float]], color: str, off: bool = False) -> str:
    """Rigid link: garis tebal dengan node di setiap ujungnya."""
    path = "M" + "L".join(f"{a:.1f},{b:.1f}" for a, b in points)
    return _glyph(path, color, 2.6, off) + "".join(
        f'<circle cx="{a:.1f}" cy="{b:.1f}" r="3.4" fill="var(--permukaan)" stroke="{color}" stroke-width="2"/>' for a, b in points)


def _roller(x: float, y: float, color: str) -> str:
    return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="var(--permukaan)" stroke="{color}" stroke-width="2.4"/>'


def _pinned(x: float, y: float, outward: int, color: str) -> str:
    """Penahan di ujung dek: segitiga dari samping."""
    back = x + 11 * outward
    return _glyph(f"M{x:.1f},{y:.1f}L{back:.1f},{y - 8:.1f}V{y + 8:.1f}ZM{back + 3 * outward:.1f},{y - 9:.1f}v18", color)


def _clamp(x: float, y: float, color: str) -> str:
    return f'<path d="M{x - 11:.1f},{y - 3.5:.1f}h22v7h-22z" fill="{color}"/>'


def _props(places: Iterable[float], top: float, foot: float, color: str) -> str:
    """Perancah yang dibongkar."""
    return _glyph("".join(f"M{v:.1f},{top:.1f}V{foot:.1f}" for v in places), color, 2, True)


def stage_symbols(kinds: Collection[str]) -> list[tuple[str, str]]:
    """Nama dan gambar setiap simbol boundary dan beban yang dipakai :func:`stage_view`."""
    ink = "var(--tinta)"
    drawn = ((sm.RESTRAIN, "Dasar pier", _restraint(16, 8, ink)),
             (sm.RIGID_PIER, "Rigid link", _rigid([(6, 12), (26, 12)], ink)),
             (sm.BEARING, "Bearing", _roller(16, 12, ink)),
             (sm.TEMP_FIX, "Fiksasi sementara", _clamp(16, 12, ink)),
             (sm.STABILIZER, "Penahan ujung dek", _pinned(22, 12, -1, ink)),
             (sm.TRAVELLER, "Beban ke bawah: TR traveller, WC beton basah, PL beban terpusat", _force(16, 2, 16, 21, ink)),
             (sm.LINE, "Beban merata: SDL barrier dan aspal", _line_load(4, 28, 4, 21, ink, 3)),
             (sm.PRESTRESS, "Prategang", _force(4, 12, 28, 12, ink)))
    return [(name, f'<svg viewBox="0 0 32 24" width="32" height="24" xmlns="http://www.w3.org/2000/svg">{picture}</svg>')
            for kind, name, picture in drawn if kind in kinds]


@dataclass(frozen=True)
class _Card:
    """Nama group yang berubah di sekitar satu tempat."""
    x: float
    marks: tuple[StageMark, ...]

    @property
    def height(self) -> float:
        return CARD_LINE * len(self.marks) + 8


def _card_rows(marks: Iterable[StageMark], place: Callable[[StageMark], float], wide: float) -> list[list[_Card]]:
    """Nama group yang berdekatan menjadi satu kotak; kotaknya digeser supaya tidak bertumpuk, dan
    disusun beberapa baris bila tidak muat."""
    found: list[list[StageMark]] = []
    for m in sorted((m for m in marks if m.change != "keep"), key=place):
        near = found and place(m) - place(found[-1][-1]) < 34
        if near and len({k.pier for k in (*found[-1], m)} - {None}) < 2:            # tiap pier kotaknya sendiri
            found[-1].append(m)
        else:
            found.append([m])
    gap, limit = wide + 10, W - 8
    count = max(1, int(np.ceil(len(found) * gap / limit)))
    out = []
    for row in (found[k::count] for k in range(count)):
        at = _spread([sum(map(place, g)) / len(g) for g in row], gap)
        at = [max(v, 4 + wide / 2 + k * gap) for k, v in enumerate(at)]
        at = [min(v, W - 4 - wide / 2 - (len(at) - 1 - k) * gap) for k, v in enumerate(at)]
        out.append([_Card(v, tuple(sorted(g, key=lambda m: m.change == "on"))) for v, g in zip(at, row)])
    return [row for row in out if row]


def _draw_card(card: _Card, top: float, wide: float) -> str:
    out = [f'<rect x="{card.x - wide / 2:.1f}" y="{top:.1f}" width="{wide:.1f}" height="{card.height:.1f}" rx="6" '
           'fill="var(--permukaan)" stroke="var(--garis)"/>']
    for k, m in enumerate(card.marks):
        x, y, sign = card.x - wide / 2 + 14, top + 4 + CARD_LINE * (k + 0.5), "h8" if m.change == "off" else "h8m-4,-4v8"
        out.append(f'<g data-tip="{html.escape(_mark_tip(m))}"><circle cx="{x:.1f}" cy="{y:.1f}" r="7.5" fill="{CHANGE_COLOR[m.change]}"/>'
                   + _glyph(f"M{x - 4:.1f},{y:.1f}{sign}", "var(--permukaan)")
                   + _text(x + 13, y + 5.2, m.group + (", berat sendiri" if m.kind == sm.SELF else ""), CARD_TEXT, "start") + "</g>")
    return "".join(out)


def _cards(rows: Sequence[Sequence[_Card]], loads: bool, y: float, targets: Mapping[tuple[str, bool], Sequence[tuple[float, float]]],
           wide: float, turn: float | None = None) -> list[str]:
    """Kotak nama group beserta garis ke simbolnya: beban di atas ``y``, boundary di bawahnya. ``turn``: tinggi garisnya mulai tegak."""
    out = []
    for row in reversed(rows) if loads else rows:
        tall = max(card.height for card in row)
        y -= tall + 6 if loads else 0
        for card in row:
            level = y + tall - card.height if loads else y
            start = level + card.height if loads else level
            for m in card.marks:
                out += [_glyph(f"M{card.x:.1f},{start:.1f}L{a:.1f},{b if turn is None else turn:.1f}V{b:.1f}", CHANGE_COLOR[m.change], 1)
                        .replace("<path", '<path opacity="0.75" pointer-events="none"', 1) for a, b in targets[m.group, m.is_load]]
            out.append(_draw_card(card, level, wide))
        y += 0 if loads else tall + 6
    return out


def _mark_tip(m: StageMark) -> str:
    return f"{CHANGE_NAME[m.change]} {'beban' if m.is_load else 'boundary'}\n{m.group}\n{m.text}"


def stage_view(project: Project, sections: DeckSections, state: StageState, tendons: Sequence[DeckTendon],
               paths: Mapping[str, np.ndarray], surface: DeckSurface, marker: float | None = None,
               marks: Sequence[StageMark] = (), every: Sequence[Sequence[StageMark]] = ()) -> str:
    """Tampak samping seluruh dek di satu stage: ruas yang aktif, beton basah, traveller, penahan
    sementara, dan tendon yang sudah ditarik (tebal bila ditarik di stage ini).

    ``marks`` menambah simbol setiap boundary dan beban, dan nama group yang diaktifkan atau dilepas.
    ``every``: notasi semua stage, supaya letak dan tinggi gambarnya sama di setiap stage."""
    layout = sections.layout
    sides = [pier_side(project, i) for i in range(len(project.piers))]
    s0, s1 = _with_piers(layout.deck_start, layout.deck_end, sides)
    scale = (W - 2 * PAD) / (s1 - s0)
    shapes = {b.name: (b, _block_shape(sections, b)) for b in layout.blocks}
    deepest = max(d for _, (_, depth, _, _) in shapes.values() for d in depth)
    zoom = max(1.0, round(115 / (deepest * scale), 1))
    vertical = scale * zoom

    def x(station: float) -> float:
        return PAD + (station - s0) * scale

    def place(m: StageMark) -> float:
        if m.kind in (sm.RESTRAIN, sm.RIGID_PIER) and m.pier is not None:
            return x(project.piers[m.pier].station)
        return x((m.at[0] + m.at[-1]) / 2) if m.at else W / 2

    every = every or [marks]
    wide = 34 + 0.6 * CARD_TEXT * max((len(m.group) for found in every for m in found), default=0)

    def rows(found: Iterable[StageMark], loads: bool) -> list[list[_Card]]:
        return _card_rows([m for m in found if m.is_load == loads], place, wide)

    def height(found: list[list[_Card]]) -> float:
        return sum(max(card.height for card in row) + 6 for row in found)

    above, below = (max((height(rows(found, loads)) for found in every), default=0.0) if marks else 0.0 for loads in (True, False))
    top = 126.0 + above if marks else 66.0
    foot = top + deepest * vertical + (64 if marks else 46)
    fresh = {e.pier for e in state.stage.events if e.kind == "pier"}

    out = [_HATCH]
    for i, p in enumerate(project.piers):
        y0 = top + _soffit(shapes.values(), bearing_station(project, i)) * vertical
        out += _pier(sides[i], lambda v, at=p.station: x(at + v), y0, vertical, foot, i in state.piers,
                     "var(--sambung)" if i in fresh else "var(--beton)")[0]
        out.append(f'<rect x="{x(p.station) - 20:.1f}" y="6" width="40" height="22" rx="11" '
                   f'fill="var(--permukaan)" stroke="var(--redup)"/>')
        out.append(_text(x(p.station), 21.5, p.id, 13, extra='font-weight="600"'))
        if i in state.fixed and not marks:
            out.append(f'<g data-tip="Fiksasi sementara {p.id}">{_clamp(x(p.station), y0 + 1.5, "var(--tinta)")}</g>')
    for b, (stations, depth, _, _) in shapes.values():
        on, wet = b.name in state.blocks, b.name in state.wet
        fill = "url(#basah)" if wet else "var(--sambung)" if b.name in state.new_blocks else "var(--beton)"
        style = f'fill="{fill}" stroke="var(--beton-tepi)"' if on or wet else \
            'fill="var(--permukaan)" fill-opacity="0.01" stroke="var(--redup)" stroke-dasharray="4 3" opacity="0.6"'
        points = [(x(stations[0]), top), (x(stations[-1]), top)]
        points += [(x(s), top + d * vertical) for s, d in zip(reversed(stations), reversed(depth))]
        now = "beton basah" if wet else "baru aktif" if b.name in state.new_blocks else "aktif" if on else "belum ada"
        out.append(f'<polygon points="{" ".join(f"{a:.1f},{c:.1f}" for a, c in points)}" {style} stroke-width="1" '
                   f'data-tip="{html.escape(f"{b.name}{chr(10)}Panjang {num(b.length)} m, {now}")}"/>')
        label = {"segment": f"{b.index}", "closure": "CL"}.get(b.kind, "")
        if label and b.length * scale > 6 * len(label):
            out.append(_text(x((b.start + b.end) / 2), top + min(depth) * vertical / 2 + 4, label, 10,
                             extra='class="redup" pointer-events="none"' if not on else 'pointer-events="none"'))
        if b.kind == "sgcw" and b.span in state.shoring and on:
            count = max(2, round(b.length * scale / 14))
            level = top + max(depth) * vertical
            edge = 'stroke="var(--baik)" stroke-width="1.6"' if marks and b.name in state.new_blocks else \
                'stroke="var(--beton-tepi)" stroke-width="0.6"'
            out += [f'<rect x="{v - 2:.1f}" y="{level:.1f}" width="4" height="{foot - level:.1f}" fill="var(--perancah)" '
                    f'{edge}/>' for v in np.linspace(x(b.start) + 4, x(b.end) - 4, count)]
    for t in tendons:
        if t.group not in state.tendons or t.side != "L":
            continue
        path, new = paths[t.name], t.group in state.new_tendons
        flat = path[:, 2] - (surface.level("top", path[:, 0], path[:, 1]) if t.kind != "bottom" else 0.0)
        points = " ".join(f"{x(s):.1f},{top - v * vertical:.1f}" for s, v in zip(path[:, 0], flat))
        out.append(f'<polyline points="{points}" fill="none" stroke="{TENDON_COLOR[t.kind]}" '
                   f'stroke-width="{2.6 if new else 1}" pointer-events="none"/>')
    for (pier, side), name in state.travellers.items():
        b, (_, depth, _, _) = shapes[name]
        out.append(_traveller(*((x(b.end), x(b.start)) if side == "DS" else (x(b.start), x(b.end))), top,
                              top + max(depth) * vertical, f"Traveller {project.piers[pier].id} {side}"))
    if marker is not None:
        out.append(f'<line x1="{x(marker):.1f}" y1="{top - 12}" x2="{x(marker):.1f}" y2="{foot:.1f}" '
                   'stroke="var(--bahaya)" stroke-width="1.6" stroke-dasharray="5 3"/>')
    if marks:
        frame = _Frame(x, top, foot, vertical, sides, [_soffit(shapes.values(), bearing_station(project, i)) for i in range(len(sides))],
                       lambda s: top + _soffit(shapes.values(), s) * vertical, (layout.deck_start + layout.deck_end) / 2)
        ends = _anchors(tendons, paths, surface)
        targets = {}
        for m in marks:
            picture, targets[m.group, m.is_load] = _load_symbol(m, frame, project, ends) if m.is_load else _boundary_symbol(m, frame)
            faint = ' opacity="0.6"' if m.change == "keep" else ""
            out.append(f'<g class="notasi-{m.change}" data-tip="{html.escape(_mark_tip(m))}"{faint}>{picture}</g>')
        for loads in (True, False):
            out += _cards(rows(marks, loads), loads, 34.0 + above if loads else foot + 30, targets, wide, top - 84 if loads else foot + 20)
        foot += below + 24
    note = "Skala tegak sama dengan mendatar" if zoom == 1 else f"Tinggi digambar {num(zoom, 1)} kali"
    out.append(_text(PAD, foot + 20, f"{note}, pier tidak menurut skala tinggi. Tendon tebal = ditarik di stage ini.", 11,
                     "start", 'class="redup"'))
    return (f'<svg viewBox="0 0 {W:g} {foot + 28:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Keadaan jembatan di stage {html.escape(state.stage.name)}">{"".join(out)}</svg>')


@dataclass(frozen=True)
class _Frame:
    """Letak bagian gambar stage yang dipakai simbolnya."""
    x: Callable[[float], float]
    top: float                    # muka atas dek
    foot: float                   # dasar pier
    vertical: float
    sides: list[PierSide]
    seats: list[float]            # sisi bawah box di garis bearing setiap pier, m dari muka atas dek
    soffit: Callable[[float], float]
    middle: float                 # stasiun tengah dek

    def drop(self, pier: int, value: float) -> float:
        """Letak tegak satu bagian pier, seperti di :func:`_pier`."""
        y0, head = self.top + self.seats[pier] * self.vertical, self.sides[pier].parts[-1].drop[0]
        return y0 + value * (min(self.vertical, max(self.foot - y0 - STUB, 0.0) / head) if head > 0 else self.vertical)


def _anchors(tendons: Sequence[DeckTendon], paths: Mapping[str, np.ndarray], surface: DeckSurface) -> dict[str, set]:
    """Angkur setiap group prategang: stasiun, level dari muka atas dek, dan arah tariknya ke dalam beton."""
    out: dict[str, set] = {}
    for t in tendons:
        if t.side == "L":
            path = paths[t.name]
            flat = path[:, 2] - (surface.level("top", path[:, 0], path[:, 1]) if t.kind != "bottom" else 0.0)
            out.setdefault(t.group, set()).update(
                (round(float(path[k, 0]), 3), round(float(flat[k]), 2), 1 if k == 0 else -1) for k in (0, -1))
    return out


def _load_symbol(m: StageMark, f: _Frame, project: Project, ends: Mapping[str, set]) -> tuple[str, list[tuple[float, float]]]:
    """Simbol satu group beban, dan titik yang ditunjuk garis dari namanya."""
    color, off = CHANGE_COLOR[m.change], m.change == "off"
    if m.kind == sm.SELF:
        return "", []
    if m.kind == sm.PRESTRESS:
        if m.change == "keep":                    # tendonnya sudah tergambar
            return "", []
        found = [(f.x(s), f.top - level * f.vertical, inward) for s, level, inward in sorted(ends.get(m.group, ()))]
        out = "".join(_force(a - 24 * inward, b, a - 2 * inward, b, color, off=off) for a, b, inward in found)
        return out, [(a - 24 * inward, b) for a, b, inward in (found[0], found[-1])] if found else []
    if m.kind == sm.LINE:
        (up, down), a, b = line_level(m.group), f.x(m.at[0]), f.x(m.at[-1])
        return _line_load(a, b, f.top - up, f.top - down, color), [((a + b) / 2, f.top - up)]
    outward = 1 if m.pier is None or m.at[0] >= project.piers[m.pier].station else -1
    low, high = f.top - (3 if m.kind == sm.POINT else 26), f.top - (42 if m.kind == sm.POINT else 66)
    out, targets = "", []
    for s in m.at:
        a = f.x(s) + (20 * outward if m.kind == sm.WET else 0)
        out += _force(a, high, a, low, color, 1.6 if m.change == "keep" else 2.4, off) + (_cross(a, (high + low) / 2) if off else "")
        beside = -outward * (9 if off else 3)     # beban yang bersebelahan: lama dan baru, atau di kedua sisi closure
        out += _text(a + beside, high - 4, LOAD_CODE[m.kind], 11, extra=f'style="fill:{color}" font-weight="600"')
        targets.append((a, high - 15))
    return out, targets


def _boundary_symbol(m: StageMark, f: _Frame) -> tuple[str, list[tuple[float, float]]]:
    """Simbol satu boundary group, dan titik yang ditunjuk garis dari namanya."""
    color, off = CHANGE_COLOR[m.change], m.change == "off"
    if m.kind in (sm.RESTRAIN, sm.RIGID_PIER):
        side = f.sides[m.pier]
        axes = [f.x(side.pier.station + v) for v in side.axes]
        middle = sum(axes) / len(axes)
        if m.kind == sm.RESTRAIN:
            return _restraint(middle, f.foot + (4 if len(axes) == 2 else 0), color, side.pier.base is not None), [(middle, f.foot + 16)]
        if len(axes) == 2:
            return _rigid([(a, f.foot) for a in axes], color, off), [(middle, f.foot + 16)]
        seat = f.x(side.pier.station + sum(side.parts[0].along) / 2), f.drop(m.pier, side.parts[0].drop[1])
        head = axes[0], f.drop(m.pier, side.parts[-1].drop[0])
        if abs(head[0] - seat[0]) + abs(head[1] - seat[1]) < 4:         # berhimpit: link-nya melintang jembatan
            seat, head = (seat[0] - 9, seat[1]), (head[0] + 9, head[1])
        return _rigid([head, seat], color, off), [(middle, f.foot + 16)]
    if m.kind == sm.SHORING:
        level = max(map(f.soffit, m.at))
        middle = f.x((m.at[0] + m.at[-1]) / 2)
        return (_props(map(f.x, m.at), level, f.foot, color) + _cross(middle, (level + f.foot) / 2) if off else ""), [(middle, f.foot + 2)]
    out, targets = "", []
    for s in m.at:
        a, low = f.x(s), f.soffit(s)
        if m.kind in (sm.RIGID_PT, sm.RIGID_SS):
            out, spot = out + _rigid([(a, f.top + 3), (a, low)], color, off), (a, low + 4)
        elif m.kind == sm.BEARING:
            seat = f.drop(m.pier, f.sides[m.pier].parts[0].drop[1])
            out, spot = out + _roller(a, (low + seat) / 2, color), (a, (low + seat) / 2 + 6)
        elif m.kind == sm.TEMP_FIX:
            out, spot = out + _clamp(a, low + 1.5, color), (a, low + 5)
        else:
            outward = 1 if s > f.middle else -1
            out, spot = out + _pinned(a, f.top + 12, outward, color), (a + 14 * outward, f.top + 23)
        out += _cross(*{sm.STABILIZER: (a + 7 * (1 if s > f.middle else -1), f.top + 12)}.get(m.kind, (a, low))) if off else ""
        targets.append(spot)
    return out, targets


def _traveller(root: float, tip: float, top: float, low: float, name: str) -> str:
    """Rangka di atas dek dari ujung lengan ``root`` ke ``tip``, dengan gantungan dan bekistingnya."""
    ahead = 1 if tip > root else -1
    back, end, high = root - ahead * 16, tip + ahead * 3, top - 22
    paths = [f"M{back:.1f},{top - 2:.1f}H{end:.1f}L{root:.1f},{high:.1f}Z", f"M{root:.1f},{high:.1f}V{top - 2:.1f}",
             f"M{end:.1f},{top - 2:.1f}V{low + 6:.1f}H{root - ahead * 4:.1f}"]
    return (f'<g fill="none" stroke="var(--tinta)" stroke-width="1.8" stroke-linejoin="round" '
            f'data-tip="{html.escape(name)}"><path d="{" ".join(paths)}"/></g>')


# --- garis waktu ------------------------------------------------------------------------

TIMELINE_NAME = {"pier": "Pier dan pier table", "cycle": "Siklus segmen", "closure": "Closure",
                 "temporary": "Penahan sementara", "dismantle": "Bongkar traveller", "dead": "Barrier dan aspal"}
TIMELINE_FILL = {"pier": "var(--beton-gelap)", "cycle": "var(--seri-1)", "closure": "var(--seri-2)",
                 "temporary": "var(--perancah)", "dismantle": "var(--seri-3)", "dead": "var(--beton-tepi)"}


def _bars(project: Project, events: Sequence[Event]) -> list[tuple[str, str, float, float, str, str]]:
    """``(baris, jenis, mulai, selesai, tulisan, keterangan)``; satu siklus segmen satu batang."""
    found: dict[tuple, list[Event]] = {}
    for e in events:
        cycle = e.pier is not None and bool(e.segment)
        part = {"pier": "Pier", "pier_table": "Pier table", "stress": "Pier table", "traveller_closure": "Traveller di closure",
                "fixity_off": "Fiksasi dilepas", "sgcw": "Perancah", "shoring_off": "Perancah",
                "dismantle": "Bongkar traveller", "barrier": "Barrier", "asphalt": "Aspal"}.get(e.kind, "Closure")
        found.setdefault((e.pier, e.span, segment_name(e.segment) if cycle else part), []).append(e)
    ends = {("pier", e.pier): e.day + e.duration for e in events if e.kind == "fixity_off"}
    out = []
    for (pier, span, part), items in found.items():
        start, end = min(e.day for e in items), max(e.day + e.duration for e in items)
        row = project.piers[pier].id if pier is not None else f"S{span + 1:02d}" if span is not None else "Akhir"
        kind = "temporary" if part in ("Perancah", "Fiksasi dilepas") else "dead" if part in ("Barrier", "Aspal") \
            else "dismantle" if span is None and pier is None \
            else "closure" if part in ("Closure", "Traveller di closure") else "pier" if part.startswith("Pier") else "cycle"
        if part == "Fiksasi dilepas":
            start = min(e.day for e in events if e.kind == "pier_table" and e.pier == pier)
            part, end = "Fiksasi sementara", ends["pier", pier]
        out.append((row, kind, start, end, part.removeprefix("SG").lstrip("0") if kind == "cycle" else "", part))
    return sorted(out, key=lambda b: b[1] != "temporary")    # penahan sementara di belakang


def timeline(project: Project, schedule: Schedule) -> str:
    """Jadwal per pier dan per closure sampai barrier dan aspal terpasang; rangkak-susut tidak digambar."""
    total = schedule.construction_end
    if total <= 0:
        return ""
    bars = _bars(project, [e for e in schedule.events if e.kind != "long_term"])
    rows = [p.id for p in project.piers] + [f"S{i + 1:02d}" for i in range(len(project.spans))] + ["Akhir"]
    left, pitch, height = 74.0, 25.0, 16.0
    scale, bottom = (W - left - 20) / total, 12 + pitch * len(rows)
    step = next((s for s in (5, 10, 20, 50, 100, 200, 500, 1000) if total / s <= 16), 2000)
    out = [f'<svg viewBox="0 0 {W:g} {bottom + 34:g}" width="100%" role="img" '
           'aria-label="Garis waktu pelaksanaan">']
    for day in range(0, int(total) + 1, step):
        x = left + day * scale
        out += [_line(x, 6, x, bottom, 'opacity="0.35"'), _text(x, bottom + 15, str(day), 11, extra='class="redup"')]
    out.append(_text(left - 10, bottom + 15, "Hari", 11, "end", 'class="redup"'))
    out += [_text(left - 10, 12 + pitch * k + pitch / 2 + 4, name, 12, "end") for k, name in enumerate(rows)]
    for row, kind, start, end, label, title in bars:
        x, width = left + start * scale, max((end - start) * scale - 1.5, 2.0)
        thin = kind == "temporary"
        y = 12 + pitch * rows.index(row) + (pitch - height) / 2 + (height - 1 if thin else 0)
        out.append(f'<g><title>{html.escape(f"{row}, {title}: hari {num(start)}–{num(end)}")}</title>'
                   f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{5 if thin else height:g}" rx="2" '
                   f'fill="{TIMELINE_FILL[kind]}"/>')
        if label and width > 8 * len(label) + 3:
            out.append(_text(x + width / 2, y + 12, label, 10.5, extra='style="fill:#fff"'))
        out.append("</g>")
    return "".join([*out, "</svg>"])
