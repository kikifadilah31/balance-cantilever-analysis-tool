"""Bagian halaman Hasil Analisis: tegangan lentur dan principal di web."""

from __future__ import annotations

import html
from collections.abc import Callable, Sequence
from typing import Any, NamedTuple

from nicegui import ui

from bcat.analysis.along import Spot
from bcat.analysis.check import KINDS, Checked, Finding, Kind, combined_states, opened_stage
from bcat.analysis.explain import Explained
from bcat.analysis.limits import STATES, State
from bcat.project.model import StressChecks
from bcat.segmentation.issues import joined, num
from bcat.segmentation.layout import TOL
from bcat.ui import charts, shell, stress_drawings
from bcat.ui import components as c
from bcat.ui.pages import limits, pick
from bcat.ui.pages.pick import stage_end
from bcat.ui.results import Results
from bcat.ui.state import SESSION

#: Jenis tegangan di setiap tab.
BENDING: dict[Kind, str] = {"tension": "Tarik", "compression": "Tekan"}
WEB: dict[Kind, str] = {"principal": "Principal"}
LINES = {"principal": ("Principal", "Tanpa pengurangan ducting")}
FIBRES = ("Serat atas", "Serat bawah")
PICK_ROW = "(e) => { const r = e.target.closest('[data-segmen]'); if (r) emit(r.dataset.segmen); }"

#: Baris terpilih digulir ke tengah tabelnya, tanpa menggulir halamannya.
SHOW_ROW = ("requestAnimationFrame(() => { const r = document.querySelector('.tabel-tinggi .terpilih'); if (r) { "
             "const b = r.closest('.tabel-tinggi'); b.scrollTop = r.offsetTop - b.clientHeight / 2; } })")
#: Halaman digulir ke rinciannya bila belum terlihat, sesudah kartunya selesai diganti.
SHOW_DETAIL = ("setTimeout(() => { const d = document.querySelector('.rincian-tegangan'); "
                "if (d && d.getBoundingClientRect().top > innerHeight - 240) d.scrollIntoView({behavior: 'smooth', block: 'start'}); }, 200)")


class Segment(NamedTuple):
    """Satu segmen dek dan temuan yang paling dekat dengan batasnya."""
    name: str
    start: float
    end: float
    worst: Finding | None


def segment_title(name: str) -> str:
    """``P02 DS SG05`` dari ``B1_P02_DS_SG05``."""
    return name.partition("_")[2].replace("_", " ")


def rank_of(f: Finding) -> float:
    """Makin kecil makin menentukan: sisa menurut batasnya, atau tegangan terbesar bila tidak dibatasi."""
    return -abs(f.value) if f.limit is None else _left(f)


def segments(r: Results, found: Sequence[Finding], rank: Callable[[Finding], float] = lambda f: f.reserve) -> list[Segment]:
    """Setiap temuan milik segmen tempat elemennya berada, jadi kedua sisi sambungan terpisah."""
    middle = {(key, e): sum(s.forces.stations[i]) / 2 for key, s in r.solved.items() for i, e in enumerate(s.forces.elements)}
    out = []
    for b in r.layout.blocks:
        here = [f for f in found if b.start - TOL < middle[f.model, f.element] < b.end + TOL]
        out.append(Segment(b.name, b.start, b.end, min(here, key=rank, default=None)))
    return out


# --- pilihan ------------------------------------------------------------------------------

ALL = "batas"                     # cara melihat: yang terburuk terhadap batasnya, seperti di ringkasan


def _choices(checked: Checked, kinds: dict[Kind, str]) -> dict[State, list[Kind]]:
    """Keadaan yang punya hasil, dan jenis tegangan yang dibatasi di sana."""
    known = {(f.state, f.kind) for f in checked.findings}
    return {s: found for s in STATES if (found := [k for k in kinds if (s, k) in known])}


def _left(f: Finding) -> float:
    """Sisa sebagai bagian dari batasnya. Batas tarik boleh 0, yaitu tanpa tarik sama sekali."""
    return f.reserve / max(f.limit, 1e-6)


def _settle(state: dict[str, Any], tab: str, checked: Checked, choices: dict[State, list[Kind]]) -> tuple[State, Kind]:
    """Pilihan yang berlaku. Mulanya yang paling dekat dengan batasnya."""
    chosen, kind = state.get(f"{tab}-keadaan"), state.get(f"{tab}-jenis")
    if chosen not in choices:
        worst = min((f for s, kinds in choices.items() for k in kinds if (f := checked.worst(s, k))), key=_left)
        chosen, kind = worst.state, worst.kind
    if kind not in choices[chosen]:
        kind = min(choices[chosen], key=lambda k: _left(checked.worst(chosen, k)))
    state[f"{tab}-keadaan"], state[f"{tab}-jenis"] = chosen, kind
    return chosen, kind


