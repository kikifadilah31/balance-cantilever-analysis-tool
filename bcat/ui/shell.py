"""Kerangka aplikasi: kepala halaman, navigasi berstatus, dan penggambaran ulang halaman."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from nicegui import app, ui

from bcat.ui import components as c
from bcat.ui import files, theme
from bcat.ui.state import SESSION, shape

TITLE = "Balance Cantilever Analysis Tool"
KEEP = "min-[900px]:shrink-0 min-[900px]:whitespace-nowrap"      # di bagian atas; yang dipotong nama proyeknya


@dataclass(frozen=True)
class Page:
    route: str
    title: str
    icon: str


PAGES = (
    Page("/", "Proyek", "folder_open"),
    Page("/material", "Material", "science"),
    Page("/tata-letak", "Tata Letak", "straighten"),
    Page("/penampang", "Penampang", "crop_landscape"),
    Page("/segmentasi", "Segmentasi", "view_week"),
    Page("/tendon", "Tendon", "cable"),
    Page("/stage", "Construction Stage", "timeline"),
    Page("/pembebanan", "Pembebanan", "local_shipping"),
    Page("/kombinasi", "Kombinasi", "functions"),
    Page("/kirim", "Kirim ke MIDAS", "send"),
    Page("/hasil", "Hasil Analisis", "query_stats"),
    Page("/tulangan", "Tulangan Box", "grid_on"),
    Page("/precamber", "Precamber", "height"),
    Page("/pratinjau", "Pratinjau & Ekspor", "view_in_ar"),
    Page("/gambar-laporan", "Gambar & Laporan", "print"),
)


def dark() -> bool:
    return bool(app.storage.general.get("gelap", False))


def _toggle_theme() -> None:
    app.storage.general["gelap"] = not dark()
    app.storage.client["tema"].set_value(dark())
    SESSION.announce()                            # grafik memakai warna tetap per tema


def _navigation() -> None:
    here = c.view_state("navigasi", rute="/")["rute"]
    status = SESSION.results.status
    with ui.list().classes("w-full py-3"):
        for i, page in enumerate(PAGES, 1):
            active = page.route == here
            item = ui.item(on_click=lambda route=page.route: ui.navigate.to(route))
            item.classes("nav-item" + (" nav-aktif" if active else "")).mark(f"nav-{page.title}")
            item.props("clickable dense")
            with item:
                with ui.item_section().props("avatar"):
                    ui.icon(page.icon, size="xs").classes("text-primary" if active else "opacity-70")
                with ui.item_section():
                    ui.item_label(f"{i}. {page.title}").classes("font-medium" if active else "")
                    ui.item_label(status[page.route].text).props("caption lines=1")
                code = status[page.route].code
                with ui.item_section().props("side"):
                    ui.icon(c.STATUS_ICON[code], size="xs", color=c.STATUS_COLOR[code]).props(
                        f'aria-label="{c.STATUS_WORD[code]}"')


def _project_name() -> None:
    with ui.row().classes("items-center gap-2 no-wrap min-w-0"):
        ui.label(SESSION.project.info.name or "Tanpa nama").classes(
            "text-base font-medium truncate max-w-[340px]").tooltip(
                str(SESSION.path) if SESSION.path else "Belum punya berkas")
        if SESSION.dirty:
            ui.badge("belum disimpan", color="amber-3", text_color="grey-10").props("rounded").classes("shrink-0")


def _history() -> None:
    with ui.row().classes("gap-0 no-wrap"):
        for icon, tip, action, on in (("undo", "Batalkan perubahan terakhir", SESSION.undo, SESSION.can_undo),
                                      ("redo", "Ulangi perubahan", SESSION.redo, SESSION.can_redo)):
            ui.button(icon=icon, on_click=action).props(
                f'flat round dense color=white aria-label="{tip}"').tooltip(tip).set_enabled(on)


def _menu(more: Sequence[tuple[str, Callable[[], object]]]) -> None:
    with ui.button(icon="more_vert").props('flat round color=white aria-label="Menu lain"'), ui.menu():
        for text, action in (("Buka proyek contoh…", files.new_example), ("Proyek kosong", files.new_empty),
                             ("Impor generator lama…", files.import_project),
                             ("Simpan sebagai…", lambda: files.save_project(True)),
                             *more, ("Tema terang / gelap", _toggle_theme)):
            ui.menu_item(text, on_click=action)


def _reminder(footer: ui.footer) -> None:
    """Model di Civil NX belum mengikuti isian. Di halaman Hasil Analisis kalimatnya ada di bawah judul."""
    text = "" if c.view_state("navigasi", rute="/")["rute"] == "/hasil" else SESSION.results.reminder
    footer.set_value(bool(text))
    if not text:
        return

    def go() -> None:
        c.view_state("hasil", tab="analisis")["tab"] = "analisis"
        ui.navigate.to("/hasil")

    with ui.row().classes("w-full items-center gap-3 no-wrap").props("role=status"):
        ui.icon("error", size="sm", color="warning").props('aria-label="Peringatan"')
        ui.label(text).classes("text-sm min-w-0").mark("pengingat")
        c.button("Ke Hasil Analisis", "query_stats", go).classes("shrink-0").mark("ke-hasil")


def frame(pages: dict[str, Callable[[], None]], menu: Sequence[tuple[str, Callable[[], object]]] = ()) -> None:
    """``menu``: isi tambahan di Menu lain."""
    theme.install()
    app.storage.client["tema"] = ui.dark_mode(dark())
    ui.query("body").classes("latar")
    path = ui.context.client.sub_pages_router.current_path.split("?")[0].split("#")[0]
    if path in pages:
        c.view_state("navigasi")["rute"] = path

    with ui.left_drawer(bordered=True).classes("latar p-0").props("width=262") as drawer:
        draw_navigation = c.live(_navigation, "w-full gap-0")
    with ui.header().classes("bg-[#1f4e79] text-white px-4 py-2"), \
            ui.row().classes("w-full items-center gap-2 no-wrap"):
        ui.button(icon="menu", on_click=drawer.toggle).props(
            'flat round color=white aria-label="Tampilkan navigasi"')
        ui.label(TITLE).classes(f"text-sm min-[900px]:text-lg leading-tight font-semibold tracking-tight {KEEP}")
        ui.separator().props("vertical dark").classes("mx-1 opacity-40")
        c.live(_project_name, "gap-0 min-w-0 items-stretch")
        ui.space()
        c.live(_history, "gap-0 shrink-0")
        ui.button("Buka", icon="file_open", on_click=files.open_project).props(
            "flat no-caps color=white").classes(f"rounded-lg {KEEP}").tooltip("Ctrl+O")
        ui.button("Simpan", icon="save", on_click=lambda: files.save_project()).props(
            "outline no-caps color=white").classes(f"rounded-lg {KEEP}").tooltip("Ctrl+S").mark("simpan")
        _menu(menu)
    with ui.footer(value=False).classes("pengingat px-4 py-2") as footer:
        draw_reminder = c.live(lambda: _reminder(footer), "w-full gap-0")
    ui.on("bcat-simpan", lambda: files.save_project())
    ui.on("bcat-buka", files.open_project)
    ui.on("bcat-gambar", files.save_picture)

    def wrap(route: str, build: Callable[[], None]) -> Callable[[], None]:
        def content() -> None:
            c.view_state("navigasi")["rute"] = route
            draw_navigation()
            draw_reminder()
            box = ui.column().classes("halaman w-full max-w-[1500px] mx-auto px-6 py-6 gap-5")
            drawn: list = [None]

            def redraw() -> None:
                now = SESSION.generation, shape(SESSION.project.model_dump())
                if now == drawn[0]:
                    return
                drawn[0] = now
                box.clear()
                with box:
                    build()

            SESSION.listen(box, redraw)           # sebelum isinya; lihat Session.listen
            redraw()
        return content

    ui.sub_pages({route: wrap(route, build) for route, build in pages.items()}).classes("w-full")
