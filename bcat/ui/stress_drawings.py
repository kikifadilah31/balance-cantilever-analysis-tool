"""Gambar SVG satu potongan yang dicek: letak stress point di penampang, dan kontur tegangannya."""

from __future__ import annotations

import html
from collections.abc import Sequence
from typing import NamedTuple

import shapely

from bcat.analysis import contour
from bcat.analysis.explain import Explained
from bcat.analysis.stress import CORNERS, SHARED, SectionCut
from bcat.segmentation.issues import num
from bcat.ui.drawings import _HALO, _hatched, _line, _spread, _text, _within

WIDE, TOP = 760.0, 58.0
TITLES = {"compression": "Kontur tegangan lentur", "tension": "Kontur tegangan lentur", "principal": "Kontur principal tarik di web"}
_GAP = 11.0                       # jarak nomor stress point di web, px


class _Panel(NamedTuple):
    """Satu gambar penampang di dalam SVG-nya."""
    cut: SectionCut
    left: float                   # px
    top: float
    scale: float                  # px per m

    def x(self, v: float) -> float:
        return self.left + (v - self.cut.outline.bounds[0]) * self.scale

    def y(self, v: float) -> float:
        return self.top + (self.cut.outline.bounds[3] - v) * self.scale

    @property
    def right(self) -> float:
        return self.x(self.cut.outline.bounds[2])

    @property
    def foot(self) -> float:
        return self.y(self.cut.outline.bounds[1])

    def path(self, shape: shapely.Geometry) -> str:
        """Isi ``d`` satu bidang, dengan lubangnya."""
        rings = [ring for p in shapely.get_parts(shape) if p.geom_type == "Polygon" for ring in (p.exterior, *p.interiors)]
        return "".join("M" + "L".join(f"{self.x(a):.1f},{self.y(b):.1f}" for a, b in ring.coords[:-1]) + "Z" for ring in rings)

    def section(self, fill: str) -> str:
        return (f'<path d="{self.path(self.cut.outline)}" fill="{fill}" fill-rule="evenodd" stroke="var(--beton-tepi)" stroke-width="1.5" '
                'stroke-linejoin="round"/>')


def _scale(cut: SectionCut, wide: float, high: float) -> float:
    x0, y0, x1, y1 = cut.outline.bounds
    return min(wide / (x1 - x0), high / (y1 - y0))


# --- stress point ---------------------------------------------------------------------------------

def _dot(p: _Panel, k: int, chosen: bool, color: str) -> str:
    cut = p.cut
    return (f'<circle class="stress-point" cx="{p.x(cut.x[k]):.1f}" cy="{p.y(cut.y[k]):.1f}" r="{5 if chosen else 2.6}" '
            f'fill="{color if chosen else "var(--tinta)"}" stroke="var(--permukaan)" stroke-width="{1.5 if chosen else 0.8}" '
            f'data-tip="Stress point {cut.numbers[k]}\n{cut.place(k)}"/>')


def _number(x: float, y: float, k: int, p: _Panel, chosen: bool, color: str, anchor: str, size: float = 11) -> str:
    weight = f'font-weight="700" fill="{color}" style="fill:{color}"' if chosen else ""
    return _text(x, y + 4, str(p.cut.numbers[k]), size + (2 if chosen else 0), anchor, weight)


def _points(p: _Panel, web: bool, chosen: int, color: str) -> tuple[list[str], float]:
    """Stress point dan nomornya: keempat sudut, atau titik di kedua web. ``chosen``: urutan titik yang disorot. Mengembalikan
    juga tepi bawah nomornya."""
    cut, out, foot = p.cut, [], p.foot
    if not web:
        for k in range(len(CORNERS)):
            side = -1 if k in (0, 3) else 1
            out += [_dot(p, k, k == chosen, color),
                    _number(p.x(cut.x[k]) + 11 * side, p.y(cut.y[k]), k, p, k == chosen, color, "end" if side < 0 else "start", 13)]
        return out, foot
    for side in (-1, 1):
        rows = sorted((k for k, w in enumerate(cut.webs, len(CORNERS)) if w.side == side), key=lambda k: -cut.y[k])
        levels = [p.y(cut.y[k]) for k in rows]
        edge = (min if side < 0 else max)(p.x(cut.x[k]) for k in rows) + 20 * side
        for k, level in zip(rows, _within(levels, _GAP, max(levels[0], _under(p, edge + 8 * side) + 8), float("inf"))):
            out += [_line(edge - 3 * side, level, p.x(cut.x[k]) + 3 * side, p.y(cut.y[k]), 'opacity="0.5"'), _dot(p, k, k == chosen, color),
                    _number(edge, level, k, p, k == chosen, color, "end" if side < 0 else "start")]
            foot = max(foot, level + 6)
    return out, foot


