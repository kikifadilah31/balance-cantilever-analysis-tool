"""Hasil hitungan satu keadaan proyek, dihitung sekali saat pertama diminta, dan status halaman."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from copy import copy
from functools import cached_property, lru_cache
from typing import Any, Literal, NamedTuple, TypeVar

import numpy as np

from bcat.analysis import control, store
from bcat.analysis.along import DeckStresses, Picked, combination_loads, readable
from bcat.analysis.check import KINDS, Checked, Finding, check_all
from bcat.analysis.deflection import LiveDeflections, live_deflections
from bcat.analysis.explain import Explained, explain
from bcat.analysis.forces import ModelForces, combination_mark, fingerprint
from bcat.analysis.foundation import Base, FoundationLoads, foundation_loads
from bcat.analysis.limits import STATES
from bcat.analysis.response import LINK_FORCES, Response, boundary_stages
from bcat.analysis.tendon import (WHEN, DeckPrestress, JointCapacity, TendonFinding, check_tendons, deck_prestress, joint_capacity,
                                  weakest)
from bcat.drawing.geometry import BridgeGeometry
from bcat.fem.build import build_model
from bcat.fem.cantilever import Cantilever, build_cantilever
from bcat.fem.lookup import ModelMap
from bcat.fem.midas.mct_writer import mct_issues, name_issues
from bcat.fem.model import BridgeModel
from bcat.fem.stage_check import stage_issues
from bcat.fem.stage_items import active_elements
from bcat.fem.stage_marks import StageMark, stage_marks
from bcat.fem.substructure import STABILIZER
from bcat.fem.superstructure import build_materials, deck_stations
from bcat.loads import combine, seismic, thermal, wind
from bcat.loads.check import (COMBINATION, CONSTRUCTION, SEISMIC, THERMAL, WIND, combination_issues, construction_issues, dead_issues,
                              thermal_issues, traffic_issues, wind_issues)
from bcat.loads.permanent import SUPERIMPOSED
from bcat.loads.traffic import Traffic
from bcat.loads.traffic import compute as compute_traffic
from bcat.precamber import geometry as precamber
from bcat.precamber.geometry import Precamber
from bcat.project import storage
from bcat.project.model import Bearing, MainPier, MidasFiles, PrecamberRules, Project, StressChecks
from bcat.rebar.segments import RebarDesign, problems
from bcat.segmentation.check import ArmCheck, SpanPart, check_arm, span_parts
from bcat.segmentation.issues import Issue, error, joined, num, warning
from bcat.segmentation.layout import Layout, bearing_station, build_layout
from bcat.segmentation.profile import DeckSections
from bcat.segmentation.propose import Proposal, available_length, propose
from bcat.segmentation.section_check import section_issues
from bcat.segmentation.sgcw import SgcwRow, sgcw_issues, sgcw_rows
from bcat.stages.longest import longest_cantilevers
from bcat.stages.plan import Schedule, build_schedule
from bcat.stages.state import StageState, stage_states
from bcat.substructure.check import NO_COLUMN, pier_issues
from bcat.substructure.geometry import on_bearings
from bcat.tendon.capacity import ArmCapacity, check_capacity
from bcat.tendon.duct_check import DuctIssue, duct_issues
from bcat.tendon.plan import DeckSurface, TendonPlan, build_plan, tendon_path, unanchored
from bcat.tendon.propose import Blocking, blocking
from bcat.tendon.propose import Proposal as TendonProposal
from bcat.tendon.propose import propose as propose_tendons
from bcat.tendon.propose_bottom import BottomProposal, propose_bottom
from bcat.ui import rebar_store

log = logging.getLogger(__name__)
T = TypeVar("T")

StatusCode = Literal["ok", "attention", "empty", "error"]


class Status(NamedTuple):
    code: StatusCode
    text: str


def _guard(compute: Callable[[], T], failed: Callable[[str], T]) -> T:
    """Input yang janggal tidak boleh mematikan halaman; galatnya menjadi temuan."""
    try:
        return compute()
    except Exception as exc:
        log.exception("hitungan gagal")
        return failed(f"Tidak bisa dihitung dengan input ini ({exc}).")


def model_key(r: Results, found: Cantilever) -> str:
    """Akhiran nama file model kantilever terpanjang."""
    piers = "" if len(r.cantilevers) == 1 else "_" + "-".join(r.project.piers[i].id for i in found.case.piers)
    return f"_kantilever{piers}{'' if found.case.toward == 'main' else '_sisi-lain'}"


@lru_cache(maxsize=2)
def _kept_marks(content: str) -> dict[str, str]:
    """Sidik kombinasi setiap model menurut desain yang tersimpan bersama hasilnya."""
    if not content:
        return {}
    try:
        return {key: combination_mark(model) for key, (_, model) in Results(storage.loads(content)).analysable.items()}
    except Exception:                             # hanya untuk peringatan
        log.exception("kombinasi di hasil lama tidak terbaca")
        return {}


def analysed_combinations(found: store.Analysis, key: str) -> str | None:
    """Sidik kombinasi di satu model yang dianalisis; ``None`` bila tidak bisa diketahui."""
    mark = found.models[key].combinations
    return _kept_marks(found.content).get(key) if mark is None else mark


#: Tarik bearing yang sudah berarti, kN.
UPLIFT = 1.0
#: Pengecekan reaksi dan bearing menurut kelompok kombinasinya. Beban permanen tidak punya kombinasi sendiri.
CHECKS = {"P": "Permanen", "S": "Layan", "K": "Ultimate", "E": "Ekstrem"}
#: Lembar kerja ekspor reaksi untuk fondasi, sesudah beban permanen.
FOUNDATION_SHEETS = {"S": "LAYAN", "K": "ULTIMATE", "E": "EKSTREM", "A": "ASD"}


class Solved(NamedTuple):
    """Satu model yang hasilnya sesuai desain sekarang."""
    model: BridgeModel
    forces: ModelForces
    combined: combine.Combined | None


class Stresses(NamedTuple):
    """Cek tegangan semua model yang hasilnya masih berlaku."""
    checked: Checked
    compared: list[control.Compared]              # terhadap tabel tegangan Civil NX
    failure: str = ""                             # sebab tegangannya tidak bisa dihitung


class Strands(NamedTuple):
    """Tendon di model lengkap menurut hasil analisis."""
    findings: list[TendonFinding]                 # kosong bila tabel tendonnya belum dibaca
    deck: DeckPrestress
    joints: dict[str, list[JointCapacity]]        # M_kap per pier utama, dengan f_pe hasil analisis


#: Cek terakhir dan yang menentukannya. Disimpan di luar :class:`Results`, supaya perubahan yang tidak menyentuh tegangan
#: tidak menghitungnya lagi.
_last_stresses: tuple[tuple, Stresses] | None = None
#: Tegangan seluruh dek per model, dan gaya yang menghasilkannya.
_last_decks: dict[str, tuple[ModelForces, DeckStresses]] = {}


class Results:
    def __init__(self, project: Project):
        self.project = project
        self._arms: dict[str, ArmCheck] = {}
        self._proposals: dict[str, Proposal] = {}
        self._capacities: dict[str, ArmCapacity] = {}
        self._tendon_proposals: dict[str, TendonProposal] = {}
        self._bottom_proposals: dict[int, BottomProposal] = {}
        self._blocking: dict[str, Blocking | None] = {}
        self._sgcw: dict[int, list[SgcwRow]] = {}
        self._span_parts: dict[int, list[SpanPart]] = {}
        self._combination_loads: dict[str, dict[str, frozenset[tuple[str, str]]]] = {}
        self._strands: tuple[ModelForces, tuple[Strands | None, list[Issue]]] | None = None
        self._live: tuple[ModelForces, tuple[LiveDeflections | None, list[Issue]]] | None = None
        self._maps: dict[str, ModelMap] = {}
        self._precamber: tuple[ModelForces, PrecamberRules, tuple[Precamber | None, list[Issue]]] | None = None

    @cached_property
    def layout(self) -> Layout:
        return _guard(lambda: build_layout(self.project),
                      lambda text: Layout(issues=[error("Tata letak", text)]))

    @cached_property
    def sections(self) -> DeckSections:
        return DeckSections(self.project, self.layout)

    @cached_property
    def section_issues(self) -> list[Issue]:
        return _guard(lambda: section_issues(self.project, self.sections),
                      lambda text: [error("Penampang", text)])

    @cached_property
    def main_piers(self) -> list[MainPier]:
        return [p for p in self.project.piers if isinstance(p, MainPier)]

    def arm(self, pier_id: str) -> ArmCheck:
        if pier_id not in self._arms:
            self._arms[pier_id] = _guard(lambda: check_arm(self.project, pier_id),
                                         lambda text: ArmCheck(issues=[error(pier_id, text)]))
        return self._arms[pier_id]

    def available(self, pier_id: str) -> float | None:
        return _guard(lambda: available_length(self.project, pier_id), lambda text: None)

    def sgcw(self, span: int) -> list[SgcwRow]:
        """Volume dan berat setiap segmen SGCW satu bentang samping, dari ujung dek."""
        if span not in self._sgcw:
            self._sgcw[span] = _guard(lambda: sgcw_rows(self.sections, span), lambda text: [])
        return self._sgcw[span]

    def span_parts(self, span: int) -> list[SpanPart]:
        """Panjang dan berat setiap bagian satu bentang tengah."""
        if span not in self._span_parts:
            self._span_parts[span] = _guard(lambda: span_parts(self.sections, span), lambda text: [])
        return self._span_parts[span]

    @cached_property
    def sgcw_issues(self) -> list[Issue]:
        return _guard(lambda: sgcw_issues(self.project, self.layout), lambda text: [error("SGCW", text)])

    def proposal(self, pier_id: str) -> Proposal:
        if pier_id not in self._proposals:
            self._proposals[pier_id] = _guard(lambda: propose(self.project, pier_id),
                                              lambda text: Proposal(failure=text))
        return self._proposals[pier_id]

    # -- tendon ----------------------------------------------------------------------

    @cached_property
    def tendons(self) -> TendonPlan:
        return _guard(lambda: build_plan(self.project, self.layout),
                      lambda text: TendonPlan(issues=[error("Tendon", text)]))

    @cached_property
    def stations(self) -> list[float]:
        """Stasiun node dek."""
        return deck_stations(self.project, self.layout) if self.layout.ready else []

    @cached_property
    def surface(self) -> DeckSurface:
        return DeckSurface(self.project, self.sections, self.stations)

    @cached_property
    def paths(self) -> dict[str, np.ndarray]:
        """Lintasan setiap tendon menurut namanya."""
        return _guard(lambda: {t.name: tendon_path(t, self.surface) for t in self.tendons.tendons}, lambda text: {})

    @property
    def clashes(self) -> list[DuctIssue]:
        """Temuan ducting yang tempatnya diketahui, kesalahan dulu. Nomornya di halaman = urutannya di sini."""
        return sorted((i for i in self.duct_issues if isinstance(i, DuctIssue)), key=lambda i: i.level != "error")

    @cached_property
    def duct_issues(self) -> list[Issue]:
        return _guard(lambda: duct_issues(self.project, self.sections, self.tendons.tendons, self.paths,
                                          self.stations), lambda text: [error("Tendon", text)])

    def capacity(self, pier_id: str) -> ArmCapacity:
        """M_kap kantilever satu pier di setiap tahap."""
        if pier_id not in self._capacities:
            self._capacities[pier_id] = _guard(lambda: check_capacity(self.project, pier_id, self.arm(pier_id)),
                                               lambda text: ArmCapacity(issues=[error(pier_id, text)]))
        return self._capacities[pier_id]

    def tendon_proposal(self, pier_id: str) -> TendonProposal:
        if pier_id not in self._tendon_proposals:
            self._tendon_proposals[pier_id] = _guard(lambda: propose_tendons(self.project, pier_id),
                                                     lambda text: TendonProposal(failure=text))
        return self._tendon_proposals[pier_id]

    def bottom_proposal(self, span: int) -> BottomProposal:
        """Usulan tendon bawah satu bentang, menurut jumlah yang diisi."""
        if span not in self._bottom_proposals:
            self._bottom_proposals[span] = _guard(lambda: propose_bottom(self.project, span), lambda text: BottomProposal(failure=text))
        return self._bottom_proposals[span]

    def blocking(self, pier_id: str) -> Blocking | None:
        """Tendon atas bentang yang membuat baris atas usulan tidak penuh."""
        if pier_id not in self._blocking:
            self._blocking[pier_id] = _guard(lambda: blocking(self.project, pier_id), lambda text: None)
        return self._blocking[pier_id]

    # -- pier ------------------------------------------------------------------------

    @cached_property
    def pier_issues(self) -> list[Issue]:
        return _guard(lambda: pier_issues(self.project, self.sections), lambda text: [error("Pier", text)])

    # -- stage -----------------------------------------------------------------------

    @cached_property
    def schedule(self) -> Schedule:
        return _guard(lambda: build_schedule(self.project, self.layout, self.tendons),
                      lambda text: Schedule(issues=[error("Stage", text)]))

    @cached_property
    def _stage_issues(self) -> list[Issue]:
        model = self.model
        return _guard(lambda: stage_issues(model), lambda text: [error("Stage", text)]) if model else []

    @property
    def schedule_issues(self) -> list[Issue]:
        """Temuan jadwal, lalu hasil memutar ulang stage di model."""
        out = [*self.schedule.issues, *self._stage_issues]
        if not self.schedule.stages:
            out.append(warning("Stage", "Menunggu tata letak, segmen, dan tendon yang benar."))
        elif self.model is None:
            out.append(warning("Stage", "Belum dicek terhadap model, karena modelnya masih punya kesalahan."))
        elif not self.model.stages:
            out.append(warning("Stage", "Belum ditulis ke model, karena ada pier tanpa kolom."))
        return out

    @cached_property
    def stage_states(self) -> list[StageState]:
        return _guard(lambda: stage_states(self.project, self.layout, self.schedule), lambda text: [])

    @cached_property
    def stage_marks(self) -> list[tuple[StageMark, ...]]:
        """Boundary dan beban di setiap stage model; kosong bila modelnya belum ada."""
        model = self.model
        return _guard(lambda: stage_marks(self.project, model), lambda text: []) if model else []

    @cached_property
    def active_elements(self) -> list[dict[int, str]]:
        """Elemen yang aktif di setiap stage model; kosong bila modelnya belum ada."""
        return active_elements(self.model) if self.model else []

    # -- beban -----------------------------------------------------------------------

    @cached_property
    def deck_width(self) -> float:
        return self.sections.builder.deck_width

    def _load(self, name: str, title: str, compute: Callable[[], Any]) -> tuple[Any, list[Issue]]:
        """Hasil satu kelompok beban; ``None`` bila belum diisi atau tata letaknya belum benar."""
        if getattr(self.project.loads, name, None) is None or not self.layout.ready:
            return None, []
        return _guard(lambda: (compute(), []), lambda text: (None, [error(title, text)]))

    @cached_property
    def _wind(self) -> tuple[wind.Wind | None, list[Issue]]:
        return self._load("wind", WIND, lambda: wind.compute(self.project, self.sections))

    @cached_property
    def _thermal(self) -> tuple[thermal.Thermal | None, list[Issue]]:
        return self._load("thermal", THERMAL, lambda: thermal.compute(self.project, self.sections))

    @cached_property
    def _seismic(self) -> tuple[seismic.Seismic | None, list[Issue]]:
        return self._load("seismic", SEISMIC, lambda: seismic.compute(self.project, self.layout))

    @property
    def wind(self) -> wind.Wind | None:
        return self._wind[0]

    @property
    def thermal(self) -> thermal.Thermal | None:
        return self._thermal[0]

    @property
    def seismic(self) -> seismic.Seismic | None:
        return self._seismic[0]

    @cached_property
    def _traffic(self) -> tuple[Traffic | None, list[Issue]]:
        if self.project.loads is None or not self.layout.ready:
            return None, []
        return _guard(lambda: (compute_traffic(self.project, self.layout), []),
                      lambda text: (None, [error("Lalu lintas", text)]))

    @property
    def traffic(self) -> Traffic | None:
        """Beban lalu lintas per pola; kosong bila beban belum diisi atau tata letaknya belum benar."""
        return self._traffic[0]

    @cached_property
    def load_issues(self) -> list[Issue]:
        loads, (found, failed) = self.project.loads, self._traffic
        if loads is None:
            return []
        return _guard(lambda: [*dead_issues(loads, self.deck_width), *failed,
                               *(traffic_issues(loads, self.deck_width, found) if found else []),
                               *self._wind[1], *wind_issues(loads, self.wind), *self._thermal[1], *thermal_issues(self.project),
                               *self._seismic[1],
                               *(construction_issues(self.project, self._staged) if found else []), *self._cantilevers[1]],
                      lambda text: [error("Pembebanan", text)])

    @cached_property
    def _combined(self) -> tuple[combine.Combined | None, list[Issue]]:
        if (traffic := self.traffic) is None:
            return None, []
        return _guard(lambda: (combine.compute(self.project, traffic), []), lambda text: (None, [error(COMBINATION, text)]))

    @property
    def combined(self) -> combine.Combined | None:
        """Semua kombinasi; kosong bila beban belum diisi atau tata letaknya belum benar."""
        return self._combined[0]

    @cached_property
    def combination_issues(self) -> list[Issue]:
        found, failed = self._combined
        if found is None:
            return failed
        return _guard(lambda: [*combination_issues(self.project.loads, found, self._staged), *self._building[1]],
                      lambda text: [error(COMBINATION, text)])

    @property
    def _staged(self) -> bool:
        """Semua pier punya kolom, jadi construction stage ada di model."""
        return all(p.column for p in self.project.piers)

    # -- masa konstruksi -------------------------------------------------------------

    @cached_property
    def _building(self) -> tuple[combine.Combined | None, list[Issue]]:
        if self.project.loads is None or self.project.loads.construction is None or not self.layout.ready:
            return None, []
        piers = [i for i, p in enumerate(self.project.piers) if isinstance(p, MainPier)]
        return _guard(lambda: (combine.compute_construction(self.project, self.layout, piers), []),
                      lambda text: (None, [error(COMBINATION, text)]))

    @property
    def building(self) -> combine.Combined | None:
        """Kombinasi masa konstruksi; kosong bila bebannya belum diisi atau tata letaknya belum benar."""
        return self._building[0]

    @cached_property
    def _cantilevers(self) -> tuple[list[Cantilever], list[Issue]]:
        def compute() -> tuple[list[Cantilever], list[Issue]]:
            cases = longest_cantilevers(self.project, self.schedule)
            if not cases or self.model is None or not self.model.stages:
                return [], []
            return [build_cantilever(self.model, self.project, self.sections, self.schedule, case) for case in cases], []
        return _guard(compute, lambda text: ([], [error(CONSTRUCTION, text)]))

    @property
    def cantilevers(self) -> list[Cantilever]:
        """Model kantilever terpanjang; kosong bila beban konstruksi belum diisi atau model lengkapnya belum bisa dibuat."""
        return self._cantilevers[0]

    # -- model -----------------------------------------------------------------------

    @cached_property
    def _model(self) -> tuple[BridgeModel | None, list[Issue]]:
        """Model dan yang menghalangi pengirimannya; tanpa model bila datanya belum benar."""
        stops = [i for i in (*self.layout.issues, *self.section_issues, *self.tendons.issues, *self.pier_issues)
                 if i.level == "error"]
        stops += [error(name, "Lengannya belum dibagi menjadi segmen.") for name in self.layout.undivided]
        if stops:
            return None, stops

        def compute() -> tuple[BridgeModel | None, list[Issue]]:
            model = build_model(self.project, self.layout, self.sections, self.tendons, self.schedule)
            return model, [*mct_issues(model, self.project.modelling.section_format),
                           *(warning(p.id, NO_COLUMN) for p in self.project.piers if p.column is None),
                           *(i for p in self.main_piers for i in unanchored(p))]
        return _guard(compute, lambda text: (None, [error("Model", text)]))

    @property
    def model(self) -> BridgeModel | None:
        return self._model[0]

    @cached_property
    def geometry(self) -> BridgeGeometry | None:
        """Bentuk jembatan dari model; tanpa model, tidak ada."""
        return BridgeGeometry(self.project, self.sections, self.model, self.tendons) if self.model else None

    @property
    def model_issues(self) -> list[Issue]:
        return [*self._model[1], *self._stage_issues]

    # -- hasil analisis --------------------------------------------------------------

    @cached_property
    def analysable(self) -> dict[str, tuple[str, BridgeModel]]:
        """Model yang dianalisis menurut akhiran nama filenya: sebutannya dan isinya. Model lengkap lebih dulu."""
        if self.model is None:
            return {}
        return {"": ("Lengkap", self.model)} | {model_key(self, k): (f"Kantilever {k.name}", k.model) for k in self.cantilevers}

    def model_map(self, key: str = "") -> ModelMap:
        """Nama di desain dan nomornya di satu model dari :attr:`analysable`."""
        if key not in self._maps:
            self._maps[key] = ModelMap(self.project, self.layout, self.tendons.tendons, self.analysable[key][1])
        return self._maps[key]

    @cached_property
    def _designs(self) -> dict[str, str]:
        """Sidik setiap model menurut desain sekarang."""
        kind = self.project.modelling.section_format
        return {key: fingerprint(model, kind) for key, (_, model) in self.analysable.items()}

    @property
    def analysis(self) -> store.Analysis | None:
        """Hasil di folder model; kosong bila belum pernah dianalisis. File yang rusak: :class:`~bcat.analysis.store.StoreError`."""
        return store.current(self.project.midas.folder, self.project.midas.name)

    def up_to_date(self, key: str, forces: ModelForces) -> bool:
        """Hasil itu dari desain yang sekarang."""
        return self._designs.get(key) == forces.design

    @cached_property
    def _combination_marks(self) -> dict[str, str]:
        return {key: combination_mark(model) for key, (_, model) in self.analysable.items()}

    @property
    def behind(self) -> dict[str, Literal["design", "combinations"]]:
        """Model yang sudah dianalisis di Civil NX dan isinya berbeda dari desain sekarang: desainnya, atau hanya kombinasinya."""
        try:
            found = self.analysis
        except store.StoreError:
            return {}
        out: dict[str, Literal["design", "combinations"]] = {}
        for key, forces in found.models.items() if found else ():
            if key not in self.analysable:
                continue
            if not self.up_to_date(key, forces):
                out[key] = "design"
            elif analysed_combinations(found, key) not in (None, self._combination_marks[key]):
                out[key] = "combinations"
        return out

    @property
    def reminder(self) -> str:
        """Peringatan bila model di Civil NX perlu dikirim dan dianalisis lagi; kosong bila tidak perlu."""
        behind = self.behind
        if "design" in behind.values():
            part = "Model" if set(behind.values()) == {"design"} and not self.solved else "Sebagian model"
            return (f"{part} yang dianalisis di Civil NX sudah berbeda dari desain sekarang, jadi hasilnya tidak berlaku lagi. "
                    "Kirim dan jalankan analisis lagi.")
        if behind:
            return ("Kombinasi di model Civil NX masih yang lama. Hasil di aplikasi ini sudah memakai kombinasi yang baru, tetapi tabel "
                    "kombinasi di Civil NX belum. Kirim dan jalankan analisis lagi supaya keduanya sama.")
        return ""

    def combined_in(self, key: str) -> combine.Combined | None:
        """Kombinasi yang ditulis di satu model dari :attr:`analysable`."""
        return next((k.combined for k in self.cantilevers if model_key(self, k) == key), None) if key else self.combined

    @property
    def solved(self) -> dict[str, Solved]:
        """Model yang hasil analisisnya sesuai desain sekarang."""
        try:
            found = self.analysis
        except store.StoreError:
            return {}
        return {key: Solved(model, found.models[key], self.combined_in(key)) for key, (_, model) in self.analysable.items()
                if key in found.models and self.up_to_date(key, found.models[key])} if found else {}

    @property
    def stresses(self) -> Stresses | None:
        """Kosong bila belum ada hasil yang sesuai desain sekarang."""
        global _last_stresses
        solved = self.solved
        if not solved:
            return None
        checks = self.project.checks.model_copy(update={"live_deflection": StressChecks().live_deflection})       # tidak mengubah tegangan
        # Gaya dari sidik yang sama berarti modelnya sama, kecuali kombinasinya.
        mark = checks, [(key, id(s.forces), s.model.combinations) for key, s in solved.items()], [s.forces for s in solved.values()]
        if (kept := _last_stresses) is None or kept[0][:2] != mark[:2]:          # bisa diganti utas lain di tengah jalan
            def compute() -> Stresses:
                return Stresses(check_all([(key, *s) for key, s in solved.items()], checks),
                                [c for s in solved.values() for c in control.compare(s.model, s.forces)])
            _last_stresses = kept = mark, _guard(compute, lambda text: Stresses(Checked(()), [], text))
        return kept[1]

    def explain(self, finding: Finding, picked: Picked | None = None) -> Explained:
        """``picked``: keadaan yang dipilih pengguna; kosong = salah satu yang dicek."""
        return explain(*self.solved[finding.model], self.project.checks, finding, picked)

    def deck_stresses(self, key: str) -> DeckStresses:
        """Tegangan di setiap ujung elemen dek satu model, supaya kombinasi dan stage lain langsung bisa digambar."""
        model, forces, _ = self.solved[key]
        if (kept := _last_decks.get(key)) is None or kept[0] is not forces:
            _last_decks[key] = kept = forces, DeckStresses(model, forces)
        return kept[1]

    def combination_loads(self, key: str) -> dict[str, frozenset[tuple[str, str]]]:
        """Beban di setiap kombinasi satu model, sampai ke dalam combo perantaranya."""
        if key not in self._combination_loads:
            self._combination_loads[key] = combination_loads(self.analysable[key][1])
        return self._combination_loads[key]

    @property
    def stress_issues(self) -> list[Issue]:
        """Batas yang terlampaui, satu baris per keadaan dan jenis tegangan."""
        found = self.stresses
        if found is None:
            return []
        if found.failure:
            return [error("Tegangan", found.failure)]
        out = []
        for state, (title, _) in STATES.items():
            for kind, name in KINDS.items():
                if ranges := found.checked.exceeded(state, kind):
                    worst = found.checked.worst(state, kind)
                    where = joined([num(a) if a == b else f"{num(a)}–{num(b)}" for a, b in ranges])
                    out.append(warning(title, f"{name.lower()} sampai {num(worst.value, 2)} MPa, batasnya {num(worst.bound, 2)} MPa. Terlampaui "
                                              f"di sta {where}; terbesar di sta {num(worst.station)} ({worst.cause})."))
        out += found.checked.issues
        if far := [c for c in found.compared if not c.ok]:
            worst = max(far, key=lambda c: c.gap)
            out.append(warning("Kontrol Civil NX", f"tegangan {worst.kind} di elemen {worst.control.element} ujung {worst.control.end} "
                               f"({worst.control.cause}) {num(worst.ours, 2)} MPa di aplikasi ini dan {num(worst.theirs, 2)} MPa di Civil NX. "
                               "Jangan pakai hasilnya sebelum sebabnya diketahui."))
        return out

    @property
    def response(self) -> Response | None:
        """Tendon, reaksi, dan perpindahan model lengkap; kosong bila belum dibaca atau desainnya sudah berubah."""
        whole = self.solved.get("")
        return whole.forces.response if whole else None

    @property
    def strands(self) -> tuple[Strands | None, list[Issue]]:
        """Kosong bila model lengkapnya belum dianalisis, sudah berubah, atau tanpa tendon."""
        whole = self.solved.get("")
        if whole is None or not whole.model.tendons:
            return None, []
        if self._strands is None or self._strands[0] is not whole.forces:
            def compute() -> tuple[Strands | None, list[Issue]]:
                model, forces, _ = whole
                deck = deck_prestress(model, forces, {t.name for t in self.tendons.tendons if t.kind == "cantilever"})
                joints = {p.id: joint_capacity(self.project, model, forces, deck, i, self.arm(p.id))
                          for i, p in enumerate(self.project.piers) if isinstance(p, MainPier)}
                known = forces.response.tendons if forces.response else ()
                return Strands(check_tendons(model, known, self.project.checks), deck, joints), []
            self._strands = whole.forces, _guard(compute, lambda text: (None, [error("Tegangan tendon", text)]))
        return self._strands[1]

    @property
    def strand_issues(self) -> list[Issue]:
        """Batas tendon yang terlampaui, dan M_kap yang tidak cukup lagi bila f_pe-nya dari analisis."""
        found, out = self.strands
        if found is None:
            return out
        out, labels = list(out), {t.name: t.label for t in self.tendons.tendons}
        for when, title in WHEN.items():
            if over := [f for f in found.findings if f.when == when and not f.ok]:
                worst, names = min(over, key=lambda f: f.reserve), list(dict.fromkeys(labels[f.tendon] for f in over))
                where = joined(names if len(names) <= 10 else [*names[:9], f"{len(names) - 9} pasang lain"])
                out.append(warning("Tegangan tendon", f"{title[:1].lower()}{title[1:]} sampai {num(worst.value, 0)} MPa, batasnya "
                                   f"{num(worst.limit, 0)} MPa. Terlampaui di {where}."))
        guess = self.project.prestress.fpe_ratio * self.project.materials.strand.fpu
        for pier, joints in found.joints.items():
            if (low := weakest(joints)) and low.found < 1 - 1e-9:
                out.append(warning(f"M_kap {pier}", f"M_kap/M menjadi {num(low.found, 2)} di {low.name} saat {low.stage}, karena f_pe hasil "
                                   f"analisis di sana {num(low.stress, 0)} MPa dan taksirannya {num(guess, 0)} MPa. Kecilkan f_pe / f_pu di "
                                   "halaman Tendon, atau tambah tendonnya."))
        return out

    @property
    def pier_bases(self) -> list[Base]:
        """Dasar setiap pier yang reaksinya ada di hasil, menurut urutan piernya."""
        model, response, number = self.solved[""].model, self.response, self.project.info.bridge_number
        nodes = {n.id: n for n in model.nodes}
        group = {s.node: s.group for s in (*model.supports, *model.springs)}
        out = []
        for p in self.project.piers:
            for k, node in enumerate(response.supports):
                if group.get(node, "").startswith(f"B{number}_{p.code}_"):
                    n = nodes[node]
                    out.append(Base(p.id, node, k, (n.x, n.y, n.z), model.node_axes.get(node, 0.0)))
        return out

    def through_bearings(self, kind: str) -> np.ndarray | None:
        """``[tempat]``: reaksinya datang lewat bearing, jadi tidak ada bagian dari tendon yang ditarik sebelum bearing dipasang.
        ``kind`` seperti di :data:`bcat.analysis.response.KINDS`."""
        if kind == "links":
            return np.ones(len(self.response.bearings), dtype=bool)
        if kind != "reactions":
            return None
        out, resting = np.zeros(len(self.response.supports), dtype=bool), {p.id for p in self.project.piers if on_bearings(p)}
        out[[b.place for b in self.pier_bases if b.pier in resting]] = True
        return out

    def checked_names(self, group: str, base: bool = False) -> list[str]:
        """Kombinasi satu kelompok yang hasilnya terbaca. ``base``: yang dipakai untuk fondasi."""
        combined, source = self.combined, self.combination_loads("")
        names = [x.name for x in (combined.listed if combined else ()) if x.group == group and readable(source[x.name], self.response.loads)]
        if not base or group != "E":
            return names
        # Gaya gempa untuk kolom sudah dibagi R-nya, jadi fondasi hanya memakai target gempanya sendiri.
        target = {k.nama: k.dimensi.get("target") for k in combined.result.kombinasi} if combined else {}
        return [n for n in names if target[n] in self.base_targets] or names

    @property
    def base_targets(self) -> list[str]:
        """Target gempa untuk fondasi, misalnya PDS."""
        return [t.name for t in self.project.loads.combinations.targets if t.foundation and t.active]

    def foundation(self, early: bool, tendons: bool, groups: dict[str, Sequence[str]] | None = None) -> FoundationLoads:
        """Reaksi dasar pier untuk fondasi. ``early``: sebelum rangkak jangka panjang. ``tendons``: termasuk reaksi akibat tendon di
        pier yang memikul bearing. ``groups``: judul dan kombinasi setiap pengecekan; kosong = semua lembar Excel."""
        if groups is None:
            groups = {title: self.checked_names(key, True) for key, title in FOUNDATION_SHEETS.items()}
        return foundation_loads(self.solved[""].model, self.response.loads, self.pier_bases, groups, early,
                                None if tendons else self.through_bearings("reactions"))

    @property
    def _deflections(self) -> tuple[LiveDeflections | None, list[Issue]]:
        response, ratio = self.response, self.project.checks.live_deflection
        if response is None or response.loads is None or self.traffic is None:
            return None, []
        model, forces, _ = self.solved[""]

        def compute() -> tuple[LiveDeflections, list[Issue]]:
            piers = self.project.piers
            supports = [bearing_station(self.project, i) if on_bearings(p) else p.station for i, p in enumerate(piers)]
            found = live_deflections(model, forces, response, self.traffic, supports, ratio)
            missing = {f"S{k:02d}" for k in range(1, len(piers))} - {s.span for s in found.spans}
            return found, [
                *(warning(f"Lendutan {s.span}", f"akibat beban hidup {num(s.value * 1000, 1)} mm di sta {num(s.station, 2)} "
                          f"({'satu truk' if s.truck else s.load}), batasnya L/{num(ratio)} = {num(s.limit * 1000, 1)} mm dengan L "
                          f"{num(s.length, 1)} m.") for s in found.spans if not s.ok),
                *(warning(f"Lendutan {name}", "belum dicek, karena momen akibat beban hidupnya tidak pernah positif di bentang ini.")
                  for name in sorted(missing))]
        if self._live is None or self._live[0] is not forces:
            self._live = forces, _guard(compute, lambda text: (None, [error("Lendutan beban hidup", text)]))
        return self._live[1]

    @property
    def live_deflections(self) -> LiveDeflections | None:
        """Kosong bila hasil per bebannya belum terbaca atau proyeknya tanpa beban lalu lintas."""
        return self._deflections[0]

    @property
    def deflection_issues(self) -> list[Issue]:
        return self._deflections[1]

    @property
    def _precambers(self) -> tuple[Precamber | None, list[Issue]]:
        whole, rules = self.solved.get(""), self.project.precamber
        if whole is None or whole.forces.response is None or not whole.model.stages:
            return None, []
        if self._precamber is None or self._precamber[0] is not whole.forces or self._precamber[1] != rules:
            def compute() -> tuple[Precamber, list[Issue]]:
                found = precamber.compute(self.project, self.sections, whole.model, whole.forces.response)
                return found, found.issues
            self._precamber = whole.forces, rules, _guard(compute, lambda text: (None, [error(precamber.PRECAMBER, text)]))
        return self._precamber[2]

    @property
    def precamber(self) -> Precamber | None:
        """Kosong bila model lengkapnya belum dianalisis, sudah berubah, atau tanpa construction stage."""
        return self._precambers[0]

    @property
    def precamber_issues(self) -> list[Issue]:
        return self._precambers[1]

    @property
    def rebar(self) -> RebarDesign | None:
        """Tulangan box setiap segmen; kosong bila belum dihitung untuk desain dan isian sekarang."""
        return rebar_store.latest(self)

    @property
    def rebar_issues(self) -> list[Issue]:
        found = self.rebar
        if found is None:
            return []
        frames = {i for i, p in enumerate(self.project.piers) if isinstance(p, MainPier) and p.kind == "twin_wall"}
        return problems(found, {b.name for b in self.layout.blocks if b.kind == "core" and b.pier in frames})

    @property
    def bearing_pull(self) -> np.ndarray:
        """``[stage, bearing]``: gaya vertikal, tarik positif. Kosong selama dek di sebelahnya masih di perancah, karena yang menahan
        dek saat itu perancahnya dan bearingnya boleh terbuka."""
        model, active, number = self.solved[""].model, boundary_stages(self.solved[""].model), self.project.info.bridge_number
        last = len(self.project.piers) - 1
        beside = {self.project.piers[i].id: f"B{number}_S{span + 1:02d}_" for i, span in ((0, 0), (last, last - 1))}
        out = self.response.links[..., LINK_FORCES.index("vertical")].copy()
        for k, name in enumerate(self.bearing_names):
            for group in {p.group for p in model.props if p.group.startswith(beside.get(name.partition(" ")[0], "-"))}:
                out[active[group], k] = np.nan
        return out

    @property
    def bearing_issues(self) -> list[Issue]:
        """Bearing yang tertarik sesudah dek lepas dari perancah. Beban lalu lintas belum termasuk."""
        out = []
        if self.response is None or not self.response.bearings:
            return out
        stages = self.solved[""].forces.stages
        for name, pull in zip(self.bearing_names, self.bearing_pull.T):
            if (pull > UPLIFT).any():
                k = int(np.nanargmax(pull))
                out.append(warning(name, f"tertarik sampai {num(float(pull[k]), 0)} kN di stage {stages[k]}, tanpa beban lalu lintas."))
        return out

    @property
    def support_names(self) -> list[str]:
        """Menurut urutannya di hasil: ``Dasar P2``, ``Perancah sta 3,00``."""
        model, response = self.solved[""].model, self.response
        station = {n.id: n.station for n in model.nodes}
        piers = {f"B{self.project.info.bridge_number}_{p.code}_": p.id for p in self.project.piers}
        group = {s.node: s.group for s in (*model.supports, *model.springs, *model.props)}

        def name(node: int) -> str:
            if pier := next((title for start, title in piers.items() if group[node].startswith(start)), None):
                return f"Dasar {pier}"
            return f"{'Penahan ujung dek' if group[node].endswith(STABILIZER) else 'Perancah'} sta {num(station[node], 2)}"
        names = [name(n) for n in response.supports]
        return [f"{text} ({names[:k + 1].count(text)})" if names.count(text) > 1 else text for k, text in enumerate(names)]

    @property
    def bearing_places(self) -> list[tuple[int, Bearing]]:
        """Pier (urutannya) dan isian setiap bearing, menurut urutannya di model."""
        piers = {p.id: i for i, p in enumerate(self.project.piers)}
        out = []
        for name in self.bearing_names:
            pier, _, number = name.partition(" bearing ")
            out.append((piers[pier], self.project.piers[piers[pier]].bearings[int(number) - 1]))
        return out

    @property
    def bearing_names(self) -> list[str]:
        """Menurut urutannya di model: ``P1 bearing 1``."""
        piers, count = {f"B{self.project.info.bridge_number}_{p.code}_": p.id for p in self.project.piers}, {}
        out = []
        for b in self.solved[""].model.bearings:
            pier = next(name for start, name in piers.items() if b.group.startswith(start))
            count[pier] = count.get(pier, 0) + 1
            out.append(f"{pier} bearing {count[pier]}")
        return out

    @property
    def analysis_issues(self) -> list[Issue]:
        """Semua temuan dari hasil analisis yang sesuai desain sekarang."""
        return [*self.stress_issues, *self.strand_issues, *self.bearing_issues, *self.deflection_issues]

    def prepared(self, files: MidasFiles | None = None) -> Results:
        """Hitungan yang sama dengan hasil analisis di ``files``, dan semua yang diminta halaman sudah selesai.

        Proyek besar butuh beberapa detik. Dikerjakan di latar lebih dulu, supaya aplikasinya tetap menjawab."""
        twin = copy(self)
        if files:
            twin.project = self.project.model_copy(update={"midas": files})
        _ = twin.status
        return twin

    # -- status halaman --------------------------------------------------------------

    @property
    def status(self) -> dict[str, Status]:
        """Kunci = alamat halaman."""
        return {**self._status, "/hasil": self._analysis(), "/tulangan": self._rebar_status(), "/precamber": self._precamber_status(),
                "/pratinjau": self._preview(), "/gambar-laporan": self._deliverables()}    # hasil bertambah tanpa desain berubah

    @cached_property
    def _status(self) -> dict[str, Status]:
        return {"/": self._project(), "/material": self._material(),
                "/tata-letak": self._layout(), "/penampang": self._section(),
                "/segmentasi": self._segmentation(), "/tendon": self._tendon(),
                "/stage": self._stages(), "/pembebanan": self._loads(), "/kombinasi": self._combinations(), "/kirim": self._send()}

    def page_issues(self, route: str) -> list[Issue]:
        """Temuan satu halaman."""
        match route:
            case "/material":
                return name_issues(build_materials(self.project))
            case "/tata-letak":
                return [*self.layout.issues, *(self.pier_issues if self.layout.ok else [])] if self.project.piers else []
            case "/penampang":
                return self.section_issues if self.main_piers else []
            case "/segmentasi":
                return [*(i for p in self.main_piers for i in self.arm(p.id).issues), *self.sgcw_issues]
            case "/tendon":
                capacity = [i for pier in self.main_piers
                            for i in (*(unanchored(pier) if pier.cantilever else []), *self.capacity(pier.id).issues)]
                return [*self.tendons.issues, *self.duct_issues, *capacity]
            case "/stage":
                return self.schedule_issues
            case "/pembebanan":
                return self.load_issues
            case "/kombinasi":
                return self.combination_issues
            case "/kirim":
                return self.model_issues
            case "/hasil":
                return self.analysis_issues
            case "/tulangan":
                return self.rebar_issues
            case "/precamber":
                return self.precamber_issues
        return []

    @property
    def _waiting(self) -> str:
        return "Menunggu segmentasi" if self.layout.ok else "Menunggu tata letak yang benar"

    def _project(self) -> Status:
        name = self.project.info.name.strip()
        return Status("ok", name) if name else Status("attention", "Nama proyek belum diisi")

    def _layout(self) -> Status:
        if not self.project.piers:
            return Status("empty", "Belum ada pier")
        return _from_issues(self.page_issues("/tata-letak"), f"{len(self.project.piers)} pier, dek {num(self.layout.deck_length)} m")

    def _section(self) -> Status:
        if not self.main_piers:
            return Status("empty", "Belum ada pier utama")
        return _from_issues(self.page_issues("/penampang"), "Bentuk penampang sah")

    def _segmentation(self) -> Status:
        if not any(p.segments for p in self.main_piers):
            return Status("empty", "Belum ada segmen")
        arms = [self.arm(p.id) for p in self.main_piers]
        ratios = [r.capacity_ratio for a in arms for r in a.rows if r.capacity_ratio is not None]
        text = f"Terberat {num(max(ratios) * 100, 1)}% kapasitas" if ratios else "Sudah dihitung"
        return _from_issues(self.page_issues("/segmentasi"), text)

    def _tendon(self) -> Status:
        p = self.project
        if not any(x.cantilever for x in self.main_piers) and not any(s.tendons for s in p.spans):
            return Status("empty", "Belum ada tendon")
        if not self.layout.ready:
            return Status("attention", self._waiting)
        return _from_issues(self.page_issues("/tendon"), f"{len(self.tendons.tendons)} tendon")

    def _material(self) -> Status:
        m = self.project.materials
        return _from_issues(self.page_issues("/material"),
                            f"Box f'c {num(m.box.fc)} MPa, tendon {m.tendon.name}")

    def _stages(self) -> Status:
        if not any(p.segments for p in self.main_piers):
            return Status("empty", "Belum ada segmen")
        s = self.schedule
        return _from_issues(self.schedule_issues, f"{len(s.stages)} stage, {num(s.construction_end)} hari")

    def _loads(self) -> Status:
        if self.project.loads is None:
            return Status("empty", "Beban layan belum diisi")
        if self.traffic is None and not self.load_issues:
            return Status("attention", "Menunggu tata letak yang benar")
        more = [words for name, words in (("wind", "angin"), ("thermal", "suhu"), ("seismic", "gempa"), ("construction", "konstruksi"))
                if getattr(self.project.loads, name)]
        parts = [SUPERIMPOSED, f"{len(self.traffic.patterns) if self.traffic else 0} pola lalu lintas", *more]
        return _from_issues(self.load_issues, f"{', '.join(parts[:-1])} dan {parts[-1]}")

    def _combinations(self) -> Status:
        if self.project.loads is None:
            return Status("empty", "Menunggu beban")
        if self.combined is None and not self.combination_issues:
            return Status("attention", "Menunggu tata letak yang benar")
        text = f"{self.combined.result.jumlah} kombinasi" if self.combined else ""
        if self.building and self.building.result.jumlah:
            text += f", {self.building.result.jumlah} masa konstruksi"
        changed = len(self.project.loads.combinations.overrides)
        return _from_issues(self.combination_issues, text + (f", {changed} faktor diganti" if changed else ""))

    def _send(self) -> Status:
        if not self.project.piers:
            return Status("empty", "Belum ada pier")
        if self.layout.ok and self.layout.undivided:
            return Status("attention", self._waiting)
        model = self.model
        return _from_issues(self.model_issues, f"{len(model.elements)} elemen, {len(model.stages)} stage, "
                            f"{len(model.tendons)} tendon" if model else "")

    def _analysis(self) -> Status:
        try:
            found = self.analysis
        except store.StoreError:
            return Status("attention", "File hasil tidak bisa dibaca")
        if found is None or not found.models:
            return Status("empty", "Belum dianalisis")
        if not self.analysable:
            return Status("attention", "Menunggu data yang benar")
        behind = self.behind
        if "design" in behind.values():
            return Status("attention", "Hasil dari desain lama")
        if missing := [key for key in self.analysable if key not in found.models]:
            return Status("attention", f"{len(missing)} model belum dianalisis")
        if behind and not self.analysis_issues:
            return Status("attention", "Kombinasi Civil NX masih lama")
        return _from_issues(self.analysis_issues, "Semua tegangan memenuhi batas")

    def _rebar_status(self) -> Status:
        if not self.solved:
            found = self._analysis()
            return found if found.code == "empty" else Status("attention", "Menunggu analisis yang baru")
        match rebar_store.state(self):
            case "none":
                return Status("empty", "Belum bisa dihitung" if rebar_store.obstacle(self) else "Belum dihitung")
            case "old":
                return Status("attention", "Isian berubah, hitung lagi")
        return _from_issues(self.rebar_issues, "Semua segmen memenuhi")

    def _precamber_status(self) -> Status:
        whole = self.solved.get("")
        if whole is None:
            found = self._analysis()
            return found if found.code == "empty" else Status("attention", "Menunggu analisis yang baru")
        if whole.model.stages and whole.forces.response is None:
            return Status("attention", "Perpindahan belum terbaca")
        if not whole.model.stages:
            return Status("empty", "Model tanpa construction stage")
        text = ""
        if self.precamber:
            rise = 1000 * self.precamber.rise[:, precamber.AXIS]
            text = f"{num(rise.min(), 1)} sampai {num(rise.max(), 1)} mm"
        return _from_issues(self.precamber_issues, text)

    def _preview(self) -> Status:
        if not self.project.piers:
            return Status("empty", "Belum ada pier")
        if self.model is None:
            return Status("attention", "Menunggu segmentasi" if self.layout.ok and self.layout.undivided
                          else "Menunggu data yang benar")
        return Status("ok", "3D, DXF, dan Excel siap")

    def _deliverables(self) -> Status:
        if not self.project.piers:
            return Status("empty", "Belum ada pier")
        if self.model is None:
            return self._preview()
        if self.rebar is None or self.precamber is None:
            return Status("ok", "Bisa dibuat, belum semua bab")
        return Status("ok", "Gambar dan laporan bisa dibuat")


def _from_issues(issues: list[Issue], fine: str) -> Status:
    errors = [i for i in issues if i.level == "error"]
    if errors:
        return Status("error", f"{len(errors)} kesalahan")
    if issues:
        return Status("attention", f"{len(issues)} peringatan")
    return Status("ok", fine)
