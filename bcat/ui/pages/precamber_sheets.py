"""Tab Lembar A3 dan plot: pratinjau, lalu unduh PNG, PDF, DXF, Excel, CSV, dan ZIP."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from nicegui import ui

from bcat.precamber.export.scope import TABLES, scope, shown_stages, slug
from bcat.precamber.geometry import Precamber
from bcat.ui import components as c
from bcat.ui.pages.analysis import moment
from bcat.ui.pages.precamber_view import SCOPES, code_picker, condition
from bcat.ui.pages.stages import stage_picker
from bcat.ui.pictures import Preview, download
from bcat.ui.results import Results
from bcat.ui.state import SESSION

# Modul yang memakai matplotlib diimpor di dalam fungsi: aplikasi terbuka lebih cepat.
SHEETS = {"precamber": "Precamber", "target": "Target per stage"}
PAGES = {0: "1. Tabel", 1: "2. Diagram dan profil box"}
_TOGGLE = 'no-caps unelevated padding="4px 12px"'
_SCREEN = 120                     # dpi pratinjau


def _origin(r: Results) -> str:
    return f"Hasil {moment(r.analysis.models[''].when)}"


def _pier(state: dict[str, Any]) -> int | None:
    return None if state["lingkup"] == SCOPES else state["lingkup"]


# --- lembar A3 ---------------------------------------------------------------------------------

def _sheet_card(x: Precamber, state: dict[str, Any], controls: Callable[..., None], redraw: Callable[[], None]) -> None:
    def pick(e: Any) -> None:
        state["lembar"] = e.value
        redraw()

    def turn(e: Any) -> None:
        state["halaman"] = e.value
        show()

    with c.card("Lembar A3", "description"):
        controls(state, redraw, True, True)
        ui.toggle(SHEETS, value=state["lembar"], on_change=pick).props(_TOGGLE).mark("pilih-lembar")
        target, part, pier, names = state["lembar"] == "target", state["komponen"], _pier(state), x.tables.stages
        level = condition(state) == "global"
        s = scope(x, pier)
        if target:
            stage_picker(names, state, lambda: show())
        with ui.row().classes("items-center gap-2"):
            ui.label("Lembar").classes("teks-sub")
            ui.toggle(PAGES, value=state["halaman"], on_change=turn).props(_TOGGLE).mark("pilih-halaman")
        empty = ui.label("Belum ada yang dicor di bagian dek ini pada stage itu.").classes("teks-sub").mark("lembar-kosong")
        preview = Preview("lembar-a3")
        buttons = ui.row().classes("w-full items-center gap-2")

        def sheet(r: Results, k: int) -> Any:
            from bcat.precamber.export import precamber_sheet as p
            x = r.precamber
            s = scope(x, pier)
            return p.target_sheet(x, s, k, part, level, _origin(r)) if target else p.precamber_sheet(x, s, part, level, _origin(r))

        def png(r: Results, k: int, page: int, dpi: int = 200) -> bytes:
            from bcat.precamber.export.sheet import image
            return image(sheet(r, k), page, dpi)

        def pdf(r: Results, k: int) -> bytes:
            from bcat.precamber.export.sheet import pdf as write
            return write([sheet(r, k)], "Precamber")

        def show() -> None:
            k, r, page = state["stage"], SESSION.results, state["halaman"]
            found = not target or bool(x.tables.active[k, s.rows].any())
            empty.set_visibility(not found)
            preview.box.set_visibility(found)
            what = f"{'target' if target else 'precamber'}_{part}{'_global' if level else ''}_{slug(s.name)}" + (f"_{names[k]}" if target else "")
            buttons.clear()
            if not found:
                return
            preview.show(lambda: png(r, k, page, _SCREEN), f"Lembar A3 {what.replace('_', ' ')}, lembar {page + 1}")
            with buttons:
                download(f"PNG lembar {page + 1}", "unduh-lembar-png", f"_{what}_{page + 1}.png", "Gambar PNG", lambda r: png(r, k, page))
                download("PDF kedua lembar", "unduh-lembar-pdf", f"_{what}.pdf", "PDF", lambda r: pdf(r, k))

        show()


def _look_card() -> None:
    with c.card("Tampilan profil box", "tune", "Berlaku di lembar A3 dan DXF."), c.fields():
        c.number("Perbesaran precamber", "precamber.sheet_scale", unit="kali", hint="Precamber digambar sebesar ini kali ukuran sebenarnya. Angkanya tidak berubah.")
        c.check("precamber.sheet_values", "Tulis nilai setiap joint di atas profil box.", text="Tulis nilainya")


# --- plot ---------------------------------------------------------------------------------------

def _plot_card(x: Precamber, state: dict[str, Any], redraw: Callable[[], None]) -> None:
    from bcat.precamber.export.plots import TYPES, archive, plots

    def change(key: str) -> Callable[[Any], None]:
        def apply(e: Any) -> None:
            state[key] = e.value
            redraw()
        return apply

    kind, part, codes, pier = state["tabel"], state["komponen"], list(state["kode"]), _pier(state)
    level = condition(state) == "global" and kind == "target"

    def found(x: Precamber, number: int) -> list[Any]:
        return plots(x, scope(x, pier), number, kind, part, codes, level)

    with c.card("Plot", "stacked_line_chart"):
        ui.toggle(TYPES, value=state["tipe"], on_change=change("tipe")).props(_TOGGLE).mark("pilih-tipe")
        with ui.row().classes("w-full items-center gap-x-4 gap-y-2"):
            ui.toggle(TABLES, value=kind, on_change=change("tabel")).props(_TOGGLE).mark("pilih-tabel-plot")
            shown = found(x, state["tipe"])
            titles = [p.title for p in shown]
            if state["gambar"] not in titles:
                state["gambar"] = titles[0] if titles else None

            def go(title: str) -> None:
                if title != state["gambar"]:
                    state["gambar"] = title
                    choice.set_value(title)
                    show()

            def step(by: int) -> None:
                go(titles[min(max(titles.index(state["gambar"]) + by, 0), len(titles) - 1)])

            if shown:
                with ui.row().classes("items-center gap-1 no-wrap"):
                    c.small_button("chevron_left", "Gambar sebelumnya", lambda: step(-1)).mark("gambar-mundur")
                    choice = ui.select(titles, value=state["gambar"], label="Gambar", on_change=lambda e: go(e.value)).props(
                        "outlined dense options-dense").classes("w-56").mark("pilih-gambar")
                    c.small_button("chevron_right", "Gambar berikutnya", lambda: step(1)).mark("gambar-maju")
        if not shown:
            ui.label("Tidak ada stage dengan kode itu di bagian dek ini. Pilih kode lain di bawah.").classes("teks-sub").mark("plot-kosong")
            return
        preview = Preview("plot")

        def show() -> None:
            p = shown[titles.index(state["gambar"])]
            preview.show(lambda: p.png(100), f"Plot Tipe {state['tipe']} {p.title}")

        show()

        def one(r: Results) -> bytes:
            return next(p for p in found(r.precamber, number) if p.title == state["gambar"]).png()

        number, total = state["tipe"], sum(len(found(x, n)) for n in TYPES)
        base = f"_plot_{part}_{TABLES[kind].lower()}{'_global' if level else ''}_{slug(scope(x, pier).name)}"
        with ui.row().classes("w-full items-center gap-2"):
            download("PNG", "unduh-plot-png", f"{base}_T{number}.png", "Gambar PNG", one)
            download(f"ZIP tipe {number} ({len(shown)} gambar)", "unduh-plot-zip", f"{base}_T{number}.zip", "Arsip ZIP",
                      lambda r: archive([(f"Tipe_{number}", p) for p in found(r.precamber, number)]))
            download(f"ZIP semua tipe ({total} gambar)", "unduh-plot-semua", f"{base}.zip", "Arsip ZIP",
                      lambda r: archive([(f"Tipe_{n}", p) for n in TYPES for p in found(r.precamber, n)]))


# --- ekspor --------------------------------------------------------------------------------------

def _export_card(x: Precamber, state: dict[str, Any], redraw: Callable[[], None]) -> None:
    from bcat.precamber.export.precamber_sheet import conditions, target_stages

    codes, part, pier = list(state["kode"]), state["komponen"], _pier(state)
    s, drawn = scope(x, pier), part if part[0] == "D" else "DZ"
    pages = len(PAGES) * (1 + len(target_stages(x, s, codes))) * len(conditions(x, part))

    def book(r: Results) -> bytes:
        from bcat.precamber.export.precamber_sheet import book as sheets
        from bcat.precamber.export.sheet import pdf
        return pdf(sheets(r.precamber, pier, part, codes, _origin(r)), f"Precamber {part} {s.name}")

    def excel(r: Results) -> bytes:
        from bcat.precamber.export.excel import workbook
        return workbook(r.precamber, _origin(r))

    def dxf(r: Results) -> bytes:
        from bcat.precamber.export.dxf import drawing
        return drawing(r.precamber, (drawn,), _origin(r))

    def macro(r: Results) -> bytes:
        from bcat.precamber.export.csv_macro import archive
        return archive(r.precamber, codes)

    with c.card("Ekspor semuanya", "folder_zip"):
        code_picker(x, state, redraw, "Kode stage di PDF, plot, dan CSV")
        ui.label(f"{len(shown_stages(x, codes))} dari {len(x.tables.stages)} stage. Stage yang tidak ikut precamber tidak dicetak.").classes(
            "teks-bantu").mark("jumlah-stage-ekspor")
        rows = (
            (f"PDF {s.name} ({pages} lembar)", "ekspor-precamber-pdf", f"_lembar_{part}_{slug(s.name)}.pdf", "PDF", book,
             f"Precamber {part}, lalu target setiap stage; tabel dan diagramnya masing-masing satu lembar. Bagian dek dan komponennya menurut "
             "pilihan di atas. Seratus lembar butuh sekitar setengah menit."),
            ("Excel", "ekspor-precamber-xlsx", "_precamber.xlsx", "Buku kerja Excel", excel,
             "Precamber, setting traveller, closure, dan Tabel 1, 2, 3 setiap komponen. Semua stage."),
            (f"DXF {drawn}", "ekspor-precamber-dxf", f"_precamber_{drawn}.dxf", "Gambar DXF", dxf,
             "Profil box, precamber, dan tabelnya untuk setiap pier dan seluruh jembatan. Satuannya mm."),
            ("CSV", "ekspor-precamber-csv", "_precamber_csv.zip", "Arsip ZIP", macro,
             "Setara macro workbook precamber: Tabel 1, 2, 3 setiap komponen, per pier dan seluruh jembatan. Desimalnya titik."))
        with ui.element("div").classes("daftar-ekspor"):
            for label, name, suffix, kind, make, about in rows:
                download(label, name, suffix, kind, make)
                ui.label(about).classes("text-sm")


def build_tab(state: dict[str, Any], controls: Callable[..., None], answer: Callable[[], Any]) -> None:
    names = SESSION.results.precamber.tables.stages
    if state["stage"] is None or state["stage"] >= len(names):
        state["stage"] = max((y.placed for y in SESSION.results.precamber.casts if y.kind == "segment"), default=len(names) - 1)

    def redraw() -> None:
        for part in parts:
            part()

    # Isian di tengahnya tidak ikut digambar ulang, supaya kursornya tidak hilang.
    parts = [c.live(lambda: _sheet_card(SESSION.results.precamber, state, controls, lambda: redraw()), "w-full gap-5", key=answer)]
    _look_card()
    parts += [c.live(lambda build=build: build(SESSION.results.precamber, state, lambda: redraw()), "w-full gap-5", key=answer)
              for build in (_plot_card, _export_card)]