def _under(p: _Panel, x: float) -> float:
    """Sisi bawah sayap di ``x``, px; tepi atas penampang bila di luar sayap."""
    at = p.cut.outline.bounds[0] + (x - p.left) / p.scale
    found = p.cut.outline.intersection(shapely.LineString([(at, p.cut.outline.bounds[1] - 1), (at, p.cut.outline.bounds[3] + 1)]))
    return max((p.y(q.bounds[1]) for q in shapely.get_parts(found) if q.bounds[3] > 0.5 * p.cut.outline.bounds[1]), default=p.top)


def _two(value: float) -> str:
    """Dua angka di belakang koma."""
    text = f"{value:.2f}".replace(".", ",")
    return "0,00" if text == "-0,00" else text


def _concrete(p: _Panel) -> list[str]:
    """Penampang, arsiran bagian pejal, dan ducting yang lewat."""
    out = [p.section("var(--beton)")]
    if p.cut.shape.solid:
        out.append(_hatched([(p.x(a), p.y(b)) for a, b in p.cut.shape.outer[:-1]], 12.0))
    return out + [f'<circle cx="{p.x(d.x):.1f}" cy="{p.y(d.y):.1f}" r="{max(d.diameter / 2 * p.scale, 1.6):.1f}" fill="var(--seri-3)" '
                  f'fill-opacity="0.4" stroke="var(--seri-3)" stroke-width="1" data-tip="Ducting {num(d.diameter * 1000, 0)} mm, '
                  f'{num(-d.y, 2)} m dari muka dek"/>' for d in p.cut.ducts]


def _svg(height: float, label: str, parts: Sequence[str]) -> str:
    return (f'<svg viewBox="0 0 {WIDE:g} {height:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{html.escape(label)}">'
            f'{"".join(parts)}</svg>')


def stress_points(cut: SectionCut, chosen: int, web: bool) -> str:
    """Nomor setiap stress point di penampang itu. ``chosen``: urutan titik yang disorot."""
    p = _Panel(cut, 40.0, 26.0, _scale(cut, *((430, 230) if web else (300, 150))))
    points, foot = _points(p, web, chosen, "var(--seri-1)")
    notes = ["Nomor sama dengan Civil NX."]
    if web:
        notes = ["5 dan 6: batas atas web", "7 dan 8: titik berat box", "9 dan 10: batas bawah web", "sama dengan Civil NX"]
        if max(cut.numbers) > SHARED:
            notes += ["", f"{SHARED + 1} ke atas: titik tambahan bcat", "di sepanjang tinggi web dan as ducting"]
        notes += ["", "Ganjil di web kiri, genap di kanan"]
    else:
        notes = ["1 dan 2: serat atas", "3 dan 4: serat bawah", *notes]
    x = p.right + 60
    out = [*_concrete(p), *points, *(_text(x, p.top + 10 + 17 * k, text, 12, "start", 'class="redup"') for k, text in enumerate(notes))]
    return _svg(max(foot, p.top + 17 * len(notes)) + 16, f"Letak stress point di penampang, yang dipilih nomor {cut.numbers[chosen]}", out)


# --- kontur -------------------------------------------------------------------------------------------

def _paint(low: float, high: float, edges: Sequence[float]) -> str:
    """Warna satu pita: tarik dan tekan berbeda warna, makin jauh dari nol makin pekat."""
    step = edges[1] - edges[0]
    away = (low if low >= -1e-9 else -high) / step                 # urutan pitanya dari nol
    most = max(abs(edges[0]), abs(edges[-1])) / step
    return f'fill="var(--{"tarik" if low >= -1e-9 else "tekan"})" fill-opacity="{0.16 + 0.84 * away / max(most - 1, 1):.2f}"'


def _bar(edges: Sequence[float], x: float, top: float, foot: float) -> list[str]:
    """Skala warna dengan angka di setiap batas pitanya."""
    out, size = [], (foot - top) / (len(edges) - 1)
    every = 1 if size >= 12 else 2 if size >= 6.5 else 3
    zero = next((k for k, v in enumerate(edges) if abs(v) < 1e-9), 0)
    for k, (low, high) in enumerate(zip(edges, edges[1:])):
        y = foot - size * (k + 1)
        out += [f'<rect x="{x:.1f}" y="{y:.1f}" width="13" height="{size + 0.3:.1f}" fill="var(--netral)"/>',
                f'<rect class="pita" x="{x:.1f}" y="{y:.1f}" width="13" height="{size:.1f}" {_paint(low, high, edges)} '
                f'data-tip="{num(low)} sampai {num(high)} MPa"/>']
    out += [_text(x + 18, foot - size * k + 4, num(v), 11, "start") for k, v in enumerate(edges) if (k - zero) % every == 0]
    out.append(_text(x - 2, top - 12, "MPa", 11, "start", 'class="redup"'))
    return out


