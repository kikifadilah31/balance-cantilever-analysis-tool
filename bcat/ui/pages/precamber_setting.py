"""Tab Setting traveller: grafik form, isian equipment deflection, dan elevasi form setiap segmen."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Any

from nicegui import ui

from bcat.precamber.geometry import AXIS, POINTS, SETTING, Cast, Precamber, Setting, by_weight
from bcat.project.model import Project
from bcat.segmentation.issues import Issue, joined, parse_number
from bcat.ui import charts, shell
from bcat.ui import components as c
from bcat.ui.pages.precamber_view import SCOPES, elevation
from bcat.ui.state import SESSION

Controls = Callable[[dict[str, Any], Callable[[], None], bool, bool], None]
_EMPTY, _MIXED = "belum diisi", "berbeda"
_KIND = {"closure": "Form closure", "pier_table": "Perancah pier table", "sgcw": "Perancah SGCW"}


# --- hasil ---------------------------------------------------------------------------------------

def _shown(x: Precamber, scope: int) -> list[Setting]:
    return [s for s in x.settings if scope == SCOPES or s.cast.pier == scope]


def _name(s: Setting) -> str:
    return s.cast.title if s.cast.kind == "segment" else f"{s.cast.title}\n{s.where}"


def _chart(x: Precamber, settings: list[Setting], level: bool) -> None:
    ordered = sorted(settings, key=lambda s: s.station)

    def line(value: Callable[[Setting], float]) -> list[tuple[Any, ...]]:
        out: list[tuple[Any, ...]] = []
        for before, s in zip([None, *ordered], ordered):
            if before and (before.cast.pier, before.cast.span) != (s.cast.pier, s.cast.span):
                out.append((s.station, math.nan))             # lengan berikutnya
            out.append((s.station, value(s), f"{s.cast.title}, {s.where}, sta {c.show(s.station, 2)}"))
        return out

    if level:
        lines = [("Form sebelum dicor", "one", line(lambda s: s.form[AXIS])), ("Set-out sesudah dicor", "two", line(lambda s: s.setout[AXIS])),
                 ("Elevasi rencana", "three", line(lambda s: s.plan[AXIS]))]
        axis, unit, digits = "Elevasi (m)", " m", 3
    else:
        lines = [("Form sebelum dicor", "one", line(lambda s: 1000 * s.above[AXIS])),
                 ("Set-out sesudah dicor", "two", line(lambda s: 1000 * (s.setout - s.plan)[AXIS]))]
        axis, unit, digits = "Terhadap elevasi rencana (mm)", " mm", 1
    marks = [(p.id, p.station) for p in SESSION.project.piers if ordered[0].station <= p.station <= ordered[-1].station]
    c.chart(charts.deck_chart(lines, marks, axis, unit, digits, (), shell.dark(), symbols=True),
            f"Setting traveller{', elevasi' if level else ''}", "h-80").mark("grafik-setting")


def _table(x: Precamber, settings: list[Setting], level: bool) -> None:
    names = x.tables.stages
    if level:
        heads = ["Yang dicor", "<Form disetel di stage", "Stasiun|m", "Elevasi rencana|m, di as", *(f"Sebelum dicor|{p}, m" for p in POINTS),
                 *(f"Sesudah dicor|{p}, m" for p in POINTS)]
        rows = [(_name(s), names[s.cast.placed], c.show(s.station, 3), *map(elevation, (s.plan[AXIS], *s.form, *s.setout))) for s in settings]
        c.plain_table(heads, rows, left=2, tall=True, strong=lambda row, column: 4 <= column < 7).mark("tabel-setting")
        return
    heads = ["Yang dicor", "<Form disetel di stage", "Stasiun|m", "Precamber|mm", "DZ kantilever|mm", "Equipment deflection|mm",
             *(f"Form {p}|mm di atas rencana" for p in POINTS)]
    rows = [(_name(s), names[s.cast.placed], c.show(s.station, 3), c.show(1000 * (s.setout - s.plan)[AXIS], 1), c.show(1000 * s.sag[AXIS], 1),
             c.show(1000 * s.equipment, 1) if s.equipment is not None else f"0,0\n{_EMPTY}", *(c.show(1000 * v, 1) for v in s.above)) for s in settings]
    c.plain_table(heads, rows, left=2, tall=True, strong=lambda row, column: column >= 6).mark("tabel-setting")


# --- isian ---------------------------------------------------------------------------------------

def _groups(found: Sequence[Cast]) -> list[list[Cast]]:
    """Yang dicor sejenis di stage yang sama: satu baris isian."""
    out: dict[tuple[int, str], list[Cast]] = {}
    for x in found:
        out.setdefault((x.poured, x.kind), []).append(x)
    return list(out.values())


def _where(x: Cast) -> str:
    return SESSION.project.piers[x.pier].id if x.pier is not None else f"S{x.span + 1:02d}"


def _own(x: Cast) -> str:
    """``SG05``."""
    return x.key.rpartition("_")[2]


def _mixed(group: Sequence[Cast]) -> bool:
    known = SESSION.project.precamber.equipment
    return len({known.get(x.key) for x in group}) > 1


def _field(group: Sequence[Cast], name: str) -> None:
    """Satu isian untuk semua yang dicor di ``group``."""
    def read(p: Project) -> float | None:
        found = {p.precamber.equipment.get(x.key) for x in group}
        return found.pop() if len(found) == 1 else None

    def write(p: Project, value: float | None) -> None:
        for x in group:
            if value is None:
                p.precamber.equipment.pop(x.key, None)
            else:
                p.precamber.equipment[x.key] = value

    field = c.number(hint=f"Equipment deflection {name}, mm", optional=True, factor=1000, empty=_EMPTY, read=read, write=write)
    field.mark("alat-" + (group[0].key if len(group) == 1 else f"{group[0].poured}-{group[0].kind}"))
    field.classes("w-32")

    def hint() -> None:
        field.props["placeholder"] = _MIXED if _mixed(group) else _EMPTY

    hint()
    SESSION.listen(field, hint)


def _weights(group: Sequence[Cast]) -> str:
    low, high = min(x.weight for x in group), max(x.weight for x in group)
    return c.show(low, 0) if c.show(low, 0) == c.show(high, 0) else f"{c.show(low, 0)}–{c.show(high, 0)}"


def _names(group: Sequence[Cast]) -> tuple[str, str]:
    """``SG05``, dan ``P2 dan P3`` untuk ditulis di bawahnya."""
    own, where = list(dict.fromkeys(map(_own, group))), list(dict.fromkeys(map(_where, group)))
    return f"{own[0]}–{own[-1]}" if len(own) > 2 else joined(own), joined(where)


def _rows(x: Precamber, state: dict[str, Any]) -> None:
    arms = [y for y in x.casts if y.kind == "segment"]
    others = [y for y in x.casts if y.kind != "segment"]
    stages, apart = x.tables.stages, state["pisah"]

    def text(value: str, small: str = "", classes: str = "") -> None:
        with c.cell(classes):
            ui.label(value)
            if small:
                ui.label(small).classes("teks-bantu")

    if arms:
        c.section_title("Segmen kantilever: lendutan traveller")
        sides = list(dict.fromkeys((y.pier, y.side) for y in sorted(arms, key=lambda y: (y.pier, y.side)))) if apart else []
        titles = {(y.pier, y.side): f"{_where(y)} {y.title.rpartition(' ')[2]}|mm" for y in arms}
        with c.table(["Stage", "<Segmen", "Berat dicor|kN", *([titles[s] for s in sides] or ["Equipment deflection|mm"])], left=2):
            for group in _groups(arms):
                with ui.element("tr"):
                    text(stages[group[0].poured], classes="kiri")
                    text(*_names(group), classes="kiri")
                    text(_weights(group))
                    for side in sides:
                        with c.cell():
                            for y in (y for y in group if (y.pier, y.side) == side):
                                _field([y], y.title)
                    if not sides:
                        with c.cell():
                            _field(group, f"{_names(group)[0]} di {stages[group[0].poured]}")
    if others:
        c.section_title("Closure dan bagian di atas perancah")
        with c.table(["Stage", "<Bagian", "<Alat", "Berat dicor|kN", "Equipment deflection|mm"], left=3):
            for group in ([[y] for y in others] if apart else _groups(others)):
                with ui.element("tr"):
                    text(stages[group[0].poured], classes="kiri")
                    text(*_names(group), classes="kiri")
                    text(_KIND[group[0].kind], classes="kiri")
                    text(_weights(group))
                    with c.cell():
                        _field(group, joined([y.title for y in group]))


async def _spread(x: Precamber) -> None:
    """Dari satu uji beban ke semua pengecoran yang memakai traveller atau form closure."""
    found = [y for y in x.casts if not y.shored]
    heaviest = max(found, key=lambda y: y.weight)

    def give() -> None:
        values = []
        for field in (deflection, weight):
            field.error = None
            try:
                values.append(parse_number(field.value or ""))
            except ValueError as exc:
                field.error = str(exc)
        if len(values) == 2 and values[1] <= 0:
            weight.error = "Harus lebih besar dari 0."
        elif len(values) == 2:
            dialog.submit(values)

    with ui.dialog() as dialog, ui.card().classes("kartu p-6 gap-3 w-full max-w-[520px]"):
        ui.label("Isi menurut berat").classes("text-lg font-semibold")
        ui.label("Dari satu uji beban, setiap segmen dan closure diisi sebanding berat betonnya. Isian yang sudah ada diganti; perancah pier "
                 "table dan SGCW tidak ikut. Hasilnya tetap bisa diedit.").classes("teks-sub")
        with c.fields(190):
            deflection = ui.input("Equipment deflection saat uji", placeholder="-12", suffix="mm").props("stack-label").without_auto_validation().mark(
                "uji-lendutan").tooltip("Turun ditulis negatif")
            weight = ui.input("Berat beton saat uji", value=c.format_number(round(heaviest.weight)), suffix="kN").without_auto_validation().mark(
                "uji-berat")
        ui.label(f"Berat awalnya {heaviest.title}, segmen terberat.").classes("teks-bantu")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Batal", on_click=lambda: dialog.submit(None)).props("flat no-caps").mark("batal")
            ui.button("Isi", on_click=give).props("unelevated no-caps color=primary").mark("setuju")
    answer = await dialog
    dialog.delete()
    if answer:
        c.attempt(lambda p: p.precamber.equipment.update(by_weight(found, answer[0] / 1000, answer[1])),
                  f"{len(found)} pengecoran diisi menurut beratnya.")


def _inputs(state: dict[str, Any]) -> None:
    x = SESSION.results.precamber
    if state["pisah"] is None:                    # yang sudah berbeda langsung terlihat
        state["pisah"] = any(_mixed(g) for g in _groups(x.casts) if g[0].kind == "segment")

    def apart(e: Any) -> None:
        state["pisah"] = e.value
        rows()

    def rows() -> None:
        box.clear()
        with box:
            _rows(x, state)

    def unused() -> None:
        known = {y.key for y in x.casts}
        if gone := [key for key in SESSION.project.precamber.equipment if key not in known]:
            c.button(f"Hapus {len(gone)} isian yang tidak dipakai", "delete_sweep", lambda: c.attempt(
                lambda p: [p.precamber.equipment.pop(key, None) for key in gone])).mark("hapus-isian-lama")

    with c.card("Equipment deflection", "swap_vert", "Lendutan alatnya sendiri saat memikul beton basah. Turun ditulis negatif, dan yang kosong "
                "dihitung 0. Hanya menaikkan form; precamber dan tabel per stage tidak berubah."):
        with ui.row().classes("w-full items-center gap-x-4 gap-y-2"):
            ui.switch("Pisahkan per pier dan sisi", value=state["pisah"], on_change=apart).props("dense").mark("pisah-alat")
            c.button("Isi menurut berat", "scale", lambda: _spread(x)).mark("isi-berat")
            c.button("Kosongkan", "backspace", lambda: c.attempt(lambda p: p.precamber.equipment.clear())).mark("kosongkan-alat")
            c.live(unused, "gap-0")
        box = ui.column().classes("w-full gap-3")
        rows()


def build_tab(state: dict[str, Any], controls: Controls, answer: Callable[[], Any], found: Callable[[Callable[[Issue], bool]], list[Issue]]) -> None:
    def picture() -> None:
        x = SESSION.results.precamber
        with c.card("Letak form sebelum dan sesudah dicor", "show_chart"):
            controls(state, redraw, False, True)
            c.issue_list(found(lambda i: i.where == SETTING))
            _chart(x, _shown(x, state["lingkup"]), state["kondisi"] == "global")
            ui.label("Di as dek, di ujung depan setiap form. Form dipasang lebih tinggi daripada set-out sebesar lendutan kantilever dan alatnya "
                     "saat beton basah bekerja.").classes("teks-bantu")

    def table() -> None:
        x = SESSION.results.precamber
        with c.card("Setting setiap pengecoran", "table_rows", "Form = precamber − DZ kantilever − equipment deflection, di atas elevasi rencana. "
                    "Closure disetel di tengahnya."):
            _table(x, _shown(x, state["lingkup"]), state["kondisi"] == "global")

    def redraw() -> None:
        draw_picture()
        draw_table()

    draw_picture = c.live(picture, "w-full gap-5", key=answer)
    _inputs(state)
    draw_table = c.live(table, "w-full gap-5", key=answer)
