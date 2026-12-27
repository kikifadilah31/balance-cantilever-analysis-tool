"""Halaman Penampang: bentuk dasar, profil per pier, tebal SGCW, bagian solid, dan hasil di stasiun mana pun."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from importlib.resources import files as package_files
from typing import Any

from nicegui import ui

from bcat.box.box_girder_logic import BoxGirderParams
from bcat.box.psc_1cell import (INNER_MAIN, JOINT_FIELDS, JOINT_SUBS, OUTER_MAIN, WEB_CONSTANT_ANGLE,
                                WEB_CONSTANT_BOTTOM)
from bcat.box.section_model import psc_to_config
from bcat.fem.midas.psc_native import legacy_to_psc
from bcat.project import edit
from bcat.project.model import (LegacySection, MainPier, Project, PscSection, SegmentThickness,
                                ThicknessByDistance, ThicknessPoint)
from bcat.segmentation.issues import num
from bcat.segmentation.profile import UNDIVIDED
from bcat.ui import components as c
from bcat.ui import drawings
from bcat.ui.state import SESSION, get_path, set_path

ASSETS = package_files("bcat.ui") / "assets"
MODELS = {"legacy": "L1 / S1 / depth", "psc_1cell": "MIDAS PSC-1CELL"}
WEB_BEHAVIOR = {WEB_CONSTANT_BOTTOM: "Lebar bawah tetap", WEB_CONSTANT_ANGLE: "Kemiringan web tetap"}
WEB_HINT = "Yang dipertahankan saat tinggi box berubah"


# --- bentuk dasar --------------------------------------------------------------------

#: Dimensi L1/S1 terakhir sebelum pindah ke PSC-1CELL; bentuk PSC tidak bisa diubah balik.
_last_legacy: dict[str, Any] = {}


def _switch_model(kind: str) -> None:
    section = SESSION.project.section
    if kind == section.kind:
        return
    if kind == "psc_1cell":
        assert isinstance(section, LegacySection)
        _last_legacy[str(SESSION.generation)] = section
        c.attempt(lambda p: setattr(p, "section", PscSection(dims=psc_to_config(legacy_to_psc(p.section.base())))),
                  "Bentuknya sama, sekarang memakai dimensi PSC-1CELL")
        return
    kept = _last_legacy.get(str(SESSION.generation))
    c.attempt(lambda p: setattr(p, "section", kept or LegacySection()),
              "Dimensi PSC-1CELL tidak bisa diubah menjadi L1/S1. Dipakai "
              + ("dimensi L1/S1 sebelumnya." if kept else "dimensi bawaan."))


def _legacy_fields() -> None:
    names = list(BoxGirderParams.__dataclass_fields__)
    groups = (("Lebar dan tinggi (m)", ["L1", "S1_TOP", "L2", "S1_BOT", "depth"]),
              ("Tebal (m)", ["t1", "t2", "t3", "t4", "t5"]),
              ("Haunch (m)", [n for n in names if n.startswith("f")]))
    for title, members in groups:
        c.section_title(title)
        with c.fields(92) as grid:
            if title.startswith("Haunch"):        # satu haunch per pasang, kiri lalu kanan
                grid.style("grid-template-columns: repeat(4, minmax(0, 1fr))")
            for name in members:
                c.number(name, f"section.params.{name}")
    c.choice("Web saat tinggi berubah", "section.params.web_behavior", WEB_BEHAVIOR, hint=WEB_HINT).classes("w-64")


def _psc_fields() -> None:
    for title, members in (("Luar (m)", OUTER_MAIN), ("Dalam (m)", [n for n in INNER_MAIN if n != "BI4"])):
        c.section_title(title)
        with c.fields(92):
            for name in members:
                c.number(name, f"section.dims.{name}")
    c.section_title("Titik haunch (m)")
    with ui.element("div").classes("grid w-full gap-2 items-center").style(
            "grid-template-columns: 84px repeat(2, minmax(0, 120px))"):
        for joint in JOINT_FIELDS:
            path = f"section.dims.joints.{joint}"
            switch = ui.switch(joint, value=get_path(SESSION.project, path)).props("dense")
            subs = [c.number(name, f"section.dims.{name}") for name in JOINT_SUBS[joint]]

            def follow(switch: ui.switch = switch, subs: list = subs, path: str = path) -> None:
                on = get_path(SESSION.project, path)
                switch.set_value(on)
                for field in subs:
                    field.set_enabled(on)

            follow()
            switch.on_value_change(lambda e, path=path: c.attempt(lambda p: set_path(p, path, e.value)))
            SESSION.listen(switch, follow)
    c.choice("Web saat tinggi berubah", "section.dims.web_behavior", WEB_BEHAVIOR, hint=WEB_HINT).classes("w-64")


def _shape_tab() -> None:
    kind = SESSION.project.section.kind
    with c.columns() as (left, right):
        with left, c.card("Dimensi", "square_foot"):
            ui.toggle(MODELS, value=kind, on_change=lambda e: _switch_model(e.value)).props(
                "no-caps unelevated").mark("model-penampang")
            _legacy_fields() if kind == "legacy" else _psc_fields()
        with right:
            _shape_view(kind)


def _shape_view(kind: str) -> None:
    def shape() -> None:
        try:
            section = SESSION.results.sections.builder.base_section()
        except Exception:                         # alasannya ada di daftar temuan
            ui.label("Bentuk ini tidak bisa digambar.").classes("text-sm text-negative")
            return
        c.drawing(drawings.cross_section(section), "Bentuk penampang acuan")

    with c.card("Bentuk sekarang", "crop_landscape", "Tanpa superelevasi. Tinggi, pelat atas, pelat bawah, dan "
                                                     "web di sini hanya acuan bentuk; nilai di setiap stasiun "
                                                     "diambil dari profil pier."):
        c.live(shape)
    with c.card("Notasi", "schema"), ui.element("div").classes("notasi"):
        name = "notasi_legacy.png" if kind == "legacy" else "notasi_psc_1cell.png"
        ui.image(str(ASSETS / name)).props('alt="Notasi dimensi penampang"')


# --- tebal ----------------------------------------------------------------------------

def _draw(*views: Callable[..., str], **region: Any) -> None:
    """Gambar sepanjang dek dengan skala memanjang yang sama; digeser mendatar bila jendelanya sempit."""
    drawn, failed = [], False
    for view in views:
        try:
            drawn.append(view(SESSION.project, SESSION.results.sections, **region))
        except Exception:                         # alasannya ada di daftar temuan
            failed = True
    if failed:
        ui.label("Bentuk ini tidak bisa digambar.").classes("text-sm text-negative")
    elif not any(drawn):
        ui.label("Letaknya belum bisa dihitung. Lihat halaman Tata Letak.").classes("teks-sub")
    if any(drawn):
        with ui.element("div").classes("gambar-lebar"):
            for svg in filter(None, drawn):
                c.drawing(svg)


_cut = partial(drawings.elevation, slabs=True)


def _thickness(path: str, title: str, pier: int | None = None, from_text: str = "as pier") -> None:
    """Editor tebal di ``path``. ``pier``: boleh per segmen, bukan hanya per jarak."""
    rule = get_path(SESSION.project, path)
    with ui.column().classes("w-full gap-2 min-w-0"):
        with ui.row().classes("items-center w-full gap-3"):
            c.section_title(title)
            if pier is not None and (SESSION.project.piers[pier].segments or rule.kind == "segment"):
                def switch(kind: str) -> None:
                    change = edit.thickness_by_segment if kind == "segment" else edit.thickness_by_distance
                    c.attempt(lambda p: set_path(p, path, change(p.piers[pier], get_path(p, path))))
                ui.toggle({"segment": "Per segmen", "distance": "Per jarak"}, value=rule.kind,
                          on_change=lambda e: switch(e.value)).props('no-caps unelevated padding="2px 12px"')
        if rule.kind == "segment":
            _by_segment(path, rule)
        else:
            _by_distance(path, rule, from_text)
            if pier is not None:
                c.live(lambda: _joint_points(path, pier), "w-full gap-2")


def _joint_points(path: str, pier: int) -> None:
    """Titik tebal di tengah segmen, dan tombol untuk menggesernya ke sambungan."""
    count = edit.off_joint(SESSION.project.piers[pier], get_path(SESSION.project, path))
    if count:
        with ui.row().classes("items-center gap-3"):
            ui.label(f"{count} titik jatuh di tengah segmen.").classes("text-sm")
            c.button("Sesuaikan ke sambungan", "align_horizontal_center", lambda: c.attempt(
                lambda p: set_path(p, path, edit.snap_thickness(p.piers[pier], get_path(p, path))))).props(
                    "dense").tooltip("Geser ke sambungan segmen terdekat").mark(f"sambungan-{path}")


def _delete(path: str, i: int) -> None:
    c.small_button("delete", f"Hapus baris {i + 1}",
                   lambda: c.attempt(lambda p: get_path(p, path).pop(i)))


def _by_segment(path: str, rule: Any) -> None:
    if rule.segments:
        with c.table(["Dari", "Sampai", "Sisi pier|m", "Sisi ujung|m", ""], left=0):
            for i in range(len(rule.segments)):
                row = f"{path}.segments.{i}"
                with ui.element("tr"):
                    for name, options in (("first", {"integer": True}), ("last", {"integer": True}),
                                          ("start", {}), ("end", {"optional": True})):
                        with c.cell():
                            c.number(path=f"{row}.{name}", **options).classes("w-20")
                    with c.cell():
                        _delete(f"{path}.segments", i)

    def add(p: Project) -> None:
        found = get_path(p, path)
        n = max((s.last for s in found.segments), default=-1) + 1
        found.segments.append(SegmentThickness(first=n, last=n, start=found.default))

    with ui.row().classes("items-center gap-3"):
        c.number("Segmen lain", f"{path}.default", unit="m").classes("w-36")
        c.button("Baris", "add", lambda: c.attempt(add)).props("dense")
    ui.label("Nomor 0 = pier table, 1 = SG01. Sisi ujung diisi bila tebalnya berubah linier di dalam "
             "satu segmen.").classes("teks-bantu")


def _by_distance(path: str, rule: Any, from_text: str) -> None:
    with c.table(["Jarak|m", "Tebal|m", ""], left=0):
        for i in range(len(rule.points)):
            with ui.element("tr"):
                for name in ("distance", "thickness"):
                    with c.cell():
                        c.number(path=f"{path}.points.{i}.{name}").classes("w-24")
                with c.cell():
                    if len(rule.points) > 1:
                        _delete(f"{path}.points", i)

    def add(p: Project) -> None:
        points = get_path(p, path).points
        points.append(ThicknessPoint(distance=points[-1].distance + 1, thickness=points[-1].thickness))

    c.button("Titik", "add", lambda: c.attempt(add)).props("dense")
    ui.label(f"Jarak dari {from_text}. Linier di antara titik, tetap di luarnya.").classes("teks-bantu")


# --- profil pier ----------------------------------------------------------------------

def pier_toggle(state: dict[str, Any], redraw: Any) -> int | None:
    """Pilihan pier utama; mengembalikan indeksnya di ``project.piers``."""
    mains = {i: p.id for i, p in enumerate(SESSION.project.piers) if isinstance(p, MainPier)}
    if not mains:
        return None
    if state.get("pier") not in mains:
        state["pier"] = next(iter(mains))

    def pick(e: Any) -> None:
        state["pier"] = e.value
        redraw()

    ui.toggle(mains, value=state["pier"], on_change=pick).props("no-caps unelevated").mark("pilih-pier")
    return state["pier"]


def copy_button(label: str, tip: str, copy: Any, pier: int) -> None:
    if len(SESSION.results.main_piers) > 1:
        c.button(label, "content_copy", lambda: c.attempt(
            lambda p: copy(p, p.piers[pier].id), "Disalin ke semua pier utama lain")).props("dense").tooltip(tip)


def _profile_tab() -> None:
    state = c.view_state("penampang")

    @ui.refreshable
    def content() -> None:
        with ui.row().classes("items-center gap-3 w-full"):
            pier = pier_toggle(state, content.refresh)
            if pier is None:
                ui.label("Isi pier dulu di halaman Tata Letak.").classes("teks-sub")
                return
            copy_button("Salin ke pier lain", "Profil tinggi dan semua tebal", edit.copy_profile, pier)
        path = f"piers.{pier}.profile"

        with c.card("Tinggi dan pelat bawah", "show_chart",
                    "Tetap di sekitar pier, lalu parabola yang mendatar di ujung lengan."):
            c.live(lambda: _draw(_cut, pier=pier))
            with c.fields(150):
                c.number("Tinggi di pier", f"{path}.depth_pier", unit="m")
                c.number("Tinggi di ujung", f"{path}.depth_tip", unit="m")
                c.number("Orde tinggi", f"{path}.depth_order", hint="2 = parabola biasa")
                c.number("Pelat bawah di pier", f"{path}.bottom_pier", unit="m")
                c.number("Pelat bawah di ujung", f"{path}.bottom_tip", unit="m")
                c.number("Orde pelat bawah", f"{path}.bottom_order", hint="2 = parabola biasa")
                c.number("Bagian tetap dari as", f"{path}.constant_length", unit="m", optional=True, empty="muka inti",
                         hint="Kosong = sampai muka inti pier table")
        with c.card("Web dan pelat atas", "layers"):
            c.live(lambda: _draw(drawings.plan_view, pier=pier))
            with ui.element("div").classes("grid w-full gap-8").style(
                    "grid-template-columns: repeat(auto-fit, minmax(min(100%, 420px), 1fr))"):
                _thickness(f"{path}.web", "Tebal web", pier)
                _thickness(f"{path}.top", "Tebal pelat atas", pier)

    content()


# --- SGCW -----------------------------------------------------------------------------

def _sgcw_tab() -> None:
    spans = SESSION.project.spans
    if not spans:
        ui.label("Isi bentang dulu di halaman Tata Letak.").classes("teks-sub")
        return
    ui.label("Kosong = sama dengan ujung lengan. Tinggi box di SGCW selalu sama dengan ujung lengan.").classes(
        "teks-sub")
    for i in (0, len(spans) - 1):
        with c.card(f"SGCW di S{i + 1:02d}", "view_sidebar") as head:
            if i == 0 and len(spans) > 1:
                def copy(p: Project) -> None:
                    for name in ("sgcw_web", "sgcw_top", "sgcw_bottom"):
                        rule = getattr(p.spans[0], name)
                        setattr(p.spans[-1], name, rule and rule.model_copy(deep=True))
                with head:
                    c.button("Salin ke bentang terakhir", "content_copy", lambda: c.attempt(copy)).props("dense").mark("salin-sgcw")
            c.live(lambda i=i: _draw(_cut, drawings.plan_view, span=i))
            with ui.element("div").classes("grid w-full gap-8").style(
                    "grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr))"):
                for name, title in (("sgcw_web", "Tebal web"), ("sgcw_top", "Tebal pelat atas"),
                                    ("sgcw_bottom", "Tebal pelat bawah")):
                    path = f"spans.{i}.{name}"
                    if get_path(SESSION.project, path) is None:
                        with ui.column().classes("gap-2"):
                            c.section_title(title)
                            ui.label("Sama dengan ujung lengan.").classes("teks-sub")

                            def fill(path: str = path, name: str = name, i: int = i) -> None:
                                k = 1 if i == 0 else len(SESSION.project.piers) - 2
                                pier = SESSION.project.piers[k]
                                arm = SESSION.results.layout.arms.get(k, pier.arm_length)
                                value = {"sgcw_web": pier.profile.web, "sgcw_top": pier.profile.top}.get(name)
                                tip = pier.profile.bottom_tip if value is None else value.at(
                                    arm, len(pier.segments) or UNDIVIDED, 1.0)
                                c.attempt(lambda p: set_path(p, path, ThicknessByDistance(
                                    points=[ThicknessPoint(distance=0.0, thickness=tip)])))
                            c.button("Isi sendiri", "edit", fill).props("dense").mark(f"isi-{path}")
                    else:
                        with ui.column().classes("gap-2 min-w-0"):
                            _thickness(path, title, from_text="ujung dek")
                            c.button("Samakan dengan ujung lengan", "close",
                                     lambda path=path: c.attempt(lambda p: set_path(p, path, None))
                                     ).props("dense flat").mark(f"samakan-{path}")


# --- solid ----------------------------------------------------------------------------

def _solid_tab() -> None:
    """Panjang bagian tanpa rongga di semua pier, dan gambar pier yang dipilih."""
    piers = SESSION.project.piers
    if not piers:
        ui.label("Isi pier dulu di halaman Tata Letak.").classes("teks-sub")
        return
    state = c.view_state("penampang")
    state["solid"] = min(state.get("solid", 0), len(piers) - 1)

    def picture() -> None:
        i = state["solid"]
        with ui.element("div").classes("w-full").mark("gambar-solid"):
            if isinstance(SESSION.project.piers[i], MainPier):
                _draw(lambda p, sections: drawings.pier_table_view(p, sections, i))
            else:
                _draw(_cut, drawings.plan_view, span=0 if i == 0 else len(SESSION.project.spans) - 1)

    def pick(e: Any) -> None:
        state["solid"] = e.value
        redraw()
        mark()

    def used(i: int) -> str:
        zones = [z for z in SESSION.results.sections.solids if z.pier == i]
        return "; ".join(f"{c.show(z.start, 2)}–{c.show(z.end, 2)}" for z in zones) or "tidak ada"

    def mark() -> None:
        for k, line in enumerate(lines):
            line.classes(add="terpilih" if k == state["solid"] else "", remove="" if k == state["solid"] else "terpilih")

    with c.card("Penampang solid", "view_agenda", "Bagian box tanpa rongga, di kedua ujung box dan di atas kaki pier. "
                "Beratnya ikut di volume, model, dan semua keluaran."):
        ui.toggle({k: p.id for k, p in enumerate(piers)}, value=state["solid"], on_change=pick).props(
            'no-caps unelevated padding="2px 12px"').mark("pilih-solid")
        redraw, lines = c.live(picture), []
        with c.table(["Letak", "Panjang solid|m", "Stasiun yang dipakai|m"]):
            for i, pier in enumerate(piers):
                main = isinstance(pier, MainPier)
                with ui.element("tr") as line:
                    lines.append(line)
                    with c.cell("kiri"):
                        c.live_label(lambda i=i, main=main: (f"{SESSION.project.piers[i].id}, di atas setiap kaki" if main else
                                                             f"Ujung box di {SESSION.project.piers[i].id}"))
                    with c.cell():
                        field = c.number(path=f"piers.{i}.solid", hint=f"Panjang solid di {pier.id}", optional=main).classes("w-32")
                        if main:
                            _leg_length(field, i)
                    with c.cell():
                        c.live_label(lambda i=i: used(i)).mark(f"solid-{i}")
        mark()
        ui.label("Di ujung box diukur dari ujung box. Di pier utama diukur di as setiap kaki; kosong = setebal kakinya. "
                 "0 = tanpa solid. Batas yang kurang dari 0,25 m dari sambungan segmen atau node lain digeser ke sana, dan "
                 "lubang akses di dalamnya diabaikan.").classes("teks-bantu")


def _leg_length(field: ui.input, i: int) -> None:
    """Tampilkan tebal kaki di kotak yang kosong."""
    def update() -> None:
        column = SESSION.project.piers[i].column if i < len(SESSION.project.piers) else None
        field.props(f'stack-label placeholder="{"tebal kaki" if column is None else c.format_number(column.length)}"')
    SESSION.listen(field, update)
    update()


# --- hasil ----------------------------------------------------------------------------

def _joints() -> list[tuple[str, float, str]]:
    """Ruas, stasiun, dan sisi untuk setiap awal ruas dan batas solid, ditutup ujung dek."""
    blocks, sections = SESSION.results.layout.blocks, SESSION.results.sections
    rows = []
    for b in blocks:
        rows += [(b.name if s == b.start else f"{b.name}, batas solid", s, "after") for s in sections.cuts(b.start, b.end)[:-1]]
        if b.kind == "arm":                       # belum ada sambungan: seperempat panjangnya
            rows += [(f"{b.name}, {k}/4", b.start + b.length * k / 4, "after") for k in (1, 2, 3)]
    return rows + ([("Ujung dek", blocks[-1].end, "before")] if blocks else [])


def _result_tab() -> None:
    state = c.view_state("penampang")
    layout = SESSION.results.layout
    if not layout.blocks:
        ui.label("Tata letak belum bisa dihitung. Lihat halaman Tata Letak.").classes("teks-sub")
        return
    def show() -> None:
        now = SESSION.results
        s = c.picked_station(state)
        try:
            section = now.sections.at(s, state.get("side", "after"))
        except Exception:
            ui.label("Penampang tidak bisa dihitung di stasiun ini.").classes("text-sm text-negative")
            return
        _draw(drawings.elevation, drawings.plan_view, marker=s)
        p, d = section.props, section.dims
        with ui.row().classes("w-full gap-8 items-start"):
            with ui.element("div").classes("flex-1 min-w-[320px] max-w-[760px]"):
                c.drawing(drawings.cross_section(section, max(x.profile.depth_pier for x in now.main_piers)),
                          f"Potongan melintang di stasiun {num(s, 2)}")
                ui.label("Dilihat ke arah stasiun turun.").classes("teks-bantu")
            with ui.element("div").classes("grid gap-x-8 gap-y-3").style("grid-template-columns: auto auto"):
                c.metric("Luas A", f"{c.show(p.area, 4)} m²")
                c.metric("Inersia I", f"{c.show(p.inertia, 4)} m⁴")
                c.metric("Garis berat ke atas", f"{c.show(p.ct, 4)} m")
                c.metric("Garis berat ke bawah", f"{c.show(p.cb, 4)} m")
                c.metric("Tinggi", f"{c.show(d.depth, 3)} m")
                if section.solid:
                    c.metric("Penampang", "Solid", "tanpa rongga")
                else:
                    c.metric("Web", f"{c.show(d.web, 3)} m")
                    c.metric("Pelat atas", f"{c.show(d.top, 3)} m")
                    c.metric("Pelat bawah", f"{c.show(d.bottom, 3)} m")

    with c.card("Penampang di stasiun", "straighten"):
        c.station_picker(state, lambda: redraw())
        redraw = c.live(show)

    def joints() -> None:
        rows, sections = [], SESSION.results.sections
        for name, station, where in _joints():
            try:
                x = sections.at(station, where)
            except Exception:
                rows.append([name, c.show(station, 3), *["-"] * 8])
                continue
            depth, *thick = x.dims.values()
            rows.append([name, c.show(station, 3), c.show(depth, 3), *("solid" if x.solid else c.show(v, 3) for v in thick),
                         c.show(x.props.area, 4), c.show(x.props.inertia, 4), c.show(x.props.ct, 4),
                         c.show(x.props.cb, 4)])
        c.plain_table(["Awal ruas", "Stasiun|m", "Tinggi|m", "Pelat atas|m", "Pelat bawah|m", "Web|m",
                       "A|m²", "I|m⁴", "Ke serat atas|m", "Ke serat bawah|m"], rows)

    with c.card("Properti di setiap sambungan", "table_chart"):
        c.live(joints)


def build() -> None:
    c.page_title("Penampang", "Bentuk box dan perubahannya sepanjang dek", "crop_landscape")
    c.live(lambda: c.issue_list(SESSION.results.section_issues, "Penampang sah di semua sambungan."))
    state = c.view_state("penampang", tab="bentuk")
    tabs = {"bentuk": ("Bentuk dasar", _shape_tab), "profil": ("Profil per pier", _profile_tab),
            "sgcw": ("Tebal SGCW", _sgcw_tab), "solid": ("Penampang solid", _solid_tab),
            "hasil": ("Hasil di stasiun", _result_tab)}

    @ui.refreshable
    def content() -> None:
        tabs[state["tab"]][1]()

    def pick(e: Any) -> None:
        state["tab"] = e.value
        content.refresh()

    with ui.tabs(value=state["tab"], on_change=pick).props(
            "no-caps inline-label align=left active-color=primary").classes("w-full").mark("tab-penampang"):
        for key, (title, _) in tabs.items():
            ui.tab(key, label=title)
    with ui.column().classes("w-full gap-5"):
        content()
