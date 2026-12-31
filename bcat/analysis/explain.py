"""Hitungan satu temuan diuraikan lagi: gaya setiap beban, sumbangan setiap gaya, geser di web, dan batasnya."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

import numpy as np

from bcat.analysis.along import Picked
from bcat.analysis.check import Finding, Situation, duct_share, situations
from bcat.analysis.contour import Slab, bending, web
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
    staged: bool                  # dari construction stage, bukan load case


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
    values: np.ndarray            # tegangan jenis ini di setiap titik ceknya, MPa, tarik positif
    slabs: tuple[Slab, ...]       # tegangan itu di seluruh penampang, untuk konturnya

    @property
    def x(self) -> float:
        return float(self.found.cut.x[self.finding.point])

    @property
    def y(self) -> float:
        return float(self.found.cut.y[self.finding.point])

    @property
    def place(self) -> str:
        """``stress point 1 (tepi atas kiri)``."""
        return f"{self.finding.place} ({self.found.cut.place(self.finding.point)})"

    @property
    def normal(self) -> float:
        return sum(self.parts[k].stacked for k in ("N", "My", "Mz", "heat"))


def explain(model: BridgeModel, forces: ModelForces, combined: Combined | None, checks: StressChecks, finding: Finding,
            picked: Picked | None = None) -> Explained:
    """``model``, ``forces``, dan ``combined`` milik model ``finding.model``. ``picked``: keadaan yang dipilih pengguna; kosong
    berarti salah satu yang dicek, dikenali dari penyebabnya."""
    case = picked.situation if picked else next(s for s in situations(model, forces, combined)[finding.state] if s.cause == finding.cause)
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

    loads = [Share(name, factor, factor * force, factor * stress[NORMAL, point], factor * (stress[SHEAR, point] + stress[TORSION, point]), on)
             for on, names, factors, rows, stresses in ((True, forces.parts, case.staged, f.stage_forces[:, k], f.staged[:, k]),
                                                        (False, forces.cases, case.static, f.case_forces, f.static))
             for name, factor, force, stress in zip(names, factors, rows, stresses) if factor]
    whole = np.einsum("p,pxy->xy", case.staged, f.staged[:, k]) + np.tensordot(case.static, f.static, 1)
    share = picked.share(checks, finding.state) if picked else duct_share(checks, finding.state)
    shear = None
    if finding.kind == "principal":
        at = cut.webs[point - len(CORNERS)]
        net = net_thickness(at, share)
        shear = Shear(cut.first_moment(at.level), sum(w.width for w in cut.webs if w.level == at.level),
                      (*cut.sizes.size[:2], cut.sizes.web), at.thickness, at.ducts, share, net, at.width,
                      parts["V"].stacked * at.width / net + parts["T"].stacked * cut.sizes.web / net)
        values = cut.principal(whole, share)
        slabs = web(cut, values)
    else:
        values = whole[NORMAL, :len(CORNERS)]
        slabs = _bending(f, case, rise, until, still)
    slender = max((w.slenderness for w in walls(cut)), default=0.0)
    aged = finding.state in ("stressing", "construction", "erection")
    return Explained(finding, f, case, tuple(s for s in loads if np.abs(s.forces).max() > 1e-6 or abs(s.normal) > 1e-6), total, section,
                     parts, shear, float(f.ages[k]) if aged else None, slenderness_factor(slender), values, tuple(slabs))


def _bending(f: EndStress, case: Situation, rise: np.ndarray, until: Properties, still: np.ndarray) -> list[Slab]:
    """Tegangan lentur di seluruh penampang, ditumpuk seperti di titik ceknya. ``rise``: kenaikan gaya di setiap stage."""
    cut = f.cut
    plane = cut.plane(rise, until).sum(axis=0) + cut.plane(still, f.final)
    warm = {c: case.static[c] for c in f.gradients if case.static[c]}
    if not warm:
        return bending(cut, plane)
    top = float(cut.outline.bounds[3])
    breaks = [top - depth for c in warm for s in f.gradients[c] for depth in (s.top, s.bottom)]
    return bending(cut, plane, lambda y: sum(factor * f.heated(c, y) for c, factor in warm.items()), breaks)
