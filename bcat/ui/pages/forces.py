"""Bagian halaman Hasil Analisis: gaya dalam di sepanjang jembatan, per kombinasi, load case, dan stage, dan selubungnya."""

from __future__ import annotations

import html
from collections.abc import Sequence
from typing import Any, NamedTuple

import numpy as np
from nicegui import ui

from bcat.analysis.along import envelope, first_stage, forces_along, loads_at, pick_combination
from bcat.analysis.forces import COMPONENTS, ENDS, ModelForces
from bcat.segmentation.issues import num
from bcat.segmentation.layout import TOL
from bcat.ui import charts, shell
from bcat.ui import components as c
from bcat.ui.pages import pick
from bcat.ui.pages.stress import PICK_ROW, SHOW_DETAIL, SHOW_ROW, no_result, segment_title
from bcat.ui.results import Results
from bcat.ui.state import SESSION

#: Gaya yang bisa dipilih: sebutannya, simbolnya, dan satuannya.
KINDS = {"My": ("Momen My", "M_y", "kNm"), "Mz": ("Momen Mz", "M_z", "kNm"), "Vz": ("Geser Vz", "V_z", "kN"),
         "Vy": ("Geser Vy", "V_y", "kN"), "N": ("Aksial", "N", "kN"), "T": ("Torsi", "T", "kNm")}
#: Arti setiap gaya, dan namanya di tabel Beam Force Civil NX.
MEANINGS = {
    "My": "Moment-y di Civil NX: dek melentur ke atas dan ke bawah akibat beban tegak dan prategang.",
    "Mz": "Moment-z di Civil NX: dek melentur ke samping, dilihat dari atas. Penyebabnya angin, gempa melintang, gaya sentrifugal, dan "
          "lengkung denah. Di jembatan lurus tanpa beban melintang nilainya mendekati nol.",
    "Vz": "Shear-z di Civil NX: gaya geser ke arah tegak, yang ditahan kedua web.",
    "Vy": "Shear-y di Civil NX: gaya geser ke samping, dari penyebab yang sama dengan momen Mz.",
    "N": "Axial di Civil NX: gaya searah jembatan, terutama dari prategang.",
    "T": "Torsion di Civil NX: puntir terhadap sumbu memanjang box, dari beban yang tidak di tengah dek dan dari lengkung denah."}
SIGNS = {"My": "Digambar di sisi tarik: positif ke bawah, serat bawah tertarik.",
         "Mz": "Tandanya menurut sumbu lokal elemen.", "Vz": "Tandanya menurut sumbu lokal elemen.",
         "Vy": "Tandanya menurut sumbu lokal elemen.", "N": "Tarik positif, tekan negatif.", "T": "Tandanya menurut sumbu lokal elemen."}


class Row(NamedTuple):
    """Satu segmen, dan ujung elemen dengan gaya terbesar di dalamnya."""
    name: str
    start: float
    end: float
    at: tuple[int, int] | None    # urutan elemen dan ujungnya


def segment_ends(r: Results, forces: ModelForces, size: np.ndarray) -> list[Row]:
    """``size`` ``[elemen, ujung]``: besarnya; NaN di elemen yang belum dicor."""
    middle = forces.stations.mean(axis=1)
    out = []
    for b in r.layout.blocks:
        inside = np.flatnonzero((middle > b.start - TOL) & (middle < b.end + TOL) & ~np.isnan(size).any(axis=1))
        if len(inside):
            i, k = np.unravel_index(int(size[inside].argmax()), (len(inside), len(ENDS)))
            out.append(Row(b.name, b.start, b.end, (int(inside[i]), int(k))))
    return out


def points(forces: ModelForces, values: np.ndarray) -> list[tuple[float, float]]:
    """Titik grafik di kedua ujung setiap elemen, diputus di celah yang tidak ada deknya, misalnya closure di model kantilever."""
    out: list[tuple[float, float]] = []
    for (start, end), pair in zip(forces.stations.tolist(), values.tolist()):
        if out and start - out[-1][0] > TOL:
            out.append((start, float("nan")))
        out += zip((start, end), pair)
    return out


def _where(forces: ModelForces, at: tuple[int, int]) -> str:
    return f"sta {num(float(forces.stations[at]), 2)}, elemen {forces.elements[at[0]]} ujung {ENDS[at[1]]}"


