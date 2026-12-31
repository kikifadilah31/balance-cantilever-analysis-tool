"""Kontur tegangan di satu potongan box: pita tegangan dan garis tegangan sama.

Tegangan lentur adalah bidang datar di setiap ruas tinggi penampang, juga dengan gradien suhu, jadi batas pitanya garis lurus
yang dihitung tepat. Di web, tegangan principal dianggap lurus di antara dua titik cek, dan sama di seluruh tebal web.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import NamedTuple

import numpy as np
import shapely

from bcat.analysis.stress import CORNERS, SectionCut

_THIN = 1e-9
#: Pita paling banyak di satu gambar.
MOST = 11


class Slab(NamedTuple):
    """Satu ruas tinggi penampang dengan tegangan ``at + dx x + dy y``, MPa."""
    low: float
    high: float
    at: float
    dx: float
    dy: float
    side: int = 0                 # -1 hanya web kiri, 1 hanya web kanan, 0 seluruh lebar

    def value(self, x: float, y: float) -> float:
        return self.at + self.dx * x + self.dy * y


def bending(cut: SectionCut, plane: Sequence[float], heat: Callable[[np.ndarray], np.ndarray] | None = None,
            breaks: Sequence[float] = ()) -> list[Slab]:
    """Tegangan ``plane`` (di asal, per x, per y) ditambah ``heat`` yang hanya bergantung pada y dan lurus di antara ``breaks``."""
    _, bottom, _, top = cut.outline.bounds
    levels = sorted({bottom, top, *(y for y in breaks if bottom + _THIN < y < top - _THIN)})
    at, dx, dy = plane
    if heat is None:
        return [Slab(bottom, top, at, dx, dy)]
    out = []
    for low, high in zip(levels, levels[1:]):
        inside = np.array([low + (high - low) * 1e-6, high - (high - low) * 1e-6])          # suhunya boleh meloncat di batas ruas
        first, second = heat(inside)
        slope = (second - first) / (inside[1] - inside[0])
        out.append(Slab(low, high, at + first - slope * inside[0], dx, dy + slope))
    return out


def web(cut: SectionCut, values: Sequence[float]) -> list[Slab]:
    """``values``: tegangan di setiap titik web, menurut urutan ``cut.webs``."""
    out = []
    for side in (-1, 1):
        points = sorted((w.level, float(v)) for w, v in zip(cut.webs, values) if w.side == side)
        for (low, first), (high, second) in zip(points, points[1:]):
            slope = (second - first) / (high - low)
            out.append(Slab(low, high, first - slope * low, 0.0, slope, side))
    return out


def _parts(cut: SectionCut, slabs: Sequence[Slab]) -> list[tuple[Slab, shapely.Geometry, tuple[float, float, float, float]]]:
    """Setiap ruas, bagian penampang di dalamnya, dan kotak yang memuatnya."""
    x0, _, x1, _ = cut.outline.bounds
    middle, out = (x0 + x1) / 2, []
    for s in slabs:
        box = (middle if s.side > 0 else x0, s.low, middle if s.side < 0 else x1, s.high)
        part = cut.outline.intersection(shapely.box(*box))
        if part.area > _THIN:
            out.append((s, part, box))
    return out


def extremes(cut: SectionCut, slabs: Sequence[Slab]) -> tuple[float, float]:
    """Tegangan terkecil dan terbesar di penampang itu."""
    values = [s.value(x, y) for s, part, _ in _parts(cut, slabs) for x, y in shapely.get_coordinates(part)]
    return min(values), max(values)


def steps(low: float, high: float) -> list[float]:
    """Batas pita dengan jarak bulat yang memuat ``low`` sampai ``high``; nol selalu menjadi batas bila dilewati."""
    span = max(high - low, 0.1)
    size = 10 ** math.floor(math.log10(span / MOST))
    step = next(k * size for k in (1, 2, 2.5, 5, 10, 20) if math.ceil(high / (k * size)) - math.floor(low / (k * size)) <= MOST)
    first, last = math.floor(low / step + _THIN), math.ceil(high / step - _THIN)
    return [round(k * step, 9) for k in range(first, max(last, first + 1) + 1)]


def _above(ring: list[tuple[float, float]], s: Slab, level: float, sign: int) -> list[tuple[float, float]]:
    """Bagian ``ring`` cembung yang tegangannya di atas ``level`` (``sign`` 1) atau di bawahnya (-1)."""
    out: list[tuple[float, float]] = []
    for (xa, ya), (xb, yb) in zip(ring, ring[1:] + ring[:1]):
        a, b = sign * (s.value(xa, ya) - level), sign * (s.value(xb, yb) - level)
        if a >= 0:
            out.append((xa, ya))
        if (a > 0 > b) or (a < 0 < b):
            t = a / (a - b)
            out.append((xa + t * (xb - xa), ya + t * (yb - ya)))
    return out


def bands(cut: SectionCut, slabs: Sequence[Slab], edges: Sequence[float]) -> list[shapely.Geometry]:
    """Bagian penampang di setiap pita ``edges[k]`` sampai ``edges[k + 1]``."""
    found: list[list[shapely.Geometry]] = [[] for _ in edges[1:]]
    for s, part, (x0, y0, x1, y1) in _parts(cut, slabs):
        for k, (low, high) in enumerate(zip(edges, edges[1:])):
            ring = _above(_above([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], s, low, 1), s, high, -1)
            if len(ring) > 2:
                found[k].append(part.intersection(shapely.Polygon(ring)))
    return [shapely.union_all(pieces) if pieces else shapely.Polygon() for pieces in found]


def line(cut: SectionCut, slabs: Sequence[Slab], level: float) -> list[list[tuple[float, float]]]:
    """Garis di penampang yang tegangannya tepat ``level``."""
    out = []
    for s, part, (x0, y0, x1, y1) in _parts(cut, slabs):
        ring, ends = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], []
        for (xa, ya), (xb, yb) in zip(ring, ring[1:] + ring[:1]):
            a, b = s.value(xa, ya) - level, s.value(xb, yb) - level
            if (a >= 0) != (b >= 0):
                t = a / (a - b)
                ends.append((xa + t * (xb - xa), ya + t * (yb - ya)))
        if len(ends) == 2 and math.dist(*ends) > _THIN:
            found = part.intersection(shapely.LineString(ends))
            out += [[(float(x), float(y)) for x, y in p.coords] for p in shapely.get_parts(found) if p.geom_type == "LineString"]
    return out


def corners(cut: SectionCut) -> list[tuple[float, float]]:
    return list(zip(cut.x[:len(CORNERS)].tolist(), cut.y[:len(CORNERS)].tolist()))
