"""Pekerjaan setiap pier dan closure, disusun pada satu garis waktu lalu dibagi menjadi stage.

Setiap pekerjaan mulai setelah pendahulunya selesai. Pekerjaan yang mulai bersamaan menjadi
satu stage, dan lama stage adalah jarak ke stage berikutnya. Pekerjaan berdurasi 0 hari tetap
menjadi stage sendiri, sebelum pekerjaan yang menunggunya.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import groupby
from typing import Literal

from bcat.project.model import MainPier, Project, segment_name
from bcat.segmentation.issues import Issue, warning
from bcat.segmentation.layout import TOL, Layout
from bcat.segmentation.sgcw import sgcw_name
from bcat.tendon.plan import TendonPlan, unanchored

Kind = Literal["pier", "pier_table", "stress", "traveller", "wet", "cast", "traveller_closure", "sgcw", "closure_wet",
               "closure_cast", "closure_stress", "shoring_off", "fixity_off", "dismantle", "barrier", "asphalt", "long_term"]

#: Kode di nama stage. DSH dan DTF usulan, mengikuti pola DTR (PRD T-02 dan T-03).
CODES: dict[str, str] = {
    "pier": "ACT", "pier_table": "ACT", "stress": "SRS", "traveller": "TRV", "wet": "WCT", "cast": "ACT",
    "traveller_closure": "TRV", "sgcw": "ACT", "closure_wet": "WCT", "closure_cast": "ACT", "closure_stress": "SRS",
    "shoring_off": "DSH", "fixity_off": "DTF", "dismantle": "DTR", "barrier": "SDL", "asphalt": "SDL",
    "long_term": "CSH"}
CODE_NAMES = {"ACT": "Elemen atau segmen diaktifkan", "SRS": "Stressing tendon", "TRV": "Traveller maju",
              "WCT": "Beton basah bekerja", "DSH": "Perancah dibongkar", "DTF": "Fiksasi sementara dilepas",
              "DTR": "Traveller dibongkar", "SDL": "Beban mati tambahan dipasang", "CSH": "Rangkak dan susut jangka panjang"}

Moment = tuple[float, int]        # hari, lalu urutan di hari itu


@dataclass(frozen=True)
class Event:
    kind: Kind
    day: float
    order: int                    # urutan di antara pekerjaan yang mulai di hari yang sama
    duration: float
    pier: int | None = None       # indeks di project.piers
    span: int | None = None       # indeks di project.spans
    segment: int | None = None    # 0 = pier table, 1 = SG01 atau SGCW01

    @property
    def code(self) -> str:
        return CODES[self.kind]

    @property
    def end(self) -> Moment:
        return (round(self.day + self.duration, 6), 0) if self.duration > 0 else (self.day, self.order + 1)


@dataclass(frozen=True)
class Stage:
    name: str
    day: float
    duration: float
    events: tuple[Event, ...]


@dataclass
class Schedule:
    stages: list[Stage] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)

    @property
    def events(self) -> list[Event]:
        return [e for s in self.stages for e in s.events]

    @property
    def construction_end(self) -> float:
        """Hari terakhir pelaksanaan, sebelum rangkak dan susut jangka panjang."""
        return self.stages[-1].day if self.stages else 0.0


def closure_steps(project: Project) -> list[list[int]]:
    """Bentang menurut urutan closure-nya; yang serempak dalam satu daftar."""
    last = len(project.spans) - 1
    order = [s.closure_order or min(i, last - i) + 1 for i, s in enumerate(project.spans)]
    return [[i for i, n in enumerate(order) if n == step] for step in sorted(set(order))]


class _Planner:
    def __init__(self, project: Project, layout: Layout, plan: TendonPlan):
        self.project, self.days = project, project.durations
        self.stressed = set(plan.groups)
        self.sgcw: dict[int, int] = {}            # bentang ke jumlah segmen SGCW-nya
        for b in layout.blocks:
            if b.kind == "sgcw" and b.length > TOL:
                self.sgcw[b.span] = self.sgcw.get(b.span, 0) + 1
        self.events: list[Event] = []

    def add(self, kind: Kind, at: Moment, duration: float, **where: int) -> Moment:
        event = Event(kind, *at, duration, **where)
        self.events.append(event)
        return event.end

    def _stress(self, i: int, segment: int, at: Moment, duration: float) -> Moment:
        """Segmen tanpa angkur tidak punya pekerjaan stressing."""
        pier = self.project.piers[i]
        group = f"B{self.project.info.bridge_number}_{pier.code}_PT_{segment_name(segment)}"
        return self.add("stress", at, duration, pier=i, segment=segment) if group in self.stressed else at

    def pier(self, i: int) -> Moment:
        pier, d = self.project.piers[i], self.days
        t = self.add("pier", (pier.start_day, 0), d.pier, pier=i)
        if not isinstance(pier, MainPier):
            return t
        t = self.add("pier_table", t, d.pier_table_cast, pier=i, segment=0)
        t = self._stress(i, 0, t, d.pier_table_stress)
        own = {s.segment: s for s in d.segments}
        for n in range(1, len(pier.segments) + 1):
            days = dict(traveller=d.traveller_first if n == 1 else d.traveller, wet_concrete=d.wet_concrete,
                        cast=d.cast, stress=d.stress)
            if n in own:
                days |= {k: v for k, v in own[n].model_dump(exclude={"segment"}).items() if v is not None}
            t = self.add("traveller", t, days["traveller"], pier=i, segment=n)
            t = self.add("wet", t, days["wet_concrete"], pier=i, segment=n)
            t = self.add("cast", t, days["cast"], pier=i, segment=n)
            t = self._stress(i, n, t, days["stress"])
        return self.add("traveller_closure", t, d.closure_traveller, pier=i)

    def counterweight(self, i: int, at: Moment, ready: Moment) -> Moment:
        """Sekaligus pada ``at``; atau per segmen dari ujung dek, supaya segmen terakhirnya selesai pada ``at``.
        Tidak lebih awal dari ``ready``, saat Side Pier-nya selesai."""
        days, count = self.days.sgcw_segment, self.sgcw[i]
        if days is None or count == 1:
            return self.add("sgcw", at, self.days.sgcw, span=i)
        t = max(ready, (round(at[0] - days * count, 6), 0))
        for n in range(1, count + 1):
            t = self.add("sgcw", t, days, span=i, segment=n)
        return max(at, t)

    def closure(self, i: int, at: Moment, ready: Moment) -> Moment:
        d, rules, name = self.days, self.project.stages, f"B{self.project.info.bridge_number}_PT_S{i + 1:02d}"
        if i in self.sgcw:
            at = self.counterweight(i, at, ready)
        middle = 0 < i < len(self.project.spans) - 1 and d.closure_wet_middle is not None
        at = self.add("closure_wet", at, d.closure_wet_middle if middle else d.closure_wet, span=i)
        at = self.add("closure_cast", at, d.closure_cast, span=i)
        if name in self.stressed:
            at = self.add("closure_stress", at, d.closure_stress, span=i)
        if i in self.sgcw and rules.shoring_release == "stressed":
            at = self.add("shoring_off", at, d.shoring, span=i)
        return at

    def run(self) -> list[Event]:
        piers, d = self.project.piers, self.days
        ready = [self.pier(i) for i in range(len(piers))]
        fixed = {i for i, p in enumerate(piers) if isinstance(p, MainPier) and p.kind == "bearing"}
        done: dict[int, Moment] = {}
        gate: Moment = (0.0, 0)
        for spans in closure_steps(self.project):
            for i in spans:
                done[i] = self.closure(i, max(gate, ready[i], ready[i + 1]), ready[0 if i == 0 else i + 1])
            ends = [done[i] for i in spans]
            for i in sorted(fixed):
                beside = [done[k] for k in (i - 1, i) if k in done]
                if len(beside) >= (1 if self.project.stages.fixity_release == "first" else 2):
                    ends.append(self.add("fixity_off", max(beside), d.fixity, pier=i))
                    fixed.discard(i)
            gate = max(gate, *ends)
        if self.project.stages.shoring_release == "dismantle":
            for i in sorted(self.sgcw):
                self.add("shoring_off", gate, d.dismantle, span=i)
        gate = self.add("dismantle", gate, d.dismantle)
        for work in self.project.loads.dead.works if self.project.loads else ():
            gate = self.add(work, gate, getattr(d, work))
        self.add("long_term", gate, d.long_term)
        return self.events


# --- nama stage ---------------------------------------------------------------------

def _joined(codes: list[str]) -> str:
    """Lebih dari tiga tempat disingkat, supaya nama stage tidak terlalu panjang."""
    return "_".join(codes if len(codes) <= 3 else [codes[0], "DLL"])


#: Objek pekerjaan yang mengenai seluruh jembatan. Rangkak dan susut memakai lamanya.
_AT_END = {"dismantle": "SGCL", "barrier": "BARRIER", "asphalt": "ASPAL"}


def _names(project: Project, events: Iterable[Event]) -> list[tuple[str, str, str]]:
    """``(kode, letak, objek)`` setiap pekerjaan yang berbeda. Letak kosong bila semua pier ikut."""
    last = len(project.spans) - 1
    side, middle = {0, last}, set(range(1, last))
    main = {i for i, p in enumerate(project.piers) if isinstance(p, MainPier)}
    groups: dict[tuple[str, int | None], list[Event]] = {}
    for e in events:
        groups.setdefault((e.kind, e.segment), []).append(e)
    if any(kind == "dismantle" for kind, _ in groups):    # perancah ikut dibongkar bersama traveller
        groups = {k: v for k, v in groups.items() if k[0] != "shoring_off"}
    out = []
    for (kind, segment), items in groups.items():
        code = CODES[kind]
        if items[0].pier is not None:
            piers = {e.pier for e in items}
            everyone = set(range(len(project.piers))) if kind == "pier" else main
            who = "" if piers == everyone else _joined([project.piers[i].code for i in sorted(piers)])
            what = {"pier": "PIER", "traveller_closure": "SGCL", "fixity_off": "FIX"}.get(kind) or segment_name(segment)
        elif items[0].span is not None:
            spans = {e.span for e in items}
            whole = "SS" if spans == side else "MS" if spans == middle else ""
            who = "" if whole else _joined([f"S{i + 1:02d}" for i in sorted(spans)])
            what = {"sgcw": sgcw_name(segment) if segment else "SGSS" if whole else "SGCW", "closure_stress": whole or "SGCL",
                    "shoring_off": whole or "SGCW"}.get(kind) or f"SGCL{whole}"
        else:
            who, what = "", _AT_END.get(kind) or f"{project.durations.long_term:g}DAY"
        out.append((code, who, what))
    return out


def stage_name(project: Project, number: int, count: int, events: Iterable[Event]) -> str:
    """Nama stage ke-``number`` dari ``count`` stage."""
    parts, width = _names(project, events), max(2, len(str(count - 1)))
    if len(parts) == 1:
        words = [w for w in parts[0] if w]
    else:                                         # pier mana saja ada di data stage, supaya namanya pendek
        words = [w for code, _, what in parts[:2] for w in (code, what)] + ["DLL"] * (len(parts) > 2)
    return "_".join([f"{number:0{width}d}", *words])


# --- hasil ----------------------------------------------------------------------------

def _input_issues(project: Project, layout: Layout) -> list[Issue]:
    out = []
    longest = max((len(p.segments) for p in project.piers if isinstance(p, MainPier)), default=0)
    for s in project.durations.segments:
        if s.segment > longest:
            out.append(warning("Durasi", f"{segment_name(s.segment)} tidak ada di pier mana pun."))
    out += [i for p in project.piers if isinstance(p, MainPier) for i in unanchored(p)]
    if project.traveller.weight_kn is None:
        out.append(warning("Traveller", "Beratnya belum diisi, jadi bebannya tidak ada di model."))
    return out


def build_schedule(project: Project, layout: Layout, plan: TendonPlan) -> Schedule:
    """Tata letak dan data tendon harus sudah benar; bila tidak, jadwalnya kosong."""
    out = Schedule()
    if not layout.ready or not plan.ok:
        return out
    out.issues += _input_issues(project, layout)
    events = sorted(_Planner(project, layout, plan).run(), key=lambda e: (e.day, e.order))
    groups = [(at, tuple(items)) for at, items in groupby(events, key=lambda e: (e.day, e.order))]
    for k, ((day, _), items) in enumerate(groups):
        duration = groups[k + 1][0][0] - day if k + 1 < len(groups) else max(e.duration for e in items)
        out.stages.append(Stage(stage_name(project, k, len(groups), items), day, round(duration, 6), items))
    return out
