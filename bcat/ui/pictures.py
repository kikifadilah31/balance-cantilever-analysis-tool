"""Gambar yang dibuat di luar rangkaian tampilan, dan tombol unduhnya."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable

from nicegui import run, ui

from bcat.ui import components as c
from bcat.ui import files
from bcat.ui.results import Results

_PAUSE = 0.15                     # s; selama penggeser ditarik gambarnya belum dibuat


class Preview:
    """Satu gambar PNG. Hanya permintaan terakhir yang ditampilkan."""

    def __init__(self, name: str) -> None:
        self.name, self.wanted = name, 0
        self.box = ui.element("div").classes("pratinjau w-full").mark(name)

    def show(self, make: Callable[[], bytes], title: str) -> None:
        self.wanted += 1
        mine = self.wanted

        def produce() -> bytes | None:
            return make() if mine == self.wanted else None

        async def draw() -> None:
            await asyncio.sleep(_PAUSE)
            if mine != self.wanted:
                return
            try:
                data = await run.io_bound(produce)
            except Exception as exc:
                data, failed = None, f"Gambar gagal dibuat: {exc}"
            else:
                failed = ""
            if mine != self.wanted or self.box.is_deleted:
                return
            self.box.clear()
            with self.box:
                if failed:
                    ui.label(failed).classes("text-sm text-negative")
                elif data:
                    self._image(base64.b64encode(data).decode("ascii"), title)

        with self.box:
            ui.timer(0, draw, once=True)

    def _image(self, data: str, title: str) -> None:
        def large() -> None:
            with ui.dialog().props("maximized") as dialog, ui.card().classes("kartu w-full h-full p-3 gap-2"):
                with ui.row().classes("w-full items-center justify-between no-wrap"):
                    ui.label(title).classes("text-sm font-semibold")
                    ui.button(icon="close", on_click=dialog.close).props('flat dense aria-label="Tutup"')
                with ui.element("div").classes("w-full flex-1 overflow-auto"):
                    ui.element("img").classes("max-w-none").props.update({"src": f"data:image/png;base64,{data}", "alt": title})
            dialog.on("hide", dialog.delete)
            dialog.open()

        image = ui.element("img").classes("lembar").on("click", large).mark(f"{self.name}-gambar")
        image.props.update({"src": f"data:image/png;base64,{data}", "alt": title, "title": "Klik untuk memperbesar"})


def download(label: str, name: str, suffix: str, kind: str, make: Callable[[Results], bytes], main: bool = False) -> ui.button:
    button = c.button(label, "download", lambda: files.export(button, suffix, kind, make), main=main).props("dense").mark(name)
    return button
