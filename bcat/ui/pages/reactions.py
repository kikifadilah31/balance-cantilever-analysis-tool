"""Tab reaksi perletakan, gaya bearing, dan perpindahan dek di halaman Hasil Analisis. Ketiganya memakai pilihan yang sama: per pengecekan,
per kombinasi, per load case, atau per stage. Reaksinya bisa diekspor untuk fondasi."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple

import numpy as np
from nicegui import ui

from bcat.analysis.along import pick_permanent, response_envelope
from bcat.analysis.response import FORCES, LINK_FORCES, MOVES, Response
from bcat.drawing.reaction_book import reaction_book
from bcat.segmentation.issues import Issue, joined, warning
from bcat.stages.state import describe
from bcat.ui import bearing_drawings, charts, files, shell
from bcat.ui import components as c
from bcat.substructure.articulation import CODES, articulation
from bcat.ui.bearing_drawings import Force
from bcat.ui.pages import deflection, limits, pick
from bcat.ui.pages.reaction_details import foundation_cards, loads_card, summary_card
from bcat.ui.pages.stages import stage_picker
from bcat.ui.pages.stress import no_result
from bcat.ui.results import CHECKS, UPLIFT, Results
from bcat.ui.state import SESSION

SHOWN_MOVES = {"DZ": "Vertikal (DZ)", "DX": "Global X (DX)", "DY": "Global Y (DY)"}
_UNIT = {name: "kN" if name[0] == "F" else "kNm" for name in FORCES}
_TOGGLE = 'no-caps unelevated padding="4px 12px"'
#: Gaya bearing yang ditampilkan: judul, kolomnya di hasil, dan isian yang menahannya.
_BEARING = (("Vertikal", LINK_FORCES.index("vertical"), None), ("Memanjang", LINK_FORCES.index("longitudinal"), "fixed_longitudinal"),
            ("Melintang", LINK_FORCES.index("transverse"), "fixed_transverse"))
_VERTICAL = _BEARING[0][1]
#: Selubung satu kelompok kombinasi, atau beban permanen saja. Di Perpindahan: lendutan beban hidup terhadap batasnya.
_CHECK = "cek"
_MODES = {_CHECK: "Pengecekan", **pick.MODES}
#: Sebutannya di setiap tab bila hasilnya belum ada.
_MISSING = {"reactions": "reaksinya", "links": "gaya bearingnya", "movements": "perpindahannya"}


class Range(NamedTuple):
    """Nilai ``[tempat, 6]``. Untuk selubung: terkecil dan terbesarnya, dengan nama kombinasi yang memberinya."""
    low: np.ndarray
    high: np.ndarray
    least: np.ndarray | None = None
    most: np.ndarray | None = None

    @property
    def sides(self) -> list[tuple[str, np.ndarray, np.ndarray | None]]:
        if self.least is None:
            return [("", self.high, None)]
        return [("Terkecil", self.low, self.least), ("Terbesar", self.high, self.most)]


class View(NamedTuple):
    """Yang sedang ditampilkan."""
    name: str                     # untuk judul grafik
    mode: str                     # seperti di _MODES
    found: Range                  # nilai untuk tab ini
    whole: bool = True            # termasuk berat sendiri dan prategang, jadi bearing yang tertarik memang terangkat
    stage: int = 0                # hanya untuk mode stage
    tendons: bool = True          # reaksi akibat tendon ikut di bearing dan di pier yang memikulnya


def _value(value: float, digits: int = 0) -> str:
    return "-" if np.isnan(value) else c.show(float(value), digits)


def _cell(value: float, cause: str | None) -> str:
    """Angka, dan nama kombinasinya di baris kedua."""
    return _value(value) + (f"\n{cause}" if cause and not np.isnan(value) else "")


# --- reaksi ------------------------------------------------------------------------------------------

def _export_button(view: View, early: bool) -> None:
    """Semua pengecekan sekaligus; yang mengikuti pilihan di atas hanya tendon dan rangkaknya."""
    def make(r: Results) -> bytes:
        return reaction_book(r.foundation(early, view.tendons), r.project.info.name)
    suffix = "_reaksi_fondasi.xlsx" if view.tendons else "_reaksi_fondasi_tanpa_tendon.xlsx"
    button = c.button("Excel untuk fondasi", "download", lambda: files.export(button, suffix, "Buku kerja Excel", make)).props("dense").mark(
        "ekspor-reaksi")


def _supports(r: Results, view: View, early: bool) -> None:
    names, found = r.support_names, view.found
    known = [i for i in range(len(names)) if not np.isnan(found.high[i]).all()]
    envelope = found.least is not None
    rows = [(names[i], *([side] if envelope else []), *(_cell(v, w) for v, w in zip(here[i], why[i] if envelope else [None] * 6)))
            for i in known for side, here, why in found.sides]
    with c.card("Reaksi perletakan", "foundation", "Sumbu global. FZ positif ke atas.") as head:
        if combined := view.mode in (_CHECK, "kombinasi"):
            with head:
                _export_button(view, early)
        if total := not envelope and view.tendons:
            rows.append(("Jumlah gaya", *(_value(v) for v in np.nansum(found.high, axis=0)[:3]), "", "", ""))
        c.plain_table(["Tumpuan", *(["<Nilai"] if envelope else []), *(f"{name}|{_UNIT[name]}" for name in FORCES)], rows, left=1 + envelope,
                      chosen=len(rows) - 1 if total else -1)
        if view.mode == "stage":
            ui.label("Jumlah FZ adalah semua beban tegak yang sedang bekerja: berat sendiri, traveller, dan beton basah. Civil NX mengurangi "
                     "berat sendiri sebesar lubang ducting sampai tendonnya ditarik.").classes("teks-bantu")
        elif envelope:
            ui.label("Setiap angka dicari sendiri-sendiri, dengan nama kombinasinya di bawahnya, jadi keenamnya tidak terjadi bersamaan. Pilih "
                     "kombinasinya di atas untuk melihat gaya yang bersamaan.").classes("teks-bantu")
        if not view.tendons:
            loose = r.through_bearings("reactions")
            ui.label(f"Reaksi akibat tendon tidak diikutkan di {joined([b.pier for b in r.pier_bases if loose[b.place]])}. Di pier yang menyatu "
                     "dengan dek reaksinya tetap ikut, dan pengaruh bearing yang dipasang belakangan ke pier itu belum dihitung.").classes(
                         "teks-bantu").mark("tanpa-tendon")
        if combined:
            ui.label("Excel berisi reaksi setiap kombinasi di dasar pier, lalu yang terkecil dan terbesar untuk permanen, layan, ultimate, "
                     "ekstrem, dan ASD, beserta gaya yang bersamaan dan masukan program GROUP.").classes("teks-bantu")


# --- bearing --------------------------------------------------------------------------------------------

def _uplift(r: Results, view: View, found: Range) -> list[Issue]:
    """Bearing yang tertarik di kombinasi yang sedang tampil."""
    out = []
    for i, name in enumerate(r.bearing_names):
        if found.high[i, _VERTICAL] > UPLIFT:
            cause = found.most[i, _VERTICAL] if found.most is not None else view.name
            out.append(warning(name, f"tertarik sampai {c.show(float(found.high[i, _VERTICAL]), 0)} kN di {cause}. Bearing ini perlu penahan "
                                     "angkat, atau reaksinya perlu ditambah."))
    return out


def _on_plan(r: Results, view: View, found: Range, pulled: np.ndarray) -> list[Force]:
    """Tulisan gaya setiap bearing di denah."""
    out = []
    for i, (_, b) in enumerate(r.bearing_places):
        if np.isnan(found.high[i]).all():
            out.append(Force(()))
            continue
        if found.least is not None:
            lines = [f"{word} {_value(v[i, _VERTICAL])} kN" for word, v in (("min", found.low), ("maks", found.high))]
            if pulled[i]:                         # yang menonjol adalah tariknya
                lines = [lines[1].replace("maks", "tarik"), lines[0]]
        else:
            lines = [("tarik " if pulled[i] else "") + f"{_value(found.high[i, _VERTICAL])} kN"]
            lines += [f"{title.lower()} {_value(found.high[i, k])} kN" for title, k, held in _BEARING[1:] if getattr(b, held)]
        out.append(Force(tuple(lines), bool(pulled[i])))
    return out


def _bearings(r: Results, view: View) -> None:
    found, places, names = view.found, r.bearing_places, r.bearing_names
    pull = r.bearing_pull[view.stage] if view.mode == "stage" else found.high[:, _VERTICAL]
    pulled = np.nan_to_num(pull) > UPLIFT if view.whole else np.zeros(len(places), dtype=bool)
    known = [i for i in range(len(places)) if not np.isnan(found.high[i]).all()]
    with c.card("Gaya bearing", "vertical_align_center", f"Sumbu bearing. Gaya vertikal: tekan negatif, tarik positif. {CODES}"):
        if view.mode == "stage":
            c.issue_list(r.bearing_issues, "Semua bearing tertekan di semua stage sesudah dek lepas dari perancah, tanpa beban lalu lintas.")
        elif view.whole:
            c.issue_list(_uplift(r, view, found), "Semua bearing tertekan di kombinasi yang dipilih.")
        half = float(np.abs(r.sections.at(r.layout.deck_start).outer[:, 0]).max())
        c.drawing(bearing_drawings.bearing_plan(r.project, r.layout, half, places, names, _on_plan(r, view, found, pulled)),
                  f"Denah bearing, {view.name}").mark("denah-bearing")
        ui.label("Panah menunjukkan arah yang bebas bergerak. Skematik: panjang dan lebarnya tidak satu skala, dan lengkung denahnya tidak digambar.").classes(
            "teks-bantu")
        if not known:
            ui.label("Belum ada bearing yang bekerja di stage ini.").classes("teks-sub")
            return
        envelope = found.least is not None
        rows, marks = [], []
        for i in known:
            for side, here, why in found.sides:
                cells = ["bebas" if held and not getattr(places[i][1], held) else _cell(here[i, k], why[i, k] if envelope else None)
                         for _, k, held in _BEARING]
                rows.append((names[i], articulation(places[i][1]), *([side] if envelope else []), *cells))
                marks.append(bool(pulled[i]) and side != "Terkecil")
        c.plain_table(["Bearing", "Artikulasi", *(["<Nilai"] if envelope else []), *(f"{title}|kN" for title, *_ in _BEARING)], rows,
                      left=2 + envelope, wrong=lambda row, column: column == 2 + envelope and marks[row])
        if view.mode == "stage" and np.isnan(pull[known]).any():
            ui.label("Dek di sebelahnya masih di perancah, jadi bearing yang sedikit tertarik di stage ini belum menahan dek.").classes(
                "teks-bantu")
        elif not view.whole:
            words = "Akibat beban ini saja" if view.mode == "beban" else "Berat sendiri tidak termasuk di pilihan ini"
            ui.label(f"{words}, jadi angka positif belum berarti bearingnya terangkat.").classes("teks-bantu")


# --- perpindahan dan riwayat -----------------------------------------------------------------------------

def _movements(r: Results, q: Response, view: View, state: dict[str, Any], change: Any) -> None:
    station, found = {n.id: n.station for n in r.solved[""].model.nodes}, view.found
    at, part, envelope = [station[n] for n in q.nodes], state["arah"], found.least is not None
    column = MOVES.index(part)
    top, bottom = found.high[:, column] * 1000, found.low[:, column] * 1000
    with c.card("Perpindahan dek", "swap_vert", "Sumbu global. DZ negatif berarti turun."):
        ui.toggle(SHOWN_MOVES, value=part, on_change=change("arah")).props(_TOGGLE).mark("pilih-arah")
        if np.isnan(top).all():
            ui.label("Belum ada dek di stage ini.").classes("teks-sub")
            return
        low, high = int(np.nanargmin(bottom)), int(np.nanargmax(top))
        with ui.row().classes("gap-x-8 gap-y-2"):
            for title, values, k, why in (("Terkecil", bottom, low, found.least), ("Terbesar", top, high, found.most)):
                c.metric(title, f"{c.show(float(values[k]), 1)} mm", f"sta {c.show(at[k], 1)}" + (f", {why[k, column]}" if envelope else ""))
        lines = [("Terbesar", "one", list(zip(at, top.tolist()))), ("Terkecil", "two", list(zip(at, bottom.tolist())))]
        c.chart(charts.deck_chart(lines if envelope else [(SHOWN_MOVES[part], "one", lines[0][2])],
                                  [(p.id, p.station) for p in r.project.piers], f"{part} (mm)", " mm", 1, (), shell.dark()),
                f"Perpindahan dek {part}, {view.name}", "h-80").mark("grafik-perpindahan")
        if view.mode == "beban":
            words = "Akibat beban ini saja, tanpa faktor."
        elif not view.whole:
            words = "Berat sendiri, prategang, rangkak, dan susut tidak termasuk di pilihan ini."
        else:
            words = "Dihitung sejak setiap segmen dipasang, jadi garisnya patah di sambungan yang umurnya berbeda. Lawan lendut belum diperhitungkan."
        ui.label(words).classes("teks-bantu")
        if view.mode in (_CHECK, "kombinasi") and view.whole:
            ui.label("Perpindahan akibat prategang, rangkak, dan susut ikut dihitung di sini. Tabel kombinasi Civil NX tidak memuat rangkak "
                     "dan susutnya, dan di kombinasi tanpa prategang primer juga tidak memuat prategangnya, jadi angkanya berbeda.").classes(
                         "teks-bantu").mark("beda-perpindahan")
        with ui.expansion("Lihat angkanya").props("dense").classes("w-full text-sm"):
            if envelope:
                c.plain_table(["Stasiun|m", "Node", f"{part} terkecil|mm", f"{part} terbesar|mm"],
                              [(c.show(s), str(n), *(_value(v[i], 2) + f"\n{why[i, column]}" for v, why in ((bottom, found.least), (top, found.most))))
                               for i, (s, n) in enumerate(zip(at, q.nodes))], left=0, tall=True)
            else:
                c.plain_table(["Stasiun|m", "Node", "DX|mm", "DY|mm", "DZ|mm"],
                              [(c.show(s), str(n), *(_value(v * 1000, 2) for v in found.high[i, :3])) for i, (s, n) in enumerate(zip(at, q.nodes))
                               if not np.isnan(found.high[i]).all()], left=0, tall=True)


def _history(r: Results, q: Response, state: dict[str, Any], k: int, change: Any) -> None:
    names, forces = r.support_names, r.solved[""].forces
    place, part = state["tumpuan"], state["komponen"]
    values = q.reactions[:, place, FORCES.index(part)]
    with c.card("Reaksi selama pelaksanaan", "show_chart"):
        with ui.row().classes("w-full items-center gap-x-4 gap-y-2"):
            ui.select(dict(enumerate(names)), value=place, label="Tumpuan", on_change=change("tumpuan")).classes("w-64").mark("pilih-tumpuan")
            ui.toggle(list(FORCES), value=part, on_change=change("komponen")).props(_TOGGLE).mark("pilih-komponen")
        c.chart(charts.history_chart(forces.stages, values.tolist(), k, f"{part} ({_UNIT[part]})", f" {_UNIT[part]}", 0, shell.dark()),
                f"Reaksi {part} di {names[place]} selama pelaksanaan", "h-72").mark("grafik-reaksi")
        ui.label("Garisnya hanya ada selama tumpuan itu terpasang. Garis tegak menandai stage yang dipilih di atas.").classes("teks-bantu")


# --- tab -------------------------------------------------------------------------------------------------

def checked(r: Results, q: Response, kind: str, check: str, choice: dict[str, Any]) -> pick.Shown | str:
    """Beban permanen, atau selubung kelompok kombinasi pengecekan itu; berupa kalimat bila belum terbaca. Reaksinya untuk fondasi,
    jadi Ekstrem hanya memakai target gempa fondasi."""
    if check != "P":
        chosen = {**choice, "kelompok": {"": check}, "kombinasi": {"": pick.ENVELOPE}}
        only = r.checked_names(check, kind == "reactions")
        shown = pick.current(r, chosen, "kombinasi", True, "", q.loads, only)
        if isinstance(shown, str) or len(only) == len(r.checked_names(check)):
            return shown
        return shown._replace(about=f"{shown.about} Hanya target gempa {joined(r.base_targets)}, yaitu untuk fondasi.")
    model = r.solved[""].model
    found = pick_permanent(model, q.loads, choice["awal"])
    return pick.Shown("", "beban permanen", "Berat sendiri, prategang, rangkak, susut, dan beban mati tambahan, semua berfaktor 1,0. Hasil "
                      f"construction stage di {pick.stage_end(model, found.situation.stage)}.", found)


def loaded(r: Results, q: Response, kind: str, shown: pick.Shown, mode: str, early: bool, tendons: bool) -> View:
    """Nilai untuk satu kombinasi, satu load case, beban permanen, atau selubung satu kelompok. ``kind`` seperti di :func:`build_tab`."""
    loose = None if tendons else r.through_bearings(kind)
    if shown.picked:
        s = shown.picked.situation
        values = q.loads.combined(kind, s.stage, s.staged[None], s.static[None], loose)[0]
        found = Range(values, values)
    else:
        low, high, least, most = response_envelope(r.solved[""].model, q.loads, kind, shown.names, early, loose)
        causes = np.array(shown.names, dtype=object)
        found = Range(low, high, causes[least], causes[most])
    loads = r.combination_loads("")
    names = shown.names or tuple(n for n in (shown.name,) if n in loads)              # beban permanen bukan kombinasi
    whole = mode != "beban" and all(any(source == "stage" for source, _ in loads[n]) for n in names)
    return View(shown.name, mode, found, whole, tendons=tendons)


def _settle(state: dict[str, Any], r: Results, q: Response) -> None:
    """Pilihan stage dan tumpuannya hanya berlaku untuk proyek dan stage itu."""
    stages = r.solved[""].model.stages
    owner = SESSION.generation, tuple(s.name for s in stages), q.supports
    if state["milik"] != owner:
        heaviest = max(range(len(q.supports)), key=lambda i: np.nan_to_num(q.reactions[-1, i, FORCES.index("FZ")]))
        bases = {b.place: b.pier for b in r.pier_bases}
        state.update(milik=owner, stage=len(stages) - 1, tumpuan=heaviest, cara=_CHECK if q.loads else "stage",
                     pier=bases.get(heaviest) or next(iter(bases.values()), ""), bearing=next(iter(r.bearing_names), ""))


def _details(r: Results, kind: str, shown: pick.Shown, mode: str, early: bool, tendons: bool, state: dict[str, Any], box: ui.column) -> None:
    """Kartu di bawah tabelnya; yang digambar ulang saat pier atau bearingnya diganti hanya ini."""
    def draw() -> None:
        box.clear()
        with box:
            if kind == "reactions" and (mode == _CHECK or not shown.picked) and r.pier_bases:
                title = CHECKS[state["cek"]] if mode == _CHECK else f"Kombinasi {shown.name.removeprefix('selubung ')}"
                foundation_cards(r, shown, title, early, tendons, state, draw)
            if shown.picked and state["pier" if kind == "reactions" else "bearing"]:
                loads_card(r, kind, shown, tendons, state, draw)
            if kind == "links" and mode == _CHECK:
                summary_card(r, early, tendons)
    draw()


def build_tab(kind: str) -> None:
    """``kind``: hasil yang ditampilkan, seperti di :data:`bcat.analysis.response.KINDS`."""
    state = c.view_state("reaksi", milik=None, cara="stage", stage=0, tumpuan=0, komponen="FZ", arah="DZ", cek="S", tendon=True, pier="",
                         bearing="")

    def content() -> None:
        r = SESSION.results
        q = r.response
        if q is None:
            with c.card():
                if "" in r.solved:
                    ui.label("Hasil ini belum memuat reaksi dan perpindahan. Jalankan analisis lagi untuk membacanya.").classes(
                        "teks-sub").mark("tanpa-reaksi")
                else:
                    no_result(_MISSING[kind])
            return
        stages = r.solved[""].model.stages
        if not stages:
            with c.card():
                ui.label("Model ini tidak punya construction stage.").classes("teks-sub")
            return
        if kind == "links" and not q.bearings:
            with c.card():
                ui.label("Semua pier di proyek ini menyatu dengan dek, jadi tidak ada bearing.").classes("teks-sub").mark("tanpa-bearing")
            return
        _settle(state, r, q)
        choice, known = pick.view(), [_CHECK, *pick.modes(r, "", True)]
        checks = {g: name for g, name in CHECKS.items() if g == "P" or g in pick.combinations(r, "", True)}
        if state["cek"] not in checks:
            state["cek"] = "P"
        if state["cara"] not in known:
            state["cara"] = "stage"
        mode = state["cara"]
        # Reaksi akibat tendon boleh dikeluarkan; perpindahan selalu memuat prategangnya.
        deflecting = kind == "movements" and mode == _CHECK
        optional = kind != "movements" and mode in (_CHECK, "kombinasi") and bool(q.bearings and r.solved[""].model.tendons)

        def change(key: str, then: Callable[[], None] | None = None) -> Any:
            def apply(e: Any) -> None:
                state[key] = getattr(e, "value", e)
                (then or draw)()
            return apply

        def draw() -> None:
            box.clear()
            if mode == "stage":
                k = state["stage"]
                values = getattr(q, kind)[k]
                view = View(f"stage {stages[k].name}", mode, Range(values, values), stage=k)
                about.set_text(describe(r.project, stages[k].events))
            elif deflecting:
                about.set_text("Akibat beban hidup saja, dengan faktor 1,0. Perpindahan akibat beban lain ada di Kombinasi, Load case, dan Stage.")
                with box:
                    deflection.build(r)
                return
            else:
                shown = checked(r, q, kind, state["cek"], choice) if mode == _CHECK else pick.current(r, choice, mode, True, "", q.loads)
                if isinstance(shown, str):
                    about.set_text(shown)
                    return
                view = loaded(r, q, kind, shown, mode, choice["awal"], state["tendon"] or not optional)
                more = "" if view.tendons else (" Reaksi akibat tendon dikeluarkan dari bearing dan pier yang memikulnya; rangkak dan susut "
                                                "tetap ikut.")
                if mode == "beban" and shown.name == "PR":
                    more = (" Tidak dipisah menjadi primer dan sekunder." if kind == "movements" else
                            " Prategang primer tidak menimbulkan reaksi, jadi ini seluruhnya bagian sekunder.")
                about.set_text(shown.about + more)
            with box:
                if kind == "links":
                    _bearings(r, view)
                elif kind == "movements":
                    _movements(r, q, view, state, change)
                else:
                    _supports(r, view, choice["awal"])
                    if mode == "stage":
                        _history(r, q, state, state["stage"], change)
                if kind != "movements" and mode in (_CHECK, "kombinasi"):
                    details = ui.column().classes("w-full gap-5")
                    _details(r, kind, shown, mode, choice["awal"], view.tendons, state, details)

        with c.card("Yang ditampilkan", "tune", "Model lengkap. Pilihan ini berlaku di tab Reaksi perletakan, Gaya bearing, dan Perpindahan."):
            pick.mode_toggle({m: _MODES[m] for m in known}, mode, change("cara", lambda: redraw()))
            if mode == "stage":
                stage_picker([s.name for s in stages], state, draw)
            elif q.loads is None:
                ui.label("Reaksi per beban belum terbaca di hasil ini. Tekan Baca hasil di tab Analisis bila modelnya masih ada di folder model, "
                         "atau jalankan analisis lagi.").classes("teks-sub").mark("belum-terbaca")
                return
            elif mode == _CHECK and not deflecting:
                with ui.row().classes("w-full items-center gap-x-3 gap-y-2"):
                    ui.toggle(checks, value=state["cek"], on_change=change("cek")).props(_TOGGLE).mark("pilih-cek")
                    pick.creep(r.solved[""].model, choice, draw)
            elif not deflecting:
                pick.controls(r, choice, mode, lambda: redraw(), draw, True, True, "", q.loads)
            if optional:
                with ui.row().classes("w-full items-center gap-x-3 gap-y-2"):
                    ui.toggle({True: "Dengan tendon", False: "Tanpa tendon"}, value=state["tendon"], on_change=change("tendon")).props(
                        _TOGGLE).mark("pilih-tendon")
                    ui.label("Tanpa tendon: untuk bearing yang dipasang sesudah tendon ditarik.").classes("teks-bantu")
            about = ui.label().classes("text-sm").mark("isi-stage")
        box = ui.column().classes("w-full gap-5")
        draw()

    redraw = c.live(content, "w-full gap-5")
    if kind == "movements":
        limits.deflection()
