"""Kartu di bawah reaksi dan gaya bearing: gaya yang bersamaan, masukan GROUP, gaya setiap beban, dan rekap bearing."""

from __future__ import annotations

import html
from collections.abc import Callable
from typing import Any

import numpy as np
from nicegui import ui

from bcat.analysis.along import pick_permanent, response_envelope, response_loads_at
from bcat.analysis.foundation import GROUP, PIER_FORCES, Row
from bcat.analysis.response import FORCES, LINK_FORCES
from bcat.drawing.reaction_book import forces_book
from bcat.segmentation.issues import num
from bcat.ui import components as c
from bcat.ui import files
from bcat.substructure.articulation import articulation
from bcat.ui.pages import pick
from bcat.ui.results import CHECKS, UPLIFT, Results

_TOGGLE = 'no-caps unelevated padding="4px 12px"'
_UNITS = ("kN", "kN", "kN", "kNm", "kNm", "kNm")
_VERTICAL, _ACROSS, _ALONG = (LINK_FORCES.index(name) for name in ("vertical", "transverse", "longitudinal"))
#: Judul rincian per beban, menurut urutan gayanya di hasil.
_HEADS = {"reactions": tuple(f"{name}|{unit}" for name, unit in zip(FORCES, _UNITS)),
          "links": tuple({_VERTICAL: "Vertikal|kN", _ACROSS: "Melintang|kN", _ALONG: "Memanjang|kN"}.get(k, name) for k, name in enumerate(LINK_FORCES))}


def _choice(options: dict[Any, str], state: dict[str, Any], key: str, draw: Callable[[], None]) -> None:
    def put(e: Any) -> None:
        state[key] = e.value
        draw()
    if len(options) > 1:
        ui.toggle(options, value=state[key], on_change=put).props(_TOGGLE).mark(f"rincian-{key}")


# --- reaksi untuk fondasi ----------------------------------------------------------------------------

