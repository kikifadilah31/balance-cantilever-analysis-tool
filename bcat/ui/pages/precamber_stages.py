"""Tab Tabel per stage: Current, Accumulative, dan Target setiap joint, dan stage yang ikut precamber."""

from __future__ import annotations

import html
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from nicegui import ui

from bcat.analysis.response import MOVES
from bcat.precamber.export.scope import scale
from bcat.precamber.geometry import AXIS, Precamber
from bcat.project.model import Project
from bcat.ui import charts, shell
from bcat.ui import components as c
from bcat.ui.pages.precamber_view import SCOPES, code_picker, component_name, condition, lines_at, node_range, pier_lines
from bcat.ui.pages.stages import stage_picker
from bcat.ui.state import SESSION

TABLES = {"current": "1 Current", "accumulated": "2 Accumulative", "target": "3 Target"}
#: Tabelnya digambar ulang setiap stage diganti: letak gulirnya dipasang lagi, lalu stage pilihannya dibawa ke tengah.
_FOLLOW = """setTimeout(() => {
  const box = document.querySelector('.tabel-stage'), row = box && box.querySelector('tr.terpilih'), kept = window.__bcatTabelStage || [0, 0];
  if (!box) return;
  [box.scrollLeft, box.scrollTop] = kept;
  if (row) box.scrollTop = row.offsetTop - (box.clientHeight - row.offsetHeight) / 2;
  box.addEventListener('scroll', () => { window.__bcatTabelStage = [box.scrollLeft, box.scrollTop]; }, {passive: true});
}, 0)"""
_ABOUT = {"current": "Lendutan yang terjadi di stage itu saja.",
          "accumulated": "Jumlah lendutan sejak setiap joint dipasang, dari stage yang ikut precamber.",
          "target": "Precamber ditambah Accumulative: letak yang diharapkan di akhir stage itu, terhadap elevasi rencana."}


def _values(x: Precamber, state: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray, str, int]:
    """Isi tabel ``[stage, node]``, letak form traveller dengan ukuran yang sama, baris precamber, satuannya, dan jumlah desimalnya."""
    t, part = x.tables, state["komponen"]
    (factor, unit, digits), k = scale(part), MOVES.index(part)
    known = {"current": t.current, "accumulated": t.accumulated, "target": t.target}[state["tabel"]][..., k] * factor
    forms, last = np.full_like(known, np.nan), t.precamber[:, k] * factor
    if state["tabel"] == "target" and part == "DZ":
        forms = np.where(np.isfinite(known), np.nan, x.forms[..., AXIS] * factor)
        if condition(state) == "global":
            plan = x.deck.plan[:, AXIS]
            return plan + known / 1000, plan + forms / 1000, x.setout[:, AXIS], "m", 3
    return known, forms, last, unit, digits


def _table(x: Precamber, state: dict[str, Any], rows: Sequence[int], stages: Sequence[int]) -> None:
    known, forms, last, unit, digits = _values(x, state)
    local, joints = state["lingkup"] != SCOPES, [x.joints[i] for i in rows]
    piers = SESSION.project.piers

    def line(title: str, values: Sequence[str], tag: str = "th") -> str:
        return f"<tr><th class='kiri'>{title}</th>{''.join(f'<{tag}>{v}</{tag}>' for v in values)}</tr>"

    head = [line("Segmen", [j.segment for j in joints])]
    if not local:
        head.insert(0, line("Pier", [piers[j.pier].id if j.pier is not None else "" for j in joints]))
    head += [line("Node", [str(j.node) for j in joints]), line("STA (m)", [c.show(j.station, 2) for j in joints])]
    if local:
        head.append(line("STA lokal (m)", [c.show(j.local, 2) for j in joints]))
    body = []
    for s in stages:
        cells = []
        for i in rows:
            if np.isfinite(known[s, i]):
                cells.append(f"<td class='aktif'>{c.show(known[s, i], digits)}</td>")
            elif np.isfinite(forms[s, i]):
                cells.append(f"<td class='form'>{c.show(forms[s, i], digits)}</td>")
            else:
                cells.append("<td></td>")
        out = "" if x.tables.included[s] else "<small>tidak ikut</small>"
        body.append(f"<tr{' class=terpilih' if s == state['stage'] else ''}><th class='kiri'>{html.escape(x.tables.stages[s])}{out}</th>{''.join(cells)}</tr>")
    title = "SET-OUT" if condition(state) == "global" and state["tabel"] == "target" else "PRECAMBER"
    foot = line(f"{title} ({unit})", [c.show(last[i], digits) for i in rows], "td")
    ui.html(f"<div class='tabel-stage'><table class='tabel'><thead>{''.join(head)}</thead><tbody>{''.join(body)}</tbody>"
            f"<tfoot>{foot}</tfoot></table></div>", sanitize=False).classes("w-full").mark("tabel-stage")
    ui.run_javascript(_FOLLOW)


