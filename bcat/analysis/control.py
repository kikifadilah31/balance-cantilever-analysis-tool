"""Pemeriksaan hitungan aplikasi terhadap tabel tegangan program analisis, di potongan yang menentukan."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import numpy as np

from bcat.analysis.check import KINDS, Checked, Situation, situations
from bcat.analysis.deck import deck_stress
from bcat.analysis.forces import Control, ModelForces
from bcat.analysis.limits import STATES, State
from bcat.analysis.stress import CORNERS, NORMAL
from bcat.fem.model import BridgeModel
from bcat.loads.combine import Combined

#: Selisih yang masih wajar: MPa, dan bagian dari tegangannya. Beda cara hitung yang sudah diketahui sampai 0,09 MPa (PRD, H1).
CLOSE, SHARE = 0.15, 0.02
#: Keadaan yang tabelnya tidak ada di program analisis: gabungan stage tengah dan beban statik, dan beban tetap.
_WITHOUT_TABLE: tuple[State, ...] = ("permanent", "service3_open")


@dataclass(frozen=True)
class Compared:
    """Titik dengan selisih terbesar di satu potongan, untuk satu jenis tegangan. MPa."""
    control: Control
    kind: str                     # "sudut box" atau "principal di web"
    theirs: float
    ours: float

    @property
    def gap(self) -> float:
        return abs(self.ours - self.theirs)

    @property
    def ok(self) -> bool:
        return self.gap <= max(CLOSE, SHARE * abs(self.theirs))


def wanted(model: BridgeModel, forces: ModelForces, combined: Combined | None, checked: Checked) -> list[Control]:
    """Potongan yang paling dekat dengan batasnya untuk setiap keadaan dan jenis tegangan, tanpa pengulangan."""
    known = situations(model, forces, combined)
    out: dict[tuple[str, int, str], Control] = {}
    for state in known:
        for kind in KINDS:
            if state in _WITHOUT_TABLE or (f := checked.worst(state, kind)) is None:
                continue
            case: Situation = next(s for s in known[state] if s.cause == f.cause)
            out.setdefault((f.cause, f.element, f.end), Control(STATES[state][0], f.cause, f.element, f.end, case.stage,
                                                                tuple(map(float, case.staged)), tuple(map(float, case.static))))
    return list(out.values())


def compare(model: BridgeModel, forces: ModelForces) -> list[Compared]:
    """Setiap tegangan yang dibaca, dan hitungan aplikasi di titik yang sama tanpa pengurangan ducting."""
    out: list[Compared] = []

    def widest(control: Control, kind: str, theirs: Sequence[float], ours: np.ndarray) -> Iterator[Compared]:
        if len(theirs):
            k = int(np.abs(ours - np.array(theirs)).argmax())
            yield Compared(control, kind, float(theirs[k]), float(ours[k]))

    for f in deck_stress(model, forces, {(c.element, c.end) for c in forces.controls}, coarse=True):
        for c in forces.controls:
            if (c.element, c.end) == (f.element, f.end):
                stress = np.tensordot(c.staged, f.staged[:, c.stage], 1) + np.tensordot(c.static, f.static, 1)
                out += widest(c, "sudut box", c.normal, stress[NORMAL, :len(CORNERS)])
                if f.cut.webs:
                    out += widest(c, "principal di web", c.principal, f.cut.principal(stress))
    return out
