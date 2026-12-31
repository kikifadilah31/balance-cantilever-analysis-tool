"""Daftar tulangan satu segmen: jumlah, panjang, dan berat, dari letak batangnya di semua potongan segmen itu.

Panjangnya bersih: sambungan lewatan, kait, dan sisa potongan belum termasuk."""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import NamedTuple

import numpy as np

from bcat.project.model import Bars, RebarRules, RebarZone
from bcat.rebar.batch import SLABS, WEBS
from bcat.rebar.places import Placed, length, place
from bcat.rebar.segments import CutResult, Segment

STEEL = 7850.0                    # kg/m3


class Item(NamedTuple):
    """Satu baris daftar tulangan. ``length``: panjang satu batang, m; ``weight``: seluruhnya, kg."""
    zone: RebarZone
    bars: Bars
    what: str
    number: int
    length: float

    @property
    def weight(self) -> float:
        return self.number * self.length * unit_weight(self.bars.diameter)


def unit_weight(diameter: float) -> float:
    """kg/m."""
    return math.pi / 4 * (diameter / 1000) ** 2 * STEEL


def ordered(s: Segment) -> list[CutResult]:
    """Potongannya menurut stasiun, satu untuk setiap tempat."""
    return sorted({round(c.data.station, 6): c for c in s.cuts}.values(), key=lambda c: c.data.station)


def deepest(s: Segment) -> CutResult:
    return max(ordered(s), key=lambda c: c.data.middle[1] - c.data.middle[0])


def ties(bars: Bars, along: float) -> int:
    """Jumlah sengkang di ruas sepanjang ``along`` m. Yang di batas dengan segmen berikutnya milik segmen berikutnya."""
    return math.ceil(1000 * along / bars.spacing - 1e-6)


def takeoff(s: Segment, rules: RebarRules) -> list[Item]:
    """Tulangan satu segmen. Panjang sengkang dirata-ratakan, karena tinggi boxnya berubah di sepanjang segmen."""
    if s.solid:
        return []
    cuts, long = ordered(s), s.block.length
    placed = [place(c.data, s.bars, rules) for c in cuts]
    at = [c.data.station for c in cuts]

    def mean(values: Iterable[float]) -> float:
        found = list(values)
        return float(np.trapezoid(found, at) / (at[-1] - at[0])) if at[-1] - at[0] > 1e-9 else found[0]

    out = []
    for zone in (*SLABS, *WEBS):
        if one := s.bars.get(zone):               # yang terbanyak di segmen itu: batangnya menerus sepanjang segmen
            out.append(Item(zone, one, "Memanjang", max(len(p.along[zone]) for p in placed) * one.count, long))
    if one := s.bars.get("stirrup"):
        count = ties(one, long)

        def hoops(p: Placed) -> float:
            return sum(length(h, True) for h in p.hoops) / len(p.hoops)

        out.append(Item("stirrup", one, "Tertutup, 2 kaki", 2 * count, mean(hoops(p) for p in placed)))
        if one.count > 2:
            out.append(Item("stirrup", one, "Kaki tengah", 2 * (one.count - 2) * count, mean(sum(length(g) for g in p.legs) / len(p.legs) for p in placed)))
    for zone in ("at_top", "at_bot"):
        if one := s.bars.get(zone):
            out.append(Item(zone, one, "Melintang", ties(one, long), mean(length(p.across[zone]) for p in placed)))
    return out
