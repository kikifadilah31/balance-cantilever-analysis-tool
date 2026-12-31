"""Mencari jumlah tendon bawah dan tebal web terkecil yang tegangannya masih memenuhi batas.

Gaya setiap desain yang dicoba ditaksir dari hasil analisis desain yang terakhir (:mod:`bcat.analysis.estimate`), lalu dicek
dengan cek yang sama seperti hasil analisis (:mod:`bcat.analysis.check`). Modul ini tidak menjalankan program analisis;
sesudah usulannya dianalisis, hasilnya diberikan lewat :meth:`Search.learn` dan pencarian diulang dari sana.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal, NamedTuple

import numpy as np

from bcat.analysis.check import Checked, Finding, Kind, Stressed, check_ends, duct_share, stressed_ends
from bcat.analysis.deck import EndStress, combination_factors
from bcat.analysis.estimate import Estimator, NotAlike
from bcat.analysis.forces import ENDS, ModelForces, deck_elements
from bcat.analysis.limits import STATES, State, limits
from bcat.analysis.web_shear import UltimateShear, ultimate_in, web_for_ducts
from bcat.fem.model import BridgeModel, TaperedSection
from bcat.loads.combine import Combined
from bcat.fem.superstructure import deck_stations
from bcat.project.model import Project, StressChecks
from bcat.segmentation.issues import num
from bcat.segmentation.layout import build_layout
from bcat.segmentation.profile import DeckSections
from bcat.segmentation.web_zones import WebZone, set_webs, split_at_tables, web_shares, web_text, web_thickness, web_zones
from bcat.tendon.duct_check import duct_issues
from bcat.tendon.plan import DeckSurface, build_plan, tendon_path
from bcat.tendon.propose_bottom import propose_bottom, use_bottom

THICKEST = 1.2                    # m; web yang perlu lebih tebal dari ini dianggap tidak bisa diatasi tebal web
TRIES = 14                        # desain yang dicoba paling banyak dalam satu pencarian
_PRINCIPAL: tuple[State, ...] = ("stressing", "construction", "erection", "service3_open", "service3")
_SERVICE: tuple[State, ...] = ("service3_open", "service3")
_ULTIMATE = "K"                   # huruf pertama kombinasi Kuat
_WORSE = 0.03                     # MPa per tendon; perubahan yang lebih kecil dianggap bukan akibat tendon itu
_EXCESS, _SAME = 1e-6, 1e-9

Reason = Literal["principal", "shear", "duct", "least"]
Builder = Callable[[Project], Mapping[str, BridgeModel]]


class CannotSearch(ValueError):
    """Sebab pencarian tidak bisa dijalankan, untuk pengguna."""


class _NoRoom(Exception):
    """Tendon bawah sebanyak itu tidak muat di satu bentang."""
    def __init__(self, span: int, reason: str):
        super().__init__(reason)
        self.span, self.reason = span, reason


class Solution(NamedTuple):
    """Satu model yang sudah dianalisis."""
    model: BridgeModel
    forces: ModelForces
    combined: Combined | None


@dataclass(frozen=True)
class Choice:
    """Nilai yang dicari."""
    tendons: tuple[int, ...]      # per web, menurut bentang
    webs: tuple[float, ...]       # m, menurut ruas


@dataclass(frozen=True)
class WebNeed:
    """Tebal web yang diperlukan di satu ujung elemen dek."""
    element: int
    end: str
    station: float
    web: float                    # m, di desain yang dicek
    needs: dict[Reason, float]    # m; tak hingga = tidak bisa diatasi tebal web
    shear: UltimateShear | None
    shear_cause: str = ""

    @property
    def needed(self) -> float:
        return max(self.needs.values(), default=0.0)

    @property
    def reason(self) -> Reason:
        return max(self.needs, key=lambda r: self.needs[r])


@dataclass(frozen=True)
class SpanState:
    """Tegangan yang menentukan jumlah tendon bawah satu bentang."""
    bottom: Finding | None        # tarik serat bawah terbesar di Layan III; kosong bila tidak dicek
    others: dict[tuple[State, Kind, int, str], Finding]           # tekan dan tarik lain yang bisa memburuk bila tendonnya ditambah

    @property
    def stress(self) -> float:
        """Tegangan serat bawah itu, MPa."""
        return self.bottom.fibres[1] if self.bottom else -math.inf

    @property
    def over(self) -> float:
        """Kelebihan tarik serat bawah, MPa. Negatif = masih ada sisa."""
        return self.stress - self.bottom.limit if self.bottom else -math.inf


@dataclass(frozen=True, eq=False)
class Tried:
    """Satu desain yang sudah dicoba."""
    choice: Choice
    project: Project
    models: dict[str, BridgeModel]
    forces: dict[str, ModelForces]
    checked: Checked
    webs: dict[tuple[int, str], WebNeed]
    spans: tuple[SpanState, ...]
    weight: float                 # berat box, kN
    exact: bool                   # gayanya dari program analisis, bukan taksiran


@dataclass(frozen=True)
class Problem:
    """Batas yang masih terlampaui."""
    state: State
    kind: Kind
    worst: Finding
    ranges: tuple[tuple[float, float], ...]
    why: str


@dataclass(frozen=True, eq=False)
class Proposal:
    choice: Choice
    tried: Tried
    settled: bool                 # taksirannya sudah tidak berubah lagi
    refused: dict[int, str]       # bentang yang jumlah tendonnya tidak bisa ditentukan, dan sebabnya
    clashes: dict[int, str]       # bentang yang jumlahnya berkurang, tetapi batas lain masih terlampaui
    problems: tuple[Problem, ...]
    ducts: tuple[str, ...]        # temuan ducting yang belum ada di desain asalnya
    sheared: tuple[WebNeed, ...]  # tempat yang webnya masih kurang tebal untuk geser ultimit, menurut stasiunnya


def _estimators(solved: Mapping[str, Solution]) -> dict[str, Estimator]:
    try:
        return {key: Estimator(s.model, s.forces) for key, s in solved.items()}
    except NotAlike as exc:
        raise CannotSearch(f"Gayanya tidak bisa ditaksir: {exc}.") from None


def deck_weight(model: BridgeModel) -> float:
    """Berat box tanpa kolom, kN."""
    gamma = {m.id: m.gamma for m in model.materials}
    out = 0.0
    for e in deck_elements(model):
        if isinstance(s := model.section(e), TaperedSection):
            out += (float(s.start.properties["area"]) + float(s.end.properties["area"])) / 2 * model.length(e) * gamma[e.material]
    return out


def bottom_counts(project: Project) -> tuple[int, ...]:
    """Jumlah tendon bawah per web di setiap bentang."""
    return tuple(sum(t.slab == "bottom" for t in s.tendons) for s in project.spans)


def _shortage(end: EndStress, states: Sequence[Stressed], checks: StressChecks, spare: float) -> float:
    """Tambahan tebal web supaya principal di semua keadaan memenuhi batasnya, m."""
    out = -math.inf
    for s in states:
        if s.state in _PRINCIPAL:
            allowed = [limits(checks, s.state, fc).principal for fc in s.strengths]
            if None not in allowed:
                out = max(out, end.cut.web_shortage(s.stress, np.array(allowed) - spare, duct_share(checks, s.state)))
    return out


class Search:
    """Pencarian untuk satu desain yang sudah dianalisis.

    ``build`` membuat model dari satu proyek, menurut kunci yang sama dengan ``solved``."""

    def __init__(self, project: Project, solved: Mapping[str, Solution], build: Builder):
        if "" not in solved:
            raise CannotSearch("Model lengkapnya belum dianalisis.")
        self.rules, self.build, self.origin = project.iteration, build, project
        self.layout = build_layout(project)
        self.split = split_at_tables(project, self.layout)
        self.zones: tuple[WebZone, ...] = web_zones(self.split, self.layout)
        self.start = self.last = Choice(bottom_counts(project), tuple(z.now for z in self.zones))
        self.combined = {key: s.combined for key, s in solved.items()}
        self.estimators = _estimators(solved)
        self._exact = {self.start: {key: s.forces for key, s in solved.items()}}
        self._tried: dict[Choice, Tried] = {}

        model, forces, combined = solved[""]
        self.start_forces = forces
        self._places = {(e, end): (float(s), side) for e, row in zip(forces.elements, forces.stations)
                        for end, s, side in zip(ENDS, row, ("after", "before"))}
        #: Bagian setiap ruas di tebal web setiap ujung elemen. Nol semua = pier table.
        self.shares = dict(zip(self._places, web_shares(self.split, self.zones, list(self._places.values()))))
        edges = [p.station for p in project.piers[1:-1]]
        self._span_of = {e: int(np.searchsorted(edges, row.mean())) for e, row in zip(forces.elements, forces.stations)}
        names = [k.nama for k in combined.result.kombinasi if k.dasar.startswith(_ULTIMATE)] if combined else []
        self._ultimate = names, *(combination_factors(model, names, forces) if names else (np.zeros((0, 0)), np.zeros((0, 0))))
        self._old_ducts = self._ducts(project)
        # Nilai yang terbukti gagal di hasil analisis: yang diusulkan harus lebih besar.
        self._failed_tendons, self._failed_webs = [0] * len(project.spans), [0.0] * len(self.zones)

    # --- satu desain --------------------------------------------------------------------------

    def design(self, choice: Choice) -> Project:
        """Proyek dengan nilai itu. Isian yang nilainya tetap tidak disentuh. Tendon yang tidak muat: :class:`CannotSearch`."""
        try:
            return self._design(choice)
        except _NoRoom as problem:
            raise CannotSearch(f"Bentang {span_name(problem.span)}: {problem.reason}") from None

    def _design(self, choice: Choice) -> Project:
        moved = any(abs(a - b) > _SAME for a, b in zip(choice.webs, self.start.webs))
        out = (self.split if moved else self.origin).model_copy(deep=True)
        if moved:
            set_webs(out, self.zones, choice.webs)
        for i, (count, now) in enumerate(zip(choice.tendons, self.start.tendons)):
            if count == now:
                continue
            asked, out.spans[i].bottom_count = out.spans[i].bottom_count, count
            found = propose_bottom(out, i)
            if found.failure:
                raise _NoRoom(i, found.failure)
            use_bottom(out, i, found.tendons)
            if asked is None:                     # kosong = sebanyak yang ada
                out.spans[i].bottom_count = None
        return out

    def _ducts(self, project: Project) -> dict[str, str]:
        """Temuan ducting menurut tendonnya."""
        layout = build_layout(project)
        sections, plan, stations = DeckSections(project, layout), build_plan(project, layout), deck_stations(project, layout)
        surface = DeckSurface(project, sections, stations)
        paths = {t.name: tendon_path(t, surface) for t in plan.tendons}
        return {i.where: i.message for i in duct_issues(project, sections, plan.tendons, paths, stations)}

    def attempt(self, choice: Choice) -> Tried:
        """Desain itu dengan gaya taksirannya, atau gaya hasil analisisnya bila sudah ada."""
        try:
            return self._attempt(choice)
        except _NoRoom as problem:
            raise CannotSearch(f"Bentang {span_name(problem.span)}: {problem.reason}") from None

    def _attempt(self, choice: Choice) -> Tried:
        if choice not in self._tried:
            project, exact = self._design(choice), self._exact.get(choice, {})
            models = {key: m for key, m in self.build(project).items() if key in self.estimators}
            if "" not in models:
                raise CannotSearch("Model dengan nilai itu tidak bisa dibuat.")
            try:
                forces = {key: exact[key] if key in exact else self.estimators[key](m) for key, m in models.items()}
            except NotAlike as exc:
                raise CannotSearch(f"Gayanya tidak bisa ditaksir: {exc}.") from None
            self._tried[choice] = self._examine(choice, project, models, forces, "" in exact)
        return self._tried[choice]

    def _examine(self, choice: Choice, project: Project, models: dict[str, BridgeModel], forces: dict[str, ModelForces],
                 exact: bool) -> Tried:
        checked, webs, sections = Checked(()), dict[tuple[int, str], WebNeed](), DeckSections(project, self.layout)
        for key, model in models.items():
            ends = list(stressed_ends(model, forces[key], self.combined[key], project.checks))
            checked += check_ends(ends, project.checks, key)
            for end, states in ends:
                at = end.element, end.end
                if not end.cut.webs or at not in self._places:
                    continue
                need = self._need(end, states, project.checks, web_thickness(sections, *self._places[at]), ultimate=not key)
                if (other := webs.get(at)) is not None:                          # model lengkap dan kantilever
                    need = replace(other, needs={**other.needs, "principal": max(other.needs["principal"], need.needs["principal"])})
                webs[at] = need
        rows: list[list[Finding]] = [[] for _ in project.spans]
        for f in checked.findings:
            if not f.model and f.limit is not None and f.kind != "principal":
                rows[self._span_of[f.element]].append(f)
        return Tried(choice, project, models, forces, checked, webs, tuple(map(_span_state, rows)), deck_weight(models[""]), exact)

    def _need(self, end: EndStress, states: Sequence[Stressed], checks: StressChecks, web: float, ultimate: bool) -> WebNeed:
        needs: dict[Reason, float] = {"principal": max(web + _shortage(end, states, checks, self.rules.spare), 0.0)}
        shear, cause = None, ""
        if ultimate:
            needs["duct"], (names, staged, static) = web_for_ducts(end.cut), self._ultimate
            if names:
                shear = ultimate_in(end.cut, staged @ end.stage_forces[:, -1] + static @ end.case_forces, web, end.fc)
                needs["shear"], cause = shear.needed, names[shear.row]
        return WebNeed(end.element, end.end, end.station, web, needs, shear, cause)

    def analysed(self, choice: Choice) -> frozenset[str]:
        """Model yang sudah dianalisis untuk desain itu."""
        return frozenset(self._exact.get(choice, {}))

    # --- hasil program analisis -----------------------------------------------------------------

    def learn(self, choice: Choice, solved: Mapping[str, Solution]) -> Tried:
        """Pakai hasil analisis desain itu. Taksiran berikutnya berangkat dari sini, dan nilai yang ternyata gagal tidak
        diusulkan lagi."""
        self._exact.setdefault(choice, {}).update({key: s.forces for key, s in solved.items()})
        self.estimators |= _estimators(solved)
        self.combined |= {key: s.combined for key, s in solved.items()}
        self.last = choice
        self._tried = {c: t for c, t in self._tried.items() if t.exact and c != choice}
        tried = self.attempt(choice)
        for i, state in enumerate(tried.spans):
            if state.over + self.rules.spare > _EXCESS:
                self._failed_tendons[i] = max(self._failed_tendons[i], choice.tendons[i])
        for j, need in enumerate(self.required(tried)):
            if need > choice.webs[j] + _SAME:
                self._failed_webs[j] = max(self._failed_webs[j], choice.webs[j])
        return tried

    # --- pencarian ------------------------------------------------------------------------------

    def solvable(self, need: WebNeed) -> bool:
        """Web yang cukup tebal bisa memenuhi semua syarat di tempat itu."""
        return need.needed <= THICKEST

    def required(self, tried: Tried) -> list[float]:
        """Tebal terkecil setiap ruas di desain itu, m, tanpa pembulatan. Tempat yang tidak bisa diatasi tebal web dilewati."""
        out = [0.0] * len(self.zones)
        for at, need in tried.webs.items():
            for j in np.flatnonzero(self.shares[at] > _SAME):
                out[j] = max(out[j], *(v for v in need.needs.values() if v <= THICKEST), 0.0)
        return out

    def _round(self, zone: int, need: float) -> float:
        """Kelipatan terkecil yang cukup, atau tebal yang sekarang bila lebih kecil dari kelipatan itu."""
        need, step = max(need, self.rules.web_least), self.rules.web_step
        failed, now = self._failed_webs[zone], self.start.webs[zone]
        value = round(math.ceil(round(need / step, 6)) * step, 6)
        while value <= failed + _SAME:
            value = round(value + step, 6)
        return now if need <= now < value and now > failed + _SAME else value

    def _slope(self, tried: Tried, span: int, known: dict[int, Tried]) -> float:
        """Turunnya tarik serat bawah untuk setiap tendon per web yang ditambah, MPa."""
        n, state = tried.choice.tendons[span], tried.spans[span]
        near = sorted((m for m in known if m != n), key=lambda m: abs(m - n))
        for m in near[:1]:
            if (found := (known[m].spans[span].stress - state.stress) / (n - m)) > _WORSE:
                return found
        station = state.bottom.station if state.bottom else 0.0
        props = DeckSections(tried.project, self.layout).at(station).props
        return 2 * tried.project.tendon_force * (1 / props.area + max(props.cb - 0.2, 0.0) * props.cb / props.inertia) / 1000

    def _count(self, tried: Tried, span: int, known: dict[int, Tried], most: float) -> int:
        """Jumlah tendon berikutnya yang dicoba; sama dengan sekarang bila yang lebih sedikit sudah diketahui gagal."""
        n, spare, failed = tried.choice.tendons[span], self.rules.spare, self._failed_tendons[span]
        over = tried.spans[span].over + spare
        if over > _EXCESS or n <= failed:
            enough = [m for m, t in known.items() if m > n and m > failed and t.spans[span].over + spare <= _EXCESS]
            more = max(n + max(1, math.ceil(over / self._slope(tried, span, known) - 0.05)) if over > 0 else n + 1, failed + 1)
            return int(min([more, most, *enough]))
        lacking = max([failed, 0, *(m for m, t in known.items() if m < n and t.spans[span].over + spare > _EXCESS)])
        if n - 1 <= lacking:
            return n
        return max(n - max(1, math.floor(-over / self._slope(tried, span, known))), lacking + 1)

    def propose(self, report: Callable[[str], None] = lambda text: None) -> Proposal:
        """Nilai terkecil menurut taksiran, berangkat dari desain terakhir yang dianalisis."""
        spans = range(len(self.start.tendons))
        known: list[dict[int, Tried]] = [{t.choice.tendons[i]: t for t in self._tried.values() if t.exact} for i in spans]
        most, room, refused = [math.inf] * len(spans), dict[int, str](), dict[int, str]()
        if self.rules.tendons:
            refused = {i: "Belum ada tendon bawah di bentang ini. Buat dulu di halaman Tendon." for i in spans if not self.start.tendons[i]}
        choice, best, settled = self.last, self.attempt(self.last), False
        history: list[Choice] = []
        thinned, returned = set[Choice](), set[Choice]()

        tries = 0
        while tries < TRIES:
            report(f"mencoba tendon bawah {' / '.join(map(str, choice.tendons))}, web "
                   f"{' / '.join(map(web_text, choice.webs))} m")
            try:
                tried = best = self._attempt(choice)
            except _NoRoom as problem:
                i, n = problem.span, choice.tendons[problem.span]
                most[i], room[i] = n - 1, problem.reason
                choice = replace(choice, tendons=_with(choice.tendons, i, n - 1))
                continue                          # belum dihitung sebagai percobaan: hanya letak tendonnya yang dicoba
            tries += 1
            for i in spans:
                known[i][choice.tendons[i]] = tried
            tendons = list(choice.tendons)
            if self.rules.tendons:
                for i in spans:
                    if i not in refused:
                        tendons[i] = self._count(tried, i, known[i], most[i])
            webs = choice.webs
            if self.rules.webs:
                webs = tuple(self._round(j, need) for j, need in enumerate(self.required(tried)))
            if tuple(tendons) != choice.tendons and (back := self._earlier(tuple(tendons), refused)):
                webs = back.webs                  # tebal dari desain yang tendonnya kurang tidak berlaku untuk jumlah ini
            following = Choice(tuple(tendons), webs)
            if following == choice:
                if (fewer := self._fewer(choice, known, refused)) is not None:
                    self._compare(fewer, known)   # satu tendon lebih sedikit, dengan web yang sama
                    continue
                if (thinner := self._thinner(choice, thinned)) is not None:
                    choice = thinner
                    continue
                if (blocked := self._blocked(tried, known, refused, room)):
                    refused |= blocked
                    choice = replace(choice, tendons=tuple(self.start.tendons[i] if i in blocked else n for i, n in enumerate(choice.tendons)))
                    continue
                settled = True
                break
            if following in history and self._enough(self._attempt(following), refused):
                if following in returned:
                    best, settled = self._attempt(following), True
                    break
                returned.add(following)           # sekarang jumlah tendon yang lebih sedikit sudah diketahui gagal
            elif following in history:            # bolak-balik: ambil yang lebih besar dari keduanya
                following = Choice(tuple(map(max, following.tendons, choice.tendons)), tuple(map(max, following.webs, choice.webs)))
                if following == choice:
                    settled = True
                    break
            history.append(choice)
            choice = following
        clashes = {i: text for i, n in enumerate(best.choice.tendons)
                   if i not in refused and n < self.start.tendons[i] and (text := self._clash(best, i, known[i]))}
        return Proposal(best.choice, best, settled, refused, clashes, self.problems(best, {*refused, *clashes}), self.new_ducts(best),
                        self.sheared(best))

    def _enough(self, tried: Tried, refused: Collection[int]) -> bool:
        """Yang dicari memenuhi batasnya di desain itu."""
        spans = [s for i, s in enumerate(tried.spans) if i not in refused] if self.rules.tendons else []
        needs = zip(self.required(tried), tried.choice.webs) if self.rules.webs else ()
        return all(s.over + self.rules.spare <= _EXCESS for s in spans) and all(need <= web + _SAME for need, web in needs)

    def _earlier(self, tendons: tuple[int, ...], refused: Collection[int]) -> Choice | None:
        """Desain paling ringan yang sudah dihitung dengan jumlah tendon itu dan cukup."""
        found = [t for c, t in self._tried.items() if c.tendons == tendons and self._enough(t, refused)]
        return min(found, key=lambda t: t.weight).choice if found else None

    def _fewer(self, choice: Choice, known: list[dict[int, Tried]], refused: Mapping[int, str]) -> Choice | None:
        """Desain dengan satu tendon lebih sedikit di bentang yang belum dicoba dengan web ini; kosong bila sudah semua."""
        if not self.rules.tendons:
            return None
        rows = []
        for i, n in enumerate(choice.tendons):
            before = known[i].get(n - 1)
            checked = before is not None and (before.exact or before.choice.webs == choice.webs)
            rows.append(n - 1 if i not in refused and n - 1 > self._failed_tendons[i] and not checked else n)
        return replace(choice, tendons=tuple(rows)) if tuple(rows) != choice.tendons else None

    def _compare(self, fewer: Choice, known: list[dict[int, Tried]]) -> None:
        tried = self._attempt(fewer)
        for i, n in enumerate(fewer.tendons):
            if n not in known[i] or not known[i][n].exact:
                known[i][n] = tried

    def _thinner(self, choice: Choice, done: set[Choice]) -> Choice | None:
        """Desain dengan web satu kelipatan lebih tipis di ruas yang ternyata masih cukup; kosong bila tidak ada.

        :meth:`required` menganggap gaya dan luas penampangnya tetap, padahal web yang lebih tipis juga lebih tertekan
        prategangnya. Jadi kelipatan di bawah usulan dicoba langsung."""
        if not self.rules.webs or choice in done:
            return None
        done.add(choice)
        least = [max(self.rules.web_least, failed + _SAME) for failed in self._failed_webs]
        lower = [round(w - self.rules.web_step, 6) for w in choice.webs]
        webs = tuple(low if low >= bound - _SAME else w for w, low, bound in zip(choice.webs, lower, least))
        if webs == choice.webs:
            return None
        needs = self.required(self._attempt(replace(choice, webs=webs)))
        kept = tuple(low if low < w and need <= low + _SAME else w for w, low, need in zip(choice.webs, webs, needs))
        return replace(choice, webs=kept) if kept != choice.webs else None

    def _blocked(self, tried: Tried, known: list[dict[int, Tried]], refused: Mapping[int, str], room: Mapping[int, str]) -> dict[int, str]:
        """Bentang yang tidak punya jumlah yang memenuhi semuanya: tidak muat, atau cukup untuk serat bawah tetapi membuat
        batas lain terlampaui."""
        out: dict[int, str] = {}
        if not self.rules.tendons:
            return out
        for i, n in enumerate(tried.choice.tendons):
            state = tried.spans[i]
            if i in refused:
                continue
            if i in room and state.over + self.rules.spare > _EXCESS:
                out[i] = (f"Dengan {n} per web tarik serat bawahnya masih {num(state.stress, 2)} MPa, dan yang lebih banyak "
                          f"tidak muat. {room[i]}")
            elif n > self.start.tendons[i] and (text := self._clash(tried, i, known[i])):
                out[i] = text
        return out

    def _clash(self, tried: Tried, span: int, known: Mapping[int, Tried]) -> str:
        """Batas lain yang terlampaui karena tendon bawah sebanyak itu; kosong bila tidak ada."""
        n, others = tried.choice.tendons[span], tried.spans[span].others
        fewer = max((m for m in known if m < n), default=None)
        if fewer is None:
            return ""
        before = known[fewer].spans[span].others
        worse = [f for at, f in others.items()
                 if f.reserve < -_EXCESS and at in before and (f.demand - before[at].demand) / (n - fewer) > _WORSE]
        if not worse:
            return ""
        f = min(worse, key=lambda f: f.reserve)
        return (f"Serat bawahnya perlu {n} per web, tetapi {'tekan' if f.kind == 'compression' else 'tarik'} di sta "
                f"{num(f.station, 1)} lalu {num(f.value, 2)} MPa, batasnya {num(f.bound, 2)} MPa ({STATES[f.state][0]}).")

    # --- yang tersisa ---------------------------------------------------------------------------

    def new_ducts(self, tried: Tried) -> tuple[str, ...]:
        return tuple(f"{where}: {message}" for where, message in self._ducts(tried.project).items() if where not in self._old_ducts)

    def sheared(self, tried: Tried) -> tuple[WebNeed, ...]:
        """Tempat yang webnya kurang tebal untuk geser ultimit."""
        return tuple(sorted((n for n in tried.webs.values() if n.needs.get("shear", 0.0) > n.web + 1e-6), key=lambda n: n.station))

    def problems(self, tried: Tried, noted: Collection[int] = ()) -> tuple[Problem, ...]:
        """Batas tegangan yang masih terlampaui di desain itu, dan sebabnya tidak hilang. ``noted``: bentang yang jumlah tendon
        bawahnya sudah punya catatan sendiri."""
        out = []
        for state in STATES:
            for kind in ("compression", "tension", "principal"):
                if ranges := tried.checked.exceeded(state, kind):
                    worst = tried.checked.worst(state, kind)
                    out.append(Problem(state, kind, worst, tuple(ranges), self._why(tried, worst, noted)))
        return tuple(out)

    def _why(self, tried: Tried, worst: Finding, noted: Collection[int]) -> str:
        at, span = (worst.element, worst.end), self._span_of[worst.element]
        if worst.kind == "principal":
            if at not in self.shares or not (self.shares[at] > _SAME).any():
                return "Tempatnya di pier table, yang tebal webnya tidak diubah di sini."
            if at in tried.webs and tried.webs[at].needs["principal"] > THICKEST:
                return "Tarikan lenturnya saja sudah hampir atau lebih besar dari batas, jadi web lebih tebal tidak menolong."
            if not self.rules.webs:
                return "Tebal web tidak dicentang."
            return ("Tebalnya sebagian mengikuti pier table, yang tidak diubah di sini." if self.shares[at].sum() < 1 - 1e-6 else
                    "Tebal web usulannya belum cukup di sini.")
        if worst.fibres and worst.kind == "tension" and worst.fibres[0] > worst.fibres[1]:
            if self._in_arm(worst.station):
                return "Yang tertarik serat atas, jadi yang diperlukan tendon kantilever lebih banyak atau perubahan di pier, bukan tendon bawah."
            return "Yang tertarik serat atas di luar lengan kantilever, jadi tendon bawah yang lebih banyak tidak menolong."
        if worst.state in _SERVICE and span not in noted:
            return "Jumlah tendon bawah usulannya belum cukup di sini." if self.rules.tendons else "Tendon bawah tidak dicentang."
        if span in noted:
            return f"Lihat catatan {span_name(span)} di bagian Tendon bawah."
        return "Bukan tarik serat bawah atau principal, jadi tidak dicari di sini."

    def _in_arm(self, station: float) -> bool:
        """Stasiun itu di pier table atau lengan kantilever."""
        return any(b.start - 1e-6 <= station <= b.end + 1e-6 for b in self.layout.blocks if b.kind in ("core", "segment", "arm"))


def _with(row: tuple[int, ...], index: int, value: int) -> tuple[int, ...]:
    return tuple(value if k == index else v for k, v in enumerate(row))


def _span_state(rows: Sequence[Finding]) -> SpanState:
    service = [f for f in rows if f.state in _SERVICE and f.kind == "tension"]
    return SpanState(max(service, key=lambda f: f.fibres[1] - f.limit, default=None),
                     {(f.state, f.kind, f.element, f.end): f for f in rows if not (f.state in _SERVICE and f.kind == "tension")})


def span_name(index: int) -> str:
    return f"S{index + 1:02d}"