def _table(rows: Sequence[Row], chosen: Row, forces: ModelForces, values: Sequence[tuple[str, np.ndarray]], choose: Any) -> None:
    """Nilai di setiap segmen. ``values``: judul kolom, lalu angkanya ``[elemen, ujung]`` atau teksnya."""
    out = ["<div class='tabel-wadah tabel-tinggi'><table class='tabel pilihan'><thead><tr>", c.table_head("Segmen", True),
           c.table_head("Stasiun|m"), c.table_head("Elemen"), *(c.table_head(title) for title, _ in values), "</tr></thead><tbody>"]
    for s in rows:
        out.append(f"<tr class='{'terpilih' if s is chosen else ''}' data-segmen='{html.escape(s.name, quote=True)}'><td class='kiri'>"
                   f"<button type='button'>{html.escape(segment_title(s.name))}</button></td><td>{c.show(float(forces.stations[s.at]))}</td>"
                   f"<td>{forces.elements[s.at[0]]} {ENDS[s.at[1]]}</td>")
        out += [f"<td>{html.escape(v[s.at]) if v.dtype == object else c.show(float(v[s.at]), 0)}</td>" for _, v in values]
        out.append("</tr>")
    out.append("</tbody></table></div>")
    with c.card("Per segmen", "table_rows", "Ujung elemen dengan nilai terbesar di setiap segmen. Klik satu baris untuk rinciannya."):
        ui.html("".join(out), sanitize=False).classes("w-full simbol").on("click", lambda e: choose(str(e.args)), js_handler=PICK_ROW).mark(
            "tabel-gaya")


def _ends_table(forces: ModelForces, values: np.ndarray) -> None:
    """Semua ujung elemen, untuk dicocokkan dengan tabel Beam Force."""
    with ui.expansion("Lihat semua elemen").props("dense").classes("w-full text-sm"):
        c.plain_table(["Elemen", "Ujung", "Stasiun|m", *(f"{KINDS[k][1]}|{KINDS[k][2]}" for k in COMPONENTS)],
                      [(str(e), ENDS[k], c.show(float(forces.stations[i, k])), *(c.show(float(v), 1) for v in values[i, k]))
                       for i, e in enumerate(forces.elements) for k in range(len(ENDS)) if not np.isnan(values[i, k]).any()],
                      left=2, tall=True)


