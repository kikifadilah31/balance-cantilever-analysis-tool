"""Kartu pier di halaman Tata Letak: tipe dan ukuran kolom semua pier, lalu bearing, pierhead, dan dasar satu pier."""

from __future__ import annotations

from typing import Any

from nicegui import ui

from bcat.project import edit
from bcat.project.model import BaseSpring, Bearing, MainPier, Pierhead, Project
from bcat.substructure.geometry import on_bearings
from bcat.ui import components as c
from bcat.ui import drawings
from bcat.ui.state import SESSION, get_path

BASES = {"fixed": "Jepit", "spring": "Pegas"}
#: Isi awal pegas dasar; pengguna menggantinya dengan kekakuan fondasinya.
FIRST_SPRING = dict(longitudinal=1e6, transverse=1e6, vertical=1e7, about_longitudinal=1e8, about_transverse=1e8,
                    about_vertical=1e8)


# --- semua pier ------------------------------------------------------------------------

def _table() -> list[ui.element]:
    """Letak, tipe, dan ukuran kolom semua pier, supaya mudah dibandingkan. Mengembalikan barisnya."""
    lines = []
    piers = SESSION.project.piers
    removable = sum(isinstance(p, MainPier) for p in piers) > 1
    with c.table(["ID", "Stasiun|m", "<Tipe", "Panjang Pier|m", "Lebar Pier|m", "Tinggi|m", "Dinding|m",
                  "As ke as kaki|m", ""]):
        for i, pier in enumerate(piers):
            path, main = f"piers.{i}", isinstance(pier, MainPier)
            with ui.element("tr") as line:
                lines.append(line)
                with c.cell("kiri"):
                    c.text("", f"{path}.id", hint="ID pier").classes("w-24")
                with c.cell():
                    c.number(path=f"{path}.station", hint="Stasiun as pier").classes("w-24")
                with c.cell("kiri"):
                    if main:
                        c.choice("", f"{path}.kind", drawings.PIER_KINDS, hint="Tipe pier",
                                 write=lambda p, v, i=i: edit.set_pier_kind(p, i, v)).classes("w-40")
                    else:
                        ui.label("Side Pier")
                if pier.column is None:
                    with c.cell("kiri").props("colspan=5"), ui.row().classes("items-center gap-3 no-wrap"):
                        c.button("Isi kolom", "add", lambda i=i: c.attempt(lambda p: edit.start_pier(p, i)),
                                 main=True).props("dense").mark(f"isi-kolom-{i}")
                        ui.label("Belum ikut di model").classes("teks-bantu")
                else:
                    for name, hint in (("length", "Ukuran kolom searah jembatan"), ("width", "Ukuran kolom melintang jembatan"),
                                       ("height", "Tinggi kolom")):
                        with c.cell():
                            c.number(path=f"{path}.column.{name}", hint=hint).classes("w-24")
                    with c.cell():
                        c.number(path=f"{path}.column.wall", optional=True, empty="pejal",
                                 hint="Tebal dinding kolom berongga").classes("w-24")
                    with c.cell():
                        if main and pier.kind == "twin_wall":
                            c.number(path=f"{path}.leg_spacing", optional=True, hint="As ke as kaki").classes("w-24")
                with c.cell():
                    if main and removable:
                        c.small_button("delete", f"Hapus {pier.id}",
                                       lambda i=i: c.attempt(lambda p: edit.remove_pier(p, i)))
    ui.label("Double Pier: ukuran satu kaki. Tinggi kolom sampai sisi bawah box, bearing, atau pierhead. "
             "Dinding kosong = kolom pejal.").classes("teks-bantu")
    return lines


# --- satu pier -------------------------------------------------------------------------

def _drawing(i: int) -> None:
    r = SESSION.results
    # Alinyemen yang sedang diisi tidak mengubah bentuk pier, jadi gambarnya tetap ada.
    if not any(issue.level == "error" and issue.where != "Alinyemen" for issue in (*r.layout.issues, *r.section_issues)):
        with ui.element("div").classes("gambar-lebar max-w-[960px]"):
            c.drawing(drawings.pier_views(r.project, r.sections, i), f"Tampak pier {r.project.piers[i].id}")
    else:
        ui.label("Tersedia setelah tata letak dan penampang benar.").classes("teks-sub")


def _place(i: int) -> None:
    """Letak garis bearing Side Pier, dan geser kolomnya."""
    c.section_title(f"Letak bearing dan kolom {SESSION.project.piers[i].id}")
    with c.fields(130):
        c.number("As pier ke bearing", f"piers.{i}.bearing_offset", unit="m", hint="Ke arah dek; garis bearing harus di bawah box")
        c.number("Geser melintang", f"piers.{i}.column_y", unit="m", hint="y as kolom dari as dek")


def _pierhead(i: int) -> None:
    path = f"piers.{i}.pierhead"
    c.section_title(f"Pierhead {SESSION.project.piers[i].id}")
    if get_path(SESSION.project, path) is None:
        c.button("Pierhead", "add", lambda: c.attempt(lambda p: setattr(
            p.piers[i], "pierhead", Pierhead(depth=2.5, length=6.0, y_min=-4.5, y_max=4.5)))).props("dense")
        return
    with c.fields(130):
        c.number("Searah jembatan", f"{path}.length", unit="m")
        c.number("Tinggi", f"{path}.depth", unit="m")
        c.number("Ujung y negatif", f"{path}.y_min", unit="m")
        c.number("Ujung y positif", f"{path}.y_max", unit="m")
    c.numbers("Node tambahan, y (m)", f"{path}.nodes", empty="tidak ada",
              hint="Dipisah titik koma. Node di ujung, kolom, dan bearing dibuat otomatis").classes("w-full")
    c.button("Hapus pierhead", "delete", lambda: c.attempt(
        lambda p: setattr(p.piers[i], "pierhead", None))).props("dense flat")