def _forces_table(rows: list[Row], heads: list[str], values: Callable[[Row], Any], order: tuple[int, ...], mark: str) -> None:
    """``order``: gaya di sumbu pier untuk setiap kolom, supaya nilai yang dicari di baris itu bisa ditebalkan."""
    single = not rows[0].case
    first = ["Tumpuan", "<OutputName"] if single else ["OutputCase", "<OutputName"]
    c.plain_table([*first, *heads], [(r.base.pier if single else r.case, r.name, *(c.show(float(v), 0) for v in values(r))) for r in rows],
                  left=2, strong=lambda i, k: not single and k >= 2 and order[k - 2] == i // 2).mark(mark)


def _export_button(title: str, about: str, early: bool, tendons: bool, groups: dict[str, tuple[str, ...]], group: bool) -> None:
    """Tabel di kartu itu untuk semua pier. ``group``: masukan GROUP."""
    def make(r: Results) -> bytes:
        return forces_book(r.foundation(early, tendons, groups), r.project.info.name, title, about, group)
    what = "input_group" if group else "gaya_bersamaan"
    suffix = f"_{what}_{title.lower().replace(' ', '_')}{'' if tendons else '_tanpa_tendon'}.xlsx"
    button = c.button("Excel", "download", lambda: files.export(button, suffix, "Buku kerja Excel", make)).props("dense").mark(
        f"ekspor-{what.replace('_', '-')}")
    button.tooltip("Tabel ini untuk semua pier")


def foundation_cards(r: Results, shown: pick.Shown, title: str, early: bool, tendons: bool, state: dict[str, Any],
                     draw: Callable[[], None]) -> None:
    """Gaya yang bekerja bersamaan di dasar pier, di sumbu pier dan di sumbu GROUP. Angkanya sama dengan Excel untuk fondasi.
    ``title``: sebutan keadaannya di berkas Excel."""
    single = shown.picked is not None
    groups = {} if single else {title: shown.names}
    found = r.foundation(early, tendons, groups)
    rows = found.rows(found.checks[-1], "" if single else state["pier"])
    piers = {b.pier: b.pier for b in found.bases}
    axes = ", ".join(f"{b.pier} {num(b.angle, 2)}°" for b in found.bases if single or b.pier == state["pier"])
    with c.card("Gaya bersamaan", "table_rows", "Reaksi di dasar pier, di sumbu pier." if single else
                "Terkecil dan terbesar setiap arah, dengan gaya lain di kombinasi yang sama. Reaksi di dasar pier, di sumbu pier.") as head:
        with head:
            _export_button(title, shown.about, early, tendons, groups, False)
        if not single:
            _choice(piers, state, "pier", draw)
        _forces_table(rows, [f"{name}|{unit}" for name, unit in zip(PIER_FORCES, _UNITS)], lambda row: row.forces, tuple(range(6)), "gaya-bersamaan")
        ui.label(f"LONG searah stasiun naik, TRANS ke kiri, AXIAL ke atas. Sudut sumbu memanjang pier dari X global: {axes}.").classes("teks-bantu").mark("sumbu-pier")
    with c.card("Input GROUP", "input", "Beban di atas tiang, yaitu kebalikan reaksi. X ke bawah, Y searah stasiun naik, Z ke kiri.") as head:
        with head:
            _export_button(title, shown.about, early, tendons, groups, True)
        if not single:
            _choice(piers, state, "pier", draw)
        _forces_table(rows, [f"{name}|{'-' if sign < 0 else ''}{PIER_FORCES[k]}, {_UNITS[k]}" for name, k, sign in GROUP], lambda row: row.group,
                      tuple(k for _, k, _ in GROUP), "input-group")
        ui.label("Di node dasar kolom. Berat pilecap dan tanah di atasnya belum termasuk."
                 + ("" if single else " Nama barisnya menurut reaksi di kartu Gaya bersamaan: Fx_min adalah F_LONG terkecil, bukan Fx di GROUP.")).classes(
                     "teks-bantu")


# --- gaya setiap beban ---------------------------------------------------------------------------------

def loads_card(r: Results, kind: str, shown: pick.Shown, tendons: bool, state: dict[str, Any], draw: Callable[[], None]) -> None:
    """Asal reaksi satu pier atau gaya satu bearing di satu keadaan. ``kind``: "reactions" atau "links"."""
    s, loose = shown.picked.situation, None if tendons else r.through_bearings(kind)
    if kind == "links":                           # hanya arah yang ditahan; yang bebas selalu nol
        key, places = "bearing", {name: (name, i) for i, name in enumerate(r.bearing_names)}
        _, b = r.bearing_places[places[state[key]][1]]
        picked = [_VERTICAL, *([_ALONG] if b.fixed_longitudinal else []), *([_ACROSS] if b.fixed_transverse else [])]
    else:
        key, places = "pier", {b.pier: (f"dasar {b.pier}", b.place) for b in r.pier_bases}
        picked = range(len(FORCES))
    title, place = places[state[key]]
    rows = response_loads_at(r.response.loads, kind, s, place, loose is None or not loose[place])
    with c.card("Rincian per beban", "calculate", f"Gaya setiap beban di {title}, sudah dikali faktornya, {shown.name}. "
                + ("Sumbu global." if kind == "reactions" else "Sumbu bearing, tarik positif.")):
        _choice({name: name for name in places}, state, key, draw)
        pick.loads_table(r.solved[""].model, s.stage, rows, tuple(picked), heads=_HEADS[kind])


# --- rekap bearing -----------------------------------------------------------------------------------------

def bearing_summary(r: Results, check: str, early: bool, loose: np.ndarray | None) -> tuple[str, list[tuple[list[tuple[float, str]], bool]]] | None:
    """Judul satu pengecekan, lalu tarik, tekan, memanjang, dan melintang setiap bearing dengan nama kombinasinya."""
    model, loads, names = r.solved[""].model, r.response.loads, [] if check == "P" else r.checked_names(check)
    if check == "P":
        s = pick_permanent(model, loads, early).situation
        low = high = loads.combined("links", s.stage, s.staged[None], s.static[None], loose)[0]
        least = most = np.full(low.shape, "", dtype=object)
    elif names:
        low, high, at_low, at_high = response_envelope(model, loads, "links", names, early, loose)
        least, most = np.array(names, dtype=object)[at_low], np.array(names, dtype=object)[at_high]
    else:
        return None

    def side(i: int, k: int) -> tuple[float, str]:
        """Nilai mutlak terbesar di satu arah."""
        return (-low[i, k], least[i, k]) if -low[i, k] > high[i, k] else (high[i, k], most[i, k])
    out = []
    for i, (_, b) in enumerate(r.bearing_places):
        cells = [(high[i, _VERTICAL], most[i, _VERTICAL]), (low[i, _VERTICAL], least[i, _VERTICAL]),
                 side(i, _ALONG) if b.fixed_longitudinal else (0.0, ""), side(i, _ACROSS) if b.fixed_transverse else (0.0, "")]
        cells[0], cells[1] = cells[0] if cells[0][0] > 0 else (0.0, ""), cells[1] if cells[1][0] < 0 else (0.0, "")
        out.append(([(v, name if abs(v) >= 0.5 else "") for v, name in cells], cells[0][0] > UPLIFT))
    return CHECKS[check].upper() + (f", {len(names)} kombinasi" if names else ""), out


def summary_card(r: Results, early: bool, tendons: bool) -> None:
    """Semua pengecekan di satu tabel, menurut susunan yang biasa diberikan ke pemasok bearing."""
    loose = None if tendons else r.through_bearings("links")
    out = ["<div class='tabel-wadah'><table class='tabel'><thead><tr><th class='kiri' rowspan='2'>Bearing</th><th class='kiri' rowspan='2'>Tipe</th>"
           "<th class='induk' colspan='2'>AXIAL</th><th class='induk' colspan='2'>HORIZONTAL</th></tr><tr>",
           *(c.table_head(f"{name}|kN") for name in ("Tarik", "Tekan", "Long", "Trans")), "</tr></thead><tbody>"]
    for check in CHECKS:
        if (found := bearing_summary(r, check, early, loose)) is None:
            continue
        out.append(f"<tr class='kelompok'><td class='kiri' colspan='6'>{html.escape(found[0])}</td></tr>")
        for name, (_, b), (cells, pulled) in zip(r.bearing_names, r.bearing_places, found[1]):
            out.append(f"<tr><td class='kiri'>{html.escape(name)}</td><td class='kiri'>{articulation(b)}</td>")
            for k, (value, cause) in enumerate(cells):
                out.append(f"<td class='{'salah' if pulled and not k else ''}'>{'-' if np.isnan(value) else c.show(float(value), 0)}"
                           + (f"<small>{html.escape(cause)}</small>" if cause else "") + "</td>")
            out.append("</tr>")
    out.append("</tbody></table></div>")
    with c.card("Rekap gaya bearing", "summarize", "Semua pengecekan sekaligus. Tekan negatif; long dan trans nilai mutlaknya."):
        ui.html("".join(out), sanitize=False).classes("w-full simbol").mark("rekap-bearing")
        ui.label("Setiap angka dicari sendiri-sendiri, dengan nama kombinasinya di bawahnya. Arah yang bebas ditulis 0. Ekstrem memuat semua "
                 "target gempa. Pilihan rangkak dan tendon di atas berlaku juga di sini.").classes("teks-bantu")
