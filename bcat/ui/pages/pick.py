"""Bagian halaman Hasil Analisis: memilih satu kombinasi, satu load case, atau satu stage, dan uraian bebannya."""

from __future__ import annotations

import html
from collections.abc import Callable, Container, Sequence
from typing import Any, NamedTuple

from nicegui import ui

from bcat.analysis.along import (EXTERNAL, PARTS, WHOLE, LoadForces, Picked, last_day, pick_case, pick_combination, pick_stage,
                                 readable, seismic, staged_loads)
from bcat.analysis.check import Finding, opened_stage
from bcat.analysis.forces import PRESTRESS, Loads, spectrum_cases
from bcat.fem.model import BridgeModel
from bcat.segmentation.issues import joined, num
from bcat.stages.state import describe
from bcat.ui import components as c
from bcat.ui.pages.stages import stage_picker
from bcat.ui.results import Results
from bcat.ui.state import SESSION

MODES = {"kombinasi": "Kombinasi", "beban": "Load case", "stage": "Stage"}
#: Pilihan kombinasi yang berarti semua kombinasi di kelompoknya.
ENVELOPE = "*"
_BUTTONS = 'no-caps unelevated padding="4px 12px"'


class Shown(NamedTuple):
    """Yang sedang digambar."""
    model: str                    # kunci modelnya di hasil analisis
    name: str                     # untuk judul grafik
    about: str                    # kalimat di bawah pilihannya
    picked: Picked | None         # kosong = selubung
    names: tuple[str, ...] = ()   # kombinasi di dalam selubung


def view() -> dict[str, Any]:
    """Pilihan yang dipakai bersama semua tab, supaya kombinasi yang sama tetap terpilih saat pindah tab."""
    state = c.view_state("pilihan", milik=None)
    if state["milik"] != SESSION.generation:      # nama kombinasi dan nomor stage hanya berlaku untuk proyek itu
        state.update(milik=SESSION.generation, model="", kelompok={}, kombinasi={}, awal=False, beban={}, stage={}, bagian=WHOLE)
    return state


def follow(r: Results, finding: Finding, early: bool) -> None:
    """Mulai dari stage atau kombinasi yang menentukan di temuan itu. ``early``: sebelum rangkak jangka panjang."""
    state, key = view(), finding.model
    stages = [s.name for s in r.solved[key].model.stages]
    group = next((g for g, names in combinations(r, key, False).items() if finding.cause in names), None)
    if finding.cause in stages:
        state["stage"][key] = {"stage": stages.index(finding.cause)}
        state.update(model=key, bagian=WHOLE)
    elif group:
        state["kelompok"][key], state["kombinasi"][key] = group, finding.cause
        state.update(model=key, awal=early)


# --- nama beban ---------------------------------------------------------------------------------

def load_names(model: BridgeModel) -> dict[str, str]:
    """Nama lengkap setiap beban di model itu."""
    found = {x.name: x.description or x.name for x in model.load_cases}
    if model.spectrum:
        for x in model.spectrum.cases:
            along = "tegak" if x.vertical else {0.0: "memanjang (global X)", 90.0: "melintang (global Y)"}.get(x.angle, f"{num(x.angle)}°")
            found[x.name] = f"Gempa arah {along}, respons spektra"
    return found | PARTS


def stage_end(model: BridgeModel, stage: int) -> str:
    """``akhir 92_DTR_SGCL, hari ke-234``."""
    return f"akhir {model.stages[stage].name}, hari ke-{c.show(last_day(model, stage), 0)}"


# --- pilihannya ---------------------------------------------------------------------------------

def combinations(r: Results, key: str, quakes: bool) -> dict[str, list[str]]:
    """Kombinasi menurut kelompoknya, layan lebih dulu di kantilever. ``quakes``: termasuk yang memuat gempa."""
    combined, loads = r.combined_in(key), r.combination_loads(key)
    out: dict[str, list[str]] = {}
    for x in combined.listed if combined else ():
        if x.group and x.name in loads and (quakes or not seismic(loads[x.name])):
            out.setdefault(x.group, []).append(x.name)
    return {g: out[g] for g in combined.groups if g in out} if combined else out


def case_names(r: Results, key: str, quakes: bool, source: Loads | None = None) -> list[str]:
    """Load case yang hasilnya ada, yang dari construction stage lebih dulu. Tegangan gempa tidak digambar, karena gaya terbesarnya
    tidak terjadi bersamaan."""
    model, forces = r.solved[key].model, source or r.solved[key].forces
    hidden = set() if quakes else set(spectrum_cases(model))
    return [*staged_loads(model, forces), *(n for n in forces.cases if n not in hidden)]