def _draw(r: Results, state: dict[str, Any], view: dict[str, Any], below: ui.element, again: Any) -> None:
    """Angka dan grafik untuk pilihan sekarang; tabel dan rinciannya di ``below``."""
    shown = pick.current(r, view, state["cara"], True)
    if isinstance(shown, str):
        ui.label(shown).classes("teks-sub").mark("belum-terbaca")
        return
    model, forces, combined = r.solved[shown.model]
    part, (title, symbol, unit) = state["gaya"], KINDS[state["gaya"]]
    column = COMPONENTS.index(part)
    ui.label(MEANINGS[part]).classes("text-sm").mark("arti-gaya")
    ui.label(shown.about).classes("text-sm").mark("asal-angka")
    if shown.picked:
        values = forces_along(forces, shown.picked, first_stage(model, forces))
        lines = [(title, "one", values[..., column])]
        size = np.abs(values[..., column])
    else:
        low, high, least, most = envelope(model, forces, shown.names, view["awal"])
        lines = [("Terbesar", "one", high[..., column]), ("Terkecil", "two", low[..., column])]
        size = np.maximum(np.abs(low[..., column]), np.abs(high[..., column]))
    rows = segment_ends(r, forces, size)
    if not rows:
        ui.label("Belum ada dek di stage ini.").classes("teks-sub")
        return
    chosen = next((s for s in rows if s.name == state.get("segmen")), None) or max(rows, key=lambda s: size[s.at])

    def choose(name: str) -> None:
        if name in {s.name for s in rows}:
            client = ui.context.client
            state["segmen"] = name
            again()
            client.run_javascript(SHOW_DETAIL)

    top, bottom = lines[0][2], lines[-1][2]
    most_at = tuple(map(int, np.unravel_index(int(np.nanargmax(top)), top.shape)))
    least_at = tuple(map(int, np.unravel_index(int(np.nanargmin(bottom)), bottom.shape)))
    with ui.row().classes("gap-x-8 gap-y-2"):
        c.metric("Terbesar", f"{c.show(float(top[most_at]), 0)} {unit}", _where(forces, most_at))
        c.metric("Terkecil", f"{c.show(float(bottom[least_at]), 0)} {unit}", _where(forces, least_at))
    c.chart(charts.deck_chart(
        [(name, color, points(forces, v)) for name, color, v in lines],
        [(p.id, p.station) for p in r.project.piers], f"{title} ({unit})", f" {unit}", 0, (), shell.dark(),
        [(s.name, s.start, s.end) for s in rows], chosen.name, part == "My", (r.layout.deck_start, r.layout.deck_end)),
        f"{title}, {shown.name}", "h-80",
        lambda e: choose(e.name) if e.component_type == "markArea" else None).mark("grafik-gaya")
    ui.label(f"{SIGNS[part]} Klik satu segmen untuk melihat gaya setiap bebannya.").classes("teks-bantu")
    if shown.picked:
        _ends_table(forces, values)
        columns: list[tuple[str, np.ndarray]] = [(f"{KINDS[k][1]}|{KINDS[k][2]}", values[..., COMPONENTS.index(k)]) for k in KINDS]
        picked, cause = shown.picked, shown.name
    else:
        def named(found: np.ndarray) -> np.ndarray:
            return np.array(shown.names, dtype=object)[found[..., column]]
        columns = [(f"Terkecil|{unit}", low[..., column]), ("Kombinasi", named(least)), (f"Terbesar|{unit}", high[..., column]),
                   ("Kombinasi", named(most))]
        upper = abs(high[(*chosen.at, column)]) >= abs(low[(*chosen.at, column)])
        cause = named(most if upper else least)[chosen.at]
        basic = {k.nama: k.dasar for k in combined.result.kombinasi}
        picked = pick_combination(model, forces, cause, basic.get(cause, ""), combined.building, view["awal"])
    ui.run_javascript(SHOW_ROW)
    with below:
        _table(rows, chosen, forces, columns, choose)
        found = loads_at(forces, picked.situation, *chosen.at)
        with c.card(f"Rincian {segment_title(chosen.name)}", "calculate", f"{num(chosen.start, 2)}–{num(chosen.end, 2)} m. Ujung elemen "
                    f"dengan {title[:1].lower()}{title[1:]} terbesar di segmen ini.", "rincian-tegangan"):
            total = sum(float(x.forces[column]) for x in found)
            c.rich(f"{title.split()[0]} {symbol} = {c.show(total, 0)} {unit} di {_where(forces, chosen.at)}, {cause}.", "text-sm").mark("uraian-gaya")
            c.section_title("Gaya setiap beban, sudah dikali faktornya")
            pick.loads_table(model, picked.situation.stage, found, [COMPONENTS.index(k) for k in KINDS])


def build_tab() -> None:
    state = c.view_state("gaya", cara="kombinasi", gaya="My")

    def content() -> None:
        r = SESSION.results
        if not r.solved:
            with c.card():
                no_result("gaya dalamnya", whole=False)
            return
        view = pick.view()
        known = pick.modes(r, pick.settle(r, view), True)
        if state["cara"] not in known:
            state["cara"] = known[0]

        def change(key: str, then: Any) -> Any:
            def apply(value: str) -> None:
                state[key] = value
                then()
            return apply

        def draw() -> None:
            inside.clear()
            below.clear()
            with inside:
                _draw(r, state, view, below, draw)

        with c.card("Gaya dalam sepanjang jembatan", "show_chart"):
            pick.mode_toggle({m: pick.MODES[m] for m in known}, state["cara"], change("cara", lambda: redraw()))
            pick.controls(r, view, state["cara"], lambda: redraw(), draw, quakes=True, envelope=True)
            pick.absent(r)
            set_part = change("gaya", draw)
            ui.toggle({k: v[0] for k, v in KINDS.items()}, value=state["gaya"], on_change=lambda e: set_part(e.value)).props(
                'no-caps unelevated padding="4px 12px"').mark("pilih-gaya")
            inside = ui.column().classes("w-full gap-3")
        below = ui.column().classes("w-full gap-5")
        draw()

    redraw = c.live(content, "w-full gap-5")