# --- grafik ---------------------------------------------------------------------------------

def _tip(f: Finding, name: str) -> str:
    rows = [f"<b>{html.escape(name)}</b>, sta {num(f.station, 2)}, elemen {f.element} ujung {f.end}"]
    if f.fibres:
        rows += [f"{title} {c.show(v)} MPa" for title, v in zip(FIBRES, f.fibres)]
    else:
        rows += [f"Principal {c.show(f.value)} MPa", f"Tanpa pengurangan ducting {c.show(f.without_ducts)} MPa"]
    rows += [f"Batas {c.show(f.bound)} MPa, sisa {c.show(f.reserve)} MPa", html.escape(f"{f.cause}, {f.place}")]
    return "<br>".join(rows)


def chart_runs(rows: Sequence[Segment], found: Sequence[Finding]) -> list[list[charts.StressPoint]]:
    """Titik grafik, diputus di tempat tegangan ini tidak dicek, misalnya principal di bagian pejal."""
    out: list[list[charts.StressPoint]] = []
    before: Finding | None = None
    for f in found:                               # urut elemen, ujung I lalu J
        values = tuple(f.fibres) if f.fibres else (f.value, f.without_ducts or 0.0)
        inside = [s for s in rows if s.start - TOL < f.station < s.end + TOL]
        name = segment_title(inside[0 if f.end == "J" else -1].name) if inside else ""
        if before is None or f.station - before.station > TOL and f.element != before.element:
            out.append([])
        out[-1].append(charts.StressPoint(f.station, values, f.bound, f.ok, _tip(f, name), crossed=f.value))
        before = f
    return out


def _spot_tip(f: Finding, spot: Spot, name: str) -> str:
    rows = [f"<b>{html.escape(name)}</b>, sta {num(f.station, 2)}, elemen {f.element} ujung {f.end}"]
    if spot.corners:
        rows += [f"{title} {c.show(v)} MPa" for title, v in zip(FIBRES, spot.fibres)]
        rows += [f"Batas {word} {c.show(sign * v)} MPa" for word, sign, v in (("tarik", 1, spot.limits.tension),
                                                                              ("tekan", -1, spot.limits.compression)) if v is not None]
    else:
        rows += [f"{title} {c.show(v)} MPa" for title, v in zip(LINES["principal"], spot.fibres)]
        rows += [] if f.limit is None else [f"Batas {c.show(f.limit)} MPa"]
    return "<br>".join([*rows, html.escape(f"Terbesar di {f.place}")])


def spot_runs(rows: Sequence[Segment], spots: Sequence[Spot]) -> list[list[charts.StressPoint]]:
    """Titik grafik satu keadaan: tarik positif, tekan negatif, dengan kedua batasnya."""
    out: list[list[charts.StressPoint]] = []
    before: Finding | None = None
    for s in spots:
        f = s.finding
        inside = [x for x in rows if x.start - TOL < f.station < x.end + TOL]
        name = segment_title(inside[0 if f.end == "J" else -1].name) if inside else ""
        if before is None or f.station - before.station > TOL and f.element != before.element:
            out.append([])
        upper = s.limits.tension if s.corners else f.limit
        lower = -s.limits.compression if s.corners and s.limits.compression is not None else None
        out[-1].append(charts.StressPoint(f.station, s.fibres, upper, f.ok, _spot_tip(f, s, name), lower, f.value))
        before = f
    return out


# --- rincian -------------------------------------------------------------------------------------

def _whole(value: float) -> str:
    return c.show(value, 0)


def _factor(value: float, digits: int = 2) -> str:
    """Bilangan sesudah tanda kali atau di bawah kuadrat; yang negatif dikurung."""
    text = c.show(value, digits)
    return f"({text})" if text.startswith("-") else text


