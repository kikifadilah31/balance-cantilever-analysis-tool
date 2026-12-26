"""Tegangan tendon terhadap batasnya (AASHTO LRFD 2020 Ps. 5.9.2.2), dan f_pe hasil analisis di setiap potongan dek.

f_pe hasil analisis lalu dipakai untuk menghitung ulang M_kap, supaya taksirannya di halaman Tendon bisa dinilai.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np

from bcat.analysis.deck import pulled_at, tendon_ends
from bcat.analysis.forces import COMPONENTS, PRESTRESS, ModelForces
from bcat.analysis.response import TendonStress
from bcat.fem.model import BridgeModel
from bcat.project.model import MainPier, Project, StressChecks, segment_index
from bcat.segmentation.check import ArmCheck, Stage
from bcat.tendon.capacity import tendon_joints

When = Literal["jacking", "anchor", "along", "effective"]
#: Keadaan yang dibatasi di Tabel 5.9.2.2-1, untuk strand relaksasi rendah pascatarik.
WHEN: dict[When, str] = {"jacking": "Saat ditarik", "anchor": "Di angkur, sesudah dikunci",
                         "along": "Di tempat lain, sesudah dikunci", "effective": "Layan, sesudah semua kehilangan"}
CLAUSE = "5.9.2.2"
_TOL = 1e-3                       # m; ujung elemen di sambungan yang sama
_STEP = 1e-4                      # m; jarak ke dalam elemen untuk membaca kemiringan tendon


@dataclass(frozen=True)
class TendonFinding:
    when: When
    tendon: str
    value: float                  # MPa
    limit: float

    @property
    def reserve(self) -> float:
        return self.limit - self.value

    @property
    def ok(self) -> bool:
        return self.reserve >= -1e-9


def strand_limits(checks: StressChecks, fpu: float, fpy: float) -> dict[When, float]:
    """MPa."""
    return {"jacking": checks.strand_jacking * fpy, "anchor": checks.strand_anchor * fpu, "along": checks.strand_along * fpu,
            "effective": checks.strand_service * fpy}


def check_tendons(model: BridgeModel, tendons: Iterable[TendonStress], checks: StressChecks) -> list[TendonFinding]:
    """Setiap tendon di setiap keadaan, menurut urutan tendonnya."""
    kind = {p.name: p for p in model.tendon_properties}
    limits = {t.name: strand_limits(checks, kind[t.property].fpu, kind[t.property].fpy) for t in model.tendons}
    jacking = {j.tendon: j.stress for j in model.jacking}
    out = []
    for t in tendons:
        values: dict[When, float] = {"jacking": jacking[t.name], "anchor": t.anchor, "along": t.along, "effective": t.effective}
        out += [TendonFinding(when, t.name, value, limits[t.name][when]) for when, value in values.items()]
    return out


# --- f_pe di setiap potongan -------------------------------------------------------------------------

@dataclass(frozen=True, eq=False)
class DeckPrestress:
    """``[stage, elemen, ujung]`` di akhir setiap stage, elemen menurut urutan di :class:`ModelForces`."""
    stress: np.ndarray            # rata-rata tendon yang lewat, MPa; NaN bila tidak ada
    count: np.ndarray             # jumlah tendonnya yang sudah ditarik
    others: np.ndarray            # di antaranya, yang bukan tendon kantilever


def deck_prestress(model: BridgeModel, forces: ModelForces, cantilever: Collection[str] = ()) -> DeckPrestress:
    """Gaya prategang di potongan dibagi luas strand yang melewatinya. ``cantilever``: nama tendon kantilever."""
    place = {e: i for i, e in enumerate(forces.elements)}
    area, when = {p.name: p.area for p in model.tendon_properties}, pulled_at(model)
    shape = (len(forces.stages), *forces.stations.shape)
    steel, count, others = np.zeros(shape), np.zeros(shape, dtype=int), np.zeros(shape, dtype=int)
    for t, element, k, s in tendon_ends(model):
        if (first := when.get(t.name)) is None:
            continue
        x, y, z = t.points.T
        inside = min(max(s + (_STEP if k == 0 else -_STEP), x[0]), x[-1])
        piece = min(max(int(np.searchsorted(x, inside)) - 1, 0), len(x) - 2)
        run = x[piece + 1] - x[piece]
        slope = ((y[piece + 1] - y[piece]) / run, (z[piece + 1] - z[piece]) / run)
        at = np.s_[first:, place[element], k]
        steel[at] += area[t.property] / np.sqrt(1 + slope[0] ** 2 + slope[1] ** 2)
        count[at] += 1
        others[at] += t.name not in cantilever
    force = -forces.staged[forces.parts.index(PRESTRESS), ..., COMPONENTS.index("N")]
    stress = np.full(shape, np.nan)
    np.divide(force, steel * 1000, out=stress, where=count > 0)
    return DeckPrestress(stress, count, others)


# --- M_kap dengan f_pe hasil analisis ------------------------------------------------------------------

@dataclass(frozen=True)
class JointCapacity:
    """M_kap di satu sambungan, pada tahap yang M_kap / M-nya paling kecil bila f_pe-nya dari analisis."""
    name: str
    stage: str
    side: str                     # "DS" atau "US"
    stress: float                 # f_pe rata-rata di sana, MPa
    assumed: float                # M_kap / M terkecil dengan f_pe taksiran
    found: float                  # M_kap / M terkecil dengan f_pe hasil analisis


def _model_stage(model: BridgeModel, pier: int, stage: Stage) -> int | None:
    """Stage model tempat tahap itu bekerja; kosong bila pekerjaannya tidak ada, misalnya segmen tanpa angkur."""
    def same(e) -> bool:
        if e.kind != stage.work:
            return False
        if stage.work == "closure_wet":
            return e.span == int(stage.part[1:]) - 1
        return e.pier == pier and (stage.work == "traveller_closure" or e.segment == segment_index(stage.part))
    return next((k for k, s in enumerate(model.stages) if any(map(same, s.events))), None)


def joint_capacity(project: Project, model: BridgeModel, forces: ModelForces, deck: DeckPrestress, number: int,
                   arm: ArmCheck) -> list[JointCapacity]:
    """Sambungan satu pier, ``number`` = urutannya di proyek. Kedua lengannya dicek, dan yang terlemah diambil.

    Sesudah tendon lain ikut lewat di satu sambungan, f_pe tendon kantilevernya diambil dari stage terakhir sebelum itu."""
    pier = project.piers[number]
    if not isinstance(pier, MainPier) or not pier.cantilever or not arm.rows:
        return []
    assumed = tendon_joints(project, pier, arm, pier.cantilever)
    at: list[int | None] = []
    for s in arm.stages:                      # segmen tanpa angkur tidak punya stage penarikan; keadaannya masih yang sebelumnya
        stage = _model_stage(model, number, s)
        at.append(stage if stage is not None or not at else at[-1])
    out: dict[int, JointCapacity] = {}
    for side, sign in (("DS", -1), ("US", 1)):
        end = 0 if sign > 0 else 1                # ujung elemen yang menghadap pier
        stress = np.full((len(arm.stages), len(arm.rows)), project.prestress.fpe_ratio * project.materials.strand.fpu)
        for i, row in enumerate(arm.rows):
            station = pier.station + sign * (pier.core_length / 2 + row.s0)
            here = np.flatnonzero(np.abs(forces.stations[:, end] - station) < _TOL)
            if not len(here):
                continue
            own = np.where(deck.others[:, here[0], end] == 0, deck.stress[:, here[0], end], np.nan)
            known = np.flatnonzero(np.isfinite(own))
            for k, stage in enumerate(at):
                if stage is not None and len(known) and known[0] <= stage:
                    stress[k, i] = own[known[known <= stage][-1]]
        area = project.materials.strand.area * project.materials.tendon.strands / 1000        # kN per MPa
        for i, (joint, before) in enumerate(zip(tendon_joints(project, pier, arm, pier.cantilever, stress * area), assumed)):
            if i not in out or joint.reserve < out[i].found:
                k = next(k for k, s in enumerate(arm.stages) if s.name == joint.stage)
                out[i] = JointCapacity(joint.name, joint.stage, side, float(stress[k, i]), before.reserve, joint.reserve)
    return [out[i] for i in sorted(out)]


def weakest(joints: Sequence[JointCapacity]) -> JointCapacity | None:
    return min(joints, key=lambda j: j.found, default=None)
