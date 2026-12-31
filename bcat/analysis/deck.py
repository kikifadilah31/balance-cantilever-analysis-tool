"""Tegangan di setiap ujung elemen dek dari gaya satu model: per beban statik, dan ditumpuk di sepanjang construction stage."""

from __future__ import annotations

import math
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass

import numpy as np

from bcat.analysis.forces import ENDS, Loads, ModelForces, deck_elements
from bcat.analysis.stress import Duct, Properties, SectionCut
from bcat.box.section_model import roles_of
from bcat.fem.model import BridgeModel, HeatStrip, Material, Tendon, TimeDependent

#: Koefisien s menurut kelas semen, CEB-FIP 2010 Tabel 5.1-9.
_CEMENT = {"32.5N": 0.38, "32.5R/42.5N": 0.25, "42.5R/52.5N/52.5R": 0.20}
#: Umur sesudah modulus beton tidak bertambah lagi di hitungan penampang Civil NX, hari (PRD, H1).
STEADY = 800.0
_TOL = 1e-6


def stiffness_growth(time: TimeDependent, age: np.ndarray) -> np.ndarray:
    """Modulus beton pada satu umur dibagi modulus 28 hari (CEB-FIP 2010 Pers. 5.1-51 dan 5.1-57)."""
    days = np.clip(age, 0.5, STEADY)
    return np.exp(_CEMENT[time.cement] / 2 * (1 - np.sqrt(28 / days)))


@dataclass(frozen=True, eq=False)
class EndStress:
    """Satu ujung elemen dek. Tegangan ``[..., 3, titik]`` seperti di :meth:`SectionCut.stress`."""
    element: int
    end: str                      # "I" atau "J"
    station: float
    cut: SectionCut
    fc: float                     # f'c 28 hari, MPa
    born: int                     # stage pertama elemennya aktif
    ages: np.ndarray              # [stage] umur beton di awal stage, hari
    pulled: np.ndarray            # [stage] ada tendon di potongan ini yang ditarik di awal stage itu
    staged: np.ndarray            # [bagian, stage, 3, titik], keadaan di akhir stage
    static: np.ndarray            # [load case, 3, titik]
    stage_forces: np.ndarray      # [bagian, stage, gaya], keadaan di akhir stage
    case_forces: np.ndarray       # [load case, gaya]
    section: Properties           # [stage] penampang yang menahan kenaikan gaya di setiap stage
    final: Properties             # penampang yang menahan beban statik
    concrete: Material
    gradients: dict[int, tuple[HeatStrip, ...]]           # gradien suhu di elemen ini, menurut urutan load case-nya

    def heated(self, case: int, y: np.ndarray) -> np.ndarray:
        """Tegangan swaimbang akibat gradien suhu satu load case di ketinggian ``y``, MPa."""
        return self.cut.heated(self.gradients[case], self.concrete.modulus, self.concrete.alpha, self.final, y)


def pulled_at(model: BridgeModel) -> dict[str, int]:
    """Stage saat setiap tendon ditarik."""
    first = {g: k for k, s in enumerate(model.stages) for g in s.loads_on}
    return {j.tendon: first[j.group] for j in model.jacking if j.group in first}


def tendon_ends(model: BridgeModel) -> Iterator[tuple[Tendon, int, int, float]]:
    """Setiap ujung elemen yang dilewati satu tendon: tendonnya, nomor elemen, ujungnya (0 atau 1), dan letaknya di tendon."""
    elements = {e.id: e for e in model.elements}
    for t in model.tendons:
        at, first, last = 0.0, t.points[0, 0] - _TOL, t.points[-1, 0] + _TOL
        for number in t.elements:
            after = at + model.length(elements[number])
            yield from ((t, number, k, s) for k, s in enumerate((at, after)) if first <= s <= last)
            at = after


def _ducts(model: BridgeModel) -> dict[tuple[int, str], list[tuple[Duct, int | None]]]:
    """Ducting yang lewat di setiap ujung elemen, dan stage saat tendonnya ditarik."""
    kinds, when = {p.name: p for p in model.tendon_properties}, pulled_at(model)
    out: dict[tuple[int, str], list[tuple[Duct, int | None]]] = {}
    for t, number, k, s in tendon_ends(model):
        kind, x, y, z = kinds[t.property], *t.points.T
        duct = Duct(float(np.interp(s, x, y)), float(np.interp(s, x, z)), kind.duct, kind.area)
        out.setdefault((number, ENDS[k]), []).append((duct, when.get(t.name)))
    return out


