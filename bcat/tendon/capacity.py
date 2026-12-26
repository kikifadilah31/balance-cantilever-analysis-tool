"""Momen kapasitas kantilever dari tendonnya, dibandingkan dengan momen di setiap tahap.

Di setiap potongan dan setiap tahap: ``M_kap = P (e + I / (A c_t)) + f_t I / c_t``, yaitu momen
yang membuat serat atas tepat di batas tarik (Bab 11 buku). Tendon yang bekerja hanya yang
melewati potongan itu dan sudah ditarik, dan ``e`` dihitung dari letak ducting setiap tendon.
Momennya dari :mod:`bcat.segmentation.check`. Satuan kN dan m; tegangan MPa, tarik positif.

Selama siklus segmen, momen di potongan yang tendonnya baru ditarik masih kecil sehingga serat
bawahnya bisa tertarik. Batasnya selama siklus itu batas transfer di sambungan, 0,25 √f'ci
(AASHTO 5.9.2.3.1b), dan sesudah kantilever selesai batas tarik yang diisi.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from bcat.project.model import CantileverPrestress, CantileverTendon, MainPier, Project, segment_index
from bcat.segmentation.check import ArmCheck, SegmentRow, Stage
from bcat.segmentation.issues import Issue, error, num, warning
from bcat.segmentation.profile import crossfall

#: Kekuatan beton saat tendon ditarik terhadap f'c.
EARLY = 0.7


@dataclass(frozen=True)
class Peak:
    value: float                  # MPa
    stage: str
    limit: float | None = None    # batas tarik di tahap itu


@dataclass(frozen=True)
class Joint:
    """Potongan di awal satu ruas."""
    name: str
    index: int
    anchored: int                 # tendon yang diangkur di ujung ruas ini
    passing: int                  # tendon yang melewati potongan ini setelah kantilever selesai
    depth: float | None           # d_p rata-rata tendon itu, dari muka atas dek di as box
    stage: str                    # tahap dengan M_kap / M terkecil
    moment: float                 # di tahap itu
    capacity: float
    top_tension: Peak             # tegangan paling tarik dan paling tekan di semua tahap
    top_compression: Peak
    bottom_tension: Peak          # yang paling dekat ke batas tahapnya
    bottom_compression: Peak

    @property
    def reserve(self) -> float:
        """M_kap / M."""
        return self.capacity / self.moment


@dataclass
class ArmCapacity:
    joints: list[Joint] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)

    @property
    def weakest(self) -> Joint | None:
        return min(self.joints, key=lambda j: j.reserve, default=None)


def duct_depths(project: Project, pier: MainPier, tendons: Sequence[CantileverTendon],
                starts: Sequence[float]) -> np.ndarray:
    """Kedalaman as ducting setiap tendon ``[potongan, tendon]`` dari muka dek di as box.

    Rata-rata kiri dan kanan, karena muka dek di atas ducting mengikuti kemiringan melintang.
    ``starts`` = jarak potongan dari muka inti pier table."""
    falls = np.array([sum(crossfall(project, pier.station + pier.core_length / 2 + s)) / 200 for s in starts])
    y, z = np.array([t.y for t in tendons]), np.array([t.z for t in tendons])
    return z - np.outer(falls, y)


def cycle_limit(project: Project) -> float:
    """Batas tarik serat bawah selama siklus segmen, MPa."""
    return max(project.prestress.tension_limit, 0.25 * math.sqrt(EARLY * project.materials.box.fc))


def evaluate(rows: Sequence[SegmentRow], stages: Sequence[Stage], anchors: Sequence[int], depths: np.ndarray,
             prestress: CantileverPrestress, force: float | np.ndarray, cycle: float | None = None) -> list[Joint]:
    """Hitungan murni. ``anchors`` = nomor urut ruas angkur setiap tendon, ``depths`` seperti
    :func:`duct_depths`, ``force`` = gaya efektif satu tendon, sama di semua tempat atau ``[tahap, potongan]``,
    ``cycle`` = :func:`cycle_limit`."""
    count = len(rows)
    a, inertia, ct, cb = (np.array([getattr(r.props, k) for r in rows]) for k in ("area", "inertia", "ct", "cb"))
    limit = prestress.tension_limit * 1000
    # [potongan, ruas terakhir yang tendonnya sudah ditarik]
    last, anchors = np.arange(count), np.asarray(anchors, dtype=int)
    active = (anchors[None, None, :] >= last[:, None, None]) & (anchors[None, None, :] <= last[None, :, None])
    number, level = active.sum(axis=2), (active * depths[:, None, :]).sum(axis=2)

    at = np.array([s.last for s in stages])
    moment = np.full((len(stages), count), np.nan)
    for k, s in enumerate(stages):
        moment[k, :s.last + 1] = s.moments
    p = force * number[:, at].T
    pe = force * (number[:, at] * ct[:, None] - level[:, at]).T
    capacity = pe + p * inertia / (a * ct) + limit * inertia / ct
    top = ((moment - pe) * ct / inertia - p / a) / 1000
    bottom = (-(moment - pe) * cb / inertia - p / a) / 1000

    def peak(stress: np.ndarray, i: int, pick) -> Peak:
        k = int(pick(stress[:, i]))
        return Peak(float(stress[k, i]), stages[k].name)

    ft = prestress.tension_limit
    limits = np.array([cycle if s.cycle and cycle is not None else ft for s in stages])

    def lifted(i: int) -> Peak:
        k = int(np.nanargmax(bottom[:, i] - limits))
        return Peak(float(bottom[k, i]), stages[k].name, float(limits[k]))

    out = []
    for i, row in enumerate(rows):
        k = int(np.nanargmin(capacity[:, i] / moment[:, i]))
        through = int(number[i, -1])
        out.append(Joint(
            row.name, row.index, int((anchors == i).sum()), through, float(level[i, -1] / through) if through else None,
            stages[k].name, float(moment[k, i]), float(capacity[k, i]),
            peak(top, i, np.nanargmax), peak(top, i, np.nanargmin),
            lifted(i), peak(bottom, i, np.nanargmin)))
    return out


def stress_issues(pier_id: str, joints: Sequence[Joint], prestress: CantileverPrestress) -> list[Issue]:
    out, ft, fc = [], prestress.tension_limit, prestress.compression_limit
    for j in joints:
        name = f"{pier_id} {j.name}"
        if j.moment > j.capacity * (1 + 1e-9):
            out.append(error(name, f"Momen {num(j.moment, 0)} kNm saat {j.stage} melebihi M_kap {num(j.capacity, 0)} "
                                   f"kNm; tarik serat atas {num(j.top_tension.value, 2)} MPa (batas {num(ft, 2)})."))
        low = j.bottom_tension
        if low.value > low.limit + 1e-6:          # prategang berlebih menarik serat bawah
            out.append(error(name, f"Tarik serat bawah {num(low.value, 2)} MPa saat {low.stage}, "
                                   f"melebihi {num(low.limit, 2)} MPa."))
        if fc is not None:
            worst, place = min(((j.top_compression, "atas"), (j.bottom_compression, "bawah")),
                               key=lambda x: x[0].value)
            if -worst.value > fc + 1e-6:
                out.append(error(name, f"Tekan serat {place} {num(-worst.value, 2)} MPa saat {worst.stage}, "
                                       f"melebihi {num(fc, 2)} MPa."))
    return out


def tendon_joints(project: Project, pier: MainPier, arm: ArmCheck,
                  tendons: Sequence[CantileverTendon], force: np.ndarray | None = None) -> list[Joint]:
    """Seperti :func:`evaluate`, untuk pasangan tendon ``tendons`` di pier ini. ``force`` kosong = taksiran f_pe."""
    pairs = [t for t in tendons if segment_index(t.segment) < len(arm.rows)]
    depths = duct_depths(project, pier, pairs, [r.s0 for r in arm.rows])
    return evaluate(arm.rows, arm.stages, np.repeat([segment_index(t.segment) for t in pairs], 2),
                    np.repeat(depths, 2, axis=1), project.prestress, project.tendon_force if force is None else force,
                    cycle_limit(project))


def check_capacity(project: Project, pier_id: str, arm: ArmCheck) -> ArmCapacity:
    """M_kap satu pier dengan tendon yang tersimpan."""
    pier = project.main_pier(pier_id)
    if not arm.rows:
        return ArmCapacity()                      # sebabnya sudah dilaporkan di Segmentasi
    if not pier.cantilever:
        return ArmCapacity(issues=[warning(pier.id, "Belum ada tendon kantilever; M_kap tidak dihitung.")])
    joints = tendon_joints(project, pier, arm, pier.cantilever)
    return ArmCapacity(joints, stress_issues(pier.id, joints, project.prestress))
