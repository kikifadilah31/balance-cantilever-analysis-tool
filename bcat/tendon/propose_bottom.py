"""Usulan tendon bawah satu bentang, dari jumlahnya saja.

Tendon terpendek diangkur satu segmen sebelum ujung lengan, dan berikutnya makin panjang ke arah
pier. Satu per segmen selama semuanya tetap di luar seperlima lengan yang paling dekat ke pier;
bila tidak, dua per segmen dengan Angkur 1 dan 2.

Yang terpendek paling dekat ke web, jadi saat tendon yang lebih panjang berbelok ke angkurnya,
tendon di antaranya sudah berakhir. Dengan alasan yang sama, bila dibuat dua baris, tendon yang
pendek ada di baris atas. Setiap susunan diperiksa dengan cek ducting yang sama seperti di
halaman Tendon (:mod:`bcat.tendon.duct_check`), dan yang punya temuan tidak ditawarkan.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import numpy as np

from bcat.fem.superstructure import deck_stations
from bcat.project.model import DECK_END, MainPier, Project, SpanTendon, segment_name
from bcat.segmentation.issues import num
from bcat.segmentation.layout import TOL, Layout, build_layout
from bcat.segmentation.profile import DeckSections, Section, web_face
from bcat.tendon.duct_check import DuctIssue, duct_issues
from bcat.tendon.plan import DeckSurface, DeckTendon, build_plan, keep_stressing, tendon_path
from bcat.tendon.propose import PITCH, PITCH_STEP, _margin

#: Bagian lengan di dekat pier yang dihindari selama satu tendon per segmen masih cukup.
NEAR_PIER = 0.20
#: Angkur otomatis: jarak Angkur 1 dari muka web, lalu Angkur 2 dari Angkur 1, m.
ANCHOR_GAP, ANCHOR_APART = 0.30, 0.50
#: Tinggi angkur otomatis: sekian di atas pelat bawah di segmen angkurnya, dan paling rendah sekian, m.
ANCHOR_ABOVE, ANCHOR_LOWEST = 0.20, 0.75


class NoRoom(ValueError):
    """Jumlah atau isian yang tidak bisa disusun, beserta sebabnya."""


@dataclass(frozen=True)
class BottomProposal:
    tendons: tuple[SpanTendon, ...] = ()          # dari yang terpendek
    laid: tuple[DeckTendon, ...] = ()             # yang sama di jembatannya, kiri dan kanan
    places: tuple[int, ...] = ()                  # Angkur 1 atau 2 untuk setiap tendon
    pitch: float = 0.0
    rows: int = 0
    failure: str = ""


def bottom_count(project: Project, span: int) -> int:
    """Jumlah per web yang diminta; bila belum diisi, sebanyak yang sudah ada."""
    data = project.spans[span]
    return sum(t.slab == "bottom" for t in data.tendons) if data.bottom_count is None else data.bottom_count


def propose_bottom(project: Project, span: int) -> BottomProposal:
    """Usulan tendon bawah. Tendon bawah yang sudah ada di bentang itu tidak berpengaruh."""
    layout, count = build_layout(project), bottom_count(project, span)
    if not count:
        return BottomProposal(failure="Isi jumlah tendon bawah per web.")
    if not layout.ready:
        return BottomProposal(failure="Tata letak belum benar. Lihat halaman Tata Letak.")
    try:
        return _Slab(project, layout, span, count).solve()
    except NoRoom as problem:
        return BottomProposal(failure=str(problem))


def use_bottom(project: Project, span: int, rows: Sequence[SpanTendon]) -> None:
    """Ganti tendon bawah satu bentang. Tendon atasnya tetap, dan ujung tarik yang sudah dipilih dipertahankan."""
    old = project.spans[span].tendons
    kept = keep_stressing([t for t in old if t.slab == "bottom"], rows)
    project.spans[span].tendons = [*kept, *(t for t in old if t.slab == "top")]


def _segments(project: Project, span: int, count: int) -> list[tuple[str, str]]:
    """Segmen awal dan segmen akhir setiap tendon, dari yang terpendek."""
    data, rules = project.spans[span], project.bottom_rules
    piers = project.piers[span:span + 2]
    arms = [p for p in piers if isinstance(p, MainPier)]
    if not arms or any(not p.segments for p in arms):
        raise NoRoom("Kantilevernya belum dibagi menjadi segmen.")
    if data.bottom_first is not None and (short := [p for p in arms if len(p.segments) < data.bottom_first]):
        raise NoRoom(f"{segment_name(data.bottom_first)} tidak ada di {short[0].id} (sampai {segment_name(len(short[0].segments))}).")
    first = [data.bottom_first or max(len(p.segments) - 1, 1) for p in arms]
    room = min(first)

    def far(pier: MainPier, k: int) -> bool:      # angkurnya di sisi segmen yang menghadap pier
        return pier.root_length + math.fsum(pier.segments[:k - 1]) >= NEAR_PIER * pier.arm_length - TOL
    good = sum(all(far(p, f - j) for p, f in zip(arms, first)) for j in range(room))
    each = rules.per_segment or (1 if count <= good else 2)
    if count > each * room:
        more = " Isi 2 per segmen, atau kurangi jumlahnya." if each == 1 else " Kurangi jumlahnya."
        raise NoRoom(f"Paling banyak {each * room} tendon per web: segmen angkurnya {segment_name(first[0])} sampai "
                     f"{segment_name(first[0] - room + 1)}, {each} per segmen.{more}")
    used = math.ceil(count / each)
    out = []
    for j in range(used):
        names = iter(segment_name(f - j) for f in first)
        start, end = (next(names) if isinstance(p, MainPier) else DECK_END for p in piers)
        here = count - each * (used - 1) if j == 0 else each       # sisanya di segmen pertama
        out += [(start, end)] * here
    return out


class _Slab:
    """Pelat bawah satu bentang: penampangnya di setiap node, dan tendon lain yang lewat di dekatnya."""

    def __init__(self, project: Project, layout: Layout, span: int, count: int):
        self.project, self.layout, self.span, self.rules = project, layout, span, project.bottom_rules
        self.sections = DeckSections(project, layout)
        self.anchors = _segments(project, span, count)
        self.need = project.materials.tendon.duct + project.ducts.spacing
        if self.rules.pitch is not None and self.rules.pitch < self.need - 1e-6:
            raise NoRoom(f"Jarak antar-ducting {num(self.rules.pitch, 3)} m terlalu rapat. Paling kecil {num(self.need, 3)} m, dari "
                         "diameter duct dan jarak bersih di Batas ducting.")
        trial = self._with([SpanTendon(start=a, end=b, y=1.0, z=self.rules.height) for a, b in self.anchors])
        self.stations = deck_stations(trial, layout)
        plan = build_plan(trial, layout)
        if bad := [i for i in plan.issues if i.where.startswith(self._name)]:
            raise NoRoom(bad[0].message)
        #: Letak memanjang setiap tendon, sudah pasti sebelum letak melintangnya dicari.
        self.lines = [t for t in plan.tendons if self._ours(t) and t.side == "R"]
        self.surface = DeckSurface(trial, self.sections, self.stations)
        low, high = min(t.start for t in self.lines), max(t.end for t in self.lines)
        others = [t for t in plan.tendons if not self._ours(t) and t.start < high and t.end > low]
        paths = {t.name: tendon_path(t, self.surface) for t in others}
        self._others = {n: p for n, p in paths.items() if self._near(p)}
        self._neighbours = [t for t in others if t.name in self._others]

    @property
    def _name(self) -> str:
        return f"S{self.span + 1:02d} B"

    def _ours(self, t: DeckTendon) -> bool:
        return t.label.startswith(self._name)

    def _with(self, rows: Sequence[SpanTendon]) -> Project:
        spans = list(self.project.spans)
        spans[self.span] = spans[self.span].model_copy(
            update={"tendons": [*rows, *(t for t in spans[self.span].tendons if t.slab == "top")]})
        return self.project.model_copy(update={"spans": spans})

    def _near(self, path: np.ndarray) -> bool:
        """Lintasannya turun sampai ke dekat pelat bawah."""
        height = path[:, 2] - self.surface.level("bottom", path[:, 0], path[:, 1])
        return float(height.min()) < 2.0

    def _along(self, t: DeckTendon) -> list[Section]:
        """Penampang di bagian lurusnya."""
        found = {}
        for s in self.stations:
            if t.straight[0] - TOL <= s <= t.straight[1] + TOL:
                for section in (self.sections.hollow(s, "before"), self.sections.hollow(s)):     # webnya juga di bagian solid
                    found[id(section)] = section
        return list(found.values())

    # -- letak melintang ------------------------------------------------------------------

    def _row(self, lines: Sequence[DeckTendon], height: float, pitch: float) -> list[float]:
        """y setiap tendon dalam satu baris, dari yang terpendek; berhenti di yang tidak mendapat tempat."""
        limit = self.project.ducts.cover + self.project.materials.tendon.duct / 2 - 1e-6
        out: list[float] = []
        y = math.inf
        for t in lines:
            sections = self._along(t)
            if not out:
                y = math.floor((min(web_face(s.inner, s.dims.depth - height) for s in sections) - self.rules.web_gap) * 100 + 1e-6) / 100
            while y >= self.need / 2 - 1e-6:
                ring = [(_margin(np.array([[y, height - s.dims.depth], [-y, height - s.dims.depth]]), (s.outer, s.inner)) >= limit).all()
                        for s in sections]
                if all(ring):
                    break
                y = round(y - pitch, 3)
            else:
                return out
            out.append(round(y, 3))
            y = round(y - pitch, 3)
        return out

    def _anchor(self, t: DeckTendon, place: int) -> tuple[float, float]:
        """Letak angkur dari as box dan dari sisi bawah box, sama di kedua ujungnya."""
        r = self.rules
        first = r.first_gap if r.first_gap is not None else ANCHOR_GAP
        gap = first if place == 1 else r.second_gap if r.second_gap is not None else first + ANCHOR_APART
        ends = [self.sections.hollow(at, side) for at, inner, side in ((t.start, t.straight[0], "after"), (t.end, t.straight[1], "before"))
                if at != inner]                   # di ujung dek tendon lurus sampai angkurnya
        height = r.first_height if place == 1 else r.second_height
        if height is None:
            height = math.ceil(round(max(ANCHOR_LOWEST, max(s.dims.bottom for s in ends) + ANCHOR_ABOVE) * 20, 6)) / 20
        return round(min(web_face(s.inner, s.dims.depth - height) for s in ends) - gap, 3), height

    def _arrangements(self) -> Iterator[tuple[list[tuple[float, float]], float, int]]:
        """((y, tinggi) setiap tendon, jarak, baris) dari yang disukai: satu baris, lalu dua, dan makin rapat."""
        r, n = self.rules, len(self.lines)
        tightest = math.ceil(round(self.need / PITCH_STEP, 3))
        pitches = [r.pitch] if r.pitch is not None else [
            round(k * PITCH_STEP, 3) for k in range(max(round(PITCH / PITCH_STEP), tightest), tightest - 1, -1)]
        self.most = 0
        for pitch in pitches:
            row = self._row(self.lines, r.height, pitch)
            self.most = max(self.most, len(row))
            if len(row) == n:
                yield [(y, r.height) for y in row], pitch, 1
        upper = round(r.height + math.ceil(round(self.need * 100, 3)) / 100, 3)
        for pitch in pitches:
            for short in range(1, n):             # tendon pendek di baris atas, sesedikit mungkin
                above, below = self._row(self.lines[:short], upper, pitch), self._row(self.lines[short:], r.height, pitch)
                self.most = max(self.most, len(above) + len(below))
                if len(above) < short:
                    break
                if len(below) == n - short:
                    yield [*((y, upper) for y in above), *((y, r.height) for y in below)], pitch, 2
                    break

    def _check(self, rows: Sequence[SpanTendon]) -> tuple[list[DeckTendon], list[DuctIssue]]:
        trial = self._with(rows)
        ours = [t for t in build_plan(trial, self.layout).tendons if self._ours(t)]
        paths = self._others | {t.name: tendon_path(t, self.surface) for t in ours}
        names = {t.name for t in ours}
        found = duct_issues(trial, self.sections, [*self._neighbours, *ours], paths, self.stations)
        return ours, [i for i in found if names.intersection(i.tendons)]

    def solve(self) -> BottomProposal:
        ends = [{place: self._anchor(t, place) for place in (1, 2)} for t in self.lines]
        problem = ""
        for spots, pitch, count in self._arrangements():
            # Dari dua tendon di satu segmen, yang lebih dekat ke web memakai Angkur 1, jadi keduanya tidak bersilangan.
            places = [1 + any(other == own and y2 > y for other, (y2, _) in zip(self.anchors, spots))
                      for own, (y, _) in zip(self.anchors, spots)]
            rows = [SpanTendon(start=a, end=b, y=y, z=z, anchor_y=max(anchor[place][0], 0.01), anchor_z=anchor[place][1])
                    for (a, b), (y, z), anchor, place in zip(self.anchors, spots, ends, places)]
            laid, issues = self._check(rows)
            if not issues:
                return BottomProposal(tuple(rows), tuple(laid), tuple(places), pitch, count)
            problem = problem or f"{issues[0].where}: {issues[0].message}"
        if problem:
            raise NoRoom(f"Susunannya masih punya temuan ducting. {problem} Kurangi jumlahnya, atau ubah letak angkur atau jarak ducting.")
        thin = min(s.dims.bottom for s in self._along(self.lines[0]))
        raise NoRoom(f"Hanya {self.most} dari {len(self.lines)} tendon per web yang mendapat tempat di pelat bawah setebal {num(thin)} m, "
                     "termasuk dengan baris kedua. Kurangi jumlahnya, atau tebalkan pelat bawahnya.")
