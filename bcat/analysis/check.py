"""Cek tegangan beton di setiap ujung elemen dek terhadap batasnya, di semua stage dan kombinasi yang diatur."""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Literal, NamedTuple, Protocol

import numpy as np

from bcat.analysis.deck import EndStress, combination_factors, deck_stress
from bcat.analysis.forces import Loads, ModelForces
from bcat.analysis.limits import (GROUTED, SLENDEREST, STATES, Limits, State, limits, slenderness_factor, strength, walls)
from bcat.analysis.stress import CORNERS, NORMAL
from bcat.fem.model import BridgeModel
from bcat.loads.combine import Combined
from bcat.project.model import StressChecks
from bcat.segmentation.issues import Issue, num, warning

Kind = Literal["compression", "tension", "principal"]
KINDS: dict[Kind, str] = {"compression": "Tekan", "tension": "Tarik lentur", "principal": "Principal tarik di web"}
#: Kombinasi dasar yang dicek, dan keadaan batasnya. Layan III dicek dua kali, lihat :func:`check_deck`.
_COMBINED: dict[str, tuple[State, ...]] = {"S1": ("service1",), "S3": ("service3_open", "service3"),
                                           **{code: ("erection",) for code in ("KA", "KB", "KC", "KD", "KE", "KF")}}
#: Keadaan yang dibaca langsung dari construction stage, dan apakah stage itu menarik tendon di potongannya.
_STAGED: dict[State, bool] = {"stressing": True, "construction": False}
_FIBRES = ((0, 1), (2, 3))        # sudut di serat atas dan serat bawah
_TOL = 1e-3                       # m; ujung elemen di stasiun yang sama


@dataclass(frozen=True)
class Finding:
    """Yang paling dekat dengan batasnya di satu ujung elemen, untuk satu keadaan dan satu jenis tegangan."""
    state: State | None           # kosong = keadaan yang tidak punya batas
    kind: Kind
    element: int
    end: str                      # "I" atau "J"
    station: float
    value: float                  # MPa, tarik positif
    limit: float | None           # MPa, selalu positif; kosong = tidak dibatasi
    cause: str                    # stage atau kombinasi
    number: int                   # nomor stress point, lihat SectionCut.numbers
    point: int                    # urutan titiknya di SectionCut
    fc: float                     # kuat tekan beton saat itu, MPa
    model: str = ""               # kunci modelnya; kosong = model lengkap
    #: Lentur: tegangan yang menentukan di serat atas dan serat bawah, di antara sebab yang batasnya sama dengan ``limit``.
    fibres: tuple[float, float] | None = None
    without_ducts: float | None = None            # principal terbesar bila tebal web tidak dikurangi ducting

    @property
    def demand(self) -> float:
        """Tegangan yang dibatasi. Negatif: serat ini masih jauh dari batasnya karena tegangannya berlawanan."""
        return -self.value if self.kind == "compression" else self.value

    @property
    def bound(self) -> float | None:
        """Batasnya dengan tanda tegangannya: tekan negatif."""
        return -self.limit if self.limit is not None and self.kind == "compression" else self.limit

    @property
    def place(self) -> str:
        return f"stress point {self.number}"

    @property
    def reserve(self) -> float:
        """Sisa sampai batasnya, MPa. Negatif = terlampaui."""
        return math.inf if self.limit is None else self.limit - self.demand

    @property
    def ok(self) -> bool:
        return self.reserve >= -1e-9


@dataclass(frozen=True)
class Checked:
    findings: tuple[Finding, ...]
    issues: tuple[Issue, ...] = ()

    @property
    def ok(self) -> bool:
        return all(f.ok for f in self.findings)

    def select(self, state: State | None = None, kind: Kind | None = None) -> list[Finding]:
        return [f for f in self.findings if state in (None, f.state) and kind in (None, f.kind)]

    def along(self, state: State | None = None, kind: Kind | None = None) -> list[Finding]:
        """Yang menentukan di setiap stasiun, dari kedua elemen yang bertemu di sana."""
        out: list[Finding] = []
        for f in sorted(self.select(state, kind), key=lambda f: f.station):
            if out and f.station - out[-1].station < _TOL:
                out[-1] = min(out[-1], f, key=lambda x: x.reserve)
            else:
                out.append(f)
        return out

    def exceeded(self, state: State, kind: Kind) -> list[tuple[float, float]]:
        """Ruas yang semua stasiunnya melewati batas: stasiun awal dan akhirnya."""
        out: list[tuple[float, float]] = []
        inside = False
        for f in self.along(state, kind):
            if not f.ok:
                out.append((out.pop()[0] if inside else f.station, f.station))
            inside = not f.ok
        return out

    def worst(self, state: State | None = None, kind: Kind | None = None) -> Finding | None:
        return min(self.select(state, kind), key=lambda f: f.reserve, default=None)

    def __add__(self, other: Checked) -> Checked:
        return Checked(self.findings + other.findings, self.issues + other.issues)