def limit_text(e: Explained, checks: StressChecks) -> list[str]:
    """Batasnya dengan angkanya, dan f'c yang dipakai."""
    f, fc = e.finding, num(e.finding.fc, 2)
    clause = STATES[f.state][1]
    group = {"stressing": "stressing", "permanent": "permanent"}.get(f.state, "service" if f.state.startswith("service") else "construction")
    factor = getattr(checks, f"{group}_{f.kind}")
    if f.kind == "compression":
        slender = f" × {num(e.slenderness)}" if f.state == "service1" else ""
        words = f"{num(factor)} {'φw ' if slender else ''}f'c = {num(factor)}{slender} × {fc} = {num(f.limit, 2)} MPa tekan, ditulis {c.show(f.bound)} MPa"
    else:
        plain = factor * e.finding.fc ** 0.5
        words = f"{num(factor)} √f'c = {num(factor)} × √{fc} = {num(plain, 2)} MPa"
        if plain > f.limit + 1e-6:
            words += f", dibatasi paling besar {num(f.limit, 2)} MPa"
    out = [f"{words} (AASHTO LRFD 2020 Ps. {clause})."]
    if e.age is None:
        out.append(f"f'c 28 hari, {fc} MPa.")
    elif e.age >= checks.mature_age:
        out.append(f"Umur beton {num(e.age, 0)} hari, jadi f'c penuh, {fc} MPa.")
    else:
        out.append(f"Umur beton {num(e.age, 0)} hari, di bawah {num(checks.mature_age, 0)} hari, jadi f'c = {num(checks.early_strength)} × "
                   f"{num(e.found.fc)} = {fc} MPa.")
    return out


def _loads_table(r: Results, e: Explained) -> None:
    more = [("σ|MPa", [s.normal for s in e.loads])]
    if e.shear:
        more.append(("τ|MPa", [s.shear for s in e.loads]))
    pick.loads_table(r.solved[e.finding.model].model, e.situation.stage, e.loads, (0, 2, 3, 4, 5) if e.shear else (0, 4, 5), more)


def _bending_steps(e: Explained) -> None:
    p, s, t = e.parts, e.section, e.total
    rows = [("Gaya aksial", f"N / A = {_whole(t[0])} / {num(s.area)}", p["N"]),
            ("Momen terhadap sumbu mendatar", f"-M_y (y - y0) / I_y = {_whole(-t[4])} × {_factor(e.y - s.y, 3)} / {num(s.iy)}", p["My"]),
            ("Momen terhadap sumbu tegak", f"-M_z (x - x0) / I_z = {_whole(-t[5])} × {_factor(e.x - s.x, 3)} / {num(s.iz)}", p["Mz"])]
    if abs(p["heat"].stacked) > 1e-9:
        rows.append(("Gradien suhu, swaimbang", "-E α T + P / A + M z / I", p["heat"]))
    lines = [(title, text, c.show(v.at_once, 3), c.show(v.stacked, 3)) for title, text, v in rows]
    lines.append(("σ, tarik positif", "", c.show(sum(v.at_once for *_, v in rows), 3), c.show(e.normal, 3)))
    c.plain_table(["Sumbangan", "<Rumus", "Sekaligus|MPa", "Dipakai|MPa"], lines, left=2, chosen=len(lines) - 1)
    ui.label("Sekaligus: gaya total di penampang akhir, bisa dicek dengan tangan. Dipakai: setiap kenaikan gaya ditahan penampang saat "
             "itu, dengan tendon yang sudah ditarik dan modulus beton menurut umurnya, lalu dijumlahkan. Dibagi 1000 dari kN/m² ke "
             "MPa.").classes("teks-bantu")


def _shear_steps(e: Explained) -> None:
    w, p, s = e.shear, e.parts, e.section
    height, width, wall = w.cell
    v, t = p["V"].stacked, p["T"].stacked
    f = e.finding
    turn = "-" if t * e.total[3] < 0 else ""      # arah aliran torsi berlawanan di kedua web
    rows = [("Geser akibat V", f"V Q / (I_y b) = {_whole(e.total[2])} × {num(w.first_moment)} / ({num(s.iy)} × {num(w.width)})", v),
            ("Geser akibat torsi", f"{turn}T / (2 A0 t) = {turn and '-'}{_factor(e.total[3], 0) if turn else _whole(e.total[3])} / (2 × {num(height)} × {num(width)} × "
             f"{num(wall)})", t)]
    if w.ducts:
        rows.append(("Tebal web tegak lurus asnya", f"{num(w.thickness)} - {num(w.share)} × {num(w.ducts)} = {num(w.net)} m", None))
    else:
        rows.append(("Tebal web tegak lurus asnya", f"{num(w.thickness)} m, tidak ada ducting di ketinggian ini", None))
    rows += [("τ di tebal itu", f"{c.show(v)} × {num(w.web_width)} / {num(w.net)} + {_factor(t)} × {num(wall)} / {num(w.net)}", w.after_ducts),
             ("Principal tarik", f"σ/2 + √((σ/2)² + τ²) = {c.show(e.normal / 2)} + √({_factor(e.normal / 2)}² + {_factor(w.after_ducts)}²)", f.value)]
    c.plain_table(["Geser dan principal", "<Rumus", "MPa"], [(a, b, c.show(v, 3)) for a, b, v in rows], left=2, chosen=len(rows) - 1)
    ui.label(f"Principal terbesar di potongan ini tanpa pengurangan ducting: {c.show(f.without_ducts)} MPa. b adalah lebar mendatar "
             "kedua web, A0 luas di dalam garis tengah dinding, dan t tebal web.").classes("teks-bantu")


