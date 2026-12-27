"""Bagian halaman Hasil Analisis: reaksi tumpuan, gaya bearing, dan perpindahan dek di setiap stage."""

from __future__ import annotations

from typing import Any

import numpy as np
from nicegui import ui

from bcat.analysis.response import FORCES, MOVES, Response
from bcat.stages.state import describe
from bcat.ui import charts, shell
from bcat.ui import components as c
from bcat.ui.pages.stages import stage_picker
from bcat.ui.pages.stress import no_result
from bcat.ui.results import UPLIFT, Results
from bcat.ui.state import SESSION

SHOWN_MOVES = {"DZ": "Tegak (DZ)", "DX": "Global X (DX)", "DY": "Global Y (DY)"}
_UNIT = {name: "kN" if name[0] == "F" else "kNm" for name in FORCES}


def _value(value: float, digits: int = 0) -> str:
    return "-" if np.isnan(value) else c.show(float(value), digits)


def _supports(r: Results, q: Response, k: int) -> None:
    names, here = r.support_names, q.reactions[k]
    rows = [(names[i], *(_value(v) for v in here[i])) for i in range(len(names)) if not np.isnan(here[i]).all()]
    total = np.nansum(here, axis=0)
    with c.card("Reaksi tumpuan", "foundation", "Di akhir stage ini, sumbu global. FZ positif ke atas."):
        c.plain_table(["Tumpuan", *(f"{name}|{_UNIT[name]}" for name in FORCES)],
                      [*rows, ("Jumlah gaya", *(_value(v) for v in total[:3]), "", "", "")], chosen=len(rows))
        ui.label("Jumlah FZ adalah semua beban tegak yang sedang bekerja: berat sendiri, traveller, dan beton basah. Civil NX mengurangi "
                 "berat sendiri sebesar lubang ducting sampai tendonnya ditarik.").classes("teks-bantu")


def _bearings(r: Results, q: Response, k: int) -> None:
    if not q.bearings:
        return
    here, pull = q.links[k], r.bearing_pull[k]
    known = [i for i in range(len(q.bearings)) if not np.isnan(here[i]).all()]
    with c.card("Gaya bearing", "vertical_align_center", "Di akhir stage ini, sumbu bearing. Gaya tegak: tekan negatif, tarik positif."):
        c.issue_list(r.bearing_issues, "Semua bearing tertekan di semua stage sesudah dek lepas dari perancah, tanpa beban lalu lintas.")
        if not known:
            ui.label("Belum ada bearing yang bekerja di stage ini.").classes("teks-sub")
            return
        c.plain_table(["Bearing", "Tegak|kN", "Melintang|kN", "Memanjang|kN"],
                      [(r.bearing_names[i], *(_value(v) for v in here[i, :3])) for i in known],
                      wrong=lambda row, column: column == 1 and pull[known[row]] > UPLIFT)
        if np.isnan(pull[known]).any():
            ui.label("Dek di sebelahnya masih di perancah, jadi bearing yang sedikit tertarik di stage ini belum menahan dek.").classes(
                "teks-bantu")


def _history(r: Results, q: Response, state: dict[str, Any], k: int, change: Any) -> None:
    names, forces = r.support_names, r.solved[""].forces
    place, part = state["tumpuan"], state["komponen"]
    values = q.reactions[:, place, FORCES.index(part)]
    with c.card("Reaksi selama pelaksanaan", "show_chart"):
        with ui.row().classes("w-full items-center gap-x-4 gap-y-2"):
            ui.select(dict(enumerate(names)), value=place, label="Tumpuan", on_change=change("tumpuan")).classes("w-64").mark("pilih-tumpuan")
            ui.toggle(list(FORCES), value=part, on_change=change("komponen")).props('no-caps unelevated padding="4px 12px"').mark("pilih-komponen")
        c.chart(charts.history_chart(forces.stages, values.tolist(), k, f"{part} ({_UNIT[part]})", f" {_UNIT[part]}", 0, shell.dark()),
                f"Reaksi {part} di {names[place]} selama pelaksanaan", "h-72").mark("grafik-reaksi")
        ui.label("Garisnya hanya ada selama tumpuan itu terpasang. Garis tegak menandai stage yang dipilih di atas.").classes("teks-bantu")


