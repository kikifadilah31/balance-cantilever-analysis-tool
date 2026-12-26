"""Halaman Material: beton, rangkak-susut, strand, tendon, dan ukuran nosional."""

from __future__ import annotations

from nicegui import ui

from bcat.segmentation.issues import num
from bcat.ui import components as c
from bcat.ui.state import SESSION, get_path

CONCRETES = (("box", "Box"), ("main_pier", "Pier utama"), ("transition_pier", "Side Pier"))
CEMENT = {"32.5N": "32,5 N", "32.5R/42.5N": "32,5 R atau 42,5 N",
          "42.5R/52.5N/52.5R": "42,5 R, 52,5 N, atau 52,5 R"}
AGGREGATE = {"basalt": "Basal atau gamping padat", "quartzite": "Kuarsit", "limestone": "Gamping",
             "sandstone": "Batu pasir"}


def _concrete() -> None:
    with c.card("Beton", "view_in_ar"):
        with c.table(["Bagian", "<Nama", "f'c|MPa", "Modulus E|MPa", "Berat isi|kN/m³", "Muai|10⁻⁵/°C",
                      "Poisson"]):
            for key, title in CONCRETES:
                path = f"materials.{key}"
                with ui.element("tr"):
                    with c.cell("kiri"):
                        ui.label(title)
                    with c.cell("kiri"):
                        c.text("", f"{path}.name", hint=f"Nama beton {title.lower()}").classes("w-40")
                    with c.cell():
                        c.number(path=f"{path}.fc").classes("w-20")
                    with c.cell():
                        field = c.number(path=f"{path}.modulus", optional=True).classes("w-28")
                        _automatic(field, path)
                    with c.cell():
                        c.number(path=f"{path}.gamma").classes("w-20")
                    with c.cell():
                        c.number(path=f"{path}.alpha", factor=1e5).classes("w-20")
                    with c.cell():
                        c.number(path=f"{path}.poisson").classes("w-20")
        ui.label("Modulus kosong = 4.700 √f'c. Berat isi ini dipakai untuk berat sendiri di model; "
                 "berat untuk cek traveller ada di halaman Segmentasi.").classes("teks-bantu")


def _automatic(field: ui.input, path: str) -> None:
    """Tampilkan modulus hitungan di kotak yang kosong."""
    def update() -> None:
        value = num(4700 * get_path(SESSION.project, path).fc ** 0.5, 0)
        field.props(f'placeholder="{value}"')
    SESSION.listen(field, update)
    update()


def _creep() -> None:
    with c.card("Rangkak dan susut beton box", "timelapse", "CEB-FIP 2010"):
        with c.fields(170):
            c.number("Kelembapan", "materials.creep.humidity", unit="%")
            c.number("Awal susut", "materials.creep.drying_age", unit="hari",
                     hint="Umur beton saat mulai mengering")
            c.choice("Kelas semen", "materials.creep.cement", CEMENT)
            c.choice("Agregat", "materials.creep.aggregate", AGGREGATE)
        c.live_label(lambda: "Perkembangan kuat tekan memakai f_cm = f'c + 8 = "
                             f"{num(SESSION.project.materials.box.fc + 8)} MPa.", "teks-bantu")


def _strand() -> None:
    with c.card("Strand dan tendon", "cable"):
        c.section_title("Strand")
        with c.fields(140):
            c.text("Nama", "materials.strand.name")
            c.number("Luas satu strand", "materials.strand.area", unit="mm²")
            c.number("f_pu", "materials.strand.fpu", unit="MPa")
            c.number("f_py", "materials.strand.fpy", unit="MPa")
            c.number("Modulus", "materials.strand.modulus", unit="MPa")
            c.number("Relaksasi", "materials.strand.relaxation", unit="%", hint="Pada 1.000 jam")
        c.section_title("Tendon")
        with c.fields(140):
            c.text("Tipe", "materials.tendon.name")
            c.number("Jumlah strand", "materials.tendon.strands", integer=True)
            c.number("Diameter duct", "materials.tendon.duct", unit="mm", factor=1000)
        c.section_title("Penarikan dan kehilangan")
        with c.fields(140):
            c.number("Tegangan jacking", "materials.strand.jacking_ratio", unit="% f_pu", factor=100)
            c.number("Gesekan μ", "materials.strand.friction", unit="/rad")
            c.number("Wobble k", "materials.strand.wobble", unit="/m")
            c.number("Slip angkur", "materials.strand.anchor_slip", unit="mm", factor=1000)

        def summary() -> str:
            m = SESSION.project.materials
            area = m.strand.area * m.tendon.strands
            return (f"Luas tendon {num(area, 1)} mm², tegangan jacking {num(m.strand.jacking_stress, 1)} MPa, "
                    f"gaya jacking {c.show(area * m.strand.jacking_stress / 1000, 0)} kN.")
        c.live_label(summary, "teks-bantu")


def _notional() -> None:
    model = SESSION.results.model
    if model is None:
        ui.label("Dihitung per elemen model, jadi baru muncul setelah segmentasi, tendon, dan pier benar.").classes("teks-sub")
        return
    sizes = {e.id: e.notional_size for e in model.elements if e.notional_size is not None}
    with ui.row().classes("gap-8"):
        c.metric("Terkecil", f"{c.show(min(sizes.values()), 3)} m")
        c.metric("Terbesar", f"{c.show(max(sizes.values()), 3)} m")
    with ui.expansion("Nilai per elemen").props("dense").classes("w-full text-sm"):
        c.plain_table(["Group", "Elemen", "h|m"],
                      [(g.name, str(i), c.show(sizes[i], 4)) for g in model.groups for i in g.elements if i in sizes])


def build() -> None:
    c.page_title("Material", "Beton, rangkak dan susut, strand, dan tendon", "science")
    _concrete()
    with ui.element("div").classes("tata-wadah"), \
            ui.element("div").classes("tata").style("grid-template-columns: repeat(auto-fit, minmax(min(100%, 460px), 1fr))"):
        with ui.column().classes("gap-5"):
            _creep()
            with c.card("Ukuran nosional", "square_foot",
                        "h = 2A / (keliling luar + ½ keliling dalam), rata-rata kedua ujung elemen."):
                c.live(_notional)
        _strand()
