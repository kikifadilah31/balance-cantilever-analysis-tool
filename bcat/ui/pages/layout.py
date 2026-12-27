"""Halaman Tata Letak: bentang, pier dan tumpuan, kantilever, closure, SGCW, dan alinyemen."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from nicegui import ui

from bcat.project import edit
from bcat.project.model import (CrossfallPoint, HorizontalElement, MainPier, Project, VerticalPoint)
from bcat.segmentation.issues import num
from bcat.segmentation.layout import TOL, SpanCheck, planned_arm
from bcat.substructure.geometry import on_bearings
from bcat.ui import components as c
from bcat.ui import drawings
from bcat.ui.pages import pier as pier_card
from bcat.ui.state import SESSION, get_path

LINE_KINDS = {"Straight": "Lurus", "Arc": "Busur", "Clothoid": "Clothoid",
              "Cubic Parabola": "Parabola kubik"}


def legend(items: list[tuple[str, str]]) -> None:
    with ui.row().classes("keterangan-warna gap-x-4 gap-y-1"):
        for name, color in items:
            with ui.row().classes("items-center gap-1.5 no-wrap"):
                ui.element("div").style(f"width:14px;height:14px;border-radius:3px;background:{color};"
                                        "border:1px solid var(--beton-tepi)")
                ui.label(name).classes("teks-bantu")


def _overview() -> None:
    results = SESSION.results
    c.issue_list(results.layout.issues, "Semua bentang menutup.")
    blocks = results.layout.blocks
    if blocks:
        c.drawing(drawings.elevation(SESSION.project, results.sections, parts=True, tall=True))
        name, fill = drawings.KIND_NAME, drawings.KIND_FILL
        used = {b.kind for b in blocks}
        legend([("Pier table", fill["core"])] + [(name[k], fill[k]) for k in ("segment", "arm", "closure", "sgcw")
                                                 if k in used]
               + ([("Solid", drawings.SOLID_FILL)] if results.sections.solids else [])
               + ([("Bearing", "var(--seri-2)")] if any(map(on_bearings, SESSION.project.piers)) else []))


# --- susunan dari panjang bentang ---------------------------------------------------

def _spans_form() -> None:
    ui.label("Tulis panjang bentang antar as pier, dipisah tanda tambah. Panjang kantilever dan SGCW langsung "
             "dihitung. Pier table, closure, dan penampang diisi seperti proyek contoh; kantilevernya dibagi "
             "menjadi segmen nanti, di halaman Segmentasi.").classes("teks-sub")

    def apply() -> None:
        try:
            lengths = [c.parse_number(t) for t in re.split(r"[+;]", field.value or "") if t.strip()]
        except ValueError:
            field.error = "Contoh: 75 + 120 + 75"
            return
        field.error = None
        c.attempt(lambda p: edit.build_from_spans(p, lengths), "Pier dan bentang disusun")

    with ui.row().classes("items-start gap-3"):
        field = ui.input("Panjang bentang (m)", placeholder="75 + 120 + 75").classes("w-80").mark("susun-bentang")
        field.without_auto_validation().on("keydown.enter", apply)
        c.button("Susun", "auto_fix_high", apply, main=True).mark("susun")


# --- bentang, lengan, lalu SGCW --------------------------------------------------------

def _span_name(i: int) -> ui.label:
    return c.live_label(lambda: f"S{i + 1:02d}  {SESSION.project.piers[i].id}–{SESSION.project.piers[i + 1].id}")


def _check(i: int) -> SpanCheck | None:
    found = SESSION.results.layout.spans
    return found[i] if i < len(found) else None


def _result(i: int, name: str) -> str:
    found = _check(i)
    value = getattr(found, name) if found else None
    return "-" if value is None else c.format_number(round(value, 6))


def _spans() -> None:
    spans = SESSION.project.spans
    with c.table(["Bentang", "Panjang antar as pier|m", "As pier ke ujung box|m", "Panjang box|m"]):
        for i in range(len(spans)):
            with ui.element("tr"):
                with c.cell("kiri"):
                    _span_name(i)
                with c.cell():
                    c.number(hint=f"Panjang S{i + 1:02d}; pier sesudahnya ikut bergeser",
                             read=lambda p, i=i: p.piers[i + 1].station - p.piers[i].station,
                             write=lambda p, v, i=i: edit.set_span_length(p, i, v)
                             ).classes("w-28").mark(f"bentang-{i}")
                end = 0 if i == 0 else i + 1      # Side Pier di ujung bentang ini
                for part in (lambda: c.number(path=f"piers.{end}.box_gap", hint="Dari as pier ke arah dek").classes("w-24"),
                             lambda: c.live_label(lambda i=i: _result(i, "required"), "font-semibold").mark(f"box-{i}")):
                    with c.cell():
                        if i in (0, len(spans) - 1):
                            part()


def _planned(field: ui.input, i: int) -> None:
    """Tampilkan panjang lengan hitungan di kotak yang kosong."""
    def update() -> None:
        value = planned_arm(SESSION.project, i) if i < len(SESSION.project.piers) else None
        field.props(f'stack-label placeholder="{"?" if value is None else num(value)}"')
    SESSION.listen(field, update)
    update()


def _cantilever(i: int) -> str:
    arm = SESSION.results.layout.arms.get(i)
    return "-" if arm is None else num(arm - SESSION.project.piers[i].root_length)


def _arms() -> None:
    with c.table(["Pier", "Inti pier table|m", "SGPT, tiap sisi|m", "Lengan dari as|m", "Kantilever|m"]):
        for i, pier in enumerate(SESSION.project.piers):
            if not isinstance(pier, MainPier):
                continue
            path = f"piers.{i}"
            with ui.element("tr"):
                with c.cell("kiri"):
                    c.live_label(lambda i=i: SESSION.project.piers[i].id, "font-medium")
                with c.cell():
                    c.number(path=f"{path}.core_length").classes("w-24")
                with c.cell():
                    c.number(path=f"{path}.end_length").classes("w-24")
                with c.cell():
                    _planned(c.number(path=f"{path}.arm", optional=True).classes("w-28"), i)
                with c.cell():
                    c.live_label(lambda i=i: _cantilever(i), "font-semibold").mark(f"kantilever-{i}")
    ui.label("Lengan kosong = (bentang utama − closure) / 2. Kantilever = lengan dikurangi pier table; "
             "panjang ini yang dibagi menjadi segmen di halaman Segmentasi.").classes("teks-bantu")
    c.live(_divided)


def _notation() -> None:
    """Gambar letak inti, SGPT, kantilever, dan lengan, untuk satu pier utama."""
    state = c.view_state("tata-letak")

    def content() -> None:
        mains = {i: p.id for i, p in enumerate(SESSION.project.piers) if isinstance(p, MainPier)}
        if not mains:
            return
        if state.get("pier") not in mains:
            state["pier"] = next(iter(mains))

        def pick(e: Any) -> None:
            state["pier"] = e.value
            redraw()

        if len(mains) > 1:
            ui.toggle(mains, value=state["pier"], on_change=pick).props(
                'no-caps unelevated padding="2px 12px"').mark("pilih-notasi")
        with ui.element("div").classes("gambar-lebar"):
            c.drawing(drawings.pier_table_view(SESSION.project, SESSION.results.sections, state["pier"]),
                      f"Notasi pier table {SESSION.project.piers[state['pier']].id}")
        ui.label("Inti = bagian tengah pier table di atas kolom, tinggi box tetap. SGPT = bagian di kiri dan kanan "
                 "inti, sampai awal SG01. Panjang SGPT diisi untuk satu sisi; sisi lainnya sama.").classes("teks-bantu")

    redraw = c.live(content)


def _divided() -> None:
    """Pier yang segmennya tidak lagi sama dengan rencana lengannya."""
    project = SESSION.project
    for i, pier in enumerate(project.piers):
        if not isinstance(pier, MainPier) or not pier.segments:
            continue
        plan = planned_arm(project, i) if len(project.spans) == len(project.piers) - 1 else None
        if plan is None or abs(plan - pier.arm_length) <= TOL:
            continue

        def clear(i: int = i) -> None:
            c.attempt(lambda p: p.piers[i].segments.clear())

        with ui.row().classes("items-center gap-3"):
            ui.icon("info", color="warning", size="xs")
            ui.label(f"{pier.id}: segmen yang ada memberi lengan {num(pier.arm_length)} m, rencananya {num(plan)} m. "
                     "Yang dipakai panjang dari segmen.").classes("text-sm")
            c.button("Kosongkan segmen", "restart_alt", clear).props("dense").tooltip(
                "Kembali ke lengan rencana, lalu bagi ulang di halaman Segmentasi").mark(f"kosongkan-{i}")


BALANCE = {None: "Tidak ada", "closure": "Closure", "sgcw": "SGCW"}


def _closing() -> None:
    """Besaran yang menjadi sisa ditampilkan sebagai hasil, bukan isian."""
    spans = SESSION.project.spans

    def arms(i: int) -> str:
        known = SESSION.results.layout.arms
        return " + ".join(num(known[k]) if k in known else "?" for k in (i, i + 1)
                          if isinstance(SESSION.project.piers[k], MainPier))

    with c.table(["Bentang", "Panjang box|m", "Lengan|m", "Closure|m", "SGCW|m", "<Dihitung sebagai sisa", "Selisih|m"]):
        for i, span in enumerate(spans):
            side = i in (0, len(spans) - 1)
            path = f"spans.{i}"
            with ui.element("tr"):
                with c.cell("kiri"):
                    _span_name(i)
                with c.cell():
                    c.live_label(lambda i=i: _result(i, "required"))
                with c.cell():
                    c.live_label(lambda i=i: arms(i))
                for name in ("closure", "sgcw"):
                    with c.cell():
                        if name == "sgcw" and not side:
                            continue
                        if span.balance == name:
                            c.live_label(lambda i=i, name=name: _result(i, name), "font-semibold").mark(f"{name}-{i}")
                        else:
                            c.number(path=f"{path}.{name}", optional=True).classes("w-24")
                with c.cell("kiri"):
                    options = BALANCE if side else {k: v for k, v in BALANCE.items() if k != "sgcw"}
                    c.choice("", f"{path}.balance", options).classes("w-32")
                with c.cell():
                    gap = c.live_label(lambda i=i: _result(i, "gap"))

                    def mark(gap: ui.label = gap, i: int = i) -> None:
                        found = _check(i)
                        wrong = found is not None and abs(found.gap or 0.0) > TOL
                        gap.classes(add="salah" if wrong else "", remove="" if wrong else "salah")
                    mark()
                    SESSION.listen(gap, mark)


def _shoring() -> None:
    c.section_title("Perancah SGCW")
    c.number("Kekakuan per node", "modelling.shoring_stiffness", unit="kN/m").classes("w-60")
    ui.label("Pegas tekan saja di setiap node SGCW, dari garis bearing sampai closure. Selama SGCW belum tersambung, "
             "ujung dek ditahan ke tiga arah lewat boundary group STABILIZER.").classes("teks-bantu")


# --- alinyemen -----------------------------------------------------------------------

def _rows(path: str, heads: list[str], fields: list[tuple[str, Callable[[str], Any]]],
          fresh: Callable[[Project], Any], label: str, empty: str, left: int = 0) -> None:
    """Tabel daftar yang barisnya bisa ditambah dan dihapus."""
    rows = get_path(SESSION.project, path)
    if rows:
        with c.table([*heads, ""], left=left):
            for i in range(len(rows)):
                with ui.element("tr"):
                    for n, (name, make) in enumerate(fields):
                        with c.cell("kiri" if n < left else ""):
                            make(f"{path}.{i}.{name}")
                    with c.cell():
                        c.small_button("delete", f"Hapus baris {i + 1}", lambda i=i: c.attempt(
                            lambda p: get_path(p, path).pop(i)))
    else:
        ui.label(empty).classes("teks-sub")
    c.button(label, "add", lambda: c.attempt(lambda p: get_path(p, path).append(fresh(p)))).props(
        "dense").mark(f"tambah-{path}")


def _number_cell(path: str) -> None:
    c.number(path=path).classes("w-28")


def _alignment() -> None:
    def horizontal(p: Project) -> HorizontalElement:
        layout = SESSION.results.layout
        done = sum(e.length for e in p.alignment.horizontal)
        start = layout.deck_start if p.alignment.start_station is None else p.alignment.start_station
        rest = round(layout.deck_end - start - done, 6)
        return HorizontalElement(kind="Straight", length=rest if rest > 0 else 10.0)

    def next_station(rows: list) -> float:
        return rows[-1].station + 10 if rows else SESSION.results.layout.deck_start

    def picture(draw: Callable[..., str]) -> None:
        try:
            svg = draw(SESSION.project, SESSION.results.sections)
        except (ArithmeticError, ValueError):     # misalnya radius yang terlalu kecil untuk panjangnya
            ui.label("Gambar ini belum bisa dibuat dari isian sekarang.").classes("text-sm text-negative")
            return
        if svg:
            with ui.element("div").classes("gambar-lebar max-w-[1100px]"):
                c.drawing(svg)

    def plan() -> None:
        c.issue_list(i for i in SESSION.results.layout.issues if i.where == "Alinyemen")
        picture(drawings.alignment_plan)

    c.live(plan)
    with ui.column().classes("gap-2 min-w-0 w-full"):
        c.section_title("Horizontal")
        with ui.row().classes("gap-x-4 gap-y-1"):
            c.number("Stasiun awal", "alignment.start_station", unit="m", optional=True, empty="ujung dek",
                     hint="Kosong = ujung dek").classes("w-44")
            c.number("Arah awal", "alignment.start_heading", unit="°",
                     hint="Sudut jalan di stasiun awal terhadap sumbu X model, positif ke kiri").classes("w-44")
        _rows("alignment.horizontal", ["Jenis", "Panjang|m", "Radius awal|m", "Radius akhir|m"],
              [("kind", lambda path: c.choice("", path, LINE_KINDS).classes("w-36")),
               ("length", _number_cell), ("radius_start", _number_cell), ("radius_end", _number_cell)],
              horizontal, "Elemen", "Dek lurus.", left=1)
        ui.label("Radius negatif = belok kiri bila melihat ke stasiun naik. "
                 "Nol = lurus, misalnya di ujung clothoid.").classes("teks-bantu")
    with ui.column().classes("gap-2 min-w-0 w-full"):
        c.section_title("Vertikal")
        c.live(lambda: picture(drawings.grade_view))
        _rows("alignment.vertical", ["Stasiun titik|m", "Elevasi|m", "Panjang lengkung|m"],
              [("station", _number_cell), ("elevation", _number_cell), ("curve_length", _number_cell)],
              lambda p: VerticalPoint(station=next_station(p.alignment.vertical),
                                      elevation=p.alignment.vertical[-1].elevation
                                      if p.alignment.vertical else 0.0),
              "Titik", "Dek datar.")
        ui.label("Titik = pertemuan dua kelandaian (PVI). Isi paling sedikit dua titik; gambarnya muncul di atas tabel ini. Titik "
                 "pertama dan terakhir tidak punya lengkung.").classes("teks-bantu")
    with ui.column().classes("gap-2 min-w-0 w-full"):
        c.section_title("Superelevasi")
        c.live(lambda: picture(drawings.crossfall_view))
        _rows("alignment.crossfall", ["Stasiun|m", "Tepi kiri|%", "Tepi kanan|%"],
              # Di data, "left" adalah sisi kanan bila melihat ke stasiun naik.
              [("station", _number_cell), ("right", _number_cell), ("left", _number_cell)],
              lambda p: CrossfallPoint(
                  station=next_station(p.alignment.crossfall),
                  left=p.alignment.crossfall[-1].left if p.alignment.crossfall else -2.0,
                  right=p.alignment.crossfall[-1].right if p.alignment.crossfall else -2.0),
              "Titik", "Dek tanpa kemiringan melintang.")
        ui.label("Kiri dan kanan bila melihat ke stasiun naik. Positif = tepi lebih tinggi dari as. "
                 "Linier di antara titik, tetap di luarnya.").classes("teks-bantu")


def build() -> None:
    c.page_title("Tata Letak", "Bentang, pier dan tumpuan, kantilever, closure, SGCW, dan alinyemen", "straighten")
    if not SESSION.project.piers:
        with c.card("Susun pier dan bentang", "auto_fix_high"):
            _spans_form()
        return
    with c.card("Tampak samping", "landscape"):
        c.live(_overview)
    with c.card("1. Bentang", "linear_scale", "Semua bentang diukur antar as pier. Di kedua ujung jembatan, "
                "box baru mulai beberapa jarak dari as pier."):
        _spans()
    with c.card("2. Pier dan tumpuan", "foundation", "Letak, tipe, dan ukuran semua pier. Bearing, pierhead, dan dasarnya "
                "diisi per pier di bawah tabel.") as head:
        with head:
            c.button("Pier utama", "add", lambda: c.attempt(edit.add_main_pier)).props("dense").tooltip(
                "Salinan pier utama terakhir, dengan panjang bentang yang sama").mark("tambah-pier")
        pier_card.build()
    with c.card("3. Pier table dan kantilever", "straighten"):
        _notation()
        _arms()
    with c.card("4. Closure dan SGCW", "splitscreen",
                "Bentang samping: SGCW = panjang box − lengan − closure. Bentang utama: lengan + closure + lengan. "
                "Segmen cor SGCW dibagi di halaman Segmentasi."):
        _closing()
        _shoring()
    with c.card("5. Alinyemen", "route"):
        _alignment()
    with ui.expansion("Susun ulang dari panjang bentang", icon="auto_fix_high").classes("kartu w-full"), \
            ui.column().classes("p-3 gap-3"):
        ui.label("Semua pier dan bentang yang ada akan diganti.").classes("text-sm")
        _spans_form()
