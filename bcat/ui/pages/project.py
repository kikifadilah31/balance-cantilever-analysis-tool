"""Halaman Proyek: identitas, berkas, dan laporan impor."""

from __future__ import annotations

from nicegui import ui

from bcat.ui import components as c
from bcat.ui import files
from bcat.ui.state import SESSION


def _report() -> None:
    report = SESSION.import_report
    if report is None:
        return
    with c.card("Laporan impor", "fact_check",
                "Yang tidak ada di file generator lama perlu dilengkapi di halaman lain."):
        if not report:
            ui.label("Semua data terbaca.").classes("text-sm")
        for line in report:
            with ui.row().classes("items-start gap-2 no-wrap"):
                ui.icon("arrow_right", size="xs").classes("mt-0.5 opacity-60")
                ui.label(line).classes("text-sm")


def build() -> None:
    c.page_title("Proyek", "Identitas proyek dan berkasnya", "folder_open")
    _report()
    with ui.element("div").classes("tata-wadah"), \
            ui.element("div").classes("tata").style("grid-template-columns: minmax(0, 1fr) minmax(0, 380px)"):
        with c.card("Identitas", "badge"):
            c.text("Nama proyek", "info.name").classes("w-full")
            c.text("Lokasi", "info.location").classes("w-full")
            c.number("Nomor jembatan", "info.bridge_number", integer=True,
                     hint="Dipakai di nama group, misalnya B1_P02_DS_SG05").classes("w-48")
            c.text("Catatan", "info.notes", area=True).classes("w-full")
        with c.card("Berkas", "description"):
            c.live_label(lambda: str(SESSION.path) if SESSION.path else "Belum punya berkas",
                         "teks-sub break-all")
            with ui.column().classes("w-full gap-2"):
                c.button("Simpan", "save", lambda: files.save_project(), main=True).classes("w-full")
                c.button("Buka proyek", "file_open", files.open_project).classes("w-full")
                c.button("Impor generator lama", "move_to_inbox", files.import_project).classes("w-full")
                with ui.row().classes("w-full gap-2 no-wrap"):
                    c.button("Contoh", "note_add", files.new_example).classes("flex-1")
                    c.button("Kosong", "insert_drive_file", files.new_empty).classes("flex-1")
            paths = [p for p in files.recent() if p != SESSION.path]
            if paths:
                c.section_title("Terakhir dibuka")
                with ui.list().props("dense").classes("w-full"):
                    for path in paths:
                        with ui.item(on_click=lambda p=path: files.open_path(p)), ui.item_section():
                            ui.item_label(path.name)
                            ui.item_label(str(path.parent)).props("caption").classes("break-all")