def _section_table(e: Explained) -> None:
    def row(title: str, s: Any) -> tuple[str, ...]:
        return (title, num(s.area), num(-s.y), num(s.x), num(s.iy), num(s.iz))
    when = "saat kombinasinya bekerja" if e.situation.static.any() else f"di {e.situation.cause}"
    c.plain_table(["Penampang", "A|m²", "y0|m dari muka dek", "x0|m dari as", "I_y|m⁴", "I_z|m⁴"],
                  [row("Kotor", e.found.cut.gross), row(f"Dengan tendon, {when}", e.section)])


def _detail(r: Results, e: Explained, title: str) -> None:
    f = e.finding
    where = f"{f.cause}, di sta {num(f.station, 2)}, {e.place}, elemen {f.element} ujung {f.end}."
    if f.limit is None:
        c.rich(f"{title} {c.show(f.value)} MPa oleh {where} Tegangan di keadaan ini tidak dibatasi.", "text-sm").mark("uraian")
    else:
        with ui.row().classes("items-start gap-2 no-wrap"):
            ui.icon("check_circle" if f.ok else "cancel", color="positive" if f.ok else "negative", size="xs").classes("mt-0.5")
            c.rich(f"{title} {c.show(f.value)} MPa, batasnya {c.show(f.bound)} MPa: "
                   + (f"tersisa {c.show(f.reserve)} MPa." if f.ok else f"terlampaui {c.show(-f.reserve)} MPa.") + f" Penyebabnya {where}",
                   "text-sm").mark("uraian")
    c.drawing(stress_drawings.stress_section(e), f"Tegangan di stasiun {num(f.station, 2)}, {f.cause}")
    if f.limit is not None:
        c.section_title("Batas")
        for text in limit_text(e, r.project.checks):
            c.rich(text, "text-sm")
    c.section_title("Tegangan lentur dan aksial di titik ini" if f.kind == "principal" else "Hitungan")
    _bending_steps(e)
    if e.shear:
        _shear_steps(e)
    c.section_title("Gaya setiap beban, sudah dikali faktornya")
    _loads_table(r, e)
    c.section_title("Sifat penampang")
    _section_table(e)


# --- tab tegangan --------------------------------------------------------------------------------

def no_result(what: str, whole: bool = True) -> None:
    """Sebab ``what`` tidak ada. ``whole``: hanya dari model lengkap."""
    try:
        saved = SESSION.results.analysis
    except ValueError as exc:                     # file hasil rusak
        ui.label(str(exc)).classes("text-sm")
        return
    if saved is None or not saved.models:
        text = "Belum ada hasil. Jalankan analisis di tab Analisis lebih dulu."
    elif whole and "" not in saved.models:
        text = f"Model lengkap belum dianalisis, jadi {what} belum ada. Jalankan analisis di tab Analisis."
    else:
        text = (f"Hasil yang tersimpan dari desain lama, jadi {what} tidak ditampilkan. Jalankan analisis lagi, atau kembalikan "
                "desainnya dengan Undo.")
    ui.label(text).classes("teks-sub").mark("tanpa-tegangan")


def _nothing(r: Results) -> None:
    """Sebab tegangannya tidak ada."""
    found = r.stresses
    if found and found.failure:
        c.issue_list(r.stress_issues)
    else:
        no_result("tegangannya", whole=False)


def _mode(r: Results, state: dict[str, Any], tab: str) -> tuple[str, dict[str, str]]:
    """Cara melihat yang berlaku, dan semua yang ada."""
    known = {ALL: "Menurut batas"} | {m: pick.MODES[m] for m in pick.modes(r, pick.settle(r, pick.view()), False)}
    if state.get(f"{tab}-cara") not in known:
        state[f"{tab}-cara"] = ALL
    return state[f"{tab}-cara"], known


def _shown_finding(r: Results, state: dict[str, Any], tab: str, kinds: dict[Kind, str]) -> Finding | None:
    """Temuan yang rinciannya sedang tampil di "Menurut batas"."""
    checked = r.stresses.checked
    if not (choices := _choices(checked, kinds)):
        return None
    chosen, kind = _settle(state, tab, checked, choices)
    found = {s.name: s.worst for s in segments(r, checked.select(chosen, kind))}
    return found.get(state.get("segmen")) or checked.worst(chosen, kind)