def _levels(e: Explained, p: _Panel, low: float, high: float) -> list[str]:
    """Garis tegangan nol dan garis batasnya, dengan namanya di ujung kiri."""
    found = [(0.0, "0", 'stroke-width="1.1"')]
    if e.finding.bound is not None:
        found.append((e.finding.bound, f"batas {_two(e.finding.bound)}", 'stroke-width="1.8" stroke-dasharray="6 3"'))
    out, names = [], []
    for level, name, style in found:
        lines = contour.line(p.cut, e.slabs, level) if low < level < high else []
        if not lines:
            continue
        out += [f'<polyline class="garis-tegangan" points="{" ".join(f"{p.x(a):.1f},{p.y(b):.1f}" for a, b in one)}" fill="none" '
                f'stroke="var(--tinta)" {style}/>' for one in lines]
        a, b = min((q for one in lines for q in one), key=lambda q: q[0])
        names.append((p.y(b), p.x(a), name))
    names.sort()
    out += [_text(x - 6, at + 4, name, 11, "end", _HALO) for (_, x, name), at in zip(names, _spread([y for y, *_ in names], 13))]
    return out


def stress_section(e: Explained) -> str:
    """Penampang dengan stress point-nya di kiri dan kontur tegangannya di kanan, dengan skala yang sama."""
    cut, f = e.found.cut, e.finding
    web, color = f.kind == "principal", "var(--tinta)" if f.ok else "var(--bahaya)"
    scale = _scale(cut, 270, 260)
    one = _Panel(cut, 36.0, TOP, scale)
    two = _Panel(cut, one.right + 96, TOP, scale)
    points, foot = _points(one, web, f.point, color)
    low, high = contour.extremes(cut, e.slabs)
    edges = contour.steps(low, high)
    out = [_text((one.left + one.right) / 2, 18, "Stress point", 13, extra='font-weight="600"'),
           _text((two.left + two.right) / 2, 18, TITLES[f.kind], 13, extra='font-weight="600"'), *_concrete(one), two.section("var(--netral)")]
    out += [f'<path class="kontur" d="{two.path(shape)}" fill-rule="evenodd" {_paint(a, b, edges)}/>'
            for shape, a, b in zip(contour.bands(cut, e.slabs, edges), edges, edges[1:]) if shape.area > 1e-9]
    out.append(two.section("none"))

    axis = one.y(e.section.y)
    out.append(f'<line class="sumbu-netral" x1="{one.left - 12:.1f}" y1="{axis:.1f}" x2="{two.right + 12:.1f}" y2="{axis:.1f}" stroke="var(--redup)" '
               'stroke-width="1.2" stroke-dasharray="10 4 3 4"/>')
    out.append(_text((one.right + two.left) / 2, axis - 6, "sumbu netral", 12, extra=f'class="redup" {_HALO}'))
    out += _levels(e, two, low, high)

    first = len(CORNERS) if web else 0
    for k, value in enumerate(e.values.tolist(), first):
        x, y, on = two.x(cut.x[k]), two.y(cut.y[k]), k == f.point
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{5 if on else 2.6}" fill="{color if on else "var(--tinta)"}" stroke="var(--permukaan)" '
                   f'stroke-width="{1.5 if on else 0.8}" data-tip="Stress point {cut.numbers[k]}\n{_two(value)} MPa"/>')
        if on or not web:                         # di web hanya yang menentukan; yang lain lewat keterangannya
            bold = ('font-weight="700" ' if on else "") + _HALO
            if web:                               # di dalam rongga, karena di luarnya ada sayap
                side = cut.webs[k - first].side
                out.append(_text(x - side * (cut.webs[k - first].width * scale + 7), max(y + 4, two.top + 24), _two(value), 13,
                                 "start" if side < 0 else "end", bold))
            else:
                out.append(_text(x, y - 9 if k < 2 else y + 19, _two(value), 13 if on else 12, extra=bold))
    out += points
    foot = max(foot, two.foot + (0 if web else 22), TOP + 130)
    out += _bar(edges, 704.0, TOP, foot - 6)
    return _svg(foot + 14, f"Letak {f.place} di penampang, dan kontur tegangannya", out)