def _movements(r: Results, q: Response, state: dict[str, Any], k: int, change: Any) -> None:
    station = {n.id: n.station for n in r.solved[""].model.nodes}
    at, part = [station[n] for n in q.nodes], state["arah"]
    values = q.movements[k] * 1000
    chosen = values[:, MOVES.index(part)]
    with c.card("Perpindahan dek", "swap_vert", "Di akhir stage ini, sumbu global."):
        ui.toggle(SHOWN_MOVES, value=part, on_change=change("arah")).props('no-caps unelevated padding="4px 12px"').mark("pilih-arah")
        if np.isnan(chosen).all():
            ui.label("Belum ada dek di stage ini.").classes("teks-sub")
            return
        low, high = int(np.nanargmin(chosen)), int(np.nanargmax(chosen))
        with ui.row().classes("gap-x-8 gap-y-2"):
            c.metric("Terkecil", f"{c.show(float(chosen[low]), 1)} mm", f"sta {c.show(at[low], 1)}")
            c.metric("Terbesar", f"{c.show(float(chosen[high]), 1)} mm", f"sta {c.show(at[high], 1)}")
        c.chart(charts.deck_chart([(SHOWN_MOVES[part], "one", list(zip(at, chosen.tolist())))], [(p.id, p.station) for p in r.project.piers],
                                  f"{part} (mm)", " mm", 1, None, shell.dark()),
                f"Perpindahan dek {part} di stage {r.solved[''].forces.stages[k]}", "h-80").mark("grafik-perpindahan")
        ui.label("Dihitung sejak setiap segmen dipasang, jadi garisnya patah di sambungan yang umurnya berbeda. DZ negatif berarti turun. "
                 "Lawan lendut belum diperhitungkan.").classes("teks-bantu")
        with ui.expansion("Lihat angkanya").props("dense").classes("w-full text-sm"):
            c.plain_table(["Stasiun|m", "Node", "DX|mm", "DY|mm", "DZ|mm"],
                          [(c.show(s), str(n), *(_value(v, 2) for v in values[i, :3])) for i, (s, n) in enumerate(zip(at, q.nodes))
                           if not np.isnan(values[i]).all()], left=0, tall=True)


def build_tab() -> None:
    state = c.view_state("reaksi", milik=None, stage=0, tumpuan=0, komponen="FZ", arah="DZ")

    def content() -> None:
        r = SESSION.results
        q = r.response
        if q is None:
            with c.card():
                if "" in r.solved:
                    ui.label("Hasil ini belum memuat reaksi dan perpindahan. Jalankan analisis lagi untuk membacanya.").classes(
                        "teks-sub").mark("tanpa-reaksi")
                else:
                    no_result("reaksi dan perpindahannya")
            return
        stages = r.solved[""].model.stages
        if not stages:
            with c.card():
                ui.label("Model ini tidak punya construction stage.").classes("teks-sub")
            return
        owner = SESSION.generation, tuple(s.name for s in stages), q.supports
        if state["milik"] != owner:               # nomor stage dan tumpuannya hanya berlaku untuk proyek dan stage itu
            heaviest = max(range(len(q.supports)), key=lambda i: np.nan_to_num(q.reactions[-1, i, FORCES.index("FZ")]))
            state.update(milik=owner, stage=len(stages) - 1, tumpuan=heaviest)

        def draw() -> None:
            k = state["stage"]
            box.clear()
            with box:
                _supports(r, q, k)
                _bearings(r, q, k)
                _movements(r, q, state, k, change)
                _history(r, q, state, k, change)
            work.set_text(describe(r.project, stages[k].events))

        def change(key: str) -> Any:
            def apply(e: Any) -> None:
                state[key] = e.value
                draw()
            return apply

        with c.card("Stage", "timeline", "Model lengkap. Semua angka di bawah mengikuti stage ini."):
            stage_picker([s.name for s in stages], state, draw)
            work = ui.label().classes("text-sm font-medium").mark("isi-stage")
        box = ui.column().classes("w-full gap-5")
        draw()

    c.live(content, "w-full gap-5")