def _case(state: dict[str, Any], key: str, cases: Sequence[str]) -> str:
    """Load case yang dipilih. Prategang primer dan sekunder hanya terpisah di gaya dalam dan tegangan; di tempat lain satu."""
    whole = "PR" if str(state["beban"].get(key)).startswith("PR_") and "PR" in cases else None
    return _valid(state, "beban", key, cases, whole)


def _valid(state: dict[str, Any], what: str, key: str, options: Sequence[Any], first: Any = None) -> Any:
    """Pilihan untuk model itu, atau yang pertama bila belum ada."""
    if state[what].get(key) not in options:
        state[what][key] = options[0] if first is None else first
    return state[what][key]


def modes(r: Results, key: str, quakes: bool) -> list[str]:
    """Cara melihat yang ada isinya di model itu."""
    model = r.solved[key].model
    return [m for m, on in (("kombinasi", combinations(r, key, quakes)), ("beban", case_names(r, key, quakes)), ("stage", model.stages)) if on]


def settle(r: Results, state: dict[str, Any]) -> str:
    """Kunci model pilihan yang hasilnya ada."""
    if state["model"] not in r.solved:
        state["model"] = next(iter(r.solved))
    return state["model"]


def current(r: Results, state: dict[str, Any], mode: str, quakes: bool, key: str | None = None, source: Loads | None = None,
            only: Container[str] | None = None) -> Shown | str:
    """Yang dipilih; berupa kalimat bila belum bisa digambar. ``key`` dan ``source`` seperti di :func:`controls`. ``only``: selubungnya
    hanya dari kombinasi ini."""
    key = settle(r, state) if key is None else key
    model, forces, combined = r.solved[key]
    forces = source or forces
    if mode == "stage":
        k, part = state["stage"][key]["stage"], state["bagian"]
        what = "Semua beban" if part == WHOLE else "Semua beban tanpa prategang primer" if part == EXTERNAL else PARTS.get(part, part)
        done = describe(r.project, model.stages[k].events) or "hanya waktu yang berjalan"
        return Shown(key, f"{model.stages[k].name}, {what[:1].lower()}{what[1:]}", f"{what}, {stage_end(model, k)}. Pekerjaannya: {done}.",
                     pick_stage(model, forces, k, part))
    if mode == "beban":
        name, staged = _case(state, key, case_names(r, key, quakes, source)), staged_loads(model, forces)
        if name in staged:
            picked = pick_case(model, forces, name, state["awal"])
            return Shown(key, name, f"{staged[name][0]}. Beban construction stage tanpa faktor, dijumlahkan sejak awal pelaksanaan sampai "
                         f"{stage_end(model, picked.situation.stage)}.", picked)
        about = f"{load_names(model).get(name, name)}. Satu beban tanpa faktor, di struktur stage terakhir."
        if model.spectrum and name in {x.name for x in model.spectrum.cases}:
            about += " Gabungan ragam (CQC) dengan tanda dari ragam yang dominan; arahnya bisa bolak-balik."
        return Shown(key, name, about, pick_case(model, forces, name))
    group = state["kelompok"][key]
    names, name, loads = combinations(r, key, quakes)[group], state["kombinasi"][key], r.combination_loads(key)
    names = [n for n in names if only is None or n in only]
    known = [n for n in names if readable(loads[n], forces)]
    if not known or name != ENVELOPE and name not in known:
        return ("Gaya gempa belum terbaca di hasil ini. Tekan Baca hasil di tab Analisis bila modelnya masih ada di folder model, atau "
                "jalankan analisis lagi.")
    opened, last = opened_stage(model), len(model.stages) - 1
    early = state["awal"] and opened != last
    base = f"Hasil construction stage di {stage_end(model, opened if early else last)}, ditambah beban lain dengan faktornya." if model.stages else ""
    primary = "" if any(("stage", PRESTRESS) in loads[n] for n in known) else (
        " Kombinasi ini tidak memuat prategang primer, yang masuk ke tahanan penampang.")
    if name == ENVELOPE:
        title = combined.groups[group]
        left = len(names) - len(known)
        return Shown(key, f"selubung {title}", f"Terkecil dan terbesar dari {len(known)} kombinasi {title}. {base}{primary}"
                     + (f" {left} kombinasi gempa belum terbaca di hasil ini." if left else ""), None, tuple(known))
    basic = {k.nama: k.dasar for k in combined.result.kombinasi}
    title = next(x.title for x in combined.listed if x.name == name)
    return Shown(key, name, f"{title.split(' - Tabel')[0]}. {base}{primary}",
                 pick_combination(model, forces, name, basic.get(name, ""), combined.building, early))


