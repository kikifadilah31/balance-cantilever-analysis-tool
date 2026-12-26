"""Batas tegangan beton box yang dicor per segmen, AASHTO LRFD 2020 Ps. 5.9.2.3 dan 5.12.5.3.3. Koefisiennya dari proyek."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal, NamedTuple

import numpy as np

from bcat.analysis.stress import SectionCut
from bcat.project.model import StressChecks

State = Literal["stressing", "construction", "erection", "permanent", "service1", "service3_open", "service3"]
#: Keadaan yang dicek, nama untuk pengguna, dan pasalnya di AASHTO LRFD 2020.
STATES: dict[State, tuple[str, str]] = {
    "stressing": ("Tendon baru ditarik", "5.9.2.3.1"),
    "construction": ("Stage lain selama konstruksi", "5.12.5.3.3"),
    "erection": ("Kombinasi a–f, kantilever terpanjang", "5.12.5.3.3"),
    "permanent": ("Layan, beban tetap", "5.9.2.3.2a"),
    "service1": ("Layan I", "5.9.2.3.2a"),
    "service3_open": ("Layan III, sebelum rangkak jangka panjang", "5.9.2.3.2b, 5.9.2.3.3"),
    "service3": ("Layan III, sesudah rangkak jangka panjang", "5.9.2.3.2b, 5.9.2.3.3")}
#: Keadaan sesudah semua ducting digrouting.
GROUTED: tuple[State, ...] = ("permanent", "service1", "service3_open", "service3")
SLENDEREST = 35.0                 # kelangsingan dinding terbesar yang diatur Ps. 5.6.4.7.2c


class Limits(NamedTuple):
    """MPa, semuanya positif. Kosong = tidak dibatasi di keadaan itu."""
    compression: float | None = None
    tension: float | None = None
    principal: float | None = None                # tarik, di web


def strength(checks: StressChecks, fc: float, age: float) -> float:
    """f'c pada satu umur, MPa."""
    return fc if age >= checks.mature_age else checks.early_strength * fc


def limits(checks: StressChecks, state: State, fc: float, slenderness: float = 1.0) -> Limits:
    """``fc``: kuat tekan saat itu; ``slenderness``: :func:`slenderness_factor`."""
    root = math.sqrt(fc)
    match state:
        case "stressing":
            return Limits(checks.stressing_compression * fc, checks.stressing_tension * root, checks.stressing_principal * root)
        case "construction" | "erection":
            return Limits(checks.construction_compression * fc, checks.construction_tension * root, checks.construction_principal * root)
        case "permanent":
            return Limits(compression=checks.permanent_compression * fc)
        case "service1":
            return Limits(compression=checks.service_compression * slenderness * fc)
        case _:
            return Limits(tension=min(checks.service_tension * root, checks.service_tension_max), principal=checks.service_principal * root)


# --- kelangsingan dinding box ------------------------------------------------------------------

@dataclass(frozen=True)
class Wall:
    """Bagian dinding di antara dua sudut: panjang bersih dan tebal di tengahnya, m."""
    length: float
    thickness: float

    @property
    def slenderness(self) -> float:
        return self.length / self.thickness


def _edges(ring: np.ndarray, straight: float = 0.05) -> list[tuple[np.ndarray, np.ndarray]]:
    """Sisi satu garis tertutup. Sisi yang hampir segaris digabung, supaya puncak dek tidak memotong pelat atas.

    ``straight``: sudut belok terbesar yang masih dianggap lurus, rad."""
    points = [p for k, p in enumerate(ring[:-1]) if math.dist(p, ring[k - 1 if k else -2]) > 1e-6]

    def turn(k: int) -> float:
        a, b = points[k] - points[k - 1], points[(k + 1) % len(points)] - points[k]
        return abs(math.atan2(a[0] * b[1] - a[1] * b[0], a @ b))

    corners = [p for k, p in enumerate(points) if turn(k) > straight]
    return list(zip(corners, [*corners[1:], corners[0]]))


def walls(cut: SectionCut) -> list[Wall]:
    """Pelat atas, web, dan pelat bawah di antara haunch, dibaca dari sisi rongganya (AASHTO Ps. 5.6.4.7.1), lalu kedua
    sayap dengan tebal rata-ratanya. Ujung sayap dianggap tertahan parapet (C5.9.2.3.2a)."""
    if cut.shape.solid:
        return []
    out = [Wall(*size) for size in cut.overhangs]
    outer = cut.shape.outer
    for a, b in _edges(cut.shape.inner):
        length = math.dist(a, b)
        ray = np.array([-(b - a)[1], (b - a)[0]]) / length
        middle, best = (a + b) / 2, math.inf
        for p, q in zip(outer[:-1], outer[1:]):   # jarak tegak lurus ke sisi luar, ke arah mana pun yang lebih dekat
            side = q - p
            cross = ray[0] * side[1] - ray[1] * side[0]
            if abs(cross) > 1e-12:
                along = ((p - middle)[0] * side[1] - (p - middle)[1] * side[0]) / cross
                part = ((p - middle)[0] * ray[1] - (p - middle)[1] * ray[0]) / cross
                if -1e-9 <= part <= 1 + 1e-9:
                    best = min(best, abs(along))
        out.append(Wall(length, best))
    return out


def slenderness_factor(slenderness: float) -> float:
    """phi_w, AASHTO Ps. 5.6.4.7.2c."""
    return min(1.0, max(0.75, 1 - 0.025 * (slenderness - 15)))
