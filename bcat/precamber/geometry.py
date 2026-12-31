"""Elevasi set-out, setting traveller, dan cek closure dari tabel precamber.

    set-out = elevasi rencana + precamber                                  (sesudah dicor)
    setting = set-out - DZ kantilever saat dicor - equipment deflection    (sebelum dicor)

DZ kantilever adalah turunnya ujung lengan saat beton basah bekerja, diteruskan lurus ke ujung form menurut putaran ujungnya.
Equipment deflection hanya mengubah setting: alatnya disetel ulang di setiap segmen, jadi lendutannya tidak menumpuk.

Setiap elevasi dihitung di tiga titik: tepi kiri, as, dan tepi kanan dek, bila melihat ke stasiun naik.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import Literal

import numpy as np

from bcat.analysis.response import MOVES, Response, deck_nodes, first_stages
from bcat.fem.lookup import CLOSURE, SIDES
from bcat.fem.model import BridgeModel
from bcat.precamber.compute import Tables, currents, tables
from bcat.project.model import Project, segment_name
from bcat.segmentation.alignment import trace
from bcat.segmentation.check import wet_weight
from bcat.segmentation.issues import Issue, joined, num, warning
from bcat.segmentation.layout import Block
from bcat.segmentation.profile import DeckSections
from bcat.segmentation.sgcw import sgcw_name
from bcat.stages.plan import Event
from bcat.tendon.plan import DeckSurface

PRECAMBER, SETTING = "Precamber", "Setting traveller"
#: Urutan di dimensi terakhir setiap elevasi.
POINTS = ("kiri", "as", "kanan")
AXIS = POINTS.index("as")
#: Bagian yang dikerjakan, untuk pekerjaan yang bukan di satu segmen.
_PARTS = {"pier": "PIER", "traveller_closure": CLOSURE, "sgcw": "SGCW", "closure_wet": CLOSURE, "closure_cast": CLOSURE, "closure_stress": CLOSURE,
          "shoring_off": "SGCW", "fixity_off": "FIX", "dismantle": "TRAVELLER", "barrier": "BARRIER", "asphalt": "ASPAL", "long_term": "CSH"}
_DZ, _RX, _RY = (MOVES.index(k) for k in ("DZ", "RX", "RY"))


def code_name(block: Block) -> str:
    """Nama ruas tanpa nomor jembatan, untuk ``PrecamberRules.equipment``: ``P02_DS_SG05``."""
    return block.name.partition("_")[2]


class Deck:
    """Letak node dek: arah lintangnya, kedua tepinya, dan elevasi rencananya."""

    def __init__(self, project: Project, sections: DeckSections, model: BridgeModel):
        self.project, self.sections, self.nodes = project, sections, tuple(deck_nodes(model))
        self.index = {n: i for i, n in enumerate(self.nodes)}
        place = {n.id: n for n in model.nodes}
        self.stations = np.array([place[n].station for n in self.nodes])
        self._xy = np.array([(place[n].x, place[n].y) for n in self.nodes])
        self._across = self._normals(self.stations)
        # Di penampang, x positif ada di sisi kiri bila melihat ke stasiun naik; sama dengan y dek.
        outline = sections.builder.base_section().outer[:, 0]
        self.offsets = np.array([outline.max(), 0.0, outline.min()])
        self._surface = DeckSurface(project, sections, self.stations.tolist())

    def _normals(self, stations: np.ndarray) -> np.ndarray:
        """Arah ke kiri dek di setiap stasiun, sumbu global."""
        heading = np.array([p.heading for p in trace(self.project.alignment, stations.tolist(), self.sections.layout.deck_start)])
        return np.column_stack([-np.cos(heading), np.sin(heading)])

    def design(self, stations: Sequence[float]) -> np.ndarray:
        """Elevasi rencana muka dek ``[stasiun, 3]``."""
        height = [p.z for p in trace(self.project.alignment, list(stations), self.sections.layout.deck_start)]
        return np.column_stack([np.array(height) + self._surface.level("top", stations, np.full(len(stations), y)) for y in self.offsets])

    @cached_property
    def plan(self) -> np.ndarray:
        """Elevasi rencana setiap node ``[node, 3]``."""
        return self.design(self.stations)

    def lift(self, moves: np.ndarray) -> np.ndarray:
        """Perpindahan node ``[..., node, 6]`` menjadi gerak tegak di ketiga titiknya ``[..., node, 3]``."""
        across = moves[..., _RX] * self._across[:, 1] - moves[..., _RY] * self._across[:, 0]
        return moves[..., _DZ, None] + across[..., None] * self.offsets

    def carried(self, moves: np.ndarray, tip: int, front: int) -> np.ndarray:
        """Gerak tegak di ujung form ``front`` ``[3]`` yang ikut perpindahan ``[6]`` ujung lengan ``tip``."""
        i, j = self.index[tip], self.index[front]
        x, y = (self._xy[j] - self._xy[i])[:, None] + self._across[j][:, None] * self.offsets
        return moves[_DZ] + moves[_RX] * y - moves[_RY] * x


@dataclass(frozen=True)
class Cast:
    """Satu pengecoran: satu segmen, satu closure, atau satu bagian di atas perancah."""
    key: str                      # P02_DS_SG05; kunci di PrecamberRules.equipment
    title: str                    # P2 SG05 kiri
    kind: Literal["segment", "closure", "pier_table", "sgcw"]
    weight: float                 # beton basah seluruhnya, kN
    ends: tuple[int, int]         # node di kedua ujungnya, menurut stasiun naik
    placed: int                   # stage form disetel
    poured: int                   # stage beton basah dipasang
    cast: int                     # stage segmennya aktif
    pier: int | None = None       # indeks di project.piers
    span: int | None = None
    side: Literal["DS", "US"] | None = None

    @property
    def shored(self) -> bool:
        """Dicor di atas perancah, jadi tidak ikut lendutan kantilever."""
        return self.kind in ("pier_table", "sgcw")


def casts(project: Project, sections: DeckSections, model: BridgeModel) -> list[Cast]:
    """Semua pengecoran menurut urutannya di construction stage model."""
    layout, members = sections.layout, {g.name: g.nodes for g in model.groups}
    when: dict[tuple, int] = {}
    for k, s in enumerate(model.stages):
        for e in s.events:
            where = (e.pier, e.segment) if e.pier is not None else (e.span, e.segment)
            when.setdefault((e.kind, *where), k)
    out = []
    for b in sorted(layout.blocks, key=lambda b: (b.span, b.index) if b.kind == "sgcw" else (-1, 0)):      # SGCW dari ujung dek
        ends, weight = (members[b.name][0], members[b.name][-1]), wet_weight(sections, b)
        if b.kind == "segment":
            where, title = (b.pier, b.index), f"{project.piers[b.pier].id} {segment_name(b.index)} {SIDES[b.side]}"
            stages = when["traveller", *where], when["wet", *where], when["cast", *where]
            out.append(Cast(code_name(b), title, "segment", weight, ends, *stages, pier=b.pier, side=b.side))
        elif b.kind == "closure":
            wet = when["closure_wet", b.span, None]
            ready = [when[key] for k in (b.span, b.span + 1) if (key := ("traveller_closure", k, None)) in when]
            out.append(Cast(code_name(b), f"S{b.span + 1:02d} {CLOSURE}", "closure", weight, ends, max(ready), wet,
                            when["closure_cast", b.span, None], span=b.span))
        elif b.kind == "sgcw":
            at = when[("sgcw", b.span, b.index) if ("sgcw", b.span, b.index) in when else ("sgcw", b.span, None)]
            out.append(Cast(code_name(b), f"S{b.span + 1:02d} {sgcw_name(b.index)}", "sgcw", weight, ends, at, at, at, span=b.span))
        elif b.kind == "core":                    # SGPT dicor bersama kedua tepinya
            parts = [p for p in layout.blocks if p.pier == b.pier and p.kind in ("core", "end")]
            at = when["pier_table", b.pier, 0]
            out.append(Cast(code_name(b), f"{project.piers[b.pier].id} {segment_name(0)}", "pier_table",
                            sum(wet_weight(sections, p) for p in parts), (members[parts[0].name][0], members[parts[-1].name][-1]),
                            at, at, at, pier=b.pier))
    return sorted(out, key=lambda c: c.cast)


@dataclass(frozen=True, eq=False)
class Setting:
    """Letak form satu pengecoran di satu tempat. Elevasi dalam m ``[3]``, dan lendutan turun = negatif."""
    cast: Cast
    where: str                    # ujung depan, ujung awal, ujung akhir, atau tengah
    node: int | None              # kosong di tengah closure
    station: float
    plan: np.ndarray              # elevasi rencana
    setout: np.ndarray            # sesudah dicor
    sag: np.ndarray               # DZ kantilever saat dicor
    equipment: float | None       # kosong = belum diisi, dihitung 0

    @property
    def form(self) -> np.ndarray:
        """Elevasi form sebelum dicor."""
        return self.setout - self.sag - (self.equipment or 0.0)

    @property
    def above(self) -> np.ndarray:
        """Form terhadap elevasi rencana."""
        return self.form - self.plan


@dataclass(frozen=True, eq=False)
class ClosureGap:
    """Selisih elevasi kedua ujung satu closure terhadap garis rencana, ujung kanan dikurangi kiri, m ``[3]``."""
    cast: Cast
    before: np.ndarray            # tepat sebelum closure dicor
    after: np.ndarray             # selama beton basahnya bekerja
    ends: np.ndarray              # [ujung, 3] letak setiap ujung terhadap garis rencana sebelum dicor

    @property
    def largest(self) -> float:
        """Yang dibandingkan dengan batasnya: selisih yang tertinggal saat betonnya mengeras, terbesar di as dan kedua tepi dek."""
        return float(np.abs(self.after).max())


@dataclass(frozen=True)
class Joint:
    """Satu node dek di tabel precamber."""
    node: int
    station: float
    segment: str                  # SG05: segmen yang berakhir di node ini, atau yang memuatnya
    pier: int | None              # pier tempat lengannya; kosong di SGCW dan closure
    local: float | None           # stasiun dari as pier itu


@dataclass(frozen=True)
class Work:
    """Pekerjaan yang mulai di satu stage."""
    code: str                     # TRV
    part: str                     # SG05: bagian yang dikerjakan
    pier: int | None              # kosong bila bukan di satu pier


def _work(e: Event) -> Work:
    part = _PARTS.get(e.kind) or (segment_name(e.segment) if e.segment is not None else e.kind.upper())
    return Work(e.code, part, e.pier)


@dataclass
class Precamber:
    """Semua hasil precamber satu model yang sudah dianalisis."""
    deck: Deck
    tables: Tables
    works: tuple[tuple[Work, ...], ...]           # pekerjaan setiap stage
    casts: list[Cast]
    settings: list[Setting]
    closures: list[ClosureGap]
    issues: list[Issue] = field(default_factory=list)

    @cached_property
    def codes(self) -> tuple[tuple[str, ...], ...]:
        """Kode pekerjaan setiap stage: ACT, SRS, ..."""
        return tuple(tuple(dict.fromkeys(w.code for w in found)) for found in self.works)

    @cached_property
    def rise(self) -> np.ndarray:
        """Precamber tegak ``[node, 3]``."""
        return self.deck.lift(self.tables.precamber)

    @cached_property
    def setout(self) -> np.ndarray:
        """Elevasi set-out setiap node ``[node, 3]``."""
        return self.deck.plan + self.rise

    @cached_property
    def target(self) -> np.ndarray:
        """Letak yang diharapkan di akhir setiap stage terhadap garis rencana ``[stage, node, 3]``."""
        return self.deck.lift(self.tables.target)

    @cached_property
    def forms(self) -> np.ndarray:
        """Letak ujung form terhadap garis rencana ``[stage, node, 3]``, sejak disetel sampai segmennya aktif. NaN di luar itu."""
        out = np.full_like(self.target, np.nan)
        for s in self.settings:
            if s.node is not None and not s.cast.shored:
                i, c = self.deck.index[s.node], s.cast
                out[c.placed:c.poured, i] = s.above
                out[c.poured:c.cast, i] = s.setout - s.plan
        return out

    @cached_property
    def joints(self) -> list[Joint]:
        return joints(self.deck)

    def arm(self, pier: int) -> list[int]:
        """Indeks node kantilever satu pier, dari ujung ke ujung."""
        return [i for i, j in enumerate(self.joints) if j.pier == pier]


def joints(deck: Deck) -> list[Joint]:
    """Node dek menurut stasiunnya. Node di sambungan memakai nama segmen yang lebih dulu dicor, yang berakhir di situ."""
    blocks, out = deck.sections.layout.blocks, []
    for node, x in zip(deck.nodes, deck.stations):
        near = [b for b in blocks if b.start - 1e-6 <= x <= b.end + 1e-6]
        arm = [b for b in near if b.pier is not None]
        if arm:                                   # yang lebih dekat ke pier berakhir di sambungan itu
            middle = deck.project.piers[arm[0].pier].station
            b = min(arm, key=lambda b: abs((b.start + b.end) / 2 - middle))
            out.append(Joint(node, float(x), segment_name(b.index), b.pier, float(x - middle)))
        else:
            b = min(near, key=lambda b: (b.kind != "sgcw", b.index))            # SGCW bernomor dari ujung dek
            out.append(Joint(node, float(x), sgcw_name(b.index) if b.kind == "sgcw" else CLOSURE, None, None))
    return out


def _settings(deck: Deck, t: Tables, movements: np.ndarray, found: list[Cast], first: dict[int, int],
              equipment: dict[str, float]) -> tuple[list[Setting], list[ClosureGap]]:
    rise, target = deck.lift(t.precamber), deck.lift(t.target)
    lifted = deck.lift(np.where(np.isfinite(movements), movements, 0.0))
    settings, gaps = [], []

    def at(node: int, stage: int) -> np.ndarray:
        """Letak node di akhir satu stage; yang belum dipasang disetel di precambernya."""
        i = deck.index[node]
        return target[stage, i] if first[node] <= stage else rise[i]

    def add(cast: Cast, where: str, node: int, sag: np.ndarray) -> None:
        i = deck.index[node]
        settings.append(Setting(cast, where, node, float(deck.stations[i]), deck.plan[i], deck.plan[i] + rise[i], sag, equipment.get(cast.key)))

    for c in found:
        before, last = c.poured - 1, c.cast - 1   # stage sebelum dicor, dan stage terakhir beton basahnya bekerja
        if c.kind == "segment":
            tip, front = c.ends if c.side == "US" else c.ends[::-1]
            i = deck.index[tip]
            add(c, "ujung depan", front, deck.carried(movements[last, i] - movements[before, i], tip, front))
        elif c.shored:
            for where, node in zip(("ujung awal", "ujung akhir"), c.ends):
                if first[node] == c.cast and all(s.node != node for s in settings):          # sambungannya cukup sekali
                    add(c, where, node, np.zeros(len(POINTS)))
        else:
            ends = np.array([at(n, before) for n in c.ends])
            wet = np.array([at(n, last) for n in c.ends])
            sag = np.mean([lifted[last, i] - lifted[before, i] if first[n] <= before else np.zeros(len(POINTS))
                           for n in c.ends for i in [deck.index[n]]], axis=0)
            middle = float(np.mean([deck.stations[deck.index[n]] for n in c.ends]))
            plan = deck.design([middle])[0]
            settings.append(Setting(c, "tengah", None, middle, plan, plan + wet.mean(axis=0), sag, equipment.get(c.key)))
            gaps.append(ClosureGap(c, ends[1] - ends[0], wet[1] - wet[0], ends))
    return settings, gaps


def _issues(project: Project, out: Precamber) -> list[Issue]:
    rules, found, mm = project.precamber, [], lambda v: num(1000 * v, 1)
    dead = project.loads.dead if project.loads else None
    if dead is None or not dead.works:
        found.append(warning(PRECAMBER, "Aspal dan barrier belum termasuk, karena bebannya belum diisi di halaman Pembebanan."))
    if not project.alignment.vertical:
        found.append(warning(PRECAMBER, "Alinyemen vertikal belum diisi, jadi elevasi rencana di as dek dihitung 0."))
    rise = out.rise[:, AXIS]
    if (big := np.abs(rise) > rules.largest).any():
        k = int(np.abs(rise).argmax())
        found.append(warning(PRECAMBER, f"{int(big.sum())} joint melewati batas {mm(rules.largest)} mm; terbesar {mm(rise[k])} mm di stasiun "
                                        f"{num(out.deck.stations[k], 2)} m."))
    if gone := [name for name in rules.excluded if name not in out.tables.stages]:
        found.append(warning(PRECAMBER, f"Stage yang tidak ikut precamber tidak ada lagi di jadwal: {joined(gone)}. Pilih ulang stage-nya."))
    for g in out.closures:
        if g.largest > rules.closure_gap + 1e-9:
            found.append(warning(g.cast.title, f"Selisih elevasi kedua ujungnya {mm(g.largest)} mm selama beton basah closure bekerja, lebih dari "
                                               f"{mm(rules.closure_gap)} mm. Sebelum dicor {mm(np.abs(g.before).max())} mm."))
    known = {c.key: c for c in out.casts}
    if empty := [c for c in out.casts if c.key not in rules.equipment]:
        found.append(warning(SETTING, f"Equipment deflection {len(empty)} dari {len(out.casts)} pengecoran belum diisi, jadi dihitung 0."))
    if gone := [key for key in rules.equipment if key not in known]:
        found.append(warning(SETTING, f"Equipment deflection untuk {joined(gone)} tidak dipakai, karena bagiannya tidak ada lagi."))
    if up := [known[key].title for key, value in rules.equipment.items() if value > 0 and key in known]:
        found.append(warning(SETTING, f"Equipment deflection {joined(up)} positif, artinya alatnya naik. Turun ditulis negatif."))
    return found


def compute(project: Project, sections: DeckSections, model: BridgeModel, response: Response) -> Precamber:
    """``response`` harus dari analisis ``model`` yang sama."""
    if response.nodes != tuple(deck_nodes(model)) or len(response.movements) != len(model.stages):
        raise ValueError("hasil analisisnya bukan dari model ini")
    rules, deck, first = project.precamber, Deck(project, sections, model), first_stages(model)
    t = tables(currents(response.movements), response.nodes, [s.name for s in model.stages], rules.excluded)
    found = casts(project, sections, model)
    settings, gaps = _settings(deck, t, response.movements, found, first, rules.equipment)
    works = tuple(tuple(dict.fromkeys(map(_work, s.events))) for s in model.stages)
    out = Precamber(deck, t, works, found, settings, gaps)
    out.issues = _issues(project, out)
    return out


def by_weight(found: Sequence[Cast], deflection: float, weight: float) -> dict[str, float]:
    """Equipment deflection setiap pengecoran, sebanding beratnya, dari satu uji beban: ``deflection`` m akibat ``weight`` kN."""
    if weight <= 0:
        raise ValueError("berat uji beban harus lebih besar dari 0")
    return {c.key: round(deflection * c.weight / weight, 4) for c in found}
