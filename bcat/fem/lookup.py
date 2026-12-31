"""Peta model: penghubung nama di desain (P2 SG05 kiri) dengan nomor dan group di model analisis, dari kedua arah.

Semuanya dibaca dari model yang dikirim, jadi nomornya selalu sama dengan yang ada di software analisis selama desainnya belum
berubah lagi.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from functools import cached_property
from typing import Literal

from bcat.fem.model import BridgeModel, Group
from bcat.project.model import Project, segment_name
from bcat.segmentation.layout import Layout
from bcat.segmentation.sgcw import sgcw_name
from bcat.stages.plan import Event
from bcat.tendon.plan import DeckTendon

Kind = Literal["segment", "pier_table", "closure", "sgcw", "pier", "bearing"]
#: Sisi lengan dilihat ke stasiun naik.
SIDES = {"DS": "kiri", "US": "kanan"}
CLOSURE, PIER, BEARING = "SGCL", "PIER", "BEARING"
_TOL = 1e-3                       # m; sambungan dua ruas milik keduanya
_KINDS: dict[str, Kind] = {"core": "pier_table", "end": "pier_table", "segment": "segment", "arm": "segment", "closure": "closure",
                           "sgcw": "sgcw"}


@dataclass(frozen=True)
class Part:
    """Satu ruas dek, satu pier, atau bearing satu pier di model."""
    title: str                    # P2 SG05 kiri
    kind: Kind
    segment: str                  # SGPT, SG05, SGCW01, SGCL, PIER, atau BEARING
    group: str                    # group struktur di model
    elements: tuple[int, ...]
    nodes: tuple[int, ...]
    sections: tuple[int, ...]
    pier: str = ""                # P2; kosong untuk closure dan SGCW
    span: str = ""                # S02; hanya untuk closure dan SGCW
    side: Literal["DS", "US", ""] = ""
    start: float | None = None    # stasiun; kosong untuk pier dan bearing
    end: float | None = None
    stages: tuple[str, ...] = ()  # stage dengan pekerjaan di bagian ini
    tendons: tuple[str, ...] = ()               # tendon yang diangkur di sini


@dataclass(frozen=True)
class TendonPlace:
    """Satu tendon di model."""
    name: str
    title: str                    # P2 T07 SG05 kiri
    group: str                    # group beban prategangnya
    start: float                  # stasiun kedua angkurnya
    end: float
    elements: tuple[int, ...]
    stage: str                    # stage penarikannya; kosong bila tidak ada construction stage


@dataclass(frozen=True)
class StagePlace:
    """Yang berubah di awal satu stage."""
    number: int
    name: str
    duration: float               # hari
    day: float                    # hari mulainya di model itu
    parts: tuple[str, ...]        # judul bagian yang dikerjakan
    elements_on: tuple[str, ...]
    boundaries_on: tuple[str, ...]
    boundaries_off: tuple[str, ...]
    loads_on: tuple[str, ...]
    loads_off: tuple[str, ...]


class ModelMap:
    """Peta satu model. ``tendons``: tendon menurut desainnya, untuk letak angkurnya."""

    def __init__(self, project: Project, layout: Layout, tendons: Iterable[DeckTendon], model: BridgeModel):
        self.project, self.model = project, model
        self._blocks = {b.name: b for b in layout.blocks}
        self._placed = {t.name: t for t in tendons}

    # -- bagian ----------------------------------------------------------------------

    @cached_property
    def parts(self) -> list[Part]:
        """Ruas dek menurut stasiun naik, lalu pier dan bearingnya."""
        found = [self._part(g) for g in self.model.groups]
        return sorted(found, key=lambda p: (p.start is None, p.start or 0.0))

    def _part(self, group: Group) -> Part:
        section = {e.id: e.section for e in self.model.elements}
        numbers = dict(group=group.name, elements=group.elements, nodes=group.nodes,
                       sections=tuple(dict.fromkeys(section[e] for e in group.elements)))
        if (block := self._blocks.get(group.name)) is None:
            pier = next(p for p in self.project.piers if group.name.startswith(f"B{self.project.info.bridge_number}_{p.code}_"))
            index = self.project.piers.index(pier)
            if not group.elements:
                return Part(f"Bearing {pier.id}", "bearing", BEARING, pier=pier.id, **numbers)
            return Part(f"Pier {pier.id}", "pier", PIER, pier=pier.id, stages=self._stages(
                lambda e: e.pier == index and e.kind in ("pier", "fixity_off")), **numbers)
        where = dict(start=block.start, end=block.end, side=block.side or "", tendons=self._anchored(group))
        kind = _KINDS[block.kind]
        if block.pier is not None:
            pier, segment = self.project.piers[block.pier], segment_name(block.index)
            side = SIDES[block.side] if block.side else "inti"
            return Part(f"{pier.id} {segment} {side}", kind, segment, pier=pier.id, stages=self._stages(
                lambda e: e.pier == block.pier and e.segment == block.index), **where, **numbers)
        span = f"S{block.span + 1:02d}"
        if kind == "sgcw":
            segment = sgcw_name(block.index)
            return Part(f"{span} {segment}", kind, segment, span=span, stages=self._stages(
                lambda e: e.span == block.span and (e.kind == "shoring_off" or e.kind == "sgcw" and e.segment in (None, block.index))),
                **where, **numbers)
        return Part(f"{span} {CLOSURE}", kind, CLOSURE, span=span, stages=self._stages(
            lambda e: e.span == block.span and e.kind.startswith("closure")
            or e.kind == "traveller_closure" and e.pier in (block.span, block.span + 1)), **where, **numbers)

    def _stages(self, mine) -> tuple[str, ...]:
        return tuple(s.name for s in self.model.stages if any(mine(e) for e in s.events))

    def _anchored(self, group: Group) -> tuple[str, ...]:
        """Tendon yang elemen pertama atau terakhirnya di ruas ini."""
        return tuple(t.name for t in self.model.tendons if not {t.elements[0], t.elements[-1]}.isdisjoint(group.elements))

    @cached_property
    def _of_element(self) -> dict[int, Part]:
        return {e: p for p in self.parts for e in p.elements}

    def part(self, element: int) -> Part | None:
        """Bagian tempat satu elemen berada."""
        return self._of_element.get(element)

    def find(self, *, pier: str = "", segment: str = "", side: str = "", span: str = "", station: float | None = None,
             element: int | None = None, node: int | None = None, section: int | None = None, group: str = "", stage: str = "",
             tendon: str = "") -> list[Part]:
        """Bagian yang cocok dengan semua yang disebut. ``segment="SGPT"`` memuat inti dan kedua tepinya; ``stage``: yang dikerjakan
        di stage itu; ``tendon``: yang dilewati tendon itu."""
        path = set(next((t.elements for t in self.model.tendons if t.name == tendon), ())) if tendon else set()

        def fits(p: Part) -> bool:
            return ((not pier or p.pier == pier) and (not segment or p.segment == segment) and (not side or p.side == side)
                    and (not span or p.span == span) and (not group or p.group == group) and (not stage or stage in p.stages)
                    and (element is None or element in p.elements) and (node is None or node in p.nodes)
                    and (section is None or section in p.sections) and (not tendon or not path.isdisjoint(p.elements))
                    and (station is None or p.start is not None and p.start - _TOL <= station <= p.end + _TOL))
        return [p for p in self.parts if fits(p)]

    # -- tendon ----------------------------------------------------------------------

    @cached_property
    def tendons(self) -> list[TendonPlace]:
        group = {j.tendon: j.group for j in self.model.jacking}
        pulled = {name: s.name for s in self.model.stages for name in s.loads_on}
        out = []
        for t in self.model.tendons:
            placed = self._placed[t.name]
            out.append(TendonPlace(t.name, f"{placed.label} {'kiri' if placed.side == 'L' else 'kanan'}", group[t.name], placed.start,
                                   placed.end, t.elements, pulled.get(group[t.name], "")))
        return out

    # -- stage -----------------------------------------------------------------------

    @cached_property
    def stages(self) -> list[StagePlace]:
        out, day = [], 0.0
        for k, s in enumerate(self.model.stages):
            out.append(StagePlace(k, s.name, s.duration, day, tuple(p.title for p in self.parts if s.name in p.stages), s.elements,
                                  s.boundaries_on, s.boundaries_off, s.loads_on, s.loads_off))
            day += s.duration
        return out

    def events(self, stage: int) -> tuple[Event, ...]:
        return self.model.stages[stage].events

    # -- kombinasi -------------------------------------------------------------------

    @cached_property
    def factors(self) -> dict[str, dict[tuple[str, str], float]]:
        """Setiap kombinasi sampai ke beban asalnya: ``(asal, nama beban) -> faktor``."""
        out: dict[str, dict[tuple[str, str], float]] = {}
        for c in self.model.combinations:         # yang dirujuk selalu lebih dulu
            total: dict[tuple[str, str], float] = {}
            for term in c.terms:
                inner = out[term.name] if term.source == "combination" else {(term.source, term.name): 1.0}
                for load, factor in inner.items():
                    total[load] = total.get(load, 0.0) + factor * term.factor
            out[c.name] = total
        return out
