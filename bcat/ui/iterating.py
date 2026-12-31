"""Pencarian yang sedang dikerjakan di tab Iterasi: usulannya, putaran analisisnya di Civil NX, dan pemakaiannya di desain.

Disimpan di luar halaman, supaya masih ada bila halamannya ditinggalkan. Desain pengguna tidak berubah sampai :func:`use`.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Literal, NamedTuple

from nicegui import run

from bcat.analysis import store
from bcat.analysis.iterate import CannotSearch, Choice, Proposal, Search, Solution, Tried
from bcat.fem.midas.client import MidasError
from bcat.fem.model import BridgeModel
from bcat.project.model import MidasFiles, Project
from bcat.segmentation.web_zones import web_text
from bcat.ui.civil import ACTIVITY, may_close, model_folder, opened
from bcat.ui.results import Results
from bcat.ui.runs import Record, Runner, default_name, details, new_mark, remind, settle_name
from bcat.ui.state import SESSION

log = logging.getLogger(__name__)

OWNER = "iterasi"
#: Putaran analisis paling banyak setiap kali tombolnya ditekan.
ROUNDS = 4
_SUFFIX = "_iterasi"


class Round(NamedTuple):
    number: int
    tried: Tried
    source: str


@dataclass(frozen=True)
class Pick:
    """Satu baris yang bisa dipakai di desain."""
    on: bool
    value: float


@dataclass(eq=False)
class Board:
    """Satu pencarian, dari desain ``base``."""
    base: Project
    search: Search
    start: Tried
    rounds: list[Round]
    proposal: Proposal | None = None
    note: str = ""                                # keadaan terakhir iterasinya
    settled: bool = False                         # usulannya sudah terbukti di semua model
    files: tuple[Choice, MidasFiles] | None = None          # desain yang model lengkapnya terakhir dianalisis, dan letaknya
    complete: Choice | None = None                # desain yang tendon dan reaksinya sudah dibaca juga
    mark: str = field(default_factory=new_mark)   # tanda model-modelnya di Civil NX
    tendons: list[Pick] = field(default_factory=list)
    webs: list[Pick] = field(default_factory=list)
    seen: Tried | None = None                     # hitungan untuk nilai yang akan dipakai
    trouble: str = ""                             # sebab nilai itu tidak bisa dipakai
    used: Project | None = None
    running: bool = False
    stop: bool = False
    lock: Lock = field(default_factory=Lock)      # pencariannya dipakai beberapa utas

    @property
    def state(self) -> Literal["fits", "used", "old"]:
        """Hubungannya dengan desain yang sekarang."""
        if _same(self.base, SESSION.project):
            return "fits"
        return "used" if self.used is not None and _same(self.used, SESSION.project) else "old"

    @property
    def rules_changed(self) -> bool:
        return self.base.iteration != SESSION.project.iteration

    @property
    def picked(self) -> Choice:
        """Nilai yang akan dipakai; baris yang tidak dicentang tetap seperti sekarang."""
        start = self.search.start
        return Choice(tuple(int(p.value) if p.on else now for p, now in zip(self.tendons, start.tendons)),
                      tuple(p.value if p.on else now for p, now in zip(self.webs, start.webs)))

    def put(self, proposal: Proposal) -> None:
        self.proposal = proposal
        start, new = self.search.start, proposal.choice
        self.tendons = [Pick(a != b, b) for a, b in zip(start.tendons, new.tendons)]
        self.webs = [Pick(abs(a - b) > 1e-9, b) for a, b in zip(start.webs, new.webs)]
        self.seen, self.trouble = proposal.tried, ""


class _Bench:
    """Pencarian terakhir, selama proyeknya masih yang sama."""

    def __init__(self) -> None:
        self._kept: tuple[int, Board] | None = None

    @property
    def board(self) -> Board | None:
        return self._kept[1] if self._kept and self._kept[0] == SESSION.generation else None

    @board.setter
    def board(self, value: Board | None) -> None:
        self._kept = value and (SESSION.generation, value)


BENCH = _Bench()


def _same(a: Project, b: Project) -> bool:
    """Desain dan batasnya sama; letak file dan pengaturan pencarian tidak ikut."""
    return a.model_copy(update={"midas": b.midas, "iteration": b.iteration, "info": b.info}) == b


def build_models(project: Project) -> dict[str, BridgeModel]:
    return {key: model for key, (_, model) in Results(project).analysable.items()}


def describe(choice: Choice) -> str:
    return f"tendon bawah {' / '.join(map(str, choice.tendons))}, web {' / '.join(map(web_text, choice.webs))} m"


# --- perkiraan ------------------------------------------------------------------------------------

async def _begin() -> Board:
    ACTIVITY.say("Menyiapkan hitungan dari hasil analisis sekarang", 0.0)
    base, r = SESSION.project, SESSION.results

    def compute() -> Board:
        search = Search(base, {key: Solution(*s) for key, s in r.solved.items()}, build_models)
        start = search.attempt(search.start)
        return Board(base, search, start, [Round(0, start, "Civil NX, desain sekarang")])
    board = BENCH.board = await run.io_bound(compute)
    if missing := [title[:1].lower() + title[1:] for key, (title, _) in r.analysable.items() if key not in r.solved]:
        ACTIVITY.tell(f"Model {', '.join(missing)} belum punya hasil untuk desain ini, jadi tegangannya selama kantilever tidak "
                      "ikut dicek di perkiraan ini.", "error", "warning")
    return board


async def _propose(board: Board, prefix: str = "") -> None:
    count = 0

    def report(text: str) -> None:
        nonlocal count
        count += 1
        ACTIVITY.say(f"{prefix}{text}" if prefix else text[:1].upper() + text[1:], 1 - 0.85 ** count)

    def compute() -> Proposal:
        with board.lock:
            return board.search.propose(report)
    board.put(await run.io_bound(compute))
    SESSION.announce()


async def estimate() -> None:
    """Usulan tanpa Civil NX."""
    board = await _begin()
    await _propose(board)
    if board.proposal.choice == board.search.start:
        ACTIVITY.tell("Nilai yang sekarang sudah yang terkecil menurut perkiraan ini.", "check_circle", "positive")
    else:
        ACTIVITY.tell(f"Usulan: {describe(board.proposal.choice)}.", "check_circle", "positive")


# --- putaran di Civil NX -----------------------------------------------------------------------------

def iteration_name(now: str) -> str:
    """Nama model iterasi untuk desain bernama ``now``; tidak pernah nama yang sedang dipakai desain itu."""
    first = re.sub(rf"{_SUFFIX}(_2)?$", "", now) + _SUFFIX
    return first if now != first else first + "_2"


def _finish(board: Board, note: str, icon: str = "check_circle", color: str = "positive") -> None:
    board.note = note
    ACTIVITY.tell(note, icon, color)


async def iterate() -> None:
    """Analisis usulannya, perbaiki perkiraan dari hasilnya, dan ulangi sampai usulannya tetap."""
    board = BENCH.board
    if board is None or board.proposal is None or board.state != "fits" or board.rules_changed:
        board = await _begin()
        await _propose(board)
    board.stop = False
    if board.proposal.choice == board.search.start:
        _finish(board, "Nilai yang sekarang sudah yang terkecil, jadi tidak ada yang perlu dianalisis lagi.")
        return
    if board.settled:
        _finish(board, "Usulannya sudah tetap, jadi tidak ada yang perlu dianalisis lagi.")
        return
    keys = tuple(SESSION.results.analysable)
    if (folder := await model_folder()) is None:
        return
    now = await opened()
    name = await settle_name(folder, iteration_name(SESSION.project.midas.name or default_name()), keys)
    if name is None or (leave := await may_close(now, folder, "diganti model iterasi")) is None:
        return
    board.running = True
    try:
        await _rounds(board, Runner(now, leave, board.mark), MidasFiles(folder=str(folder), name=name), [key for key in keys if key])
    finally:
        board.running = False
        SESSION.announce()


async def _rounds(board: Board, civil: Runner, files: MidasFiles, others: list[str]) -> None:
    """``others``: model kantilever, dianalisis sekali sesudah usulannya tetap."""
    search, done, whole = board.search, 0, store.model_path(files.folder, files.name, "")
    while True:
        choice = board.proposal.choice
        if choice == search.start:
            _finish(board, "Hasil analisisnya menunjukkan nilai yang sekarang sudah yang terkecil.")
            return
        proven, known = board.files == (choice, files), search.analysed(choice)
        if proven and known.issuperset(others) and board.complete == choice:
            break
        if board.stop:
            _finish(board, f"Dihentikan sesudah putaran {board.rounds[-1].number}. "
                    + ("Usulannya sudah dianalisis, tetapi model kantilevernya belum." if proven else "Usulan terakhir masih perkiraan."),
                    "error", "warning")
            return
        if not proven and done == ROUNDS:
            _finish(board, f"Sesudah {ROUNDS} putaran usulannya masih berubah, jadi usulan terakhir masih perkiraan. Tekan Iterasi dengan "
                    "Civil NX lagi untuk melanjutkan.", "error", "warning")
            return
        r = await run.io_bound(_ready, board, choice, files)
        record = Record(Path(files.folder), files.name, r)
        if not proven:
            done, number = done + 1, board.rounds[-1].number + 1
            tried = await run.io_bound(_solve, board, civil, r, [""], record, choice, f"Putaran {number}, ")
            board.rounds.append(Round(number, tried, "Civil NX"))
            board.files = choice, files
            SESSION.announce()
            await _propose(board, f"Putaran {number} selesai, ")
            continue
        # Usulannya sama dengan yang baru dianalisis: lengkapi hasilnya, lalu buktikan di model kantilever.
        await run.io_bound(_complete, civil, r, record, whole)
        board.complete = choice
        if others:
            await run.io_bound(_solve, board, civil, r, others, record, choice, "")
            await _propose(board, "Model kantilever selesai, ")
    board.settled = True
    if civil.last != whole:
        await run.io_bound(_reopen, civil, whole)
    _finish(board, f"Usulannya sudah tetap sesudah {board.rounds[-1].number} putaran: {describe(choice)}. Modelnya "
            f"{files.name}{store.MODEL_SUFFIX} di folder model.")


def _ready(board: Board, choice: Choice, files: MidasFiles) -> Results:
    """Hitungan desain itu, siap dianalisis."""
    with board.lock:
        project = board.search.design(choice).model_copy(update={"midas": files})
    r = Results(project)
    if r.model is None or (wrong := [i for i in r.model_issues if i.level == "error"]):
        raise CannotSearch(f"Model dengan {describe(choice)} belum bisa dianalisis" + (f": {wrong[0].message}" if r.model is not None else "."))
    return r


def _solve(board: Board, civil: Runner, r: Results, keys: list[str], record: Record, choice: Choice, prefix: str) -> Tried:
    """Analisis model-model itu, lalu beri tahu pencariannya."""
    found, folder, name = {}, Path(r.project.midas.folder), r.project.midas.name
    for k, key in enumerate(keys):
        def say(text: str, share: float, k: int = k) -> None:
            ACTIVITY.say(f"{prefix}{text[:1].lower()}{text[1:]}" if prefix else text, (k + share) / len(keys))
        forces = civil.solve(r, key, record, store.model_path(folder, name, key), say)
        if key:
            details(civil.api, r, key, forces, record)
        title, model = r.analysable[key]
        found[key] = Solution(model, forces, r.combined_in(key))
        ACTIVITY.tell(f"{prefix}{title[:1].lower() + title[1:] if prefix else title}: selesai, {describe(choice)}.", "check_circle", "positive")
    with board.lock:
        return board.search.learn(choice, found)


def _complete(civil: Runner, r: Results, record: Record, path: Path) -> None:
    """Tegangan pembanding, tendon, reaksi, dan perpindahan model lengkap."""
    if civil.last != path:                        # dianalisis sebelum iterasinya dihentikan
        ACTIVITY.say(f"Membuka {path.name} di Civil NX")
        civil.open(path)
    civil.check()
    details(civil.api, r, "", record.found.models[""], record)


def _reopen(civil: Runner, path: Path) -> None:
    """Model lengkap yang tetap terbuka sesudahnya, seperti di tab Analisis."""
    ACTIVITY.say(f"Membuka {path.name} di Civil NX")
    try:
        civil.open(path)
    except MidasError as exc:
        ACTIVITY.tell(f"{path.name} tidak terbuka lagi di Civil NX. {exc}", "error", "warning")


# --- pemakaian ---------------------------------------------------------------------------------------

async def look(board: Board, update: Callable[[], None]) -> None:
    """Hitungan untuk nilai yang akan dipakai, bila berbeda dari usulannya."""
    choice, board.trouble = board.picked, ""
    if board.seen is not None and board.seen.choice == choice:
        update()
        return

    def compute() -> Tried | None:
        with board.lock:
            return board.search.attempt(choice) if board.picked == choice else None      # sudah diganti lagi saat menunggu
    board.seen = None
    update()
    try:
        found, trouble = await run.io_bound(compute), ""
    except CannotSearch as exc:
        found, trouble = None, str(exc)
    except Exception as exc:
        log.exception("nilai yang dipakai tidak bisa dihitung")
        found, trouble = None, f"Nilai ini tidak bisa dihitung. {exc}"
    if (found is not None or trouble) and board.picked == choice:
        board.seen, board.trouble = found, trouble
        update()


def analysed(board: Board, choice: Choice) -> bool:
    """Hasil Civil NX untuk nilai itu masih tersimpan, jadi langsung tampil bila dipakai."""
    return board.files is not None and board.files[0] == choice


async def use(board: Board) -> None:
    """Pakai nilai yang dicentang di desain, sebagai satu perubahan yang bisa di-Undo."""
    ACTIVITY.say("Memakai nilainya di desain", 0.0)
    before, choice = SESSION.project, board.picked
    known = analysed(board, choice)

    def compute() -> tuple[Project, Results]:
        with board.lock:
            new = board.search.design(choice)
        files = board.files[1] if known else before.midas
        new = Project.model_validate(new.model_copy(update={"midas": files, "iteration": before.iteration, "info": before.info}).model_dump())
        return new, Results(new).prepared()
    new, results = await run.io_bound(compute)
    if SESSION.project is not before:
        raise CannotSearch("Desainnya diubah saat nilainya sedang dipakai, jadi tidak ada yang diganti. Coba lagi.")
    board.used = new
    SESSION.adopt(new, results)
    ACTIVITY.tell(f"Dipakai di desain: {describe(choice)}. " + ("Hasil analisisnya langsung tampil di semua tab." if known else
                  "Nilai ini belum dianalisis, jadi jalankan analisis lagi di tab Analisis."), "check_circle", "positive")
    ACTIVITY.tell("Undo mengembalikan desain" + (" dan hasil yang lama." if known else " yang lama."))
    remind()
