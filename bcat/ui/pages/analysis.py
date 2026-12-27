"""Halaman Hasil Analisis: folder model MIDAS, analisis dengan satu tombol, dan hasil yang tersimpan."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from nicegui import run, ui

from bcat.analysis import control, store
from bcat.analysis.check import check_deck
from bcat.analysis.forces import COMPONENTS, ENDS, ModelForces
from bcat.fem.midas import runner, sender
from bcat.fem.midas.client import Midas, MidasError
from bcat.fem.midas.results import read_controls, read_response
from bcat.fem.model import BridgeModel
from bcat.loads.combine import Combined
from bcat.project.model import StressChecks
from bcat.segmentation.issues import joined, warning
from bcat.ui import components as c
from bcat.ui import files
from bcat.ui.civil import ACTIVITY, ask, connect, connection, duration, inside, model_folder, report_area, work
from bcat.ui.pages import reactions, strands, stress
from bcat.ui.state import SESSION

log = logging.getLogger(__name__)
MODELS = {"all": "Lengkap dan kantilever", "full": "Lengkap saja"}
OWNER = "analisis"
#: Cadangan model buatan aplikasi sendiri, ditimpa setiap kali.
OWN_BACKUP = "sebelum_analisis.mct"
MONTHS = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")


def moment(when: datetime) -> str:
    """``26 Des 2026 14.20``."""
    return f"{when.day} {MONTHS[when.month - 1]} {when.year} {when:%H.%M}"


def _default_name() -> str:
    return store.clean_name(files.file_name(""))


def _chosen(state: dict[str, Any]) -> dict[str, tuple[str, BridgeModel]]:
    """Model yang akan dianalisis menurut akhiran nama filenya. Model lengkap terakhir, supaya itu yang tetap terbuka."""
    found = SESSION.results.analysable
    kept = [key for key in found if state["model"] == "all" or not key]
    return {key: found[key] for key in sorted(kept, key=lambda key: not key)}


def _blocked() -> bool:
    return SESSION.results.model is None or any(i.level == "error" for i in SESSION.results.model_issues)


# --- folder ------------------------------------------------------------------------------

def _folder() -> None:
    def typed_folder() -> None:
        text = (folder.value or "").strip().strip('"')
        folder.error = store.folder_problem(text) if text else None
        if folder.error is None:
            SESSION.set_midas(str(Path(text)) if text else "", SESSION.project.midas.name)

    def typed_name() -> None:
        text = (name.value or "").strip()
        name.error = store.name_problem(text) if text else None
        if name.error is None:
            SESSION.set_midas(SESSION.project.midas.folder, text)

    async def pick() -> None:
        if found := await files.pick_folder(SESSION.project.midas.folder or files.suggested_folder()):
            SESSION.set_midas(found, SESSION.project.midas.name)

    def follow() -> None:
        here = SESSION.project.midas
        for field, value in ((folder, here.folder), (name, here.name)):
            if field.error is None and (field.value or "").strip().strip('"') != value:
                field.set_value(value)
        opened.set_enabled(bool(here.folder) and Path(here.folder).is_dir())

    def notes() -> None:
        here = SESSION.project.midas
        if not here.folder:
            ui.label("Belum dipilih. Anda ditanya saat analisis pertama, lalu foldernya diingat di file proyek.").classes("teks-sub")
            return
        problem, cloud = store.folder_problem(here.folder), store.cloud(here.folder)
        found = [warning("Folder tidak bisa dipakai", f"{problem} Pilih folder lain.")] if problem else []
        if cloud:
            found.append(warning(f"Folder ini ada di {cloud}", "setiap analisis menulis ratusan MB, dan semuanya akan diunggah. "
                                 "Sebaiknya pilih folder lain."))
        c.issue_list(found)
        base = here.name or _default_name()
        names = [base + key + store.MODEL_SUFFIX for key in SESSION.results.analysable] + [base + store.SUFFIX]
        if not problem:
            ui.label(f"Isinya: {', '.join(names)}, file analisis dari Civil NX, dan subfolder {store.BACKUP} untuk model lain yang "
                     "diganti saat pengiriman.").classes("teks-bantu")

    with c.card("Folder model", "folder", "Tempat model MIDAS, file analisisnya, dan hasil yang dibaca aplikasi."):
        with ui.row().classes("w-full items-start gap-x-3 gap-y-2"):
            folder = ui.input("Alamat folder", value=SESSION.project.midas.folder, placeholder=files.suggested_folder()
                              or r"D:\Proyek\Jembatan A\MIDAS").props("debounce=600 autocomplete=off spellcheck=false").classes(
                                  "grow min-w-[260px]").mark("folder-model").without_auto_validation()
            name = ui.input("Nama model", value=SESSION.project.midas.name, placeholder=_default_name()).props(
                "debounce=600 autocomplete=off spellcheck=false").classes("w-56").mark("nama-model").without_auto_validation()
        with ui.row().classes("items-center gap-3"):
            if files.can_pick_folder():
                c.button("Pilih folder", "folder_open", pick)
            else:
                ui.label("Di peramban, tempel alamat foldernya dari File Explorer.").classes("teks-bantu")
            opened = c.button("Buka folder", "launch", lambda: files.open_folder(SESSION.project.midas.folder)).mark("buka-folder")
        folder.on_value_change(typed_folder)
        name.on_value_change(typed_name)
        SESSION.listen(folder, follow)
        follow()
        c.live(notes)


# --- menjalankan ---------------------------------------------------------------------------

async def _settle_name(folder: Path, keys: tuple[str, ...]) -> str | None:
    """Nama yang boleh ditulis di ``folder``. Model yang bukan tulisan terakhir aplikasi ini ditanyakan dulu."""
    name = SESSION.project.midas.name or _default_name()
    try:
        old = store.current(str(folder), name) or store.Analysis()
    except store.StoreError:
        old = store.Analysis()
    paths = [store.model_path(folder, name, key) for key in keys]
    changed = [p.name for p in paths if not old.knows(p)]
    mine = str(SESSION.path or "")
    why = []
    if changed:
        why.append(f"{joined(changed)} di folder itu bukan tulisan terakhir aplikasi ini: dibuat di tempat lain, atau sudah Anda "
                   "ubah di Civil NX. Bila diganti, isinya hilang.")
    if old.project and mine and old.project != mine:
        why.append(f"Nama ini dipakai proyek lain, {old.project}. Bila diganti, hasil analisis proyek itu hilang.")
    if why:
        other = store.free_name(folder, name, keys)
        answer = await ask("Model dengan nama itu sudah ada", "\n\n".join(why), "Ganti", f"Simpan sebagai {other}")
        if answer is None:
            return None
        if answer != "Ganti":
            name = other
    SESSION.set_midas(str(folder), name)
    return name


async def _analyse(state: dict[str, Any]) -> None:
    jobs, kind, r = _chosen(state), SESSION.project.modelling.section_format, SESSION.results
    everything = tuple(r.analysable)
    if (folder := await model_folder()) is None:
        return
    ACTIVITY.say("Menghubungi Civil NX")
    api, version, contents = await run.io_bound(connect)
    opened = await run.io_bound(runner.marked, api) if contents else ""
    if (name := await _settle_name(folder, tuple(jobs))) is None:
        return
    saved = None
    if contents:
        saved = folder / store.BACKUP / (OWN_BACKUP if opened else f"civilnx_{datetime.now():%Y%m%d_%H%M%S}.mct")
        if not opened and not await ask(
                "Model di Civil NX tidak kosong",
                f"Model yang terbuka berisi {inside(contents)}. Model itu akan ditutup dan diganti model baru. Cadangannya disimpan "
                f"dulu di {saved}. Perubahan yang belum disimpan di Civil NX hanya ada di cadangan itu.", "Cadangkan dan ganti"):
            return
    target, mine = store.result_path(folder, name), str(SESSION.path or "")
    mark = f"bcat {uuid.uuid4().hex[:12]}"

    def first() -> None:
        """Kosongkan Civil NX untuk model pertama."""
        if (sender.model_contents(api), runner.marked(api) if contents else "") != (contents, opened):
            raise MidasError("Model lain baru saja dibuka di Civil NX, jadi tidak ada yang ditulis. Jalankan lagi.")
        if saved:
            ACTIVITY.say("Mencadangkan model yang terbuka")
            saved.unlink(missing_ok=True)
            sender.backup(api, saved, "Simpan model itu dari Civil NX, buka model baru yang kosong, lalu jalankan lagi.")
            ACTIVITY.tell(f"Cadangan model yang tadi terbuka: {saved}" + (" (ditimpa saat analisis berikutnya)" if opened else ""),
                          "inventory_2", "grey")
            sender.start_new(api)

    def following() -> None:
        """Tutup model yang baru saja selesai dan tersimpan."""
        if runner.marked(api) != mark:
            raise MidasError("Model yang terbuka di Civil NX diganti saat analisis berjalan, jadi analisis berikutnya tidak "
                             "dijalankan. Jalankan lagi.")
        sender.start_new(api)

    try:
        record = store.current(str(folder), name) or store.Analysis()
    except store.StoreError:
        record = store.Analysis()
    record = replace(record, project=mine or record.project, models={k: v for k, v in record.models.items() if k in everything})

    def keep(path: Path) -> None:
        nonlocal record
        record = record.written(path)
        store.save(record, target)

    def one(k: int, key: str) -> None:
        nonlocal record
        (title, model), path = jobs[key], store.model_path(folder, name, key)
        forces = runner.analyse(
            api, model, kind, path, mark, following if k else first,
            lambda text, share: ACTIVITY.say(f"{title}: {text[:1].lower()}{text[1:]}", (k + share) / len(jobs)), lambda: keep(path))
        record = replace(record, models={**record.models, key: forces})
        keep(path)                                # gayanya aman lebih dulu
        ACTIVITY.say(f"{title}: membaca tabel tegangan")
        try:
            forces = _controls(api, model, forces, r.combined_in(key), r.project.checks)
            record = replace(record, models={**record.models, key: forces})
            keep(path)
        except Exception as exc:                  # hanya pemeriksaan; gayanya tetap dipakai
            log.exception("kontrol tegangan gagal")
            ACTIVITY.tell(f"{title}: tegangannya tidak bisa dibandingkan dengan Civil NX. {exc}", "error", "warning")
        if not key:
            ACTIVITY.say(f"{title}: membaca tendon, reaksi, dan perpindahan")
            try:
                forces = replace(forces, response=read_response(api, model))
                record = replace(record, models={**record.models, key: forces})
                keep(path)
            except Exception as exc:              # tab lain tetap bisa dipakai
                log.exception("tendon dan reaksi gagal dibaca")
                ACTIVITY.tell(f"{title}: tendon, reaksi, dan perpindahannya tidak terbaca. {exc}", "error", "warning")
        ACTIVITY.tell(f"{title}: selesai dalam {duration(forces.seconds)}, {len(forces.cases)} load case dan {len(forces.stages)} "
                      "stage terbaca.", "check_circle", "positive")

    for k, key in enumerate(jobs):
        try:
            await run.io_bound(one, k, key)
        finally:
            SESSION.announce()                    # hasil yang sudah selesai langsung tampil, juga bila berikutnya gagal
    if SESSION.dirty:
        ACTIVITY.tell("Simpan proyeknya, supaya letak folder dan hasil ini diingat.")


def _run() -> None:
    state = c.view_state("analisis", model="all")

    def ready() -> bool:
        return not _blocked()

    def pick(e: Any) -> None:
        state["model"] = e.value

    def notes() -> None:
        if _blocked():
            ui.label("Modelnya belum bisa dianalisis. Kesalahannya ada di halaman Kirim ke MIDAS.").classes("text-sm")
            return
        if len(SESSION.results.analysable) == 1:
            ui.label("Hanya model lengkap. Model kantilever ikut dianalisis bila beban konstruksi diisi di halaman "
                     "Pembebanan.").classes("teks-bantu")
        try:
            old = SESSION.results.analysis
        except store.StoreError:
            old = None
        if old and old.models:
            ui.label(f"Analisis terakhir butuh {duration(sum(m.seconds for m in old.models.values()))} untuk {len(old.models)} "
                     "model.").classes("teks-bantu").mark("lama-analisis")

    with c.card("Analisis di Civil NX", "play_circle"):
        with ui.row().classes("items-center gap-x-5 gap-y-2"):
            if len(SESSION.results.analysable) > 1:
                ui.toggle(MODELS, value=state["model"], on_change=pick).props(
                    'no-caps unelevated padding="4px 12px"').mark("pilih-analisis")
            button = c.button("Jalankan analisis", "play_arrow", lambda: work(OWNER, ready, lambda: _analyse(state)),
                              main=True).mark("analisis")
        report_area(OWNER, button, ready)
        connection()
        ui.label("Buka Civil NX, lalu klik Apps > Connect. Aplikasi mengirim modelnya, menyimpannya di folder di atas, "
                 "menjalankan analisis, lalu membaca gayanya. Selama itu Civil NX jangan dipakai; halaman lain di aplikasi ini "
                 "boleh.").classes("text-sm")
        ui.label("Data model dikirim lewat server MIDAS di internet.").classes("teks-bantu")
        c.live(notes)


# --- hasil ---------------------------------------------------------------------------------

def _extreme(m: ModelForces) -> str:
    """Momen terbesar di stage terakhir, untuk dicocokkan dengan Civil NX."""
    if not m.stages:
        return "-"
    values = m.summed()[-1, :, :, COMPONENTS.index("My")]
    i, k = np.unravel_index(int(np.abs(values).argmax()), values.shape)
    return f"{c.show(float(values[i, k]), 0)} kNm di elemen {m.elements[i]} ujung {ENDS[k]}, sta {c.show(float(m.stations[i, k]), 1)}"


def _controls(api: Midas, model: BridgeModel, forces: ModelForces, combined: Combined | None, checks: StressChecks) -> ModelForces:
    """Tambahkan tabel tegangan Civil NX di potongan yang menentukan."""
    wanted = control.wanted(model, forces, combined, check_deck(model, forces, combined, checks))
    return replace(forces, controls=read_controls(api, model, wanted))


def _saved() -> None:
    r = SESSION.results
    try:
        found = r.analysis
    except store.StoreError as exc:
        c.issue_list([warning("Hasil", str(exc))])
        return
    if found is None or not found.models:
        ui.label("Belum ada hasil. Jalankan analisis lebih dulu.").classes("teks-sub").mark("tanpa-hasil")
        return

    def title(key: str) -> str:
        return r.analysable[key][0] if key in r.analysable else "Kantilever"

    old = [m for key, m in found.models.items() if key in r.analysable and not r.up_to_date(key, m)]
    if old:
        c.issue_list([warning("Hasil ini dari desain lama", "desainnya sudah berubah sejak dianalisis. Jalankan analisis lagi, atau "
                              "kembalikan desainnya dengan Undo.")])
    rows = []
    for key, m in sorted(found.models.items()):
        state = "Sesuai desain sekarang" if r.up_to_date(key, m) else "Desain lama"
        rows.append((title(key), state, moment(m.when), *(str(len(x)) for x in (m.elements, m.cases, m.stages))))
    c.plain_table(["Model", "Keadaan", "Dianalisis", "Elemen dek", "Load case", "Stage"], rows, left=3)
    if noted := [warning(title(key), text)
                 for key, m in sorted(found.models.items()) for text in m.warnings]:
        c.section_title("Peringatan dari Civil NX")
        c.issue_list(noted)
    c.section_title("Momen terbesar di stage terakhir")
    c.plain_table(["Model", "M_y, semua beban construction stage"],
                  [(title(key), _extreme(m)) for key, m in sorted(found.models.items())], left=2)
    ui.label("Untuk dicocokkan dengan tabel Beam Force di Civil NX, load Summation (CS).").classes("teks-bantu")


def _state_line() -> None:
    """Hasil yang sedang ditampilkan, di semua tab."""
    r = SESSION.results
    try:
        found = r.analysis
    except store.StoreError:
        return                                    # sebabnya ada di kartu hasil
    if found is None or not found.models:
        return
    when = moment(max(m.when for m in found.models.values()))
    current = len(r.solved) == len([k for k in found.models if k in r.analysable])
    with ui.row().classes("items-center gap-2 no-wrap"):
        ui.icon("check_circle" if current else "error", color="positive" if current else "warning", size="xs")
        ui.label(f"Hasil {when}, " + ("sesuai desain sekarang." if current else "dari desain lama. Jalankan analisis lagi.")).classes(
            "text-sm").mark("keadaan-hasil")


def _analysis_tab(state: dict[str, Any]) -> None:
    _folder()
    _run()

    def stresses() -> None:
        if SESSION.results.stresses:
            with c.card("Tegangan terhadap batasnya", "speed"):
                stress.summary(SESSION.results)

    c.live(stresses, "w-full gap-5")
    with c.card("Hasil yang tersimpan", "inventory_2"):
        c.live(_saved)


TABS: dict[str, tuple[str, Callable[[dict[str, Any]], None]]] = {
    "analisis": ("Analisis", _analysis_tab),
    "lentur": ("Tegangan lentur", lambda state: stress.build_tab(state, "lentur")),
    "web": ("Principal stress web", lambda state: stress.build_tab(state, "web")),
    "tendon": ("Tendon", strands.build_tab),
    "reaksi": ("Reaksi dan perpindahan", lambda state: reactions.build_tab()),
    "batas": ("Batas tegangan", lambda state: stress.build_limits())}


def build() -> None:
    c.page_title("Hasil Analisis", "Analisis di Civil NX, tegangan terhadap batasnya, reaksi, dan perpindahan", "query_stats")
    c.live(_state_line)
    state = c.view_state("hasil", tab="analisis")

    @ui.refreshable
    def content() -> None:
        TABS[state["tab"]][1](state)

    def pick(e: Any) -> None:
        state["tab"] = e.value
        content.refresh()

    with ui.tabs(value=state["tab"], on_change=pick).props(
            "no-caps inline-label align=left active-color=primary").classes("w-full").mark("tab-hasil"):
        for key, (title, _) in TABS.items():
            ui.tab(key, label=title)
    with ui.column().classes("w-full gap-5"):
        content()
