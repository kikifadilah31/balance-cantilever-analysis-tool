"""Halaman Kirim ke MIDAS: pembagian elemen, pemeriksaan, isi model, pengiriman lewat API, dan file MCT."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from nicegui import run, ui

from bcat.fem.midas import sender
from bcat.fem.midas.api_tables import Table, api_tables, section_table
from bcat.fem.midas.client import Midas, MidasError
from bcat.fem.midas.mct_writer import (Progress, SectionFormat, SectionRow, added_cases, deck_sections, write_loads, write_mct,
                                       write_sections)
from bcat.fem.model import BridgeModel
from bcat.segmentation.issues import joined, warning
from bcat.ui import components as c
from bcat.ui import files
from bcat.ui.civil import ACTIVITY, FULL, Chosen, ask, backup_path, chosen, connect, connection, inside, report_area, work
from bcat.ui.state import SESSION

log = logging.getLogger(__name__)
FORMATS = {"value": "PSC Value", "1cell": "PSC-1CELL"}
FULL_ONLY = {"model": FULL}


def _choices() -> dict[str, str]:
    return {FULL: "Lengkap"} | {k.name: f"Kantilever terpanjang {k.name}" for k in SESSION.results.cantilevers}


def _model(state: dict[str, Any]) -> Chosen:
    """``state["model"]``: model lengkap, atau nama model kantilever terpanjang."""
    return chosen(SESSION.results, state["model"])


def _settings() -> None:
    with c.card("Pembagian elemen", "grid_on", "Setiap segmen dan closure selalu satu elemen."):
        with c.fields(170):
            c.number("Elemen terpanjang", "modelling.longest", unit="m", hint="Di pier table dan SGCW")
            c.number("Daerah ujung dek", "modelling.end_length", unit="m",
                     hint="Dari ujung dek; di daerah ini elemennya lebih pendek")
            c.number("Elemen di ujung dek", "modelling.end_element", unit="m", hint="Panjang terbesarnya")
        ui.label("Node juga dibuat di garis bearing, as pier, as dan muka kaki pier, serta batas bagian solid.").classes("teks-bantu")
        c.section_title("Penampang")
        c.choice("Format", "modelling.section_format", FORMATS).classes("w-56")
        ui.label("PSC Value menulis bentuk persis, termasuk superelevasi. PSC-1CELL menulis dimensi yang bisa "
                 "diedit di MIDAS, tetapi hanya untuk dek tanpa superelevasi. Bagian solid selalu ditulis sebagai "
                 "PSC Value.").classes("teks-bantu")


def _boundaries(m: BridgeModel) -> list[tuple[str, str]]:
    parts = [("tumpuan", m.supports), ("pegas", m.springs), ("pegas tekan", m.props), ("sambungan kaku", m.rigid_links),
             ("bearing", m.bearings), ("sambungan sementara", m.fixed_links)]
    return [(name, ", ".join(f"{n} {word}" for word, items in parts if (n := sum(x.group == name for x in items))))
            for name in m.boundary_groups]


def _content(model: BridgeModel, full: bool) -> None:
    with ui.row().classes("gap-x-8 gap-y-3"):
        c.metric("Node", str(len(model.nodes)))
        c.metric("Elemen", str(len(model.elements)))
        c.metric("Group", str(len(model.groups)))
        c.metric("Tendon", str(len(model.tendons)))
        c.metric("Stage", str(len(model.stages)))
        c.metric("Volume beton", f"{c.show(sum(map(model.volume, model.elements)), 1)} m³")
        c.metric("Berat sendiri", f"{c.show(model.weight(), 0)} kN")
    live = [x.name for x in model.load_cases if x.kind not in ("dead", "prestress", "construction")]
    live += [x.name for x in model.spectrum.cases] if model.spectrum else []
    codes = list(dict.fromkeys(name.partition("_")[0] for name in live))
    ui.label(f"{'Beban layan' if full else 'Beban konstruksi'}: {len(live)} load case ({', '.join(codes)}), di luar construction stage." if live else
             "Tanpa beban layan. Isinya di halaman Pembebanan.").classes("teks-sub").mark("beban-layan")
    inner = sum(any(t.source != "combination" for t in x.terms) for x in model.combinations)
    ui.label(f"Kombinasi: {len(model.combinations) - inner}, dengan {inner} combo perantara." if model.combinations else
             "Tanpa kombinasi.").classes("teks-sub").mark("isi-kombinasi")
    station = {n.id: n.station for n in model.nodes}

    def number(ids: tuple[int, ...]) -> str:
        if ids and ids[-1] - ids[0] != len(ids) - 1:
            return f"{len(ids)} buah"             # nomornya tidak berurutan
        return "-" if not ids else str(ids[0]) if len(ids) == 1 else f"{ids[0]}–{ids[-1]}"

    with ui.expansion("Isi setiap group").props("dense").classes("w-full text-sm"):
        c.plain_table(["Group", "Node", "Elemen", "Stasiun awal|m", "Stasiun akhir|m"],
                      [(g.name, number(g.nodes), number(g.elements), c.show(min(station[n] for n in g.nodes), 3),
                        c.show(max(station[n] for n in g.nodes), 3)) for g in model.groups])
    if model.boundary_groups:
        with ui.expansion("Isi setiap boundary group").props("dense").classes("w-full text-sm"):
            ui.label("Dibuat per pier dan per bentang, supaya bisa diaktifkan dan dilepas sendiri di construction "
                     "stage.").classes("teks-bantu")
            c.plain_table(["Boundary group", "Isi"], _boundaries(model), left=2)


def _summary(state: dict[str, Any]) -> None:
    choices = _choices()

    def pick(e: Any) -> None:
        state["model"] = e.value
        SESSION.announce()                        # tombol kirim dan simpan ikut berganti model

    if state["model"] not in choices:
        state["model"] = FULL
    if len(choices) > 1:
        ui.toggle(choices, value=state["model"], on_change=pick).props('no-caps unelevated padding="4px 12px"').mark("pilih-model")
    model, issues, _ = _model(state)
    full = state["model"] == FULL
    if model:
        if not full:
            ui.label("Hanya pier utama dan segmennya, dengan stage sampai beton basah segmen terakhir. Kirim sebagai model tersendiri, "
                     "di samping model lengkap.").classes("teks-bantu")
        _content(model, full)
    c.issue_list(issues, "Model siap ditulis.")


Write = Callable[[BridgeModel, SectionFormat, Progress], str]


async def _write(button: ui.button, bar: ui.linear_progress, state: dict[str, Any], write: Write = write_mct, suffix: str = "") -> None:
    """Tulis model di ``state``; ``suffix`` kosong = menurut modelnya."""
    found, kind = _model(state), SESSION.project.modelling.section_format
    if (model := found.model) is None:
        return
    done = {"share": 0.0}
    timer = ui.timer(0.2, lambda: bar.set_value(done["share"]))
    button.disable()
    bar.set_visibility(True)
    try:
        text = await run.io_bound(write, model, kind,
                                  lambda k, n: done.update(share=round(k / n, 2)))
    except Exception as exc:
        log.exception("file MCT gagal dibuat")
        ui.notify(f"File MCT gagal dibuat: {exc}", type="negative", position="bottom-right", multi_line=True)
        return
    finally:
        timer.cancel()
        bar.set_visibility(False)
        button.set_enabled(_model(state).ready)
    await files.save_mct(text, suffix or found.key + ".mct")


PARTS = {"all": "Seluruh model", "loads": "Beban dan kombinasi saja"}


def _file(state: dict[str, Any]) -> None:
    def ready() -> None:
        found = _model(state)
        button.set_enabled(found.ready and (state["isi"] == "all" or bool(added_cases(found.model))))

    def pick(e: Any) -> None:
        state["isi"] = e.value
        notes()
        ready()

    def save() -> Any:
        if state["isi"] == "all":
            return _write(button, bar, state)
        return _write(button, bar, state, write_loads, _model(state).key + "_beban.mct")

    def text() -> None:
        if state["isi"] == "all":
            ui.label("Di Civil NX, buka model baru yang kosong, lalu File > Import > MCT. Impor ini mengganti seluruh isi model "
                     "yang sedang terbuka.").classes("text-sm")
            return
        if (model := _model(state).model) is None or not (added := added_cases(model)):
            ui.label("Tidak ada beban di luar construction stage. Isi di halaman Pembebanan.").classes("teks-sub")
            return
        kept = [x.name for x in model.load_cases if x not in added]
        c.issue_list([warning("Jangan lewat File > Import > MCT", "cara itu mengganti seluruh isi model yang terbuka."),
                      warning("Jalankan satu kali", "bila diulang, bebannya bertumpuk. Untuk mengganti beban lama, hapus dulu semua kombinasi "
                              f"dan load case selain {', '.join(kept[:-1])}, dan {kept[-1]} di Civil NX.")])
        ui.label("Untuk model yang sudah dikirim dari aplikasi ini, dengan tata letak dan pembagian elemen yang sama. Di Civil NX: "
                 "Tools > MCT Command Shell (Ctrl+F12), buka file ini di jendela itu, lalu klik Run.").classes("text-sm")

    with c.card("File MCT", "description", "Untuk diimpor sendiri, tanpa sambungan internet."):
        with ui.row().classes("items-center gap-x-5 gap-y-2"):
            ui.toggle(PARTS, value=state["isi"], on_change=pick).props('no-caps unelevated padding="4px 12px"').mark("isi-mct")
            button = c.button("Simpan file MCT", "save_alt", save, main=True).mark("simpan-mct")
        bar = ui.linear_progress(0, show_value=False).props("rounded instant-feedback").classes("w-full")
        bar.set_visibility(False)
        SESSION.listen(button, ready)
        notes = c.live(text)
        ready()


# --- API ---------------------------------------------------------------------------------

async def _deliver(model: BridgeModel) -> None:
    kind = SESSION.project.modelling.section_format
    api, version, contents = await run.io_bound(connect)
    saved = None
    if contents:
        if (saved := await backup_path()) is None:
            return
        if not await ask(
                "Model di Civil NX tidak kosong",
                f"Model yang terbuka berisi {inside(contents)}. Model itu akan ditutup dan diganti model baru. Cadangannya "
                f"disimpan dulu di {saved}. Perubahan yang belum disimpan di Civil NX hanya ada di cadangan itu.",
                "Cadangkan dan ganti"):
            return

    def deliver() -> tuple[list[Table], list[str]]:
        counted = ACTIVITY.step("Menghitung", 0.0, 0.3)
        tables = api_tables(model, kind, lambda k, n: counted("Penampang", k, n))
        if saved:
            ACTIVITY.say("Mencadangkan model lama")
            sender.backup(api, saved, "Simpan model itu dari Civil NX, buka model baru yang kosong, lalu kirim lagi.")
            ACTIVITY.say("Membuka model baru")
            sender.start_new(api)
        elif sender.model_contents(api):          # dibuka saat penampang dihitung
            raise MidasError("Model lain baru saja dibuka di Civil NX, jadi tidak ada yang ditulis. Kirim lagi.")
        sender.send(api, tables, ACTIVITY.step("Mengirim", 0.3, 0.4))
        return tables, sender.read_back(api, tables, ACTIVITY.step("Membaca balik", 0.7, 0.3))

    tables, differences = await run.io_bound(deliver)
    if differences:
        ACTIVITY.tell("Model terkirim, tetapi isi yang dibaca balik tidak sama:", "error", "warning")
        for text in differences:
            ACTIVITY.tell(text)
    else:
        ACTIVITY.tell(f"Model terkirim ke {version or 'Civil NX'} dan sama setelah dibaca balik ({len(tables)} tabel).",
                      "check_circle", "positive")
    if saved:
        ACTIVITY.tell(f"Cadangan model lama: {saved}")
    ACTIVITY.tell("Simpan modelnya di Civil NX dengan File > Save As.")


def _api(state: dict[str, Any]) -> None:
    def ready() -> bool:
        return _model(state).ready

    with c.card("Kirim langsung", "cloud_upload"):
        button = c.button("Kirim ke Civil NX", "send", lambda: work("kirim", ready, lambda: _deliver(_model(state).model)),
                          main=True).mark("kirim-api")
        report_area("kirim", button, ready)
        connection()
        ui.label("Buka Civil NX dengan satu model, lalu klik Apps > Connect. Bila model itu tidak kosong, Anda "
                 "ditanya dulu.").classes("text-sm")
        ui.label("Data model dikirim lewat server MIDAS di internet. Pakai file MCT bila data proyek tidak boleh "
                 "keluar dari PC ini.").classes("teks-bantu")


# --- penampang saja ---------------------------------------------------------------------

CONTENT = {"all": "Semua penampang", "solid": "Hanya solid"}


async def _deliver_sections(rows: list[SectionRow]) -> None:
    """Tambahkan ``rows`` ke model yang terbuka. Nomor yang sudah dipakai ditanyakan dulu."""
    model, kind = SESSION.results.model, SESSION.project.modelling.section_format
    first, last = rows[0].section.id, rows[-1].section.id

    def names() -> tuple[Midas, str, dict[int, str]]:
        api = Midas()
        return api, api.version(), sender.section_names(api)

    api, version, used = await run.io_bound(names)
    saved, free = None, first
    if taken := [n for n in range(first, last + 1) if n in used]:
        if (saved := await backup_path()) is None:
            return
        free = sender.free_start(used, first, len(rows))
        named = [f"{n} {used[n]}".strip() for n in taken[:3]] + ([f"{len(taken) - 3} lainnya"] if len(taken) > 3 else [])
        if not await ask(
                "Nomor penampang sudah dipakai",
                f"{len(taken)} dari {len(rows)} nomor sudah ada di model yang terbuka: {joined(named)}. Penampang itu akan "
                f"diganti, dan elemen yang memakainya ikut berubah. Cadangan modelnya disimpan dulu di {saved}.\n\n"
                f"Untuk menambah tanpa mengganti, pilih Batal lalu isi nomor awal {free}.", "Cadangkan dan ganti"):
            ACTIVITY.tell(f"Tidak ada yang dikirim. Nomor awal yang belum dipakai: {free}.", "info", "grey")
            return

    def deliver() -> list[str]:
        counted = ACTIVITY.step("Menghitung", 0.0, 0.6)
        table = section_table(model, rows, kind, lambda k, n: counted("Penampang", k, n))
        if sender.section_names(api) != used:
            raise MidasError("Penampang di Civil NX berubah saat dihitung, jadi tidak ada yang dikirim. Kirim lagi.")
        if saved:
            ACTIVITY.say("Mencadangkan model")
            sender.backup(api, saved, f"Simpan model itu dari Civil NX, atau kirim dengan nomor awal {free}.")
        return sender.add_sections(api, table, ACTIVITY.step("Mengirim", 0.6, 0.4))

    differences = await run.io_bound(deliver)
    if differences:
        ACTIVITY.tell("Penampang terkirim, tetapi isi yang dibaca balik tidak sama:", "error", "warning")
        for text in differences[:5]:
            ACTIVITY.tell(text)
    else:
        ACTIVITY.tell(f"{len(rows)} penampang (nomor {first}–{last}) masuk ke {version or 'Civil NX'} dan sama setelah dibaca balik.",
                      "check_circle", "positive")
    if saved:
        ACTIVITY.tell(f"Cadangan model sebelumnya: {saved}")
    ACTIVITY.tell("Modelnya belum disimpan; simpan sendiri di Civil NX.")


def _sections() -> None:
    """Penampang dek saja, untuk ditambahkan ke model yang sudah ada."""
    state = c.view_state("ekspor-penampang", isi="all", awal=2001)

    def rows(model: BridgeModel) -> list[SectionRow]:
        return deck_sections(model, state["awal"], state["isi"] == "solid")

    def allowed() -> bool:
        return _model(FULL_ONLY).ready and first.error is None and bool(rows(SESSION.results.model))

    def ready() -> None:
        for button, on in ((send, not ACTIVITY.owner), (save, True)):
            button.set_enabled(on and allowed())

    def typed() -> None:
        try:
            value = c.parse_number(first.value or "")
            if value != int(value) or not 1 <= value <= 900_000:
                raise ValueError
        except ValueError:
            first.error = "Bilangan bulat mulai 1"
        else:
            first.error, state["awal"] = None, int(value)
            redraw()
        ready()

    def pick(e: Any) -> None:
        state["isi"] = e.value
        redraw()
        ready()

    def table() -> None:
        model = SESSION.results.model
        if model is None:
            ui.label("Tersedia setelah modelnya tanpa kesalahan.").classes("teks-sub")
            return
        found = rows(model)
        if not found:
            ui.label("Tidak ada bagian solid. Isi di halaman Penampang, tab Penampang solid.").classes("teks-sub")
            return
        with ui.expansion(f"{len(found)} penampang, nomor {found[0].section.id}–{found[-1].section.id}", value=True).props(
                "dense").classes("w-full text-sm"), ui.element("div").classes("w-full max-h-[420px] overflow-auto"):
            c.plain_table(["No.", "Nama", "Jenis", "Stasiun awal|m", "Stasiun akhir|m", "Luas awal|m²", "Luas akhir|m²"],
                          [(str(r.section.id), r.section.name, "solid" if r.solid else "berongga", c.show(r.start, 3),
                            c.show(r.end, 3), c.show(r.section.start.area, 3), c.show(r.section.end.area, 3)) for r in found],
                          left=3)

    with c.card("Ekspor penampang saja", "crop_landscape", "Hanya penampang dek, untuk ditambahkan ke model yang sudah ada. "
                "Node, elemen, dan beban di model itu tidak berubah."):
        with ui.row().classes("items-center gap-x-5 gap-y-2"):
            ui.toggle(CONTENT, value=state["isi"], on_change=pick).props(
                'no-caps unelevated padding="4px 12px"').mark("isi-penampang")
            first = ui.input("Nomor awal", value=str(state["awal"])).props(
                "debounce=350 inputmode=numeric autocomplete=off").classes("w-36").mark("nomor-awal")
            first.without_auto_validation().on_value_change(typed)
            first.tooltip("Pilih nomor yang belum dipakai di model tujuan")
        with ui.row().classes("items-center gap-x-3 gap-y-2"):
            send = c.button("Kirim ke Civil NX", "send", lambda: work(
                "penampang", allowed, lambda: _deliver_sections(rows(SESSION.results.model))), main=True).mark("kirim-penampang")
            save: Any = c.button("Simpan MCT penampang", "save_alt", lambda: _write(
                save, bar, FULL_ONLY, lambda model, kind, progress: write_sections(model, rows(model), kind, progress),
                "_penampang.mct")).mark("simpan-penampang")
        report_area("penampang", send, allowed)
        bar = ui.linear_progress(0, show_value=False).props("rounded instant-feedback").classes("w-full")
        bar.set_visibility(False)
        ui.label("Sebelum mengirim, buka model tujuannya di Civil NX dan klik Apps > Connect. Bila ada nomor yang sudah dipakai, Anda "
                 "ditanya dulu. Data penampang dikirim lewat server MIDAS di internet.").classes("text-sm")
        redraw = c.live(table)
        SESSION.listen(save, ready)
        ready()
        c.section_title("Bila lewat file MCT")
        c.issue_list([warning("Jangan lewat File > Import > MCT", "cara itu mengganti seluruh isi model yang terbuka.")])
        ui.label("Di Civil NX: buka modelnya, lalu Tools > MCT Command Shell (Ctrl+F12), buka file ini di jendela itu, dan "
                 "klik Run. Penampang bernomor sama di model itu akan diganti, jadi pilih nomor awal yang belum dipakai. "
                 "Satuan model menjadi kN dan m.").classes("text-sm")
        c.section_title("Menempatkan ke elemen")
        ui.label("Penempatannya ke elemen diatur di Civil NX menurut stasiun di tabel ini; elemennya harus berganti di "
                 "batas solid.").classes("text-sm")


def build() -> None:
    c.page_title("Kirim ke MIDAS", "Dek, tendon, pier, construction stage, dan beban layan sebagai model MIDAS Civil NX", "send")
    state = c.view_state("kirim", model=FULL, isi="all")
    with ui.element("div").classes("tata-wadah"), ui.element("div").classes("tata"):
        _settings()
        with ui.column().classes("w-full gap-5"):
            with c.card("Isi model", "account_tree"):
                c.live(lambda: _summary(state))
            _api(state)
            _file(state)
            _sections()