def build_tab(state: dict[str, Any], tab: str) -> None:
    """``tab``: "lentur" atau "web"."""
    kinds = BENDING if tab == "lentur" else WEB

    def content() -> None:
        r = SESSION.results
        if r.solved and not (r.stresses and r.stresses.failure):
            mode, known = _mode(r, state, tab)

            def toggle() -> None:
                def apply(value: str) -> None:
                    if mode == ALL and (f := _shown_finding(r, state, tab, kinds)):
                        pick.follow(r, f, f.state == "service3_open")
                    state[f"{tab}-cara"] = value
                    state.pop("segmen", None)
                    redraw()
                pick.mode_toggle(known, mode, apply)
            if mode != ALL:
                _one(r, state, tab, mode, toggle, lambda: redraw())
                return
        else:
            def toggle() -> None:
                pass
        found = r.stresses
        choices = _choices(found.checked, kinds) if found else {}
        if not choices:
            with c.card():
                _nothing(r)
            return
        checked = found.checked
        chosen, kind = _settle(state, tab, checked, choices)
        rows = [s for s in segments(r, checked.select(chosen, kind)) if s.worst]
        picked = next((s for s in rows if s.name == state.get("segmen")), None) or min(rows, key=lambda s: s.worst.reserve)

        def choose(name: str) -> None:
            if name in {s.name for s in rows}:
                client = ui.context.client        # grafik atau tabel yang diklik ikut terhapus saat digambar ulang
                state["segmen"] = name
                redraw()
                client.run_javascript(SHOW_DETAIL)

        def change(key: str) -> Any:
            def apply(e: Any) -> None:
                state[f"{tab}-{key}"] = e.value
                state.pop("segmen", None)         # mulai dari yang terburuk lagi
                redraw()
            return apply

        e = r.explain(picked.worst)
        ui.run_javascript(SHOW_ROW)
        _overview(r, checked, choices, chosen, kind, rows, picked, change, choose, toggle)
        _table(rows, picked, kind, choose, e)
        with c.card(f"Rincian {segment_title(picked.name)}", "calculate", f"{num(picked.start, 2)}–{num(picked.end, 2)} m. Potongan yang "
                    "paling dekat dengan batasnya di segmen ini.", "rincian-tegangan"):
            _detail(r, e, KINDS[kind])

    redraw = c.live(content, "w-full gap-5")
    limits.concrete(tab == "web")                 # di luar bagian yang digambar ulang, supaya isiannya tidak terputus


def _origin(r: Results, state: State) -> str:
    """Asal angka satu keadaan: stage dan harinya, beban yang ditambahkan, dan banyaknya."""
    model, _, combined = next((s for s in r.solved.values() if bool(s.combined and s.combined.building) == (state == "erection")),
                              next(iter(r.solved.values())))
    opened, last = opened_stage(model), len(model.stages) - 1
    count = sum(state in combined_states(k.dasar) for k in combined.result.kombinasi) if combined else 0
    if state in ("stressing", "construction"):
        where = ("yang tendonnya baru ditarik di stage itu" if state == "stressing" else "yang tendonnya tidak sedang ditarik di stage itu")
        return (f"Tegangan di akhir setiap stage sampai {stage_end(model, opened).removeprefix('akhir ')} ({opened + 1} stage), di potongan {where}. "
                "Tanpa beban layan.")
    base = f"Hasil construction stage di {stage_end(model, opened if state == 'service3_open' else last)}"
    if state == "erection":
        return f"{base}, ditambah beban konstruksi dari {count} kombinasi di Tabel 5.12.5.3.3-1. Tegangan beton basah segmen terakhir termasuk."
    if state == "permanent":
        return f"{base}. Beban mati tambahan (aspal dan barrier) sudah termasuk. Tanpa beban lalu lintas."
    loads = f", ditambah beban layan dari {count} kombinasi {STATES[state][0].split(',')[0]}."
    if state == "service3_open":
        return base + loads + " Saat itu jembatan baru selesai, jadi rangkak dan susut jangka panjang belum terjadi."
    if state == "service3" and opened != last:
        return base + loads + " Rangkak dan susut jangka panjang sudah termasuk, dan prategangnya sudah berkurang."
    return base + loads


#: Arti metrik sisa.
RESERVE = ("Sisa ke batas: selisih antara batas dan tegangan di potongan yang paling kritis di sepanjang jembatan. Positif berarti masih "
           "ada cadangan sebesar itu, negatif berarti batasnya terlampaui.")


def _axis(kind: Kind) -> str:
    return "Principal tarik (MPa)" if kind == "principal" else "Tegangan (MPa), tarik positif"


