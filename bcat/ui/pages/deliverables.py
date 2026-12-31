"""Halaman Gambar & Laporan: lembar A3 siap cetak, laporan perhitungan, dan isian kop serta halaman depannya."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from nicegui import run, ui

from bcat.drawing.plates.catalog import GROUPS
from bcat.project.model import Project, ReportPart, Revision
from bcat.ui import components as c
from bcat.ui import files, plates, report
from bcat.ui.civil import ACTIVITY, report_area, work
from bcat.ui.pictures import Preview
from bcat.ui.report import store
from bcat.ui.state import SESSION

DRAWINGS, REPORT = "gambar", "laporan"            # pemilik pekerjaan panjang
_SCREEN = 120                     # dpi pratinjau lembar A3
_TOGGLE = 'no-caps unelevated padding="4px 12px"'


def _turner(count: int, now: int, go: Callable[[int], None], what: str) -> None:
    """Tombol sebelum dan sesudah di kedua sisi nomor yang tampil."""
    c.small_button("chevron_left", f"{what} sebelumnya", lambda: go(max(now - 1, 0))).mark("mundur").set_enabled(now > 0)
    ui.label(f"{now + 1} / {count}").classes("teks-sub text-center").style("min-width: 4.5em")
    c.small_button("chevron_right", f"{what} berikutnya", lambda: go(min(now + 1, count - 1))).mark("maju").set_enabled(now < count - 1)


# --- tab gambar ------------------------------------------------------------------------------------------

async def _deliver(keys: Sequence[str], kind: str, suffix: str, name: str) -> None:
    r, stem = SESSION.results, files.file_name("")
    data = await run.io_bound(plates.write, r, keys, kind, stem, ACTIVITY.say)
    if data is not None:                          # None: aplikasi sedang ditutup
        await files.save_bytes(data, suffix, name)
        ACTIVITY.tell(f"{len(keys)} kelompok gambar selesai dibuat.", "check_circle", "positive")


def _groups() -> None:
    """Satu baris per kelompok, dengan unduhannya atau sebab belum tersedia."""
    r = SESSION.results
    with c.table(["Kelompok", "Lembar", "<Unduh"]):
        for key, group in GROUPS.items():
            text = plates.obstacle(r, key)
            with ui.element("tr"):
                with c.cell("kiri kalimat"):
                    ui.label(group.title).classes("font-medium")
                    ui.label(group.about).classes("teks-bantu")
                with c.cell():
                    ui.label("-" if text else str(len(plates.plate_set(r, key).specs)))
                with c.cell("kiri kalimat"):
                    if text:
                        ui.label(text).classes("teks-bantu").mark(f"belum-{key}")
                        continue
                    with ui.row().classes("gap-2 no-wrap"):
                        for kind, name in (("dxf", "Gambar DXF"), ("pdf", "PDF")):
                            button = c.button(kind.upper(), "download", None).props("dense").mark(f"unduh-{key}-{kind}")
                            button.on_click(lambda b=button, key=key, kind=kind, name=name: files.export(
                                b, f"_gambar_{key}.{kind}", name, lambda r: plates.write(r, [key], kind)))


def _drawings_tab(state: dict[str, Any]) -> None:
    def ready() -> bool:
        return bool(plates.ready(SESSION.results))

    with c.card("Gambar siap cetak", "architecture", "Lembar A3 dengan kop. DXF berisi gambar ukuran sebenarnya dalam mm dan setiap lembarnya; "
                "PDF isinya sama."):
        c.live(_groups)
        with ui.row().classes("items-center gap-x-3 gap-y-2"):
            whole = c.button("Semua dalam satu ZIP", "folder_zip", lambda: work(DRAWINGS, ready, lambda: _deliver(
                plates.ready(SESSION.results), "zip", "_gambar.zip", "Arsip ZIP"), "Menggambar lembar"), main=True).mark("unduh-semua-gambar")
            pages = c.button("Semua PDF jadi satu", "picture_as_pdf", lambda: work(DRAWINGS, ready, lambda: _deliver(
                plates.ready(SESSION.results), "pdf", "_gambar.pdf", "PDF"), "Menggambar lembar")).mark("unduh-pdf-gambar")
        report_area(DRAWINGS, whole, ready, pages)
        ui.label("Logo hanya ada di PDF. Lembar tulangan bertanda BELUM FINAL karena lentur melintang belum termasuk. Berat tulangan tanpa "
                 "sambungan lewatan, kait, dan sisa potongan.").classes("teks-bantu")

    def show() -> None:
        r, names = SESSION.results, plates.ready(SESSION.results)
        if not names:
            ui.label(plates.obstacle(r, "umum")).classes("teks-sub").mark("tanpa-gambar")
            return
        if state["kelompok"] not in names:
            state["kelompok"], state["lembar"] = names[0], 0

        def pick(e: Any) -> None:
            state["kelompok"], state["lembar"] = e.value, 0
            redraw()

        def go(k: int | None) -> None:
            if k is not None and k != state["lembar"]:
                state["lembar"] = k
                redraw()

        found = plates.plate_set(r, state["kelompok"])
        k = state["lembar"] = min(state["lembar"], len(found.specs) - 1)
        with ui.row().classes("w-full items-center gap-x-4 gap-y-2"):
            ui.toggle({key: GROUPS[key].title for key in names}, value=state["kelompok"], on_change=pick).props(_TOGGLE).mark("pilih-kelompok")
        with ui.row().classes("w-full items-center gap-x-3 gap-y-2"):
            ui.select({i: f"{found.number(i)}  {spec.title}" for i, spec in enumerate(found.specs)}, value=k, label="Lembar",
                      on_change=lambda e: go(e.value)).classes("grow max-w-[520px]").mark("pilih-lembar")
            with ui.row().classes("items-center gap-1 no-wrap"):
                _turner(len(found.specs), k, go, "Lembar")

        def make() -> bytes:
            from bcat.drawing.plates.board import png
            return png(found, k, _SCREEN)
        Preview("lembar-gambar").show(make, f"{found.number(k)} {found.specs[k].title}")

    with c.card("Pratinjau lembar", "visibility", "Klik lembarnya untuk memperbesar."):
        redraw = c.live(show, "w-full gap-3")


# --- tab laporan -----------------------------------------------------------------------------------------

def _part(key: ReportPart) -> None:
    """Pilihan satu bab atau lampiran; yang belum tersedia menyebut sebabnya."""
    def write(p: Project, on: bool) -> None:
        kept = [x for x in p.report.skipped if x != key]
        p.report.skipped = kept if on else [*kept, key]

    title = report.TITLES[key]
    with ui.column().classes("gap-0"):
        box = c.check(None, f"Cetak {title}", text=title, read=lambda p: key not in p.report.skipped, write=write).mark(f"bab-{key}")

        def reason() -> None:
            text = "" if report.obstacle(SESSION.results) else report.missing(SESSION.results).get(key, "")
            box.set_enabled(not text)
            if text:
                ui.label(text).classes("teks-bantu ml-8").mark(f"sebab-{key}")
        c.live(reason, "gap-0")


async def _write_report() -> None:
    r, generation = SESSION.results, SESSION.generation
    found = await run.io_bound(store.make, r, generation, ACTIVITY.say)
    if found is not None:
        ACTIVITY.tell(f"Laporan {len(found.pages)} halaman selesai.", "check_circle", "positive")
        SESSION.announce()


def _report_tab(state: dict[str, Any]) -> None:
    def ready() -> bool:
        return not report.obstacle(SESSION.results)

    with c.card("Laporan perhitungan", "description", "Dokumen PDF dengan sampul, daftar isi, bab, dan lampiran. Hitungan lengkap tulangan box ditulis sebagai lembar hitung di lampirannya."):
        with ui.row().classes("w-full items-start gap-x-12 gap-y-4"):
            for title, parts in (("Bab", report.CHAPTERS), ("Lampiran", report.APPENDICES)):
                with ui.column().classes("gap-1"):
                    c.section_title(title)
                    for key in parts:
                        _part(key)
        ui.label("Pendahuluan dan Kesimpulan selalu ikut. Bab yang tidak tersedia atau tidak dipilih disebut di Kesimpulan.").classes("teks-bantu")

        def blocked() -> None:
            if text := report.obstacle(SESSION.results):
                ui.label(text).classes("teks-sub").mark("tanpa-laporan")
        c.live(blocked)
        button = c.button("Buat laporan", "print", lambda: work(REPORT, ready, _write_report, "Menulis laporan"), main=True).mark("buat-laporan")
        report_area(REPORT, button, ready)

    def show() -> None:
        found = store.latest(SESSION.generation)
        if found is None:
            ui.label("Tekan Buat laporan untuk melihat halamannya di sini.").classes("teks-sub").mark("belum-dibuat")
            return
        if store.outdated(SESSION.results):
            with ui.row().classes("items-center gap-2 no-wrap").mark("laporan-lama"):
                ui.icon("warning", color="warning", size="xs")
                ui.label("Desain, hasil, atau kopnya sudah berubah sejak laporan ini dibuat. Buat lagi supaya sesuai.").classes("text-sm")
        k = state["halaman"] = min(state["halaman"], len(found.pages) - 1)

        def go(page: int) -> None:
            state["halaman"] = page
            redraw()

        with ui.row().classes("w-full items-center gap-x-3 gap-y-2"):
            _turner(len(found.pages), k, go, "Halaman")
            ui.space()
            save = c.button("Unduh PDF", "download", None, main=True).mark("unduh-laporan")
            save.on_click(lambda: files.save_bytes(found.pdf, "_laporan.pdf", "PDF"))
        with ui.element("div").classes("w-full max-w-[820px] mx-auto"):
            Preview("halaman-laporan").show(lambda: found.pages[k], f"Halaman {k + 1}")

    with c.card("Pratinjau laporan", "visibility", "Laporan terakhir tersimpan sampai aplikasi ini ditutup."):
        redraw = c.live(show, "w-full gap-3")


# --- tab kop ---------------------------------------------------------------------------------------------

_FIELDS = (("Client", "client"), ("Project No", "project_number"), ("Job", "job"), ("Version", "version"), ("Engineer", "engineer"),
           ("Checked By", "checked_by"), ("Reviewer", "reviewer"))


def _picture(name: str, what: str, empty: str, pick: Callable[[], Any]) -> None:
    """Gambar unggahan pengguna di kop atau sampul, dengan tombol ganti dan hapus."""
    def show() -> None:
        found = getattr(SESSION.project.report, name)
        if found:
            ui.element("img").props.update({"src": found, "alt": what})
        else:
            ui.label(empty).classes("teks-sub").mark(f"tanpa-{name}")
        with ui.row().classes("gap-2"):
            c.button(f"Ganti {what.lower()}" if found else f"Pilih {what.lower()}", "upload_file", pick).mark(f"pilih-{name}")
            if found:
                c.button("Hapus", "delete", lambda: c.attempt(lambda p: setattr(p.report, name, ""), f"{what} dihapus")).mark(f"hapus-{name}")
    c.live(show, "w-full gap-3 isi-logo", key=lambda: getattr(SESSION.project.report, name))


def _revisions() -> None:
    def add(p: Project) -> None:
        now = p.report
        now.revisions.append(Revision(name=now.version, date=now.date or report.today()))

    path = "report.revisions"
    if SESSION.project.report.revisions:
        with c.table(["Revisi", "<Tanggal", "<Keterangan", ""]):
            for k in range(len(SESSION.project.report.revisions)):
                with ui.element("tr"):
                    for name, hint, wide in (("name", "Nama revisi", "w-24"), ("date", "Tanggal revisi", "w-36"), ("description", "Keterangan revisi", "w-full min-w-[260px]")):
                        with c.cell("kiri").classes("w-full" if name == "description" else ""):       # keterangannya mendapat sisa lebar tabel
                            c.text("", f"{path}.{k}.{name}", hint=f"{hint} {k + 1}").classes(wide)
                    with c.cell():
                        c.small_button("delete", f"Hapus revisi {k + 1}", lambda k=k: c.attempt(lambda p: p.report.revisions.pop(k))).mark(f"hapus-revisi-{k}")
    else:
        ui.label("Belum ada revisi; yang ditulis di laporan hanya versi sekarang.").classes("teks-sub").mark("tanpa-revisi")
    c.button("Tambah revisi", "add", lambda: c.attempt(add)).props("dense").mark("tambah-revisi")


def _kop_tab(_: dict[str, Any]) -> None:
    with c.card("Kop gambar dan laporan", "badge", "Dipakai di setiap lembar gambar dan halaman laporan. Tersimpan di file proyek, dan tidak "
                "mengubah hitungan."):
        with c.fields(240):
            for label, name in _FIELDS:
                c.text(label, f"report.{name}")
            c.text("Tanggal", "report.date", hint="Kosong = tanggal pembuatannya").props(f'placeholder="{report.today()}" stack-label')
            c.text("Awalan nomor gambar", "report.prefix")
        ui.label("Nama proyek dan lokasinya dari halaman Proyek. Di halaman Verifikasi Dokumen, Engineer ditulis sebagai Disiapkan oleh, Checked By sebagai Dicek oleh, "
                 "dan Reviewer sebagai Disetujui oleh.").classes("teks-bantu")
    with c.card("Logo", "image", "PNG atau JPEG. Tampil di kop gambar, sampul laporan, dan halaman judulnya."):
        _picture("logo", "Logo", "Belum ada logo; kop dan sampulnya dicetak tanpa logo.", files.pick_logo)
    with c.card("Halaman depan laporan", "menu_book", "Hanya dipakai di laporan."):
        with c.fields(240):
            c.text("Judul laporan", "report.title", hint="Di sampul dan kaki setiap halaman").props('placeholder="Laporan Perhitungan" stack-label')
            c.text("Nomor dokumen", "report.document_number")
        c.section_title("Riwayat revisi")
        c.live(_revisions, "w-full gap-3", key=lambda: len(SESSION.project.report.revisions))
        c.section_title("Gambar sampul")
        _picture("cover", "Gambar sampul", "Sampulnya memakai gambar jembatan dari desain ini. Bisa diganti dengan gambar PNG atau JPEG, sebaiknya tegak seukuran A4.", files.pick_cover)


# --- halaman ---------------------------------------------------------------------------------------------

TABS: dict[str, tuple[str, Callable[[dict[str, Any]], None]]] = {
    "gambar": ("Gambar", _drawings_tab), "laporan": ("Laporan", _report_tab), "kop": ("Kop", _kop_tab)}


def build() -> None:
    c.page_title("Gambar & Laporan", "Gambar A3 siap cetak dan laporan perhitungan dari desain ini.", "print")
    state = c.view_state("gambar-laporan", tab="gambar", kelompok="umum", lembar=0, halaman=0)

    @ui.refreshable
    def tab() -> None:
        TABS[state["tab"]][1](state)

    def pick(e: Any) -> None:
        state["tab"] = e.value
        tab.refresh()

    with ui.tabs(value=state["tab"], on_change=pick).props("no-caps inline-label align=left active-color=primary").classes("w-full").mark(
            "tab-gambar-laporan"):
        for key, (title, _) in TABS.items():
            ui.tab(key, label=title)
    with ui.column().classes("w-full gap-5"):
        tab()
