"""Halaman Pratinjau & Ekspor: keadaan setiap stage, model 3D, penampang, dan berkas DXF serta Excel."""

from __future__ import annotations

import io
import logging
import zipfile
from collections.abc import Callable
from typing import NamedTuple

import numpy as np
from nicegui import run, ui

from bcat.drawing import sheets
from bcat.drawing.workbook import workbook
from bcat.segmentation.issues import num
from bcat.segmentation.layout import TOL
from bcat.stages.state import StageState
from bcat.ui import components as c
from bcat.ui import drawings, files, shell
from bcat.ui.bridge_scene import VIEWS, BridgeScene
from bcat.ui.pages.stages import stage_browser
from bcat.ui.results import Results
from bcat.ui.state import SESSION

log = logging.getLogger(__name__)


class Export(NamedTuple):
    key: str
    title: str
    about: str
    icon: str
    suffix: str                   # di belakang nama proyek
    kind: str
    make: Callable[[Results], bytes]


def _workbook(r: Results) -> bytes:
    return workbook(r.geometry, r.schedule, {p.id: r.arm(p.id) for p in r.main_piers},
                    {p.id: r.capacity(p.id) for p in r.main_piers})


EXPORTS = (
    Export("excel", "Tabel segmen", "Segmen, ruas dek, sambungan, tendon, dan stage", "table_view", "_tabel.xlsx",
           "Buku kerja Excel", _workbook),
    Export("penampang", "Penampang", "Di setiap sambungan, dengan ducting dan ukuran", "crop_landscape", "_penampang.dxf",
           "Gambar DXF", lambda r: sheets.sections_dxf(r.geometry)),
    Export("memanjang", "Tampak memanjang", "Stasiun dan elevasi, segmen, pier, dan tendon", "straighten",
           "_memanjang.dxf", "Gambar DXF", lambda r: sheets.elevation_dxf(r.geometry)),
    Export("denah", "Denah", "Di koordinat alinyemen", "map", "_denah.dxf", "Gambar DXF",
           lambda r: sheets.plan_dxf(r.geometry)),
    Export("mesh", "Model 3D, mesh", "Ringan; di AutoCAD menjadi solid dengan CONVTOSOLID", "view_in_ar", "_3d.dxf",
           "Gambar DXF", lambda r: sheets.model_dxf(r.geometry)),
    Export("solid", "Model 3D, solid", "3DSOLID langsung; berkasnya sekitar 10 kali lebih besar", "category",
           "_3d_solid.dxf", "Gambar DXF", lambda r: sheets.model_dxf(r.geometry, solid=True)),
)


def archive(r: Results) -> bytes:
    """Semua berkas ekspor dalam satu ZIP."""
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
        for e in EXPORTS:
            z.writestr(files.file_name(e.suffix), e.make(r))
    return stream.getvalue()


# --- stage ----------------------------------------------------------------------------------

def _state(view: dict) -> StageState | None:
    """Stage pilihan; mulanya yang terakhir."""
    states = SESSION.results.stage_states
    if not states:
        return None
    if view["stage"] is None or view["stage"] >= len(states):
        view["stage"] = len(states) - 1
    return states[view["stage"]]


# --- 3D ---------------------------------------------------------------------------------------

def _scene(view: dict) -> BridgeScene | None:
    g = SESSION.results.geometry
    if g is None:
        ui.label("Tersedia setelah modelnya tanpa kesalahan. Lihat halaman Kirim ke MIDAS.").classes("teks-sub")
        return None
    with ui.row().classes("w-full items-center gap-x-5 gap-y-2"):
        def switch(label: str, name: str) -> None:
            def turn(e) -> None:
                view[name] = e.value
                _show(scene, view)
            ui.switch(label, value=view[name], on_change=turn).props("dense").mark(f"3d-{name}")
        switch("Ikuti stage di atas", "follow")
        switch("Tendon", "tendons")
        switch("Garis saja", "lines")
        ui.space()
        with ui.row().classes("gap-1"):
            for key, (title, _) in VIEWS.items():
                ui.button(title, on_click=lambda key=key: scene.look(key)).props("flat dense no-caps").classes("px-2")
    with c.picture("3d", "Model 3D"):
        scene = BridgeScene(g, shell.dark())
    ui.label("Tarik untuk memutar, tarik dengan tombol kanan untuk menggeser. Klik gambarnya dulu untuk "
             "memperbesar dengan roda tetikus.").classes("teks-bantu")
    _show(scene, view)
    return scene


def _show(scene: BridgeScene, view: dict) -> None:
    scene.show(_state(view) if view["follow"] else None, view["tendons"], view["lines"])


# --- penampang ----------------------------------------------------------------------------------

