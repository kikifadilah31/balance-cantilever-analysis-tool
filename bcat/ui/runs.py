"""Menjalankan satu model di Civil NX dan menyimpan hasilnya, dipakai tab Analisis dan tab Iterasi."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from nicegui import run

from bcat.analysis import control, store
from bcat.analysis.check import check_deck
from bcat.analysis.forces import ModelForces
from bcat.fem.midas import runner, sender
from bcat.fem.midas.client import Midas, MidasError
from bcat.fem.midas.results import read_controls, read_loads, read_response
from bcat.fem.model import BridgeModel
from bcat.loads.combine import Combined
from bcat.project import storage
from bcat.project.model import MidasFiles, StressChecks
from bcat.segmentation.issues import joined
from bcat.ui import files
from bcat.ui.civil import ACTIVITY, Opened, ask, duration
from bcat.ui.results import Results, analysed_combinations
from bcat.ui.state import SESSION

log = logging.getLogger(__name__)


def default_name() -> str:
    return store.clean_name(files.file_name(""))


def new_mark() -> str:
    """Tanda untuk satu pekerjaan, ditulis di keterangan proyek model yang dibuatnya."""
    return f"bcat {uuid.uuid4().hex[:12]}"


# --- yang sudah tersimpan -----------------------------------------------------------------------

def stored(folder: Path, name: str) -> store.Analysis:
    """Hasil yang sudah ada di folder itu; kosong bila belum ada atau rusak."""
    try:
        return store.current(str(folder), name) or store.Analysis()
    except store.StoreError:
        return store.Analysis()


def other_owner(old: store.Analysis) -> str:
    """Peringatan bila hasil itu milik proyek lain."""
    if old.project and SESSION.path and old.project != str(SESSION.path):
        return f"Nama ini dipakai proyek lain, {old.project}. Bila diganti, hasil analisis proyek itu hilang."
    return ""


async def settle_name(folder: Path, name: str, keys: tuple[str, ...]) -> str | None:
    """Nama yang boleh ditulis di ``folder``. Model yang bukan tulisan terakhir aplikasi ini ditanyakan dulu."""
    old = stored(folder, name)
    paths = [store.model_path(folder, name, key) for key in keys]
    changed = [p.name for p in paths if not old.knows(p)]
    why = []
    if changed:
        why.append(f"{joined(changed)} di folder itu bukan tulisan terakhir aplikasi ini: dibuat di tempat lain, atau sudah Anda "
                   "ubah di Civil NX. Bila diganti, isinya hilang.")
    if owner := other_owner(old):
        why.append(owner)
    if not why:
        return name
    other = store.free_name(folder, name, keys)
    answer = await ask("Model dengan nama itu sudah ada", "\n\n".join(why), "Ganti", f"Simpan sebagai {other}")
    return None if answer is None else name if answer == "Ganti" else other


class Record:
    """File hasil yang diisi satu demi satu, supaya yang sudah selesai aman bila berikutnya gagal."""

    def __init__(self, folder: Path, name: str, r: Results):
        old = stored(folder, name)
        self.path = store.result_path(folder, name)
        self.found = replace(old, project=str(SESSION.path or "") or old.project, content=storage.dumps(r.project),
                             models={key: replace(m, combinations=analysed_combinations(old, key))      # sebelum isinya diganti
                                     for key, m in old.models.items() if key in r.analysable})

    def put(self, key: str, forces: ModelForces) -> None:
        self.found = replace(self.found, models={**self.found.models, key: forces})
        store.save(self.found, self.path)

    def wrote(self, path: Path) -> None:
        """Model di ``path`` baru saja ditulis aplikasi ini."""
        self.found = self.found.written(path)
        store.save(self.found, self.path)


# --- satu model ---------------------------------------------------------------------------------

class Runner:
    """Model yang dianalisis berurutan di satu Civil NX.

    ``leave``: pencadang model yang tadi terbuka, dari :func:`~bcat.ui.civil.may_close`. ``mark`` ditulis di setiap model, supaya
    model lain yang dibuka pengguna di tengah jalan tidak ikut ditutup."""

    def __init__(self, now: Opened, leave: Callable[[], None], mark: str):
        self.api, self.mark, self._now, self._leave, self._begun = now.api, mark, now, leave, False
        self.last: Path | None = None             # model yang terakhir ditulis atau dibuka di sini

    def _clear(self) -> None:
        """Kosongkan Civil NX untuk model berikutnya."""
        if self._begun:
            self.check()
            sender.start_new(self.api)
            return
        self._leave()
        if self._now.contents:
            sender.start_new(self.api)
        self._begun = True

    def check(self) -> None:
        """Model yang terbuka masih yang terakhir ditulis di sini."""
        if runner.marked(self.api) != self.mark:
            raise MidasError("Model yang terbuka di Civil NX diganti saat analisis berjalan, jadi analisis berikutnya tidak "
                             "dijalankan. Jalankan lagi.")

    def solve(self, r: Results, key: str, record: Record, path: Path, say: Callable[[str, float], None]) -> ModelForces:
        """Analisis satu model dan simpan gayanya. ``say``: tahap dan bagian yang sudah selesai."""
        title, model = r.analysable[key]
        forces = runner.analyse(self.api, model, r.project.modelling.section_format, path, self.mark, self._clear,
                                lambda text, share: say(f"{title}: {text[:1].lower()}{text[1:]}", share), lambda: record.wrote(path))
        record.put(key, forces)                   # gayanya aman lebih dulu
        self.last = path
        return forces

    def open(self, path: Path) -> None:
        """Buka model yang sudah dianalisis, beserta hasilnya."""
        if self._begun:
            self.check()
        else:
            self._leave()
            self._begun = True
        runner.open_model(self.api, path)
        self.last = path


def details(api: Midas, r: Results, key: str, forces: ModelForces, record: Record, compared: bool = True) -> None:
    """Tabel tegangan Civil NX untuk dibandingkan, lalu tendon, reaksi, dan perpindahan. Bila gagal, gayanya tetap dipakai."""
    title, model = r.analysable[key]
    if compared:
        ACTIVITY.say(f"{title}: membaca tabel tegangan")
        try:
            forces = _controls(api, model, forces, r.combined_in(key), r.project.checks)
            record.put(key, forces)
        except Exception as exc:                  # hanya pemeriksaan
            log.exception("kontrol tegangan gagal")
            ACTIVITY.tell(f"{title}: tegangannya tidak bisa dibandingkan dengan Civil NX. {exc}", "error", "warning")
    if not key:
        ACTIVITY.say(f"{title}: membaca tendon, reaksi, dan perpindahan")
        try:
            response = read_response(api, model)
            record.put(key, replace(forces, response=response))
        except Exception as exc:                  # tab lain tetap bisa dipakai
            log.exception("tendon dan reaksi gagal dibaca")
            ACTIVITY.tell(f"{title}: tendon, reaksi, dan perpindahannya tidak terbaca. {exc}", "error", "warning")
            return
        ACTIVITY.say(f"{title}: membaca reaksi dan perpindahan per beban")
        try:
            record.put(key, replace(forces, response=replace(response, loads=read_loads(api, model, response, forces.cases))))
        except Exception as exc:                  # yang per stage tetap dipakai
            log.exception("reaksi per beban gagal dibaca")
            ACTIVITY.tell(f"{title}: reaksi per beban tidak terbaca, jadi reaksi hanya ada per stage. {exc}", "error", "warning")


def _controls(api: Midas, model: BridgeModel, forces: ModelForces, combined: Combined | None, checks: StressChecks) -> ModelForces:
    """Tambahkan tabel tegangan Civil NX di potongan yang menentukan."""
    wanted = control.wanted(model, forces, combined, check_deck(model, forces, combined, checks))
    return replace(forces, controls=read_controls(api, model, wanted))


def tell_solved(title: str, forces: ModelForces) -> None:
    ACTIVITY.tell(f"{title}: selesai dalam {duration(forces.seconds)}, {len(forces.cases)} load case dan {len(forces.stages)} "
                  "stage terbaca.", "check_circle", "positive")


# --- sesudahnya ---------------------------------------------------------------------------------

async def shown(folder: Path, name: str) -> None:
    """Tampilkan hasil yang baru tersimpan. Tegangannya dihitung di latar lebih dulu."""
    ACTIVITY.say("Menghitung tegangan dan ceknya")
    await run.io_bound(SESSION.results.prepared, MidasFiles(folder=str(folder), name=name))
    SESSION.announce()


def remind() -> None:
    if SESSION.dirty:
        ACTIVITY.tell("Simpan proyeknya, supaya letak folder dan hasil ini diingat.")