def controls(r: Results, state: dict[str, Any], mode: str, rebuild: Callable[[], None], draw: Callable[[], None], quakes: bool,
             envelope: bool = False, key: str | None = None, source: Loads | None = None) -> None:
    """Isian untuk satu cara melihat. ``draw`` menggambar ulang hasilnya saja, jadi penggesernya tidak terputus; ``rebuild`` juga
    isiannya. ``envelope``: ada pilihan selubung. ``key``: hanya untuk model itu; kosong = modelnya bisa dipilih. ``source``: hasil yang
    digambar, bila bukan gaya elemennya."""
    fixed, key = key is not None, settle(r, state) if key is None else key
    model, forces, combined = r.solved[key]
    forces = source or forces

    def put(what: str, value: Any, then: Callable[[], None]) -> None:
        if isinstance(state[what], dict):
            state[what][key] = value
        else:
            state[what] = value
        then()

    def models() -> None:
        if len(r.analysable) > 1 and not fixed:                 # juga bila hanya satu yang tampil, supaya modelnya terbaca
            ui.select({k: r.analysable[k][0] for k in r.solved}, value=key, label="Model", on_change=lambda e: put("model", e.value, rebuild)
                      ).classes("w-52").mark("pilih-model")

    def stepper(select: ui.select, options: Sequence[str], what: str) -> None:
        def go(step: int) -> None:
            at = options.index(select.value) + step
            if 0 <= at < len(options):
                select.set_value(options[at])
        c.small_button("chevron_left", f"{what} sebelumnya", lambda: go(-1)).mark("pilihan-mundur")
        c.small_button("chevron_right", f"{what} berikutnya", lambda: go(1)).mark("pilihan-maju")

    if mode == "stage":
        chosen = state["stage"].setdefault(key, {"stage": opened_stage(model)})
        chosen["stage"] = min(chosen["stage"], len(model.stages) - 1)
        stage_picker([s.name for s in model.stages], chosen, draw)
        parts = {WHOLE: "Semua beban", EXTERNAL: "Tanpa prategang primer", **{p: PARTS.get(p, p) for p in forces.parts}}
        if state["bagian"] not in parts:
            state["bagian"] = WHOLE
        with ui.row().classes("w-full items-center gap-x-3 gap-y-2"):
            models()
            ui.select(parts, value=state["bagian"], label="Beban", on_change=lambda e: put("bagian", e.value, draw)).classes("w-60").mark(
                "pilih-bagian-beban")
        return
    with ui.row().classes("w-full items-center gap-x-3 gap-y-2"):
        models()
        if mode == "beban":
            staged, cases = staged_loads(model, forces), case_names(r, key, quakes, source)
            names, value = load_names(model) | {n: title for n, (title, _) in staged.items()}, _case(state, key, cases)

            def choose(e: Any) -> None:
                if e.value:
                    if late:                      # hanya beban construction stage yang berubah karena rangkak
                        late.set_visibility(e.value in staged)
                    put("beban", e.value, draw)
            choice = ui.select({n: f"{n}: {names.get(n, n)}" for n in cases}, value=value, label="Load case", with_input=True,
                               on_change=choose).classes("grow min-w-[260px] max-w-[520px]").mark("pilih-beban")
            stepper(choice, cases, "Load case")
            if late := creep(model, state, draw):
                late.set_visibility(value in staged)
            return
        found, loads = combinations(r, key, quakes), r.combination_loads(key)
        group = _valid(state, "kelompok", key, list(found), "S" if "S" in found else None)
        ui.select({g: f"{combined.groups[g]} ({len(found[g])})" for g in found}, value=group, label="Kelompok",
                  on_change=lambda e: put("kelompok", e.value, rebuild)).classes("w-52").mark("pilih-kelompok")
        options = {n: n if readable(loads[n], forces) else f"{n} (belum terbaca)" for n in found[group]}
        if envelope:
            options = {ENVELOPE: "Selubung kelompok ini", **options}
        value = _valid(state, "kombinasi", key, list(options))
        choice = ui.select(options, value=value, label="Kombinasi", with_input=True, on_change=lambda e: e.value and put(
            "kombinasi", e.value, draw)).classes("w-64").mark("pilih-kombinasi")
        stepper(choice, list(options), "Kombinasi")
        creep(model, state, draw)