def _section(view: dict) -> None:
    r = SESSION.results
    station, state = c.picked_station(view), _state(view)
    try:
        section = r.sections.at(station, view.get("side", "after"))
    except Exception:
        ui.label("Penampang tidak bisa dihitung di stasiun ini.").classes("text-sm text-negative")
        return
    ducts = []
    for t in r.tendons.tendons:
        if t.name in r.paths and t.start - TOL <= station <= t.end + TOL and (state is None or t.group in state.tendons):
            path = r.paths[t.name]
            y, z = (float(np.interp(station, path[:, 0], path[:, k])) for k in (1, 2))
            ducts.append((y, z, r.project.materials.tendon.duct, drawings.TENDON_COLOR[t.kind],
                          f"{t.name}\ny {c.show(y, 3)} m, z {c.show(z, 3)} m"))
    here = [b for b in r.layout.blocks if b.start - TOL <= station <= b.end + TOL]
    block = here[0 if view.get("side") == "before" else -1]
    ui.label(f"{block.name}, {len(ducts)} tendon sudah ditarik" if state else block.name).classes(
        "teks-sub").mark("isi-penampang")
    c.drawing(drawings.elevation(r.project, r.sections, marker=station, tall=True), f"Letak penampang di stasiun {num(station, 2)}")
    with ui.element("div").classes("w-full max-w-[760px]"):
        c.drawing(drawings.cross_section(section, max(x.profile.depth_pier for x in r.main_piers), ducts),
                  f"Potongan melintang di stasiun {num(station, 2)}" + (f", stage {state.stage.name}" if state else ""))
    ui.label("Dilihat ke arah stasiun turun.").classes("teks-bantu")


# --- ekspor ---------------------------------------------------------------------------------------

async def _export(button: ui.button, suffix: str, kind: str, make: Callable[[Results], bytes]) -> None:
    """Dibuat di luar rangkaian tampilan supaya halaman tidak macet."""
    client, results = ui.context.client, SESSION.results
    button.props("loading")
    try:
        data = await run.io_bound(make, results)
    except Exception as exc:
        log.exception("ekspor gagal")
        with client:
            ui.notify(f"Berkas gagal dibuat: {exc}", type="negative", position="bottom-right", multi_line=True)
        return
    finally:
        button.props(remove="loading")
    if data is not None:                          # None: aplikasi sedang ditutup
        await files.save_bytes(data, suffix, kind)


def _exports() -> None:
    if SESSION.results.geometry is None:
        ui.label("Berkas dibuat dari model, jadi perbaiki dulu kesalahan ini:").classes("teks-sub")
        c.issue_list([i for i in SESSION.results.model_issues if i.level == "error"])
        return

    def save_button(label: str, mark: str, *what, main: bool = False) -> None:
        button = c.button(label, "download", lambda: _export(button, *what), main=main).props("dense").mark(mark)

    for i, e in enumerate(EXPORTS):
        with ui.row().classes("w-full items-center gap-3 no-wrap py-1").style(
                "border-top: 1px solid var(--garis)" if i else ""):
            ui.icon(e.icon, size="sm").classes("opacity-70")
            with ui.column().classes("flex-1 gap-0 min-w-0"):
                ui.label(e.title).classes("text-sm font-medium")
                ui.label(e.about).classes("teks-bantu")
            save_button(e.suffix.rpartition(".")[2].upper(), f"ekspor-{e.key}", e.suffix, e.kind, e.make)
    save_button("Semua dalam satu ZIP", "ekspor-semua", "_ekspor.zip", "Arsip ZIP", archive, main=True)
    ui.label("Semua gambar 1:1 dalam meter. Garisnya dari model yang dikirim ke MIDAS.").classes("teks-bantu")


def build() -> None:
    c.page_title("Pratinjau & Ekspor", "Keadaan setiap stage, model 3D, DXF, dan Excel", "view_in_ar")
    if not SESSION.results.layout.blocks:
        ui.label("Isi pier dan segmen dulu di halaman Tata Letak.").classes("teks-sub")
        return
    view = c.view_state("pratinjau", stage=None, follow=True, tendons=True, lines=False)
    scene: list[BridgeScene | None] = [None]

    def changed() -> None:
        if scene[0] is not None and view["follow"]:
            _show(scene[0], view)
        redraw()

    def draw_scene() -> None:
        scene[0] = _scene(view)

    with c.card("Tahapan pelaksanaan", "timeline"):
        c.live(lambda: stage_browser(view, changed))
    with c.card("Model 3D", "view_in_ar"):
        c.live(draw_scene)
    with c.columns() as (left, right):
        with left, c.card("Ekspor", "download"):
            c.live(_exports)
        with right, c.card("Penampang di stasiun", "crop_landscape", "Dengan tendon yang sudah ditarik di stage pilihan."):
            c.station_picker(view, lambda: redraw())
            redraw = c.live(lambda: _section(view))
