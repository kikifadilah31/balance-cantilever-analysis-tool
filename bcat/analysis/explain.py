"""Hitungan satu temuan diuraikan lagi: gaya setiap beban, sumbangan setiap gaya, geser di web, dan batasnya."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

import numpy as np

from bcat.analysis.check import Finding, Situation, duct_share, situations
from bcat.analysis.deck import EndStress, deck_stress
from bcat.analysis.forces import COMPONENTS, ModelForces
from bcat.analysis.limits import slenderness_factor, walls
from bcat.analysis.stress import CORNERS, NORMAL, SHEAR, TORSION, Properties, net_thickness
from bcat.fem.model import BridgeModel
from bcat.loads.combine import Combined
from bcat.project.model import StressChecks

N, _, V, T, MY, MZ = range(len(COMPONENTS))


class Share(NamedTuple):
    """Satu beban di keadaan ini, sudah dikali faktornya."""
    name: str
    factor: float
    forces: np.ndarray            # [gaya], kN dan kNm
    normal: float                 # MPa di titik yang ditinjau
    shear: float                  # geser akibat V dan torsi sebelum tebal web dikurangi, MPa


class Part(NamedTuple):
    """Tegangan akibat satu gaya dalam. ``at_once``: gaya total di penampang keadaan ini, bisa dicek dengan tangan.
    ``stacked``: setiap kenaikan gaya di penampang saat itu; ini yang dipakai."""
    at_once: float
    stacked: float


class Shear(NamedTuple):
    """Geser di web pada titik yang ditinjau."""
    first_moment: float           # Q, m3
    width: float                  # lebar mendatar kedua web, m
    cell: tuple[float, float, float]              # tinggi dan lebar sel tertutup, dan tebal web terkecilnya, m
    thickness: float              # tegak lurus as web, m
    ducts: float                  # jumlah diameter ducting yang lewat, m
    share: float                  # bagiannya yang mengurangi tebal
    net: float                    # tebal yang tersisa, m
    web_width: float              # lebar mendatar web ini, m
    after_ducts: float            # geser akibat V dan torsi sesudah tebal web dikurangi, MPa


@dataclass(frozen=True, eq=False)
class Explained:
    finding: Finding
    found: EndStress
    situation: Situation
    loads: tuple[Share, ...]
    total: np.ndarray             # [gaya]
    section: Properties           # di keadaan ini, dengan tendon
    parts: dict[str, Part]        # "N", "My", "Mz", "heat", "V", "T"
    shear: Shear | None           # hanya principal
    age: float | None             # umur beton yang menentukan f'c; kosong = f'c 28 hari
    slenderness: float            # phi_w
    demand: np.ndarray            # tegangan yang dibatasi di setiap titik cek jenis ini, MPa

    @property
    def x(self) -> float:
        return float(self.found.cut.x[self.finding.point])

    @property
    def y(self) -> float:
        return float(self.found.cut.y[self.finding.point])

    @property
    def normal(self) -> float:
        return sum(self.parts[k].stacked for k in ("N", "My", "Mz", "heat"))


def explain(model: BridgeModel, forces: ModelForces, combined: Combined | None, checks: StressChecks, finding: Finding) -> Explained:
    """``model``, ``forces``, dan ``combined`` milik model ``finding.model``."""
    case = next(s for s in situations(model, forces, combined)[finding.state] if s.cause == finding.cause)
    f = next(deck_stress(model, forces, {(finding.element, finding.end)}))
    cut, point, k = f.cut, finding.point, case.stage
    until = Properties(*(v[:k + 1] for v in f.section))
    section = Properties(*(float(v) for v in (f.final if case.static.any() else (v[k] for v in f.section))))
    staged = np.einsum("p,psf->sf", case.staged, f.stage_forces[:, :k + 1])
    rise, still = np.diff(staged, axis=0, prepend=0.0), case.static @ f.case_forces
    total = staged[-1] + still

    def part(component: int, kind: int) -> Part:
        only = np.eye(len(COMPONENTS))[component]
        return Part(float(cut.stress(total * only, section)[kind, point]),
                    float(cut.stress(rise * only, until)[:, kind, point].sum() + cut.stress(still * only, f.final)[kind, point]))

    parts = {"N": part(N, NORMAL), "My": part(MY, NORMAL), "Mz": part(MZ, NORMAL), "V": part(V, SHEAR), "T": part(T, TORSION)}
    heat = float(case.static @ (f.static[:, NORMAL, point] - cut.stress(f.case_forces, f.final)[:, NORMAL, point]))
    parts["heat"] = Part(heat, heat)

    loads = [Share(name, factor, factor * force, factor * stress[NORMAL, point], factor * (stress[SHEAR, point] + stress[TORSION, point]))
             for names, factors, rows, stresses in ((forces.parts, case.staged, f.stage_forces[:, k], f.staged[:, k]),
                                                    (forces.cases, case.static, f.case_forces, f.static))
             for name, factor, force, stress in zip(names, factors, rows, stresses) if factor]
    whole = np.einsum("p,pxy->xy", case.staged, f.staged[:, k]) + np.tensordot(case.static, f.static, 1)
    share = duct_share(checks, finding.state)
    shear = None
    if finding.kind == "principal":
        web = cut.webs[point - len(CORNERS)]
        net = net_thickness(web, share)
        shear = Shear(cut.first_moment(web.level), sum(w.width for w in cut.webs if w.level == web.level),
                      (*cut.sizes.size[:2], cut.sizes.web), web.thickness, web.ducts, share, net, web.width,
                      parts["V"].stacked * web.width / net + parts["T"].stacked * cut.sizes.web / net)
        demand = cut.principal(whole, share)
    else:
        demand = whole[NORMAL, :len(CORNERS)] * (-1 if finding.kind == "compression" else 1)
    slender = max((w.slenderness for w in walls(cut)), default=0.0)
    aged = finding.state in ("stressing", "construction", "erection")
    return Explained(finding, f, case, tuple(s for s in loads if np.abs(s.forces).max() > 1e-6 or abs(s.normal) > 1e-6), total, section,
                     parts, shear, float(f.ages[k]) if aged else None, slenderness_factor(slender), demand)