def deck_stress(model: BridgeModel, forces: ModelForces, only: Collection[tuple[int, str]] | None = None,
                coarse: bool = False) -> Iterator[EndStress]:
    """Satu ujung elemen demi satu, supaya tegangan seluruh stage tidak perlu disimpan sekaligus.

    ``only``: hanya ujung-ujung elemen ini. ``coarse``: titik webnya seperti tabel program analisis, lihat :class:`SectionCut`.

    Setiap perubahan gaya bekerja di penampang saat itu: tendon yang sudah ditarik, dan modulus beton di akhir stage.
    Beban statik memakai penampang di akhir stage terakhir."""
    deck = deck_elements(model)
    if not model.stages:
        raise ValueError("model tanpa construction stage tidak bisa dicek")
    if forces.elements != tuple(e.id for e in deck) or forces.stages != tuple(s.name for s in model.stages):
        raise ValueError("gaya ini bukan dari model yang sama")
    roles, passing = roles_of(model.base), _ducts(model)
    material, aging = {m.id: m for m in model.materials}, {t.material: t for t in model.time_dependent}
    strand = {material[p.material].modulus for p in model.tendon_properties}
    if len(strand) > 1:
        raise ValueError("semua tendon harus memakai modulus strand yang sama")
    steel = max(strand, default=0.0)
    days = np.cumsum([0.0, *(s.duration for s in model.stages)])
    members = {g.name: g.elements for g in model.groups}
    born = {e: (k, s.age) for k, s in enumerate(model.stages) for g in s.elements for e in members[g]}
    heated = {(g.case, g.element): g.strips for g in model.gradients}
    stages = np.arange(len(model.stages))

    for i, e in enumerate(deck):
        if only is not None and not any((e.id, end) in only for end in ENDS):
            continue
        first, age = born[e.id]
        concrete, shape = material[e.material], model.section(e)
        ages = age + days[:-1] - days[first]
        ratio = steel / (concrete.modulus * stiffness_growth(aging[e.material], ages + np.diff(days)))
        for k, end in enumerate(ENDS):
            if only is not None and (e.id, end) not in only:
                continue
            ducts = passing.get((e.id, end), [])
            when = np.array([math.inf if w is None else w for _, w in ducts])
            cut = SectionCut(shape.start if k == 0 else shape.end, roles, [d for d, _ in ducts], coarse=coarse)
            section = cut.transformed(ratio, when <= stages[:, None])
            change = np.diff(forces.staged[:, :, i, k], axis=1, prepend=0.0)
            staged = np.cumsum(cut.stress(change, section), axis=1)
            final = cut.transformed(ratio[-1])
            static = cut.stress(forces.static[:, i, k], final)
            gradients = {c: strips for c, name in enumerate(forces.cases) if (strips := heated.get((name, e.id)))}
            for c, strips in gradients.items():
                static[c] += cut.self_equilibrating(strips, concrete.modulus, concrete.alpha, final)
            yield EndStress(e.id, end, float(forces.stations[i, k]), cut, aging[e.material].fc, first, ages,
                            (when == stages[:, None]).any(axis=1), staged, static,
                            forces.staged[:, :, i, k], forces.static[:, i, k], section, final, concrete, gradients)


def combination_factors(model: BridgeModel, names: Sequence[str], forces: Loads) -> tuple[np.ndarray, np.ndarray]:
    """Faktor setiap kombinasi, sampai ke bebannya: ``[kombinasi, bagian stage]`` dan ``[kombinasi, load case]``."""
    known = {c.name: c for c in model.combinations}
    column = {("stage", p): k for k, p in enumerate(forces.parts)} | {(kind, c): k for kind in ("static", "spectrum")
                                                                      for k, c in enumerate(forces.cases)}
    staged, static = np.zeros((len(names), len(forces.parts))), np.zeros((len(names), len(forces.cases)))

    def add(row: int, name: str, factor: float) -> None:
        for t in known[name].terms:
            if t.source == "combination":
                add(row, t.name, factor * t.factor)
            elif (t.source, t.name) in column:
                (staged if t.source == "stage" else static)[row, column[t.source, t.name]] += factor * t.factor
            else:
                raise ValueError(f"beban {t.name} di kombinasi {names[row]} tidak punya gaya elemen")

    for row, name in enumerate(names):
        add(row, name, 1.0)
    return staged, static