def _chart(x: Precamber, state: dict[str, Any], rows: Sequence[int]) -> None:
    known, forms, last, unit, digits = _values(x, state)
    k, part, level = state["stage"], state["komponen"], unit == "m"
    lines = [(TABLES[state["tabel"]][2:], "one", lines_at(x, rows, known[k]))]
    dashed = ()
    if state["tabel"] == "target":
        dashed = ("Set-out" if level else "Precamber",)
        lines.append((dashed[0], "two", lines_at(x, rows, last)))
        if np.isfinite(forms[k][list(rows)]).any():
            lines.append(("Form traveller", "three", lines_at(x, rows, forms[k])))
    chart = charts.deck_chart(lines, pier_lines(x, rows), "Elevasi (m)" if level else f"{part} ({unit})", f" {unit}", digits, (), shell.dark(),
                              dashed=dashed, symbols=True)
    c.chart(chart, f"{TABLES[state['tabel']][2:]} {component_name(part)} di {x.tables.stages[k]}", "h-80").mark("grafik-stage")


def _included(stages: Sequence[str]) -> None:
    """Centang setiap stage. Semua ikut sejak awal."""
    def put(name: str) -> Callable[[Project, bool], None]:
        def write(p: Project, on: bool) -> None:
            left = set(p.precamber.excluded) - {name} if on else {*p.precamber.excluded, name}
            p.precamber.excluded = [n for n in stages if n in left]                 # menurut urutannya; yang sudah tidak ada ikut hilang
        return write

    with c.card("Stage yang ikut precamber", "checklist", "Lendutan stage yang tidak dicentang tetap tampil di Tabel 1, tetapi tidak ikut Tabel 2, "
                "Tabel 3, dan precamber."):
        c.live_label(lambda: f"{sum(n not in SESSION.project.precamber.excluded for n in stages)} dari {len(stages)} stage ikut.", "text-sm").mark(
            "jumlah-ikut")
        c.button("Ikutkan semua", "done_all", lambda: c.attempt(lambda p: setattr(p.precamber, "excluded", []))).mark("ikut-semua")
        with ui.expansion("Pilih stage").props("dense").classes("w-full text-sm").mark("daftar-ikut"), c.fields(190):
            for name in stages:
                c.check(None, name, text=name, read=lambda p, name=name: name not in p.precamber.excluded, write=put(name)).mark(f"ikut-{name}")


def build_tab(state: dict[str, Any], controls: Callable[[dict[str, Any], Callable[[], None], bool, bool], None],
              answer: Callable[[], Any]) -> None:
    x = SESSION.results.precamber
    names = x.tables.stages
    if state["stage"] is None or state["stage"] >= len(names):
        # Mulai dari form terakhir di ujung kantilever; di stage terakhir semua targetnya 0.
        state["stage"] = max((y.placed for y in x.casts if y.kind == "segment"), default=len(names) - 1)

    def change(key: str) -> Callable[[Any], None]:
        def apply(e: Any) -> None:
            state[key] = e.value
            redraw()
        return apply

    def draw() -> None:
        x = SESSION.results.precamber
        rows = node_range(x, state["lingkup"])
        with c.card("Sepanjang dek di akhir satu stage", "show_chart"):
            ui.toggle(TABLES, value=state["tabel"], on_change=change("tabel")).props('no-caps unelevated padding="4px 12px"').mark("pilih-tabel")
            controls(state, lambda: redraw(), True, state["tabel"] == "target")
            stage_picker(names, state, lambda: moved())
            chart = ui.column().classes("w-full gap-3")
            ui.label(_ABOUT[state["tabel"]]).classes("teks-bantu")
        with c.card(f"Tabel {TABLES[state['tabel']]}", "table_chart"):
            code_picker(x, state, lambda: redraw(), "Kode stage yang tampil")
            table = ui.column().classes("w-full gap-3")

        def moved() -> None:
            chart.clear()
            with chart:
                _chart(x, state, rows)
            stages = [k for k, found in enumerate(x.codes) if set(found) & set(state["kode"])]
            table.clear()
            with table:
                if not stages:
                    ui.label("Pilih paling sedikit satu kode stage.").classes("teks-sub")
                    return
                _table(x, state, rows, stages)
                if state["tabel"] == "target" and state["komponen"] == "DZ":
                    with ui.row().classes("items-center gap-x-4 gap-y-1 keterangan-stage"):
                        for kind, text in (("aktif", "Joint yang sudah dicor"), ("form", "Form traveller: sebelum dicor di TRV, sesudah dicor di WCT")):
                            with ui.row().classes("items-center gap-1 no-wrap"):
                                ui.element("span").classes(f"kotak-warna {kind}")
                                ui.label(text).classes("teks-bantu")
                ui.label(f"{len(stages)} dari {len(names)} stage tampil. Yang tidak tampil tetap ikut dihitung.").classes("teks-bantu")
        moved()

    redraw = c.live(draw, "w-full gap-5", key=answer)
    _included(names)
