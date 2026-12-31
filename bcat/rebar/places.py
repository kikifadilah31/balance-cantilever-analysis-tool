"""Letak tulangan di satu potongan box: titik batang memanjang, garis sengkang, dan garis tulangan melintang pelat.

Dipakai oleh gambar di layar, DXF, dan daftar tulangan, supaya jumlahnya sama dengan yang dipakai hitungannya."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from bcat.project.model import Bars, RebarRules, RebarZone
from bcat.rebar.batch import SLABS, WEBS, Installed, lengths
from bcat.rebar.gather import CutData

Point = tuple[float, float]
Face = Callable[[float], tuple[float, float]]
_MM = 1000.0


@dataclass(frozen=True)
class Placed:
    """Semua titik dalam m, sumbu penampangnya sendiri. ``along``: satu titik per ikat batang."""
    along: Mapping[RebarZone, tuple[Point, ...]]
    hoops: tuple[tuple[Point, ...], ...]          # sengkang luar setiap web, tertutup
    legs: tuple[tuple[Point, Point], ...]         # kaki di antaranya
    across: Mapping[RebarZone, tuple[Point, ...]]


def faces(cut: CutData, side: int) -> Face:
    """Muka luar dan dalam satu web pada satu ketinggian, m; diteruskan lurus sampai serat atas dan bawah."""
    webs = sorted((w for w in cut.cut.webs if w.side == side), key=lambda w: w.level)
    low, high = webs[0], webs[-1]
    rise = high.level - low.level
    flat = (1 + ((high.face - low.face) / rise) ** 2) ** 0.5             # tebal mendatar per tebal tegak lurus

    def at(level: float) -> tuple[float, float]:
        part = (level - low.level) / rise
        outer = low.face + part * (high.face - low.face)
        return outer, outer - side * (low.thickness + part * (high.thickness - low.thickness)) * flat
    return at


def number(zone: RebarZone, bars: Bars, cut: CutData) -> int:
    """Jumlah ikat batang memanjang yang dipakai hitungannya."""
    return int(lengths(cut)[zone] // bars.spacing) + 1


def _spread(a: float, b: float, count: int) -> np.ndarray:
    return np.linspace(a, b, count) if count > 1 else np.array([(a + b) / 2])


def place(cut: CutData, bars: Installed, rules: RebarRules) -> Placed:
    stirrup = bars.get("stirrup")
    cover, tie = rules.cover / _MM, (stirrup.diameter if stirrup else rules.stirrup_diameter) / _MM
    x0, _, x1, _ = cut.cut.outline.bounds
    low, high = cut.middle
    left, right = faces(cut, -1), faces(cut, 1)
    a, b = left(high - cover)[0] + cover, right(high - cover)[0] - cover
    c, d = left(low + cover)[0] + cover, right(low + cover)[0] - cover

    def deck(x: float, down: float) -> Point:
        return float(x), cut.upright(x)[1] - down

    def floor(x: float, up: float) -> Point:
        return float(x), cut.upright(x)[0] + up

    hoops, legs = [], []
    if stirrup:
        for face, side in ((left, -1), (right, 1)):
            (p, q), (r, s) = ((outer - side * cover, inner + side * cover) for outer, inner in (face(high - cover), face(low + cover)))
            hoops.append((deck(p, cover), deck(q, cover), floor(s, cover), floor(r, cover)))         # mengikuti kemiringan dek
            for k in range(1, stirrup.count - 1):
                part = k / (stirrup.count - 1)
                legs.append((deck(p + part * (q - p), cover), floor(r + part * (s - r), cover)))
    across: dict[RebarZone, tuple[Point, ...]] = {}
    if bars.get("at_top"):
        across["at_top"] = tuple(deck(x, cover) for x in np.linspace(a, b, 9))
    if bars.get("at_bot"):
        across["at_bot"] = tuple(floor(x, cover) for x in (c + 0.01, d - 0.01))
    along: dict[RebarZone, tuple[Point, ...]] = {}
    for zone in (*SLABS, *WEBS):
        one = bars.get(zone)
        if not one:
            continue
        inside, count = cover + tie + one.diameter / 2 / _MM, number(zone, one, cut)
        if zone == "top_cant":
            edge, half = cover + one.diameter / 2 / _MM, (count + 1) // 2           # dibagi ke kedua kantilever
            along[zone] = tuple(deck(x, inside) for start, end in ((x0 + edge, left(high)[0]), (right(high)[0], x1 - edge))
                                for x in _spread(start, end, half))
        elif zone == "top_cell":
            along[zone] = tuple(deck(x, inside) for x in _spread(a + tie, b - tie, count))
        elif zone == "bot":
            along[zone] = tuple(floor(x, inside) for x in _spread(c + tie, d - tie, count))
        else:                                     # di antara tulangan pelat atas dan bawah
            face, side = (left, -1) if zone == "web_left" else (right, 1)
            along[zone] = tuple((face(y)[0] - side * inside, float(y)) for y in np.linspace(low + inside, high - inside, count + 2)[1:-1])
    return Placed(along, tuple(hoops), tuple(legs), across)


def length(points: Sequence[Point], close: bool = False) -> float:
    """Panjang garis, m."""
    ring = [*points, points[0]] if close else list(points)
    return float(sum(np.hypot(q[0] - p[0], q[1] - p[1]) for p, q in zip(ring, ring[1:])))
