"""Dialog pilihan proyek contoh, dengan tampak samping setiap jembatan."""

from __future__ import annotations

from functools import lru_cache

from nicegui import run, ui

from bcat.project.examples import EXAMPLES, Example
from bcat.project.model import Project
from bcat.segmentation.layout import build_layout
from bcat.segmentation.profile import DeckSections
from bcat.ui import drawings


@lru_cache(maxsize=None)
def _built(key: str) -> Project:
    return next(e for e in EXAMPLES if e.key == key).build()


@lru_cache(maxsize=None)
def picture(key: str) -> str:
    project = _built(key)
    return drawings.silhouette(project, DeckSections(project, build_layout(project)))


def project(example: Example) -> Project:
    """Salinan baru, karena proyek yang terbuka akan diubah pengguna."""
    return _built(example.key).model_copy(deep=True)


async def pick() -> Example | None:
    """Contoh yang dipilih; ``None`` bila dibatalkan."""
    with ui.dialog() as dialog, ui.card().classes("kartu p-6 gap-4").style("width: min(1120px, 94vw); max-width: none"):
        ui.label("Proyek contoh").classes("text-lg font-semibold")
        ui.label("Pilih satu untuk dibuka. Semuanya terisi lengkap dari pier sampai kombinasi beban, tetapi hanya untuk mencoba dan melihat "
                 "cara mengisinya, bukan desain jadi.").classes("teks-sub")
        boxes = {}
        with ui.element("div").classes("daftar-contoh"):
            for example in EXAMPLES:
                with ui.element("button").props('type="button"').classes("contoh").on(
                        "click", lambda _, example=example: dialog.submit(example)).mark(f"contoh-{example.key}"):
                    boxes[example.key] = ui.html("", sanitize=False).classes("gambar-contoh")
                    ui.label(example.title).classes("font-medium")
                    ui.label(example.about).classes("teks-bantu")
        with ui.row().classes("w-full justify-end"):
            ui.button("Batal", on_click=lambda: dialog.submit(None)).props("flat no-caps").mark("batal")

        async def draw() -> None:
            for key, box in boxes.items():
                svg = await run.io_bound(picture, key)      # yang pertama kali perlu menyusun proyeknya
                if box.is_deleted:
                    return
                box.set_content(svg)
        ui.timer(0.05, draw, once=True)
    answer = await dialog
    dialog.delete()
    return answer
