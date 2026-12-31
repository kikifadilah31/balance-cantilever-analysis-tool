"""Halaman Pembebanan. Bentang, elemen, dan lengkung dibaca dari tata letak; tab lainnya di :mod:`environment`."""

from __future__ import annotations

from typing import Any

from nicegui import ui

from bcat.loads.explain import SEISMIC_STANDARD, STANDARD, dead_steps, of_pattern, traffic_steps
from bcat.loads.permanent import dead_loads, dead_parts
from bcat.loads.sni_input import deck_elements
from bcat.loads.traffic import spans_text, traffic_loads
from bcat.project import edit
from bcat.project.model import Barrier, EdgeBarrier, Project
from bcat.segmentation.issues import num
from bcat.sni.loads.lane_d import lebar_lajur_m
from bcat.ui import components as c
from bcat.ui import load_drawings as drawings
from bcat.ui.pages import environment
from bcat.ui.pages.construction import construction_tab
from bcat.ui.pages.layout import legend
from bcat.ui.pages.load_tables import WAITING, loads_table, steps_table
from bcat.ui.state import SESSION

SIDES = {"both": "Kedua tepi", "left": "Tepi kiri saja", "right": "Tepi kanan saja", "none": "Tidak ada"}
BRAKING = {"point": "Terpusat", "uniform": "Merata"}


# --- beban mati tambahan ------------------------------------------------------------------

def _dead_result() -> None:
    dead, layout, width = SESSION.project.loads.dead, SESSION.results.layout, SESSION.results.deck_width
    total = sum(p.weight for p in dead_parts(dead, width))
    with ui.row().classes("gap-x-8 gap-y-2"):
        c.metric("MA", f"{num(total)} kN/m", "seluruh lebar dek")
        if layout.ready:
            length = layout.deck_end - layout.deck_start
            c.metric("Jumlah di dek", f"{c.show(total * length, 0)} kN", f"sepanjang {num(length)} m")
    steps_table(dead_steps(dead, width))
    if layout.ready:
        elements = deck_elements(SESSION.project, layout)
        c.section_title("Beban per elemen")
        loads_table(dead_loads(dead, width, elements)[1], elements)


def _edge_barrier() -> None:
    def write(p: Project, sides: str) -> None:
        dead = p.loads.dead
        if sides == "none":
            dead.edge = None
        elif dead.edge:
            dead.edge.sides = sides
        else:
            dead.edge = EdgeBarrier(sides=sides)

    path = "loads.dead.edge"
    on = SESSION.project.loads.dead.edge is not None
    if on:
        c.live(lambda: c.drawing(drawings.barrier_view(SESSION.results.sections.builder.base_section(), SESSION.project.loads.dead.edge)))
    with c.fields(150):
        c.choice("Letak barrier", None, SIDES, hint="Kiri dan kanan bila melihat ke stasiun naik", write=write,
                 read=lambda p: p.loads.dead.edge.sides if p.loads.dead.edge else "none").mark("letak-barrier")
        if on:
            c.number("Tinggi barrier", f"{path}.height", unit="m", hint="Dari muka dek")
            c.number("Lebar atas", f"{path}.top_width", unit="m")
            c.number("Lebar bawah", f"{path}.base_width", unit="m", hint="Di muka dek, termasuk bagian yang lewat tepi dek")
            c.number("Tinggi kaki", f"{path}.foot_height", unit="m", hint="Bagian tegak paling bawah di sisi dalam")
            c.number("Tinggi miring", f"{path}.slope_height", unit="m", hint="Bagian miring di atas kaki")
            c.number("Lewat tepi dek", f"{path}.overhang", unit="m", hint="Bagian barrier di luar tepi dek")
            c.number("Turun di sisi dek", f"{path}.drop", unit="m", hint="Dari muka dek ke bawah")
            c.number("Berat isi barrier", f"{path}.gamma", unit="kN/m³")