def _overview(r: Results, checked: Checked, choices: dict[State, list[Kind]], chosen: State, kind: Kind, rows: list[Segment],
              picked: Segment, change: Any, choose: Any, toggle: Callable[[], None]) -> None:
    along, worst = checked.along(chosen, kind), checked.worst(chosen, kind)
    options = {s: STATES[s][0] + (" (terlampaui)" if any(not checked.worst(s, k).ok for k in found) else "") for s, found in choices.items()}
    with c.card("Sepanjang jembatan", "show_chart"):
        toggle()
        with ui.row().classes("w-full items-center gap-x-4 gap-y-2"):
            ui.select(options, value=chosen, label="Keadaan", on_change=change("keadaan")).classes("grow min-w-[260px] max-w-[460px]").mark(
                "pilih-keadaan")
            if len(choices[chosen]) > 1:
                ui.toggle({k: BENDING[k] for k in choices[chosen]}, value=kind, on_change=change("jenis")).props(
                    'no-caps unelevated padding="4px 12px"').mark("pilih-jenis")
        ui.label(_origin(r, chosen)).classes("text-sm").mark("asal-angka")
        over = [f for f in along if not f.ok]
        with ui.row().classes("gap-x-8 gap-y-2"):
            c.metric(f"{KINDS[kind]} terburuk", f"{c.show(worst.value)} MPa", f"batas {c.show(worst.bound)} MPa")
            c.metric("Sisa ke batas", f"{c.show(worst.reserve)} MPa", f"sta {num(worst.station, 2)}, {worst.cause}")
            c.metric("Melewati batas", f"{len(over)} dari {len(along)}", "sambungan dan batas elemen")
        ui.label(RESERVE).classes("teks-bantu").mark("arti-sisa")
        found = checked.select(chosen, kind)
        chart = charts.stress_chart(LINES.get(kind, FIBRES), chart_runs(rows, found), [(s.name, s.start, s.end) for s in rows], picked.name,
                                    [(p.id, p.station) for p in r.project.piers], _axis(kind), shell.dark(),
                                    (r.layout.deck_start, r.layout.deck_end))
        c.chart(chart, f"{'' if kind == 'principal' else 'Tegangan '}{KINDS[kind]}, {STATES[chosen][0]}", "h-80",
                lambda e: choose(e.name) if e.component_type == "markArea" else None).mark("grafik-tegangan")
        words = "Garis putus di bagian pejal, yang webnya tidak dicek. " if kind == "principal" else "Tarik positif, tekan negatif, seperti di Civil NX. "
        ui.label(words + "Setiap titik menampilkan stage atau kombinasi yang paling dekat dengan batasnya. Klik satu segmen untuk "
                 "melihat rinciannya.").classes("teks-bantu")


def _one(r: Results, state: dict[str, Any], tab: str, mode: str, toggle: Callable[[], None], rebuild: Callable[[], None]) -> None:
    """Satu kombinasi, load case, atau stage."""
    view = pick.view()
    web = tab == "web"

    def draw() -> None:
        inside.clear()
        below.clear()
        with inside:
            shown = pick.current(r, view, mode, False)
            if isinstance(shown, str):
                ui.label(shown).classes("teks-sub").mark("belum-terbaca")
                return
            ui.label(shown.about).classes("text-sm").mark("asal-angka")
            decks, checks = r.deck_stresses(shown.model), r.project.checks
            spots = (decks.web if web else decks.bending)(shown.picked, checks, shown.model)
            rows = [s for s in segments(r, [s.finding for s in spots], rank_of) if s.worst]
            if not rows:
                ui.label("Belum ada dek di stage ini.").classes("teks-sub")
                return
            chosen = next((s for s in rows if s.name == state.get("segmen")), None) or min(rows, key=lambda s: rank_of(s.worst))

            def choose(name: str) -> None:
                if name in {s.name for s in rows}:
                    client = ui.context.client
                    state["segmen"] = name
                    draw()
                    client.run_javascript(SHOW_DETAIL)

            _one_chart(r, shown, spots, rows, chosen, web, choose)
        with below:
            e = r.explain(chosen.worst, shown.picked)
            _one_table(rows, chosen, web, choose, e)
            words = "yang paling dekat dengan batasnya" if chosen.worst.limit is not None else "dengan tegangan terbesar"
            with c.card(f"Rincian {segment_title(chosen.name)}", "calculate", f"{num(chosen.start, 2)}–{num(chosen.end, 2)} m. Potongan "
                        f"{words} di segmen ini.", "rincian-tegangan"):
                _detail(r, e, KINDS[chosen.worst.kind])
            ui.run_javascript(SHOW_ROW)           # di dalam wadahnya: yang diklik mungkin sudah terhapus

    with c.card("Sepanjang jembatan", "show_chart"):
        toggle()
        pick.controls(r, view, mode, rebuild, draw, quakes=False)
        pick.absent(r)
        inside = ui.column().classes("w-full gap-3")
    below = ui.column().classes("w-full gap-5")
    draw()


