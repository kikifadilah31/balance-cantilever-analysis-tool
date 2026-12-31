"""Tegangan dan gaya dalam di sepanjang dek untuk satu kombinasi, satu load case, atau satu stage.

:mod:`bcat.analysis.check` mencari yang terburuk dari semua keadaan. Di sini satu keadaan yang dipilih digambar apa adanya,
dengan cara hitung tegangan dan batas yang sama."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import NamedTuple

import numpy as np

from bcat.analysis.check import Finding, Kind, Situation, combined_states, duct_share, opened_stage, permanent, strength_at
from bcat.analysis.deck import EndStress, combination_factors, deck_stress
from bcat.analysis.forces import PRESTRESS, Loads, ModelForces
from bcat.analysis.limits import Limits, State, limits, slenderness_factor, walls
from bcat.analysis.response import TENDON, LoadShares
from bcat.analysis.stress import CORNERS, NORMAL
from bcat.fem.model import BridgeModel
from bcat.project.model import StressChecks

#: Sebutan bagian hasil construction stage.
PARTS = {"Dead Load": "Berat sendiri", "TRAVELLER": "Traveller", "MA": "Aspal dan barrier", "WET_CONCRETE": "Beton basah", PRESTRESS: "Prategang primer",
         "Tendon Secondary": "Prategang sekunder", "Creep Secondary": "Rangkak", "Shrinkage Secondary": "Susut"}
#: Pilihan bagian yang bukan satu bagian saja.
WHOLE, EXTERNAL = "", "-"
#: Beban construction stage yang bisa dipilih sendiri: sebutan dan bagian hasilnya. Kodenya seperti di kombinasi; dua yang terakhir
#: tidak punya kode sendiri di sana, jadi memakai nama hasilnya di Civil NX.
STAGED = {"MS": ("Berat sendiri", ("Dead Load",)),
          "MA": ("Beban mati tambahan: aspal dan barrier", ("MA",)),
          "WC": ("Momen terkunci beton basah closure", ("WET_CONCRETE",)),
          "PL": ("Traveller", ("TRAVELLER",)),
          "PR": ("Prategang, primer dan sekunder", (PRESTRESS, "Tendon Secondary")),
          "PR_PRIMER": ("Prategang primer saja", (PRESTRESS,)),
          "PR_SEC": ("Prategang sekunder saja", ("Tendon Secondary",)),
          "SH": ("Susut dan rangkak", ("Creep Secondary", "Shrinkage Secondary")),
          "Creep Secondary": ("Rangkak saja", ("Creep Secondary",)),
          "Shrinkage Secondary": ("Susut saja", ("Shrinkage Secondary",))}


@dataclass(frozen=True)
class Picked:
    """Satu keadaan yang digambar."""
    situation: Situation
    #: Keadaan batasnya. Kosong: tegangannya tidak dibatasi. "stage": menurut stage itu menarik tendon di potongannya atau tidak.
    state: State | str = ""
    grouted: bool = True          # ducting sudah digrouting; hanya dipakai bila tegangannya tidak dibatasi

    def share(self, checks: StressChecks, state: State | None) -> float:
        """Bagian diameter ducting yang mengurangi tebal web."""
        return duct_share(checks, state) if state else checks.grouted_duct if self.grouted else checks.open_duct


# --- pilihan ----------------------------------------------------------------------------------

def _nothing(forces: Loads) -> tuple[np.ndarray, np.ndarray]:
    return np.zeros(len(forces.parts)), np.zeros(len(forces.cases))


def combination_loads(model: BridgeModel) -> dict[str, frozenset[tuple[str, str]]]:
    """Sumber dan nama setiap beban di setiap kombinasi, sampai ke dalam combo perantaranya."""
    known = {c.name: c for c in model.combinations}
    out: dict[str, frozenset[tuple[str, str]]] = {}

    def of(name: str) -> frozenset[tuple[str, str]]:
        if name not in out:
            out[name] = frozenset(x for t in known[name].terms
                                  for x in (of(t.name) if t.source == "combination" else ((t.source, t.name),)))
        return out[name]
    for name in known:
        of(name)
    return out


def readable(loads: frozenset[tuple[str, str]], forces: Loads) -> bool:
    """Semua beban itu punya gaya di hasil ini. Hasil lama belum memuat gempa."""
    return all(name in (forces.parts if source == "stage" else forces.cases) for source, name in loads)


def seismic(loads: frozenset[tuple[str, str]]) -> bool:
    """Ada gempa dari respons spektra di antaranya."""
    return any(source == "spectrum" for source, _ in loads)


def last_day(model: BridgeModel, stage: int) -> float:
    """Hari ke berapa stage itu berakhir."""
    return sum(s.duration for s in model.stages[:stage + 1])


def pick_combination(model: BridgeModel, forces: Loads, name: str, basic: str, building: bool = False, early: bool = False) -> Picked:
    """``basic``: kode dasarnya, misalnya "S3". ``building``: kombinasi masa konstruksi. ``early``: dengan hasil stage sebelum
    rangkak jangka panjang."""
    staged, static = combination_factors(model, [name], forces)
    stage = opened_stage(model) if early else len(model.stages) - 1
    states = combined_states(basic) or ("",)
    return Picked(Situation(name, stage, staged[0], static[0]), states[0 if early else -1], not building)


def pick_permanent(model: BridgeModel, forces: Loads, early: bool = False) -> Picked:
    """Beban tetap saja. ``early`` seperti di :func:`pick_combination`."""
    return Picked(permanent(model, forces, opened_stage(model) if early else len(model.stages) - 1), "permanent", True)


def staged_loads(model: BridgeModel, forces: Loads) -> dict[str, tuple[str, tuple[str, ...]]]:
    """Beban dari :data:`STAGED` yang ada di hasil itu.

    Reaksi, gaya bearing, dan perpindahan hanya punya satu bagian untuk prategang; lihat :class:`~bcat.analysis.response.LoadShares`."""
    if not model.stages:
        return {}
    whole, building = isinstance(forces, LoadShares), any(c.name == "C_CEQ" for c in model.combinations)
    out = {}
    for code, (title, parts) in STAGED.items():
        tendon = code.startswith("PR")
        if not any(p in forces.parts for p in parts) or tendon and (not model.tendons or whole and code != "PR"):
            continue
        if building and code in ("PL", "WC"):     # model kantilever: traveller adalah CEQ, dan yang basah segmen terakhirnya
            code, title = ("CEQ", title) if code == "PL" else (code, "Beton basah segmen terakhir")
        out[code] = "Prategang" if tendon and whole else title, parts
    return out


def pick_case(model: BridgeModel, forces: Loads, name: str, early: bool = False) -> Picked:
    """Satu beban tanpa faktor. Yang dari construction stage dijumlahkan sejak awal; ``early`` seperti di :func:`pick_combination`."""
    staged, static = _nothing(forces)
    if name not in (known := staged_loads(model, forces)):
        static[forces.cases.index(name)] = 1.0
        return Picked(Situation(name, len(model.stages) - 1, staged, static))
    staged = np.array([float(p in known[name][1]) for p in forces.parts])
    return Picked(Situation(name, opened_stage(model) if early else len(model.stages) - 1, staged, static))


def pick_stage(model: BridgeModel, forces: ModelForces, stage: int, part: str = WHOLE) -> Picked:
    """Akhir satu stage: semua bebannya, semua selain gaya tendon sendiri, atau satu bagian."""
    _, static = _nothing(forces)
    staged = np.array([float(part == WHOLE or (p != PRESTRESS if part == EXTERNAL else p == part)) for p in forces.parts])
    return Picked(Situation(model.stages[stage].name, stage, staged, static),
                  "stage" if part == WHOLE and stage <= opened_stage(model) else "", stage > opened_stage(model))


# --- tegangan -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Spot:
    """Satu ujung elemen di keadaan yang dipilih."""
    finding: Finding              # yang paling dekat dengan batasnya, atau yang terbesar bila tidak dibatasi
    fibres: tuple[float, ...]     # lentur: serat atas dan bawah; web: principal, dan tanpa pengurangan ducting. MPa, tarik positif
    corners: tuple[float, ...]    # lentur: keempat sudut box
    limits: Limits


def _sides(corners: np.ndarray) -> tuple[tuple[Kind, int], tuple[Kind, int]]:
    """Sudut yang paling tertarik dan yang paling tertekan."""
    return ("tension", int(corners.argmax())), ("compression", int(corners.argmin()))


class DeckStresses:
    """Tegangan satu model di setiap ujung elemen dek, untuk semua stage dan load case."""

    def __init__(self, model: BridgeModel, forces: ModelForces):
        self.model, self.forces = model, forces
        ends, staged, static = [], [], []
        for f in deck_stress(model, forces):
            ends.append(_Light(f))
            staged.append(f.staged[:, :, NORMAL, :len(CORNERS)])
            static.append(f.static[:, NORMAL, :len(CORNERS)])
        self.ends: list[_Light] = ends
        self._staged, self._static = np.array(staged), np.array(static)          # [ujung, bagian, stage, sudut], [ujung, beban, sudut]

    @cached_property
    def _webs(self) -> list[tuple[np.ndarray, np.ndarray]]:
        """Tegangan di titik web, presisi tunggal supaya semua stage bisa disimpan."""
        keep = slice(len(CORNERS), None)
        return [(f.staged[..., keep].astype(np.float32), f.static[..., keep].astype(np.float32)) for f in deck_stress(self.model, self.forces)]

    def _state(self, picked: Picked, end: _Light) -> State | None:
        if picked.state == "stage":
            return "stressing" if end.pulled[picked.situation.stage] else "construction"
        return picked.state or None

    def _limits(self, state: State | None, end: _Light, stage: int, checks: StressChecks) -> tuple[Limits, float]:
        if state is None:
            return Limits(), end.fc
        fc = strength_at(checks, state, end, stage)
        return limits(checks, state, fc, slenderness_factor(end.slender)), fc

    def bending(self, picked: Picked, checks: StressChecks, key: str = "") -> list[Spot]:
        """Ujung elemen yang belum dicor di stage itu dilewati."""
        s = picked.situation
        values = np.einsum("p,epc->ec", s.staged, self._staged[:, :, s.stage]) + np.einsum("k,ekc->ec", s.static, self._static)
        out = []
        for end, corners in zip(self.ends, values):
            if s.stage < end.born:
                continue
            state = self._state(picked, end)
            allowed, fc = self._limits(state, end, s.stage, checks)
            fibres = tuple(float(pair[np.abs(pair).argmax()]) for pair in (corners[:2], corners[2:]))
            found = [Finding(state, kind, end.element, end.end, end.station, float(corners[at]), getattr(allowed, kind), s.cause,
                             end.cut.numbers[at], at, fc, key, fibres)
                     for kind, at in _sides(corners)]
            bounded = [f for f in found if f.limit is not None]
            worst = min(bounded, key=lambda f: f.reserve / max(f.limit, 1e-6)) if bounded else max(found, key=lambda f: abs(f.value))
            out.append(Spot(worst, fibres, tuple(map(float, corners)), allowed))
        return out

    def web(self, picked: Picked, checks: StressChecks, key: str = "") -> list[Spot]:
        """Principal tarik terbesar di web. Bagian pejal dilewati."""
        s, out = picked.situation, []
        for end, (staged, static) in zip(self.ends, self._webs):
            if s.stage < end.born or not end.cut.webs:
                continue
            state = self._state(picked, end)
            allowed, fc = self._limits(state, end, s.stage, checks)
            stress = np.einsum("p,pxy->xy", s.staged, staged[:, s.stage]) + np.einsum("k,kxy->xy", s.static, static)
            whole = np.concatenate((np.zeros((len(stress), len(CORNERS))), stress), axis=1)
            demand, plain = end.cut.principal(whole, picked.share(checks, state)), float(end.cut.principal(whole).max())
            at = int(demand.argmax()) + len(CORNERS)
            value = float(demand.max())
            out.append(Spot(Finding(state, "principal", end.element, end.end, end.station, value, allowed.principal, s.cause,
                                    end.cut.numbers[at], at, fc, key, None, plain), (value, plain), (), allowed))
        return out


class _Light:
    """Keterangan satu ujung elemen, tanpa tegangannya."""

    def __init__(self, f: EndStress):
        self.element, self.end, self.station, self.cut = f.element, f.end, f.station, f.cut
        self.fc, self.born, self.ages, self.pulled = f.fc, f.born, f.ages, f.pulled
        self.slender = max((w.slenderness for w in walls(f.cut)), default=0.0)


# --- gaya dalam -----------------------------------------------------------------------------------

def forces_along(forces: ModelForces, picked: Picked, born: Sequence[int]) -> np.ndarray:
    """``[elemen, ujung, gaya]``; NaN selama elemennya belum dicor. ``born``: stage pertama setiap elemen."""
    s = picked.situation
    out = np.einsum("p,peif->eif", s.staged, forces.staged[:, s.stage]) + np.einsum("k,keif->eif", s.static, forces.static)
    out[np.array(born) > s.stage] = np.nan
    return out


class LoadForces(NamedTuple):
    """Gaya satu beban di satu ujung elemen, sudah dikali faktornya."""
    name: str
    factor: float
    forces: np.ndarray            # [gaya], kN dan kNm
    staged: bool                  # dari construction stage, bukan load case


def loads_at(forces: ModelForces, situation: Situation, element: int, end: int) -> list[LoadForces]:
    """Setiap beban yang ikut di keadaan itu. ``element``: urutan di ``forces.elements``."""
    s = situation
    return [LoadForces(name, factor, factor * row, staged)
            for staged, names, factors, rows in ((True, forces.parts, s.staged, forces.staged[:, s.stage, element, end]),
                                                 (False, forces.cases, s.static, forces.static[:, element, end]))
            for name, factor, row in zip(names, factors, rows) if factor and np.abs(row).max() > 1e-6]


def response_loads_at(loads: LoadShares, kind: str, situation: Situation, place: int, tendons: bool = True) -> list[LoadForces]:
    """Seperti :func:`loads_at` untuk satu tumpuan atau bearing. ``kind`` seperti di :data:`bcat.analysis.response.KINDS`.
    ``tendons``: termasuk bagian tendonnya."""
    s = situation
    stage = loads.staged[kind][loads.stages.index(s.stage), :, place] if loads.stages else ()
    return [LoadForces(name, factor, factor * row, staged)
            for staged, names, factors, rows in ((True, loads.parts, s.staged, stage), (False, loads.cases, s.static, loads.static[kind][:, place]))
            for name, factor, row in zip(names, factors, rows)
            if factor and np.abs(row).max() > 1e-6 and (tendons or not staged or name not in TENDON)]


def envelope(model: BridgeModel, forces: ModelForces, names: Sequence[str], early: bool = False) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Terkecil dan terbesar ``[elemen, ujung, gaya]`` dari beberapa kombinasi, lalu urutan kombinasi yang memberinya."""
    staged, static = combination_factors(model, names, forces)
    stage = opened_stage(model) if early else len(model.stages) - 1
    values = np.einsum("np,peif->neif", staged, forces.staged[:, stage]) + np.einsum("nk,keif->neif", static, forces.static)
    return values.min(axis=0), values.max(axis=0), values.argmin(axis=0), values.argmax(axis=0)


def response_envelope(model: BridgeModel, loads: LoadShares, kind: str, names: Sequence[str], early: bool = False,
                      loose: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Seperti :func:`envelope` untuk reaksi, gaya bearing, atau perpindahan: ``[tempat, 6]``. ``loose`` seperti di
    :meth:`~bcat.analysis.response.LoadShares.combined`."""
    stage = opened_stage(model) if early else len(model.stages) - 1
    values = loads.combined(kind, stage, *combination_factors(model, names, loads), loose)
    return values.min(axis=0), values.max(axis=0), values.argmin(axis=0), values.argmax(axis=0)


def first_stage(model: BridgeModel, forces: ModelForces) -> list[int]:
    """Stage pertama setiap elemen dek aktif."""
    members = {g.name: g.elements for g in model.groups}
    born = {e: k for k, s in reversed(list(enumerate(model.stages))) for g in s.elements for e in members[g]}
    return [born[e] for e in forces.elements]