def _others() -> None:
    def add(p: Project) -> None:
        found = p.loads.dead.barriers
        used = {b.y for b in found}
        last = found[-1] if found else Barrier(name="Median", y=0.0, area=0.1, height=0.25)
        p.loads.dead.barriers.append(last.model_copy(update={"y": -last.y if -last.y not in used else 0.0}))

    path = "loads.dead.barriers"
    if SESSION.project.loads.dead.barriers:
        with ui.element("div").classes("w-full rapat"), c.table(["Nama", "y|m", "Luas|m²", "Tinggi|m", "Berat isi|kN/m³", "Berat|kN/m", ""]):
            for k in range(len(SESSION.project.loads.dead.barriers)):
                with ui.element("tr"):
                    with c.cell("kiri"):
                        c.text("", f"{path}.{k}.name", hint=f"Nama beban {k + 1}").classes("w-24")
                    for name, hint in (("y", "Jarak dari as dek ke titik beratnya"), ("area", "Luas penampang"),
                                       ("height", "Tinggi di atas muka dek"), ("gamma", "Berat isi")):
                        with c.cell():
                            c.number(path=f"{path}.{k}.{name}", hint=f"{hint}, beban {k + 1}").classes("w-20")
                    with c.cell("angka"):
                        c.live_label(lambda k=k: _weight(k)).mark(f"berat-lain-{k}")
                    with c.cell():
                        c.small_button("delete", f"Hapus beban {k + 1}",
                                       lambda k=k: c.attempt(lambda p: p.loads.dead.barriers.pop(k)))
        ui.label("y positif ke kiri bila melihat ke stasiun naik, yaitu di kanan gambar penampang.").classes("teks-bantu")
    c.button("Beban lain", "add", lambda: c.attempt(add)).props("dense").mark("tambah-beban-lain")


def _weight(k: int) -> str:
    loads = SESSION.project.loads
    return num(loads.dead.barriers[k].weight) if loads and k < len(loads.dead.barriers) else ""


def _dead_tab() -> None:
    with c.card("Penampang dengan aspal dan barrier", "layers", "Beban mati tambahan (MA) dipasang di construction stage, sesudah "
                                                               "jembatan menerus dan traveller dibongkar."):
        c.live(lambda: c.drawing(drawings.dead_view(SESSION.results.sections.builder.base_section(), SESSION.project.loads.dead)))
        with c.fields(150):
            c.number("Tebal aspal", "loads.dead.asphalt_thickness", unit="m", hint="Termasuk pelapisan ulang")
            c.number("Lebar aspal", "loads.dead.asphalt_width", unit="m", hint="Simetris terhadap as dek")
            c.number("Berat isi aspal", "loads.dead.asphalt_gamma", unit="kN/m³")
    with c.card("Barrier di tepi dek", "fence", "Luas dan letaknya dihitung dari bentuk ini, dan mengikuti lebar dek."):
        _edge_barrier()
    with c.card("Median, kerb, dan utilitas", "add_road", "Beban garis lain di sepanjang dek, bila ada."):
        _others()
    with c.card("Hasil MA", "functions", f"Load case MA, {STANDARD} Ps. 7.3"):
        c.live(_dead_result)


# --- lalu lintas --------------------------------------------------------------------------

def _lanes() -> None:
    results, loads = SESSION.results, SESSION.project.loads
    if (found := results.traffic) is None:
        ui.label(WAITING).classes("teks-sub")
        return
    c.drawing(drawings.lane_view(results.sections.builder.base_section(), loads.dead, loads.traffic, found, found.patterns[-1]))
    legend([(f"{found.braking_lanes} lajur ikut gaya rem", drawings.COLOR["TB"]),
            *([(f"{found.lanes - found.braking_lanes} lajur lain", "var(--permukaan)")] if found.lanes > found.braking_lanes else [])])
    ui.label(f"Tabel 11 memberi {found.lanes_from_width} lajur untuk lebar bersih {num(loads.traffic.roadway_width)} m. "
             f"Lebar nominal satu lajur {num(lebar_lajur_m())} m. Gambar memakai pola dengan semua bentang dibebani.").classes("teks-bantu")


def _lane_fields() -> None:
    with c.fields(170):
        c.number("Lebar bersih", "loads.traffic.roadway_width", unit="m", hint="Jarak antar-kerb, menentukan jumlah lajur di Tabel 11")
        c.number("Lebar lajur D", "loads.traffic.loaded_width", unit="m", hint="Lebar yang dibebani BTR dan BGT")
        c.number("Jumlah lajur", "loads.traffic.lanes", integer=True, optional=True, empty="menurut Tabel 11")
        c.number("Lajur untuk gaya rem", "loads.traffic.braking_lanes", integer=True, optional=True, empty="setengah jumlah lajur",
                 hint="Lajur yang searah. Jalan satu arah: isi sama dengan jumlah lajur")
        c.number("Kecepatan rencana", "loads.traffic.speed", unit="km/jam", hint="Untuk gaya sentrifugal di lengkung")
        c.number("Tinggi gaya", "loads.traffic.force_height", unit="m",
                 hint="Letak gaya rem dan sentrifugal di atas muka dek. SNI: 1,8 m di atas permukaan jalan, jadi tebal aspal boleh ditambahkan")
        c.choice("Bentuk gaya rem", "loads.traffic.braking", BRAKING,
                 hint="Terpusat di tengah setiap bentang yang dibebani, atau merata di sepanjangnya")


