"""Jendela Sambungan Claude: izinnya, keterangannya, dan yang terakhir dikerjakan Claude."""

from __future__ import annotations

from nicegui import ui

from bcat.ui.claude.door import ALLOWED, allow, allowed
from bcat.ui.claude.screen import HISTORY

#: Baris riwayat yang tampil.
_SHOWN = 12


def show() -> None:
    with ui.dialog(value=True) as dialog, ui.card().classes("kartu p-6 gap-4 w-full max-w-[640px]"):
        ui.label("Sambungan Claude").classes("text-lg font-semibold")
        ui.label("Claude bisa bekerja di aplikasi yang sedang terbuka ini: membaca desain dan hasilnya, mengubah isian, dan menjalankan "
                 "analisis. Setiap perubahan bisa dibatalkan dengan Undo.").classes("text-sm")
        with ui.column().classes("gap-1"):
            ui.label("Claude boleh").classes("text-sm font-medium")
            ui.radio(ALLOWED, value=allowed(), on_change=lambda e: allow(e.value)).props("inline dense").classes("-ml-1").mark("izin-claude")
        ui.label("Isi proyek yang dibaca Claude masuk ke percakapannya, jadi datanya keluar dari komputer ini. Untuk proyek yang tidak boleh "
                 "keluar, pilih Tidak. Pilihan ini berlaku untuk semua proyek dan diingat di komputer ini. MAPI-Key tidak pernah ikut.").classes("teks-sub")
        ui.label("Terakhir").classes("text-sm font-medium")
        box = ui.column().classes("w-full gap-1 max-h-[40vh] overflow-auto no-wrap").mark("riwayat-claude")
        drawn: list[object] = [None]

        def draw() -> None:
            if (now := tuple(HISTORY)[:_SHOWN]) == drawn[0]:
                return
            drawn[0] = now
            box.clear()
            with box:
                if not now:
                    ui.label("Claude belum memakai aplikasi ini sejak dibuka.").classes("teks-sub")
                for entry in now:
                    with ui.row().classes("w-full items-baseline gap-3 no-wrap"):
                        ui.label(f"{entry.when:%H.%M}").classes("teks-bantu angka shrink-0")
                        ui.label(entry.text).classes("text-sm min-w-0 break-words" + (" font-medium" if entry.wrote else ""))
        draw()
        timer = ui.timer(1.0, draw)
        with ui.row().classes("w-full items-center justify-between gap-3"):
            ui.label("Pemasangannya di Claude Desktop: perintah bcat-mcp pasang.").classes("teks-bantu")
            ui.button("Tutup", on_click=dialog.close).props("flat no-caps")

    def closed(e: object) -> None:
        if not dialog.value:
            timer.cancel()
            dialog.delete()
    dialog.on_value_change(closed)