def _base(i: int) -> None:
    path = f"piers.{i}.base"

    def change(p: Project, kind: str) -> None:
        p.piers[i].base = None if kind == "fixed" else BaseSpring(**FIRST_SPRING)

    c.section_title(f"Dasar {SESSION.project.piers[i].id}")
    c.choice("Tumpuan", None, BASES, read=lambda p: "fixed" if p.piers[i].base is None else "spring",
             write=change).classes("w-40").mark("dasar-pier")
    if get_path(SESSION.project, path) is None:
        return
    with c.fields(170):
        for name, label, unit in (("longitudinal", "Memanjang", "kN/m"), ("transverse", "Melintang", "kN/m"),
                                  ("vertical", "Tegak", "kN/m"),
                                  ("about_transverse", "Guling searah jembatan", "kNm/rad"),
                                  ("about_longitudinal", "Guling melintang", "kNm/rad"),
                                  ("about_vertical", "Puntir", "kNm/rad")):
            c.number(label, f"{path}.{name}", unit=unit)
    ui.label("Nilai awalnya hanya contoh. Isi dari kekakuan fondasi, menurut sumbu lokal pier.").classes("teks-bantu")


def _bearings(i: int) -> None:
    pier, path = SESSION.project.piers[i], f"piers.{i}"

    def add(p: Project) -> None:
        ys = [b.y for b in p.piers[i].bearings]
        y = 2.0 if not ys else -ys[-1] if -ys[-1] not in ys else round(max(ys) + 1.0, 3)
        p.piers[i].bearings.append(Bearing(y=y))

    c.section_title(f"Bearing {pier.id}")
    ui.label("y dari as dek, positif ke kiri bila melihat ke stasiun naik. Arah tegak selalu ditahan.").classes(
        "teks-bantu -mt-2")
    c.number("Tinggi bearing", f"{path}.bearing_height", unit="m",
             hint="Dari atas kolom atau pierhead ke sisi bawah box").classes("w-44")
    if pier.bearings:
        with c.table(["No.", "y|m", "Tahan melintang", "Tahan memanjang", ""]):
            for k in range(len(pier.bearings)):
                with ui.element("tr"):
                    with c.cell("kiri"):
                        ui.label(str(k + 1))
                    with c.cell():
                        c.number(path=f"{path}.bearings.{k}.y", hint="y bearing").classes("w-24")
                    for name, hint in (("fixed_transverse", "Tahan melintang"), ("fixed_longitudinal", "Tahan memanjang")):
                        with c.cell():
                            c.check(f"{path}.bearings.{k}.{name}", hint)
                    with c.cell():
                        c.small_button("delete", f"Hapus bearing {k + 1}",
                                       lambda k=k: c.attempt(lambda p: p.piers[i].bearings.pop(k)))
    c.button("Bearing", "add", lambda: c.attempt(add)).props("dense").mark("tambah-bearing")
    if isinstance(pier, MainPier):
        ui.label("Selama kantilever, puncak kolom disambung kaku ke dek lewat boundary group TEMP_FIX. Bearing baru bekerja saat "
                 "sambungan itu dilepas di construction stage.").classes("teks-bantu")


def _details(i: int) -> None:
    pier = SESSION.project.piers[i]
    if pier.column is None:
        ui.label(f"Kolom {pier.id} belum diisi. Pilih Isi kolom di tabel, lalu sesuaikan ukurannya.").classes("teks-sub")
        return
    with c.columns() as (left, right):
        with left, ui.column().classes("w-full gap-3"):
            if not isinstance(pier, MainPier):
                _place(i)
                _pierhead(i)
            else:
                _base(i)
        with right, ui.column().classes("w-full gap-3"):
            if on_bearings(pier):
                _bearings(i)
            if not isinstance(pier, MainPier):
                _base(i)


def _copy(i: int) -> None:
    here = SESSION.project.piers[i]
    same = [p.id for k, p in enumerate(SESSION.project.piers) if k != i and p.role == here.role]
    if same and here.column is not None:
        c.button(f"Salin {here.id} ke {', '.join(same)}", "content_copy", lambda: c.attempt(
            lambda p: edit.copy_pier(p, i), f"{here.id} disalin")).props("dense").tooltip(
                "Tipe, kolom, tumpuan, dan dasar pier").mark("salin-pier")


def build() -> None:
    """Isi kartu Pier dan tumpuan: gambar pier yang dipilih, tabel ukuran semua pier, lalu isian pier itu."""
    c.live(lambda: c.issue_list(SESSION.results.pier_issues, "Data pier dan tumpuan lengkap."))
    state = c.view_state("pier", pilih=0)
    state["pilih"] = min(state["pilih"], len(SESSION.project.piers) - 1)

    def pick(e: Any) -> None:
        state["pilih"] = e.value
        for part in (picture, details):
            part.refresh()
        mark()

    @ui.refreshable
    def picture() -> None:
        i = state["pilih"]
        with ui.row().classes("items-center gap-3 w-full"):
            ui.toggle({k: p.id for k, p in enumerate(SESSION.project.piers)}, value=i, on_change=pick).props(
                'no-caps unelevated padding="2px 12px"').mark("pilih-pier")
            _copy(i)
        if SESSION.project.piers[i].column is not None:
            c.live(lambda: _drawing(i))

    @ui.refreshable
    def details() -> None:
        _details(state["pilih"])

    def mark() -> None:
        for k, line in enumerate(lines):
            on = k == state["pilih"]
            line.classes(add="terpilih" if on else "", remove="" if on else "terpilih")

    picture()
    lines = _table()
    mark()
    details()