def _pattern_tab(state: dict[str, Any]) -> None:
    @c.live
    def patterns() -> None:
        results = SESSION.results
        if (found := results.traffic) is None:
            ui.label(WAITING).classes("teks-sub")
            return
        shown = next((p for p in found.patterns if p.pola == state["pola"]), found.patterns[-1])

        def pick(e: Any) -> None:
            state["pola"] = e.value
            patterns()

        names = {p.pola: f"{p.indeks}. {spans_text(p.bentang_terbeban).capitalize()}" for p in found.patterns}
        ui.select(names, value=shown.pola, label="Pola yang ditampilkan", on_change=pick).classes("w-72").mark("pilih-pola")
        c.drawing(drawings.pattern_view(SESSION.project, results.sections, found, shown))
        if found.curved:
            c.section_title("Denah gaya sentrifugal")
            c.drawing(drawings.bend_view(SESSION.project, results.sections, found, shown))
            legend([("Bagian dek yang melengkung", "var(--sambung)"), ("Gaya sentrifugal TR", drawings.COLOR["TR"])])
        steps_table(traffic_steps(found, shown))
        c.section_title("Semua pola")
        heads = ["Pola", "Bentang yang dibebani", "L|m", "BTR|kN/m", "BGT|kN", "TB|kN"]
        c.plain_table([*heads, *(["TR|kN/m", "Jumlah TR|kN"] if found.curved else [])],
                      ([f"{p.indeks}", spans_text(p.bentang_terbeban).removeprefix("bentang "), num(p.l_terbeban_m), num(p.w_btr_kn_per_m),
                        num(p.p_bgt_kn), num(p.tb_total_kn),
                        *([num(abs(found.bend_load(p))), num(p.tr_total_kn)] if found.curved else [])] for p in found.patterns), left=2)
        if not found.curved:
            ui.label("Dek tidak punya lengkung, jadi TR tidak ada.").classes("teks-bantu")
        c.section_title(f"Beban per elemen, pola {shown.indeks}")
        _, lines, points = traffic_loads(SESSION.project, found)
        loads_table(of_pattern([*lines, *points], shown.indeks), found.elements)


def _traffic_tab() -> None:
    with c.card("Lajur di penampang", "directions_car", "Bebannya disebar merata di as box; lajur digambar di tengah dek."):
        c.live(_lanes)
        _lane_fields()
    with c.card("Beban per pola", "view_week", f"Setiap pola menjadi load case BTR, BGT, TB, dan TR sendiri, {STANDARD} Ps. 8"):
        _pattern_tab(c.view_state("pembebanan", tab="mati", pola=""))


# --- halaman ------------------------------------------------------------------------------

def _empty() -> None:
    with c.card("Beban belum diisi", "local_shipping"):
        ui.label("Tanpa beban di sini, model yang dikirim hanya berisi berat sendiri, prategang, dan beban construction stage. "
                 "Isi awalnya sama dengan proyek contoh, dengan lebar jalan menurut lebar dek. Semuanya bisa diubah; kecepatan angin, "
                 "suhu, dan percepatan gempa perlu disesuaikan dengan lokasi jembatan.").classes("teks-sub")
        c.button("Isi beban", "add", lambda: c.attempt(edit.start_loads), main=True).mark("isi-beban")


def build() -> None:
    c.page_title("Pembebanan", f"Beban layan dan beban konstruksi menurut {STANDARD} dan {SEISMIC_STANDARD}, dihitung dari tata letak proyek", "local_shipping")
    if SESSION.project.loads is None:
        _empty()
        return
    with ui.row().classes("w-full items-start no-wrap gap-4"):
        c.live(lambda: c.issue_list(SESSION.results.load_issues, "Isian beban sesuai dengan dek dan batas di SNI."))
        c.button("Kosongkan beban", "clear", lambda: c.attempt(lambda p: setattr(p, "loads", None), "Beban layan dikosongkan")).props(
            "dense").classes("shrink-0").mark("kosongkan-beban")
    state = c.view_state("pembebanan", tab="mati", pola="")
    tabs = {"mati": ("Beban mati tambahan", _dead_tab), "lalu-lintas": ("Lalu lintas", _traffic_tab),
            "angin": ("Angin", environment.wind_tab), "suhu": ("Suhu dan penurunan", environment.thermal_tab),
            "gempa": ("Gempa", environment.seismic_tab), "konstruksi": ("Konstruksi", construction_tab)}

    @ui.refreshable
    def content() -> None:
        tabs[state["tab"]][1]()

    def pick(e: Any) -> None:
        state["tab"] = e.value
        content.refresh()

    with ui.tabs(value=state["tab"], on_change=pick).props(
            "no-caps inline-label align=left active-color=primary").classes("w-full").mark("tab-pembebanan"):
        for key, (title, _) in tabs.items():
            ui.tab(key, label=title)
    with ui.column().classes("w-full gap-5"):
        content()