def _one_chart(r: Results, shown: pick.Shown, spots: Sequence[Spot], rows: list[Segment], chosen: Segment, web: bool, choose: Any) -> None:
    ends = [("Principal terbesar", max(spots, key=lambda s: s.finding.value), lambda s: s.finding.value, "principal")] if web else [
        ("Tarik terbesar", max(spots, key=lambda s: max(s.corners)), lambda s: max(s.corners), "tension"),
        ("Tekan terbesar", min(spots, key=lambda s: min(s.corners)), lambda s: min(s.corners), "compression")]
    over = [s for s in spots if not s.finding.ok]
    with ui.row().classes("gap-x-8 gap-y-2"):
        for title, spot, value, kind in ends:
            limit = getattr(spot.limits, kind)
            c.metric(title, f"{c.show(value(spot))} MPa", f"sta {num(spot.finding.station, 2)}, "
                     + ("tidak dibatasi" if limit is None else f"batas {c.show(-limit if kind == 'compression' else limit)} MPa"))
        if any(s.finding.limit is not None for s in spots):
            c.metric("Melewati batas", f"{len(over)} dari {len(spots)}", "ujung elemen")
    names = LINES["principal"] if web else FIBRES
    c.chart(charts.stress_chart(names, spot_runs(rows, spots), [(s.name, s.start, s.end) for s in rows], chosen.name,
                                [(p.id, p.station) for p in r.project.piers], _axis("principal" if web else "tension"),
                                shell.dark(), (r.layout.deck_start, r.layout.deck_end)),
            f"{'Principal stress web' if web else 'Tegangan lentur'}, {shown.name}", "h-80",
            lambda e: choose(e.name) if e.component_type == "markArea" else None).mark("grafik-tegangan")
    ui.label(("Garis putus di bagian pejal, yang webnya tidak dicek. " if web else "Setiap garis memakai sudut yang tegangannya terbesar di "
              "serat itu. ") + "Klik satu segmen untuk melihat rinciannya.").classes("teks-bantu")


def _points(e: Explained) -> None:
    """Penampang di atas tabel per segmen, dengan nomor yang dipakai di kolom Stress point."""
    f = e.finding
    c.drawing(stress_drawings.stress_points(e.found.cut, f.point, f.kind == "principal"), f"Stress point di stasiun {num(f.station, 2)}")


def _one_table(rows: list[Segment], chosen: Segment, web: bool, choose: Any, e: Explained) -> None:
    limited = any(s.worst.limit is not None for s in rows)
    head = ["Segmen", "Stasiun|m", "Stress point", *(f"{n}|MPa" for n in (("Principal", "Tanpa ducting") if web else FIBRES)),
            *(["Batas|MPa", "Sisa|MPa"] if limited else [])]
    out = ["<div class='tabel-wadah tabel-tinggi'><table class='tabel pilihan'><thead><tr>",
           *(c.table_head(h, k in (0, 2)) for k, h in enumerate(head)), "</tr></thead><tbody>"]
    for s in rows:
        f = s.worst
        values = (f.value, f.without_ducts) if web else f.fibres
        limit = [] if not limited else ["-", "-"] if f.limit is None else [
            c.show(f.bound), c.show(f.reserve)]
        cells = (f"<button type='button'>{html.escape(segment_title(s.name))}</button>", c.show(f.station),
                 str(f.number), *map(c.show, values), *limit)
        kinds = " ".join(w for w, on in (("terpilih", s is chosen), ("lewat", not f.ok)) if on)
        out.append(f"<tr class='{kinds}' data-segmen='{html.escape(s.name, quote=True)}'>")
        out += [f"<td class='{'kiri' if k in (0, 2) else ''}{' salah' if k == 6 and not f.ok else ''}'>{v}</td>" for k, v in enumerate(cells)]
        out.append("</tr>")
    out.append("</tbody></table></div>")
    what = "paling dekat dengan batasnya" if limited else "dengan tegangan terbesar"
    with c.card("Per segmen", "table_rows", f"Potongan yang {what} di setiap segmen. Klik satu baris untuk rinciannya."
                .replace("yang dengan", "dengan")):
        _points(e)
        ui.html("".join(out), sanitize=False).classes("w-full simbol").on("click", lambda e: choose(str(e.args)), js_handler=PICK_ROW).mark(
            "tabel-tegangan")


