"""Halaman Hasil Analisis: folder model MIDAS, analisis dengan satu tombol, dan hasil yang tersimpan."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from nicegui import run, ui

from bcat.analysis import store
from bcat.analysis.forces import COMPONENTS, ENDS, ModelForces
from bcat.fem.midas import runner
from bcat.fem.midas.client import MidasError
from bcat.fem.model import BridgeModel
from bcat.segmentation.issues import joined, warning
from bcat.ui import components as c
from bcat.ui import files
from bcat.ui.civil import ACTIVITY, ask, connection, duration, may_close, model_folder, opened, report_area, work
from bcat.ui.pages import forces as internal
from bcat.ui.pages import iterate, reactions, strands, stress
from bcat.ui.runs import Record, Runner, default_name, details, new_mark, other_owner, remind, settle_name, shown, stored, tell_solved
from bcat.ui.state import SESSION

MODELS = {"all": "Lengkap dan kantilever", "full": "Lengkap saja"}
OWNER = "analisis"
STATES = {"": "Sesuai desain sekarang", "design": "Desain lama", "combinations": "Kombinasi di Civil NX masih lama"}
MONTHS = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")


def moment(when: datetime) -> str:
    """``26 Des 2026 14.20``."""
    return f"{when.day} {MONTHS[when.month - 1]} {when.year} {when:%H.%M}"


def _chosen(state: dict[str, Any]) -> dict[str, tuple[str, BridgeModel]]:
    """Model yang akan dianalisis menurut akhiran nama filenya. Model lengkap terakhir, supaya itu yang tetap terbuka."""
    found = SESSION.results.analysable
    kept = [key for key in found if state["model"] == "all" or not key]
    return {key: found[key] for key in sorted(kept, key=lambda key: not key)}


def blocked() -> bool:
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
        base = here.name or default_name()
        names = [base + key + store.MODEL_SUFFIX for key in SESSION.results.analysable] + [base + store.SUFFIX]
        if not problem:
            ui.label(f"Isinya: {', '.join(names)}, file analisis dari Civil NX, dan subfolder {store.BACKUP} untuk model lain yang "
                     "diganti saat pengiriman.").classes("teks-bantu")

    with c.card("Folder model", "folder", "Tempat model MIDAS, file analisisnya, dan hasil yang dibaca aplikasi."):
        with ui.row().classes("w-full items-start gap-x-3 gap-y-2"):
            folder = ui.input("Alamat folder", value=SESSION.project.midas.folder, placeholder=files.suggested_folder()
                              or r"D:\Proyek\Jembatan A\MIDAS").props("debounce=600 autocomplete=off spellcheck=false").classes(
                                  "grow min-w-[260px]").mark("folder-model").without_auto_validation()
            name = ui.input("Nama model", value=SESSION.project.midas.name, placeholder=default_name()).props(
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

async def analyse(state: dict[str, Any]) -> None:
    jobs, r = _chosen(state), SESSION.results
    if (folder := await model_folder()) is None:
        return
    now = await opened()
    if (name := await settle_name(folder, SESSION.project.midas.name or default_name(), tuple(jobs))) is None:
        return
    SESSION.set_midas(str(folder), name)
    if (leave := await may_close(now, folder, "diganti model baru")) is None:
        return
    record, civil = Record(folder, name, r), Runner(now, leave, new_mark())

    def one(k: int, key: str) -> None:
        forces = civil.solve(r, key, record, store.model_path(folder, name, key),
                             lambda text, share: ACTIVITY.say(text, (k + share) / len(jobs)))
        details(now.api, r, key, forces, record)
        tell_solved(jobs[key][0], forces)

    for k, key in enumerate(jobs):
        try:
            await run.io_bound(one, k, key)
        finally:
            await shown(folder, name)             # hasil yang sudah selesai langsung tampil, juga bila berikutnya gagal
    remind()


# --- membaca lagi ----------------------------------------------------------------------------

async def reread(state: dict[str, Any]) -> None:
    """Hasil model yang sudah dianalisis, tanpa menghitung ulang: yang terbuka di Civil NX, atau yang ada di folder model."""
    jobs, kind, r = _chosen(state), SESSION.project.modelling.section_format, SESSION.results
    if (folder := await model_folder()) is None:
        return
    now = await opened()
    name = SESSION.project.midas.name or default_name()
    if (owner := other_owner(stored(folder, name))) and await ask("Nama itu sudah dipakai", owner, "Ganti") is None:
        return
    paths = {key: store.model_path(folder, name, key) for key in jobs}
    when = {key: runner.analysed(path) if path.is_file() else None for key, path in paths.items()}
    kept = [key for key in jobs if when[key]]
    here = next((key for key, (_, model) in jobs.items() if runner.alike(now.contents, model)), None)
    # Bila ada model lain yang perlu dibuka, yang terbuka ikut dibaca dari filenya, supaya model lengkap tetap yang terakhir.
    tries: list[tuple[str, Path | None]] = [(here, None)] if here is not None and (here not in kept or kept == [here]) else []
    tries += [(key, paths[key]) for key in kept]
    record, done, leave = Record(folder, name, r), set[str](), None

    def one(k: int, key: str, path: Path | None) -> None:
        title, model = r.analysable[key]
        if path:
            ACTIVITY.say(f"{title}: membuka {path.name} di Civil NX", k / len(tries))
            runner.open_model(now.api, path)
        forces, same = runner.reread(
            now.api, model, kind, folder / store.BACKUP / f"mencocokkan_{uuid.uuid4().hex[:8]}.mct",
            lambda text, share: ACTIVITY.say(f"{title}: {text[:1].lower()}{text[1:]}", (k + share) / len(tries)), path)
        old = record.found.models.get(key)
        forces = replace(forces, when=when[key] or forces.when)
        if old and old.design == forces.design:
            forces = replace(forces, seconds=old.seconds, controls=old.controls, response=old.response)
        record.put(key, forces)
        if not same:
            ACTIVITY.tell(f"{title}: kombinasi di model itu berbeda dari desain sekarang. Yang dipakai kombinasi dari desain, dan "
                          "tegangannya tidak dibandingkan dengan Civil NX.", "error", "warning")
        details(now.api, r, key, forces, record, same)
        done.add(key)
        ACTIVITY.tell(f"{title}: terbaca tanpa menghitung ulang, {len(forces.cases)} load case dan {len(forces.stages)} stage. "
                      f"Dianalisis {moment(forces.when)}.", "check_circle", "positive")

    for k, (key, path) in enumerate(tries):
        if key in done:
            continue
        if path and leave is None:
            if (leave := await may_close(now, folder, f"{path.name} dibuka")) is None:
                return
            await run.io_bound(leave)
        try:
            await run.io_bound(one, k, key, path)
        except MidasError as exc:
            if path or key not in kept:           # selain itu, filenya dicoba sesudah ini
                ACTIVITY.tell(f"{r.analysable[key][0]}: {exc}", "cancel", "negative")
        finally:
            await shown(folder, name)
    for key in jobs:
        if key not in done and key not in dict(tries):
            why = "file analisis Civil NX-nya sudah tidak ada" if paths[key].is_file() else f"{paths[key].name} belum ada"
            ACTIVITY.tell(f"{jobs[key][0]}: {why} di folder model, jadi hasilnya tidak bisa dibaca. Jalankan analisis.", "cancel", "negative")
    if done:
        SESSION.set_midas(str(folder), name)
        remind()


async def _show(key: str) -> None:
    """Buka satu model di Civil NX, beserta hasilnya."""
    here = SESSION.project.midas
    path = store.model_path(here.folder, here.name or default_name(), key)
    if not here.folder or not path.is_file():
        raise MidasError(f"{path.name} belum ada di folder model. Jalankan analisis lebih dulu.")
    now = await opened()
    if (leave := await may_close(now, path.parent, f"{path.name} dibuka")) is None:
        return

    def turn() -> None:
        leave()
        ACTIVITY.say(f"Membuka {path.name} di Civil NX", 0.5)
        runner.open_model(now.api, path)
    await run.io_bound(turn)
    if when := runner.analysed(path):
        ACTIVITY.tell(f"{path.name} terbuka di Civil NX, beserta hasil analisis {moment(when)}.", "check_circle", "positive")
    else:
        ACTIVITY.tell(f"{path.name} terbuka di Civil NX tanpa hasil, karena file analisisnya sudah tidak ada di folder model.",
                      "error", "warning")
    if old := SESSION.results.behind.get(key):
        ACTIVITY.tell(f"{path.name} masih memakai {'desain' if old == 'design' else 'kombinasi'} yang lama. Jalankan analisis lagi "
                      "supaya sama dengan aplikasi ini.", "error", "warning")


def _run() -> None:
    state = c.view_state("analisis", model="all")

    def ready() -> bool:
        return not blocked()

    def pick(e: Any) -> None:
        state["model"] = e.value

    def models() -> None:
        for key, (title, _) in SESSION.results.analysable.items():
            ui.menu_item(title, on_click=lambda key=key: work(OWNER, ready, lambda: _show(key))).mark(f"model{key or '_lengkap'}")

    def notes() -> None:
        if blocked():
            ui.label("Modelnya belum bisa dianalisis. Kesalahannya ada di halaman Kirim ke MIDAS.").classes("text-sm")
            return
        if len(SESSION.results.analysable) == 1:
            ui.label("Hanya model lengkap. Model kantilever ikut dianalisis bila beban konstruksi diisi di halaman "
                     "Pembebanan.").classes("teks-bantu")
        try:
            old = SESSION.results.analysis
        except store.StoreError:
            old = None
        known = [m.seconds for m in old.models.values() if m.seconds] if old else []
        if known:
            ui.label(f"Analisis terakhir butuh {duration(sum(known))} untuk {len(known)} model.").classes("teks-bantu").mark("lama-analisis")

    with c.card("Analisis di Civil NX", "play_circle"):
        if len(SESSION.results.analysable) > 1:
            ui.toggle(MODELS, value=state["model"], on_change=pick).props(
                'no-caps unelevated padding="4px 12px"').mark("pilih-analisis")
        with ui.row().classes("items-center gap-x-3 gap-y-2"):
            button = c.button("Jalankan analisis", "play_arrow", lambda: work(OWNER, ready, lambda: analyse(state)),
                              main=True).mark("analisis")
            again = c.button("Baca hasil", "download", lambda: work(OWNER, ready, lambda: reread(state))).mark("baca-hasil")
            with c.button("Buka di Civil NX", "launch", None).props("icon-right=arrow_drop_down").mark("buka-model") as show, ui.menu():
                c.live(models, "gap-0")
            c.button("Buka file hasil", "folder_open", files.open_results).mark("buka-hasil")
        ui.label("Baca hasil dan Buka di Civil NX memakai model yang sudah dianalisis, tanpa menghitung ulang. Buka file hasil tidak "
                 "memerlukan Civil NX.").classes("teks-bantu")
        report_area(OWNER, button, ready, again, show)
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
        c.issue_list([warning("Hasil ini dari desain lama", "desainnya, atau cara aplikasi membuat modelnya, sudah berubah sejak "
                              "dianalisis. Jalankan analisis lagi, atau kembalikan desainnya dengan Undo.")])
    rows, behind = [], r.behind
    for key, m in sorted(found.models.items()):
        rows.append((title(key), STATES[behind.get(key, "")] if key in r.analysable else "-", moment(m.when), *(str(len(x)) for x in (m.elements, m.cases, m.stages))))
    c.plain_table(["Model", "Keadaan", "Dianalisis", "Elemen dek", "Load case", "Stage"], rows, left=3)
    if noted := [warning(title(key), text)
                 for key, m in sorted(found.models.items()) for text in m.warnings]:
        c.section_title("Peringatan dari Civil NX")
        c.issue_list(noted)
    c.section_title("Momen terbesar di stage terakhir")
    c.plain_table(["Model", "M_y, semua beban construction stage"],
                  [(title(key), _extreme(m)) for key, m in sorted(found.models.items())], left=2)
    ui.label("Untuk dicocokkan dengan tabel Beam Force di Civil NX, load Summation (CS).").classes("teks-bantu")


def _state(text: str, fine: bool, name: str = "keadaan-hasil") -> None:
    with ui.row().classes("items-start gap-2 no-wrap"):
        ui.icon("check_circle" if fine else "error", color="positive" if fine else "warning", size="xs").classes("mt-0.5")
        ui.label(text).classes("text-sm").mark(name)


def state_line() -> None:
    """Hasil yang sedang ditampilkan, di semua tab."""
    r = SESSION.results
    try:
        found = r.analysis
    except store.StoreError:
        return                                    # sebabnya ada di kartu hasil
    if found is None or not found.models:
        return
    when = moment(max(m.when for m in found.models.values()))
    if not r.analysable:
        _state(f"Hasil {when}. Belum tampil, karena desain sekarang belum bisa dibuat menjadi model.", False)
        return
    fits, stale = ([title for key, (title, _) in r.analysable.items() if key in found.models and (key in r.solved) is ok] for ok in (True, False))
    if not stale:
        state = f"Hasil {when}, sesuai desain sekarang."
    elif not fits:
        state = f"Hasil {when}, dari desain lama. Jalankan analisis lagi."
    else:
        state = f"Hasil {when}. Yang tampil hanya {joined(fits)}: hasil model {joined(stale)} dari desain lama. Jalankan analisis lagi."
    _state(state, not stale)
    if not stale and (text := r.reminder):
        _state(text, False, "peringatan-kombinasi")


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
    "gaya": ("Gaya dalam", lambda state: internal.build_tab()),
    "tendon": ("Tendon", strands.build_tab),
    "reaksi": ("Reaksi perletakan", lambda state: reactions.build_tab("reactions")),
    "bearing": ("Gaya bearing", lambda state: reactions.build_tab("links")),
    "perpindahan": ("Perpindahan", lambda state: reactions.build_tab("movements")),
    "iterasi": ("Iterasi", iterate.build_tab)}


def build() -> None:
    c.page_title("Hasil Analisis", "Analisis di Civil NX, tegangan terhadap batasnya, reaksi, dan perpindahan", "query_stats")
    c.live(state_line)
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
