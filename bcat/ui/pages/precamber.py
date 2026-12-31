"""Halaman Precamber: precamber dan set-out setiap joint, setting traveller, tabel per stage, dan closure."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

import numpy as np
from nicegui import ui

from bcat.analysis.response import MOVES
from bcat.precamber.export.scope import scale
from bcat.precamber.geometry import AXIS, POINTS, PRECAMBER, SETTING, Precamber
from bcat.project.model import MainPier
from bcat.segmentation.issues import Issue
from bcat.ui import charts, shell
from bcat.ui import components as c
from bcat.ui.pages import precamber_setting, precamber_sheets, precamber_stages
from bcat.ui.pages.analysis import state_line
from bcat.ui.pages.precamber_view import (CONDITIONS, SCOPES, component_name, condition, elevation, joint_name, lines_at, node_range,
                                          options, pier_lines, view)
from bcat.ui.state import SESSION

_TOGGLE = 'no-caps unelevated padding="4px 12px"'


# --- pilihan bersama -------------------------------------------------------------------------

def _controls(state: dict[str, Any], redraw: Callable[[], None], component: bool, conditions: bool) -> None:
    """Lingkup, komponen, dan kondisi; berlaku di semua tab."""
    def change(key: str) -> Callable[[Any], None]:
        def apply(e: Any) -> None:
            state[key] = e.value
            redraw()
        return apply

    with ui.row().classes("w-full items-center gap-x-4 gap-y-2"):
        ui.toggle({SCOPES: "Seluruh jembatan", **{i: p.id for i, p in enumerate(SESSION.project.piers) if isinstance(p, MainPier)}},
                  value=state["lingkup"], on_change=change("lingkup")).props(_TOGGLE).mark("pilih-lingkup")
        if component:
            ui.select(options(), value=state["komponen"], label="Komponen", on_change=change("komponen")).classes("w-56").mark("pilih-komponen")
        if conditions and (not component or state["komponen"] == "DZ"):
            ui.toggle(CONDITIONS, value=state["kondisi"], on_change=change("kondisi")).props(_TOGGLE).tooltip(
                "Lokal: terhadap elevasi rencana. Global: elevasinya sendiri").mark("pilih-kondisi")


def _found(where: Callable[[Issue], bool]) -> list[Issue]:
    return [i for i in SESSION.results.precamber_issues if where(i)]


# --- precamber ---------------------------------------------------------------------------------

def _precamber_tab(state: dict[str, Any]) -> None:
    def draw() -> None:
        x = SESSION.results.precamber
        part, rows = state["komponen"], node_range(x, state["lingkup"])
        level, k = condition(state) == "global", MOVES.index(part)
        with c.card("Precamber sepanjang dek" if not level else "Elevasi set-out sepanjang dek", "show_chart"):
            _controls(state, lambda: redraw(), True, True)
            c.issue_list(_found(lambda i: i.where == PRECAMBER))
            factor, unit, digits = scale(part)
            if level:
                lines = [("Set-out di as", "one", lines_at(x, rows, x.setout[:, AXIS])),
                         ("Elevasi rencana di as", "two", lines_at(x, rows, x.deck.plan[:, AXIS]))]
                chart = charts.deck_chart(lines, pier_lines(x, rows), "Elevasi (m)", " m", 3, (), shell.dark(), dashed=("Elevasi rencana di as",))
            elif part == "DZ":
                rise = 1000 * x.rise
                lines = [("As dek", "one", lines_at(x, rows, rise[:, AXIS]))]
                if np.abs(rise[rows] - rise[rows][:, [AXIS]]).max() > 0.05:          # tepi dek hanya bila berbeda
                    lines += [(f"Tepi {POINTS[i]}", color, lines_at(x, rows, rise[:, i])) for i, color in ((0, "two"), (2, "three"))]
                limit = 1000 * SESSION.project.precamber.largest
                peak = float(rise[rows, AXIS][np.abs(rise[rows, AXIS]).argmax()])
                levels = [("Batas", math.copysign(limit, peak))] if abs(peak) > 0.7 * limit else []
                chart = charts.deck_chart(lines, pier_lines(x, rows), "Precamber (mm)", " mm", 1, levels, shell.dark(),
                                          dashed=("Tepi kiri", "Tepi kanan"))
            else:
                chart = charts.deck_chart([(component_name(part), "one", lines_at(x, rows, factor * x.tables.precamber[:, k]))],
                                          pier_lines(x, rows), f"{part} ({unit})", f" {unit}", digits, (), shell.dark())
            c.chart(chart, f"Precamber {component_name(part)}{', elevasi' if level else ''}", "h-80").mark("grafik-precamber")
            ui.label("Set-out = elevasi rencana + precamber, yaitu elevasi muka dek sesudah segmennya dicor. Precamber positif berarti dek "
                     "dibuat lebih tinggi daripada rencana." if part == "DZ" else
                     "DX hanya informasi, tidak dipakai untuk setting." if part == "DX" else "Sumbu global, sama dengan Civil NX.").classes("teks-bantu")
        with c.card("Precamber setiap joint", "table_rows"):
            head = ["Segmen", "Node", "Stasiun|m", "Stasiun lokal|m, dari as pier"]
            if part == "DZ":
                head += ["Precamber|mm, di as", "Elevasi rencana|m, di as", *(f"Set-out {name}|m" for name in POINTS)]
            else:
                head += [f"{part}|{unit}"]

            def cells(i: int) -> list[str]:
                if part != "DZ":
                    return [c.show(factor * x.tables.precamber[i, k], digits)]
                return [c.show(1000 * x.rise[i, AXIS], 1), elevation(x.deck.plan[i, AXIS]), *map(elevation, x.setout[i])]
            c.plain_table(head, [(joint_name(x, i), str(j.node), c.show(j.station, 3), c.show(j.local, 3), *cells(i))
                                 for i in rows for j in [x.joints[i]]], tall=True).mark("tabel-precamber")

    redraw = c.live(draw, "w-full gap-5", key=_answer)
    with c.card("Batas", "rule"), c.fields(200):
        c.number("Batas precamber", "precamber.largest", unit="mm", factor=1000, hint="Precamber yang lebih besar diberi peringatan")


# --- closure -----------------------------------------------------------------------------------

def _closure_tab(state: dict[str, Any]) -> None:
    def pick(e: Any) -> None:
        state["closure"] = e.value
        redraw()

    def draw() -> None:
        x, limit = SESSION.results.precamber, 1000 * SESSION.project.precamber.closure_gap
        if not x.closures:
            with c.card():
                ui.label("Jembatan ini tidak punya closure.").classes("teks-sub").mark("tanpa-closure")
            return
        state["closure"] = min(state["closure"], len(x.closures) - 1)
        g = x.closures[state["closure"]]
        names, before, wet = x.tables.stages, g.cast.poured - 1, g.cast.cast - 1
        with c.card("Kedua ujung closure", "compare_arrows"):
            ui.toggle({i: y.cast.title for i, y in enumerate(x.closures)}, value=state["closure"], on_change=pick).props(_TOGGLE).mark("pilih-closure")
            c.issue_list(_found(lambda i: i.where not in (PRECAMBER, SETTING)), f"Selisih semua closure selama beton basah bekerja tidak lebih dari {c.show(limit, 1)} mm.")
            piers, (left, right) = SESSION.project.piers, (x.deck.index[n] for n in g.cast.ends)
            start, end = piers[g.cast.span].station, piers[g.cast.span + 1].station
            rows = [i for i, s in enumerate(x.deck.stations) if start - 1e-6 <= s <= end + 1e-6]

            def line(stage: int) -> list[tuple[Any, ...]]:
                points = lines_at(x, rows, 1000 * x.target[stage, :, AXIS])
                cut = rows.index(left) + 1
                return [*points[:cut], (x.deck.stations[left], math.nan), (x.deck.stations[right], math.nan), *points[cut:]]
            c.chart(charts.deck_chart([(f"Sebelum dicor, akhir {names[before]}", "one", line(before)),
                                       (f"Beton basah bekerja, akhir {names[wet]}", "two", line(wet))], pier_lines(x, rows),
                                      "Terhadap elevasi rencana (mm)", " mm", 1, (), shell.dark(), symbols=True),
                    f"Kedua lengan di {g.cast.title}", "h-80").mark("grafik-closure")
            ui.label("Di as dek. Garisnya putus di closure. Berat closure menurunkan ujung lengan yang memikulnya, jadi sebelum dicor ujung itu "
                     "memang lebih tinggi. Yang tertinggal saat betonnya mengeras adalah selisih selama beton basah bekerja, dan itulah yang "
                     "dibandingkan dengan batasnya.").classes("teks-bantu")
        with c.card("Selisih kedua ujung", "table_rows", "Ujung kanan dikurangi ujung kiri, terhadap elevasi rencana."):
            mm = [(y, 1000 * y.ends[:, AXIS], 1000 * y.before, 1000 * y.after) for y in x.closures]
            c.plain_table(["Closure", "<Beton basah", "Ujung kiri|mm, sebelum dicor", "Ujung kanan|mm, sebelum dicor",
                           "Selisih as|mm, sebelum dicor", *(f"Selisih {name}|mm, beton basah bekerja" for name in POINTS)],
                          [(y.cast.title, names[y.cast.poured], *(c.show(v, 1) for v in (*ends, first[AXIS], *wet))) for y, ends, first, wet in mm],
                          left=2, chosen=state["closure"],
                          wrong=lambda row, column: 5 <= column < 8 and abs(mm[row][3][column - 5]) > limit + 1e-6).mark("tabel-closure")

    redraw = c.live(draw, "w-full gap-5", key=_answer)
    with c.card("Batas", "rule"), c.fields(200):
        c.number("Batas selisih closure", "precamber.closure_gap", unit="mm", factor=1000,
                 hint="Selisih kedua ujung selama beton basah bekerja yang lebih besar diberi peringatan")


# --- halaman -----------------------------------------------------------------------------------

def _answer() -> Any:
    """Berubah setiap hasil hitungannya berubah."""
    return id(SESSION.results.precamber), SESSION.project.precamber


def _missing() -> None:
    r = SESSION.results
    with c.card():
        if r.precamber_issues:
            c.issue_list(r.precamber_issues)
            return
        status = r.status["/precamber"]
        text = {"Belum dianalisis": "Precamber dihitung dari lendutan setiap construction stage. Jalankan analisis lebih dulu.",
                "Perpindahan belum terbaca": "Hasil ini belum memuat perpindahan. Jalankan analisis lagi untuk membacanya.",
                "Model tanpa construction stage": "Model ini tidak punya construction stage, jadi precamber-nya tidak bisa dihitung."}.get(
                    status.text, "Precamber hanya dihitung dari hasil yang sesuai desain sekarang. Jalankan analisis lagi, atau kembalikan "
                                 "desainnya dengan Undo.")
        ui.label(text).classes("teks-sub").mark("tanpa-precamber")

        def go() -> None:
            c.view_state("hasil", tab="analisis")["tab"] = "analisis"
            ui.navigate.to("/hasil")
        c.button("Ke Hasil Analisis", "query_stats", go).mark("ke-analisis")


TABS: dict[str, tuple[str, Callable[[dict[str, Any]], None]]] = {
    "precamber": ("Precamber", _precamber_tab),
    "setting": ("Setting traveller", lambda state: precamber_setting.build_tab(state, _controls, _answer, _found)),
    "stage": ("Tabel per stage", lambda state: precamber_stages.build_tab(state, _controls, _answer)),
    "closure": ("Closure", _closure_tab),
    "lembar": ("Lembar A3 dan plot", lambda state: precamber_sheets.build_tab(state, _controls, _answer))}


def _signature() -> Any:
    """Kerangka halamannya: ada hasilnya atau tidak, dan apa saja yang dicor. Isiannya digambar ulang hanya bila ini berubah."""
    x: Precamber | None = SESSION.results.precamber
    if x is None:
        return SESSION.results.status["/precamber"], tuple(SESSION.results.precamber_issues)
    return SESSION.generation, x.tables.nodes, x.tables.stages, tuple((y.key, y.poured) for y in x.casts)


def build() -> None:
    c.page_title("Precamber", "Elevasi set-out, setting traveller, dan target setiap stage", "height")
    c.live(state_line)

    def content() -> None:
        if SESSION.results.precamber is None:
            _missing()
            return
        state = view()

        @ui.refreshable
        def tab() -> None:
            TABS[state["tab"]][1](state)

        def pick(e: Any) -> None:
            state["tab"] = e.value
            tab.refresh()

        with ui.tabs(value=state["tab"], on_change=pick).props(
                "no-caps inline-label align=left active-color=primary").classes("w-full").mark("tab-precamber"):
            for key, (title, _) in TABS.items():
                ui.tab(key, label=title)
        with ui.column().classes("w-full gap-5"):
            tab()

    c.live(content, "w-full gap-5", key=_signature)