def _table(rows: list[Segment], picked: Segment, kind: Kind, choose: Any, e: Explained) -> None:
    head = ("Segmen", "Stasiun|m", "Stress point", f"{'Principal' if kind == 'principal' else BENDING[kind]}|MPa", "Batas|MPa", "Sisa|MPa",
            "Stage atau kombinasi")
    left = (0, 2, 6)
    out = ["<div class='tabel-wadah tabel-tinggi'><table class='tabel pilihan'><thead><tr>",
           *(c.table_head(h, k in left) for k, h in enumerate(head)), "</tr></thead><tbody>"]
    for s in rows:
        f = s.worst
        cells = (f"<button type='button'>{html.escape(segment_title(s.name))}</button>", c.show(f.station), str(f.number), c.show(f.value),
                 c.show(f.bound), c.show(f.reserve), html.escape(f.cause))
        kinds = " ".join(w for w, on in (("terpilih", s is picked), ("lewat", not f.ok)) if on)
        out.append(f"<tr class='{kinds}' data-segmen='{html.escape(s.name, quote=True)}'>")
        out += [f"<td class='{'kiri' if k in left else ''}{' salah' if k in (3, 5) and not f.ok else ''}'>{v}</td>" for k, v in enumerate(cells)]
        out.append("</tr>")
    out.append("</tbody></table></div>")
    with c.card("Per segmen", "table_rows", "Potongan yang paling dekat dengan batasnya di setiap segmen. Klik satu baris untuk rinciannya."):
        _points(e)
        ui.html("".join(out), sanitize=False).classes("w-full simbol").on("click", lambda e: choose(str(e.args)), js_handler=PICK_ROW).mark(
            "tabel-tegangan")


# --- ringkasan dan kontrol ---------------------------------------------------------------------------

def summary(r: Results) -> None:
    """Yang terburuk di setiap keadaan, dan selisihnya terhadap tabel tegangan Civil NX."""
    found = r.stresses
    if found is None:
        _nothing(r)
        return
    c.issue_list(r.analysis_issues, "Semua tegangan memenuhi batas.")
    if found.failure:
        return
    kinds: tuple[Kind, ...] = ("compression", "tension", "principal")
    cells = [[found.checked.worst(s, k) for k in kinds] for s in STATES]
    shown = [(title, row) for (title, _), row in zip(STATES.values(), cells) if any(row)]
    c.plain_table(["Keadaan", *(f"{name}|MPa" for name in ("Tekan / batas", "Tarik / batas", "Principal / batas"))],
                  [(title, *("-" if f is None else f"{c.show(f.value)} / {c.show(f.bound)}" for f in row)) for title, row in shown],
                  wrong=lambda i, k: k > 0 and (f := shown[i][1][k - 1]) is not None and not f.ok)
    if missing := [title for key, (title, _) in r.analysable.items() if key not in r.solved]:
        ui.label(f"Belum termasuk: {joined(missing)}.").classes("teks-bantu")
    c.section_title("Kontrol terhadap tabel tegangan Civil NX")
    if not found.compared:
        ui.label("Hasil ini belum memuat tabel tegangan Civil NX. Tabelnya dibaca di analisis berikutnya.").classes("teks-bantu").mark(
            "tanpa-kontrol")
        return
    widest = max(x.gap for x in found.compared)
    ui.label(f"Tegangan dihitung aplikasi ini dari gaya Civil NX. Di {len({(x.control.cause, x.control.element, x.control.end) for x in found.compared})} "
             f"potongan yang menentukan, hasilnya dibandingkan dengan tabel Beam Stresses (PSC): selisih terbesar {c.show(widest, 3)} MPa."
             ).classes("text-sm").mark("kontrol")
    with ui.expansion("Lihat perbandingannya").props("dense").classes("w-full text-sm"):
        c.plain_table(["Keadaan", "Stage atau kombinasi", "Elemen", "Titik", "Civil NX|MPa", "Aplikasi|MPa", "Selisih|MPa"],
                      [(x.control.title, x.control.cause, f"{x.control.element} {x.control.end}", x.kind, c.show(x.theirs, 3), c.show(x.ours, 3),
                        c.show(x.gap, 3)) for x in found.compared], left=4, wrong=lambda i, k: k == 6 and not found.compared[i].ok)
        ui.label("Titik dengan selisih terbesar di setiap potongan, tanpa pengurangan ducting karena Civil NX tidak menghitungnya.").classes(
            "teks-bantu")
