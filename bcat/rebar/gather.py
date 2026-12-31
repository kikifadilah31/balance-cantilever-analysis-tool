"""Masukan desain tulangan setiap potongan dek dari hasil analisis: ukuran box, tendon, prategang efektif, dan gaya terfaktor."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import NamedTuple

import numpy as np
import shapely

from bcat.analysis.deck import EndStress, combination_factors, deck_stress
from bcat.analysis.forces import COMPONENTS, PRESTRESS, ModelForces
from bcat.analysis.stress import SectionCut
from bcat.fem.model import BridgeModel
from bcat.loads.combine import Combined
from bcat.project.model import RebarRules
from bcat.segmentation.layout import TOL, Block

_N, _, _V, _T, _M, _ = range(len(COMPONENTS))
#: Prategang yang lebih kecil dari ini dianggap tidak ada, kN.
_NOTHING = 1e-6


class Force(NamedTuple):
    """Gaya dalam satu kombinasi, bersamaan, tanpa prategang primer. kN dan kNm; tarik dan momen yang menarik serat bawah positif."""
    name: str
    extreme: bool
    N: float
    V: float
    T: float
    M: float


class Box(NamedTuple):
    """Box persegi yang setara dengan penampang sebenarnya, mm."""
    depth: float
    top_width: float
    overhang: float               # kantilever tiap sisi, diukur di serat atas
    top_slab: float               # tebal rata-rata, supaya luas penampangnya sama
    web: float                    # tegak lurus as web, yang tertipis
    bottom_width: float
    bottom_slab: float
    top_wall: float               # tebal pelat atas yang tertipis di sel, untuk torsi


@dataclass(frozen=True, eq=False)
class CutData:
    """Satu ujung elemen dek yang berongga."""
    model: str                    # kunci modelnya; kosong = model lengkap
    element: int
    end: str                      # "I" atau "J"
    station: float
    segment: str                  # nama ruasnya di tata letak
    cut: SectionCut
    fc: float
    primary: tuple[float, float, float]           # N, V, dan M akibat gaya tendon di potongan ini
    forces: tuple[Force, ...]

    @property
    def key(self) -> tuple[str, int, str]:
        return self.model, self.element, self.end

    @property
    def steel(self) -> float:
        """Luas semua tendon, mm2."""
        return 1e6 * sum(d.steel for d in self.cut.ducts)

    @property
    def fpe(self) -> float:
        """Tegangan efektif tendon rata-rata di potongan ini, MPa: gaya tendonnya dibagi luasnya."""
        return -1000 * self.primary[0] / self.steel if self.steel else 0.0

    @cached_property
    def top(self) -> float:
        """Muka dek di as box, dari acuan penampangnya, m."""
        return self.middle[1]

    def upright(self, x: float) -> tuple[float, float]:
        """Tepi bawah dan atas penampang di satu garis tegak."""
        _, y0, _, y1 = self.cut.outline.bounds
        found = self.cut.outline.intersection(shapely.LineString([(x, y0 - 1), (x, y1 + 1)])).bounds
        return found[1], found[3]

    @cached_property
    def axis(self) -> float:
        """As box, m."""
        x0, _, x1, _ = self.cut.outline.bounds
        return (x0 + x1) / 2

    @cached_property
    def middle(self) -> tuple[float, float]:
        return self.upright(self.axis)

    @cached_property
    def tendons(self) -> tuple[tuple[float, float, float], ...]:
        """Setiap tendon: jarak dari as box, kedalaman dari muka dek tepat di atasnya, dan luasnya. mm dan mm2.

        Kedalamannya mengikuti kemiringan melintang dek, sama seperti box setara yang mukanya datar."""
        return tuple((1000 * (d.x - self.axis), 1000 * (self.upright(d.x)[1] - d.y), 1e6 * d.steel) for d in self.cut.ducts)

    @cached_property
    def box(self) -> Box:
        cut = self.cut
        x0, _, x1, _ = cut.outline.bounds
        low, high = self.middle
        depth, wide = high - low, x1 - x0
        _, _, top_slab, bottom_slab = cut.sizes.size
        web = min(w.thickness for w in cut.webs)
        left, right = cut.sizes.corners[3], cut.sizes.corners[2]
        bottom = abs(right[0] - left[0])
        # Muka luar web diteruskan sampai serat atas.
        lines = [[w for w in cut.webs if w.side == side] for side in (-1, 1)]
        faces = []
        for line in lines:
            a, b = max(line, key=lambda w: w.level), min(line, key=lambda w: w.level)
            lean = (a.face - b.face) / (a.level - b.level)
            faces.append(a.face + lean * (high - a.level))
        overhang = ((faces[0] - x0) + (x1 - faces[1])) / 2
        slope = (bottom - (wide - 2 * overhang)) / 2 / depth
        across = web * math.hypot(1, slope)
        mean = (cut.gross.area - bottom * bottom_slab - 2 * across * (depth - bottom_slab)) / (wide - 2 * across)
        return Box(*(1000 * v for v in (depth, wide, overhang, mean, web, bottom, bottom_slab, min(top_slab, mean))))

    def pressed(self, top: bool) -> float:
        """Tegangan tekan akibat gaya tendon di serat atas atau bawah, MPa; nol bila seratnya tertarik."""
        n, _, m = self.primary
        g, (low, high) = self.cut.gross, self.middle
        return max(0.0, -(n / g.area - m * ((high if top else low) - g.y) / g.iy) / 1000)


def short_name(block: str) -> str:
    """``P02_DS_SG05`` dari ``B1_P02_DS_SG05``."""
    return block.partition("_")[2]


def picked_combinations(combined: Combined | None, rules: RebarRules) -> list[tuple[str, bool]]:
    """Kombinasi yang dipakai menurut isian, dan apakah keadaan batasnya Ekstrem."""
    out = []
    for k in combined.result.kombinasi if combined else ():
        if k.keadaan_batas == "ultimit" and rules.strength:
            out.append((k.nama, False))
        elif k.keadaan_batas == "ekstrem" and rules.extreme and not k.dasar.startswith("ASD") and k.dimensi.get("target") in rules.targets:
            out.append((k.nama, True))
    return out


def seismic_targets(combined: Sequence[Combined | None]) -> list[str]:
    """Target gempa yang ada di kombinasi Ekstrem, menurut urutannya."""
    return list(dict.fromkeys(k.dimensi["target"] for c in combined if c for k in c.result.kombinasi
                              if k.keadaan_batas == "ekstrem" and not k.dasar.startswith("ASD") and k.dimensi.get("target")))


def factored(model: BridgeModel, forces: ModelForces, names: Sequence[str]) -> Callable[[EndStress], np.ndarray]:
    """Fungsi yang menghitung gaya terfaktor ``[kombinasi, 6]`` di satu ujung elemen, dari keadaan di akhir construction stage.

    Prategang primer dikeluarkan, berapa pun faktornya di kombinasi itu: gaya tendonnya sendiri sudah menjadi tahanan penampang.
    Prategang sekunder tetap ikut."""
    staged, static = combination_factors(model, names, forces)
    if PRESTRESS in forces.parts:
        staged[:, forces.parts.index(PRESTRESS)] = 0.0
    return lambda e: staged @ e.stage_forces[:, -1] + static @ e.case_forces


def gather(key: str, model: BridgeModel, forces: ModelForces, combined: Combined | None, blocks: Sequence[Block],
           rules: RebarRules) -> Iterator[CutData]:
    """Semua ujung elemen dek yang berongga di satu model. Bagian solid tidak dihitung, karena tidak punya sel dan web."""
    chosen = picked_combinations(combined, rules)
    if not chosen:
        return
    total = factored(model, forces, [name for name, _ in chosen])
    middle = dict(zip(forces.elements, forces.stations.mean(axis=1)))
    primary = forces.parts.index(PRESTRESS) if PRESTRESS in forces.parts else None
    for e in deck_stress(model, forces):
        if e.cut.shape.solid:
            continue
        at = middle[e.element]
        block = next((b.name for b in blocks if b.start - TOL < at < b.end + TOL), "")
        p = np.zeros(len(COMPONENTS)) if primary is None else e.stage_forces[primary, -1]
        if -p[_N] < _NOTHING:
            p = np.zeros(len(COMPONENTS))
        rows = total(e)
        yield CutData(key, e.element, e.end, e.station, short_name(block), e.cut, e.fc, (float(p[_N]), float(p[_V]), float(p[_M])),
                      tuple(Force(name, extreme, *(float(f[i]) for i in (_N, _V, _T, _M))) for (name, extreme), f in zip(chosen, rows)))