class Aged(Protocol):
    """Ujung elemen dengan umur betonnya."""
    fc: float
    ages: np.ndarray


# --- keadaan beban ----------------------------------------------------------------------------

class Situation(NamedTuple):
    """Hasil construction stage di akhir satu stage ditambah beban statik, masing-masing dengan faktornya."""
    cause: str
    stage: int
    staged: np.ndarray            # [bagian]
    static: np.ndarray            # [load case]


def opened_stage(model: BridgeModel) -> int:
    """Stage terakhir sebelum rangkak jangka panjang, saat jembatan baru selesai. Tanpa stage itu: stage terakhir."""
    long_term = [k for k, s in enumerate(model.stages) if any(e.kind == "long_term" for e in s.events)]
    return long_term[0] - 1 if long_term else len(model.stages) - 1


def combined_states(basic: str) -> tuple[State, ...]:
    """Keadaan batas untuk satu kombinasi dasar, misalnya "S3"; kosong bila tegangannya tidak dibatasi."""
    return _COMBINED.get(basic, ())


def permanent(model: BridgeModel, forces: Loads, stage: int) -> Situation:
    """Semua beban tetap tanpa faktor: hasil construction stage di akhir ``stage``, dan beban mati tambahan bila
    tidak dipasang di stage."""
    fixed = [c.name for c in model.load_cases if c.kind == "superimposed"]
    return Situation("+".join([model.stages[stage].name, *fixed]), stage, np.ones(len(forces.parts)),
                     np.array([float(c in fixed) for c in forces.cases]))


def situations(model: BridgeModel, forces: ModelForces, combined: Combined | None) -> dict[State, list[Situation]]:
    """Semua yang dicek di setiap keadaan. Stage pelaksanaan ada di ``stressing`` dan ``construction``; yang mana yang
    berlaku tergantung potongannya, lihat :func:`governs`.

    Stage jangka panjang bukan pelaksanaan, jadi hanya dicek lewat keadaan layan."""
    last, opened = len(model.stages) - 1, opened_stage(model)
    whole, nothing = np.ones(len(forces.parts)), np.zeros(len(forces.cases))
    out: dict[State, list[Situation]] = {}
    if combined is None or not combined.building:
        stages = [Situation(s.name, k, whole, nothing) for k, s in enumerate(model.stages[:opened + 1])]
        out |= {state: stages for state in _STAGED}
        out["permanent"] = [permanent(model, forces, last)]
    names: dict[State, list[str]] = {}
    for k in combined.result.kombinasi if combined else ():
        for state in combined_states(k.dasar):
            names.setdefault(state, []).append(k.nama)
    for state, found in names.items():
        at = opened if state == "service3_open" else last
        out[state] = [Situation(name, at, *row) for name, *row in zip(found, *combination_factors(model, found, forces))]
    return out


def governs(state: State, found: EndStress, stage: int) -> bool:
    """Stage ini dicek sebagai ``state`` di potongan itu. Tendon yang ditarik hanya mengubah batas potongan yang dilewatinya."""
    return state not in _STAGED or (stage >= found.born and bool(found.pulled[stage]) == _STAGED[state])


def strength_at(checks: StressChecks, state: State, found: Aged, stage: int) -> float:
    """f'c yang membatasi, MPa: menurut umurnya selama pelaksanaan, penuh saat layan."""
    return found.fc if state in GROUTED else strength(checks, found.fc, found.ages[stage])


# --- cek ----------------------------------------------------------------------------------------