def creep(model: BridgeModel, state: dict[str, Any], draw: Callable[[], None]) -> ui.toggle | None:
    """Hasil construction stage sebelum atau sesudah rangkak jangka panjang. Kosong bila modelnya tidak punya stage itu."""
    def put(e: Any) -> None:
        state["awal"] = e.value
        draw()
    if opened_stage(model) == len(model.stages) - 1:
        return None
    return ui.toggle({True: "Sebelum rangkak", False: "Sesudah rangkak"}, value=state["awal"], on_change=put).props(_BUTTONS).mark("pilih-rangkak")


def absent(r: Results) -> None:
    """Model yang tidak bisa dipilih, sebabnya, dan kombinasi yang karena itu tidak ada."""
    for key, (title, _) in r.analysable.items():
        if key in r.solved:
            continue
        why = "hasilnya dari desain lama" if key in r.analysis.models else "belum dianalisis"
        combined = r.combined_in(key)
        used = {x.group for x in combined.listed} if combined else set()
        names = [name for g, name in combined.groups.items() if g in used] if combined else []
        ui.label(f"Model {title} tidak ditampilkan karena {why}." + (f" Kombinasi {joined(names)} ada di model itu." if names else "")
                 ).classes("teks-bantu").mark("model-tidak-ada")


def mode_toggle(options: dict[str, str], value: str, change: Callable[[str], None]) -> None:
    if len(options) > 1:
        ui.toggle(options, value=value, on_change=lambda e: change(e.value)).props(_BUTTONS).mark("cara-melihat")


# --- gaya setiap beban --------------------------------------------------------------------------------

_HEADS = ("N|kN", "V_y|kN", "V_z|kN", "T|kNm", "M_y|kNm", "M_z|kNm")


def loads_table(model: BridgeModel, stage: int, rows: Sequence[LoadForces], pick: Sequence[int],
                more: Sequence[tuple[str, Sequence[float]]] = (), heads: Sequence[str] = _HEADS) -> None:
    """Gaya setiap beban, dikelompokkan menjadi construction stage dan beban lain, dengan jumlah masing-masing.

    ``pick``: gaya yang ditampilkan; ``more``: kolom tambahan, judul dan nilainya di setiap baris; ``heads``: judul setiap gaya."""
    names, width = load_names(model), 2 + len(pick) + len(more)

    def cells(chosen: Sequence[int]) -> list[str]:
        return ([c.show(float(sum(rows[i].forces[k] for i in chosen)), 0) for k in pick]
                + [c.show(float(sum(values[i] for i in chosen))) for _, values in more])

    def line(title: str, factor: str, values: Sequence[str], kind: str = "") -> str:
        return (f"<tr class='{kind}'><td class='kiri kalimat'>{title}</td><td>{factor}</td>" + "".join(f"<td>{v}</td>" for v in values) + "</tr>")

    out = ["<div class='tabel-wadah'><table class='tabel'><thead><tr>", c.table_head("Beban", True), c.table_head("Faktor"),
           *(c.table_head(heads[k]) for k in pick), *(c.table_head(title) for title, _ in more), "</tr></thead><tbody>"]
    groups = [(f"Construction stage, {stage_end(model, stage)}", [i for i, x in enumerate(rows) if x.staged]) if model.stages else ("", []),
              ("Beban lain, di struktur stage terakhir", [i for i, x in enumerate(rows) if not x.staged])]
    groups = [(title, found) for title, found in groups if found]
    for title, found in groups:
        out.append(f"<tr class='kelompok'><td class='kiri' colspan='{width}'>{html.escape(title)}</td></tr>")
        for i in found:
            name = names.get(rows[i].name, rows[i].name)
            code = "" if rows[i].staged or name == rows[i].name else f"<small>{html.escape(rows[i].name)}</small>"
            out.append(line(f"{html.escape(name)}{code}", num(rows[i].factor), cells([i])))
        if len(groups) > 1 and len(found) > 1:
            out.append(line("Jumlah bagian ini", "", cells(found), "subjumlah"))
    out.append(line("Jumlah", "", cells(range(len(rows))), "terpilih"))
    out.append("</tbody></table></div>")
    ui.html("".join(out), sanitize=False).classes("w-full simbol").mark("tabel-beban")
