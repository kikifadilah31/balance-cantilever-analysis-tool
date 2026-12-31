"""Reaksi di dasar setiap pier untuk desain fondasi tiang: semua kombinasi, lalu yang terkecil dan terbesar di setiap arah
beserta gaya lain yang bekerja bersamaan, di sumbu pier dan di sumbu program GROUP."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np

from bcat.analysis.along import pick_permanent
from bcat.analysis.check import opened_stage
from bcat.analysis.deck import combination_factors
from bcat.analysis.response import LoadShares
from bcat.fem.model import BridgeModel

PERMANENT = "PERMANEN"
#: Nama setiap arah di sumbu pier: memanjang searah stasiun naik, melintang ke kiri, aksial ke atas.
PIER_FORCES = ("F_LONG", "F_TRANS", "F_AXIAL", "M_LONG", "M_TRANS", "M_AXIAL")
_DIRECTIONS = ("Fx", "Fy", "Fz", "Mx", "My", "Mz")
#: Masukan GROUP: namanya, gaya di sumbu pier yang dipakai, dan tandanya. Sumbu X-nya ke bawah, dan yang dimasukkan adalah beban di
#: atas tiang, yaitu kebalikan reaksi.
GROUP = (("Fy", 0, -1), ("Fz", 1, -1), ("Fx", 2, 1), ("My", 3, -1), ("Mz", 4, -1), ("Mx", 5, -1))


class Base(NamedTuple):
    """Dasar satu pier."""
    pier: str
    node: int
    place: int                    # urutannya di hasil reaksi
    at: tuple[float, float, float]
    angle: float                  # sumbu memanjang pier dari sumbu X global, derajat


class Row(NamedTuple):
    """Gaya yang bekerja bersamaan di satu kombinasi, di sumbu pier."""
    base: Base
    case: str                     # ``Fx_min``; kosong bila pengecekannya hanya punya satu kombinasi
    name: str
    forces: np.ndarray            # [6]

    @property
    def group(self) -> list[float]:
        """Menurut urutan :data:`GROUP`."""
        return [float(sign * self.forces[k]) + 0.0 for _, k, sign in GROUP]


@dataclass(frozen=True)
class Check:
    title: str
    names: tuple[str, ...]
    values: np.ndarray            # [kombinasi, dasar pier, 6], sumbu global


@dataclass(frozen=True)
class FoundationLoads:
    bases: tuple[Base, ...]
    checks: tuple[Check, ...]
    stage: str                    # hasil construction stage diambil di akhir stage ini
    loose: tuple[str, ...]        # pier yang reaksi akibat tendonnya tidak diikutkan

    def rows(self, check: Check, pier: str = "") -> list[Row]:
        """Kombinasi yang memberi nilai terkecil dan terbesar di setiap arah, pier demi pier. ``pier``: hanya pier itu."""
        out = []
        for i, base in enumerate(self.bases):
            if pier not in ("", base.pier):
                continue
            turned = along_pier(check.values[:, i], base.angle)
            if len(check.names) == 1:
                out.append(Row(base, "", check.names[0], turned[0]))
                continue
            for k, direction in enumerate(_DIRECTIONS):
                for word, at in (("min", int(turned[:, k].argmin())), ("max", int(turned[:, k].argmax()))):
                    out.append(Row(base, f"{direction}_{word}", check.names[at], turned[at]))
        return out


def along_pier(values: np.ndarray, angle: float) -> np.ndarray:
    """Gaya dan momen ``[..., 6]`` dari sumbu global ke sumbu yang diputar ``angle`` derajat terhadap sumbu tegak."""
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    turn = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
    return np.concatenate([values[..., :3] @ turn, values[..., 3:] @ turn], axis=-1)


def foundation_loads(model: BridgeModel, loads: LoadShares, bases: Sequence[Base], groups: Mapping[str, Sequence[str]],
                     early: bool = False, loose: np.ndarray | None = None) -> FoundationLoads:
    """``groups``: kombinasi setiap pengecekan. Beban tetap ditambahkan di depannya. ``early`` dan ``loose`` seperti di
    :func:`~bcat.analysis.along.response_envelope`."""
    stage = opened_stage(model) if early else len(model.stages) - 1
    at = [b.place for b in bases]
    fixed = pick_permanent(model, loads, early).situation
    found = {PERMANENT: ((PERMANENT,), fixed.staged[None], fixed.static[None])}
    found |= {title: (tuple(names), *combination_factors(model, names, loads)) for title, names in groups.items() if names}
    checks = tuple(Check(title, names, loads.combined("reactions", stage, staged, static, loose)[:, at])
                   for title, (names, staged, static) in found.items())
    return FoundationLoads(tuple(bases), checks, model.stages[stage].name, tuple(b.pier for b in bases if loose is not None and loose[b.place]))