class _End:
    """Cek di satu ujung elemen."""

    def __init__(self, found: EndStress, checks: StressChecks, model: str):
        self.found, self.checks, self.model, self.out = found, checks, model, []
        self.slender = max((w.slenderness for w in walls(found.cut)), default=0.0)

    def add(self, state: State, causes: Sequence[str], stress: np.ndarray, strengths: Sequence[float]) -> None:
        """``stress`` ``[sebab, 3, titik]``, ``strengths`` = f'c saat setiap sebab bekerja."""
        if not causes:
            return
        rows = [limits(self.checks, state, fc, slenderness_factor(self.slender)) for fc in strengths]
        normal, cut = stress[:, NORMAL, :len(CORNERS)], self.found.cut
        self._pick(state, "compression", causes, -normal, rows, strengths)
        self._pick(state, "tension", causes, normal, rows, strengths)
        if cut.webs:
            self._pick(state, "principal", causes, cut.principal(stress, duct_share(self.checks, state)), rows, strengths,
                       cut.principal(stress))

    def _pick(self, state: State, kind: Kind, causes: Sequence[str], demand: np.ndarray, rows: Sequence[Limits],
              strengths: Sequence[float], plain: np.ndarray | None = None) -> None:
        allowed = [getattr(r, kind) for r in rows]
        if None in allowed:
            return
        reserve, f, sign = np.array(allowed)[:, None] - demand, self.found, -1 if kind == "compression" else 1
        k, point = map(int, np.unravel_index(np.argmin(reserve), reserve.shape))
        at = point if plain is None else point + len(CORNERS)
        same = np.isclose(allowed, allowed[k])        # batas ikut umur beton; yang lain tidak sebanding dengan batas ini
        fibres = tuple(sign * float(demand[same][:, points].max()) for points in _FIBRES) if plain is None else None
        self.out.append(Finding(state, kind, f.element, f.end, f.station, sign * float(demand[k, point]), float(allowed[k]), causes[k],
                                f.cut.numbers[at], at, float(strengths[k]), self.model, fibres,
                                None if plain is None else float(plain[same].max())))


def duct_share(checks: StressChecks, state: State) -> float:
    """Bagian diameter ducting yang mengurangi tebal web."""
    return checks.grouted_duct if state in GROUTED else checks.open_duct


class Stressed(NamedTuple):
    """Tegangan satu ujung elemen di semua situasi yang dicek sebagai satu keadaan."""
    state: State
    causes: list[str]
    stress: np.ndarray            # [sebab, 3, titik]
    strengths: list[float]        # f'c saat setiap sebab bekerja


def stressed_ends(model: BridgeModel, forces: ModelForces, combined: Combined | None,
                  checks: StressChecks) -> Iterator[tuple[EndStress, list[Stressed]]]:
    """Setiap ujung elemen dek dengan semua keadaan yang dicek di sana."""
    found = {state: (rows, np.array([s.stage for s in rows]), np.array([s.staged for s in rows]), np.array([s.static for s in rows]))
             for state, rows in situations(model, forces, combined).items()}
    for f in deck_stress(model, forces):
        out = []
        for state, (rows, stage, staged, static) in found.items():
            kept = [k for k, s in enumerate(rows) if governs(state, f, s.stage)]
            if kept:
                stress = np.einsum("cp,pcxy->cxy", staged[kept], f.staged[:, stage[kept]]) + np.tensordot(static[kept], f.static, 1)
                out.append(Stressed(state, [rows[k].cause for k in kept], stress,
                                    [strength_at(checks, state, f, rows[k].stage) for k in kept]))
        yield f, out


def check_deck(model: BridgeModel, forces: ModelForces, combined: Combined | None, checks: StressChecks, key: str = "") -> Checked:
    """Model lengkap: semua stage, beban tetap, Layan I, dan Layan III. Model kantilever terpanjang: kombinasi a-f.

    Layan III dicek dengan hasil stage sebelum dan sesudah rangkak jangka panjang. ``key``: kunci modelnya di hasil analisis."""
    return check_ends(stressed_ends(model, forces, combined, checks), checks, key)


def check_ends(ends: Iterable[tuple[EndStress, Sequence[Stressed]]], checks: StressChecks, key: str = "") -> Checked:
    """Cek ujung-ujung elemen dari :func:`stressed_ends`."""
    findings: list[Finding] = []
    slender: list[tuple[float, float]] = []
    for f, states in ends:
        end = _End(f, checks, key)
        if end.slender > SLENDEREST:
            slender.append((end.slender, f.station))
        for s in states:
            end.add(*s)
        findings += end.out
    issues = []
    if slender:
        ratio, station = max(slender)
        issues.append(warning("Kelangsingan dinding box", f"{num(ratio, 1)} di sta {num(station, 2)} melebihi {num(SLENDEREST, 0)}, "
                                                          "jadi phi_w perlu dihitung dengan cara lain (AASHTO 5.6.4.7.2)."))
    return Checked(tuple(findings), tuple(issues))


def check_all(parts: Iterable[tuple[str, BridgeModel, ModelForces, Combined | None]], checks: StressChecks) -> Checked:
    """Model lengkap dan semua model kantilever yang sudah dianalisis, masing-masing dengan kuncinya."""
    out = Checked(())
    for key, model, forces, combined in parts:
        out += check_deck(model, forces, combined, checks, key)
    return out


def describe(finding: Finding) -> str:
    """``Tarik lentur 1,92 MPa, batas 1,77 MPa (Layan III ..., S3_L1_TP_S1, stress point 1)``."""
    f = finding
    return (f"{KINDS[f.kind]} {num(f.value, 2)} MPa, batas {num(f.bound, 2)} MPa "
            f"({STATES[f.state][0]}, {f.cause}, {f.place})")
