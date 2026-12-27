"""Bagian halaman Hasil Analisis: tegangan lentur, principal di web, dan batasnya."""

from __future__ import annotations

import html
from collections.abc import Sequence
from typing import Any, NamedTuple

from nicegui import ui

from bcat.analysis.check import KINDS, Checked, Finding, Kind
from bcat.analysis.explain import Explained
from bcat.analysis.limits import STATES, Limits, State, limits, strength
from bcat.analysis.tendon import CLAUSE, WHEN, When, strand_limits
from bcat.project.model import Project, StressChecks
from bcat.segmentation.issues import joined, num
from bcat.segmentation.layout import TOL
from bcat.ui import charts, shell, stress_drawings
from bcat.ui import components as c
from bcat.ui.results import Results
from bcat.ui.state import SESSION

#: Jenis tegangan di setiap tab.
BENDING: dict[Kind, str] = {"tension": "Tarik", "compression": "Tekan"}
WEB: dict[Kind, str] = {"principal": "Principal"}
LINES = {"principal": ("Principal", "Tanpa pengurangan ducting")}
FIBRES = ("Serat atas", "Serat bawah")
_PICK = "(e) => { const r = e.target.closest('[data-segmen]'); if (r) emit(r.dataset.segmen); }"

#: Baris terpilih digulir ke tengah tabelnya, tanpa menggulir halamannya.
_SHOW_ROW = ("requestAnimationFrame(() => { const r = document.querySelector('.tabel-tinggi .terpilih'); if (r) { "
             "const b = r.closest('.tabel-tinggi'); b.scrollTop = r.offsetTop - b.clientHeight / 2; } })")
#: Halaman digulir ke rinciannya bila belum terlihat, sesudah kartunya selesai diganti.
_SHOW_DETAIL = ("setTimeout(() => { const d = document.querySelector('.rincian-tegangan'); "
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


def segments(r: Results, found: Sequence[Finding]) -> list[Segment]:
    """Setiap temuan milik segmen tempat elemennya berada, jadi kedua sisi sambungan terpisah."""
    middle = {(key, e): sum(s.forces.stations[i]) / 2 for key, s in r.solved.items() for i, e in enumerate(s.forces.elements)}
    out = []
    for b in r.layout.blocks:
        here = [f for f in found if b.start - TOL < middle[f.model, f.element] < b.end + TOL]
        out.append(Segment(b.name, b.start, b.end, min(here, key=lambda f: f.reserve, default=None)))
    return out


# --- pilihan ------------------------------------------------------------------------------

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
        sign = -1 if f.kind == "compression" else 1
        rows += [f"{title} {c.show(sign * v)} MPa" for title, v in zip(FIBRES, f.fibres)]
    else:
        rows += [f"Principal {c.show(f.demand)} MPa", f"Tanpa pengurangan ducting {c.show(f.without_ducts)} MPa"]
    rows += [f"Batas {c.show(f.limit)} MPa, sisa {c.show(f.reserve)} MPa", html.escape(f"{f.cause}, {f.place}")]
    return "<br>".join(rows)


def chart_runs(rows: Sequence[Segment], found: Sequence[Finding]) -> list[list[charts.StressPoint]]:
    """Titik grafik, diputus di tempat tegangan ini tidak dicek, misalnya principal di bagian pejal."""
    out: list[list[charts.StressPoint]] = []
    before: Finding | None = None
    for f in found:                               # urut elemen, ujung I lalu J
        sign = -1 if f.kind == "compression" else 1
        values = tuple(sign * v for v in f.fibres) if f.fibres else (f.value, f.without_ducts or 0.0)
        inside = [s for s in rows if s.start - TOL < f.station < s.end + TOL]
        name = segment_title(inside[0 if f.end == "J" else -1].name) if inside else ""
        if before is None or f.station - before.station > TOL and f.element != before.element:
            out.append([])
        out[-1].append(charts.StressPoint(f.station, values, f.limit, f.ok, _tip(f, name)))
        before = f
    return out


# --- rincian -------------------------------------------------------------------------------------

def _whole(value: float) -> str:
    return c.show(value, 0)


def _factor(value: float, digits: int = 2) -> str:
    """Bilangan sesudah tanda kali atau di bawah kuadrat; yang negatif dikurung."""
    text = c.show(value, digits)
    return f"({text})" if text.startswith("-") else text


def _limit_text(e: Explained, checks: StressChecks) -> list[str]:
    """Batasnya dengan angkanya, dan f'c yang dipakai."""
    f, fc = e.finding, num(e.finding.fc, 2)
    clause = STATES[f.state][1]
    group = {"stressing": "stressing", "permanent": "permanent"}.get(f.state, "service" if f.state.startswith("service") else "construction")
    factor = getattr(checks, f"{group}_{f.kind}")
    if f.kind == "compression":
        slender = f" × {num(e.slenderness)}" if f.state == "service1" else ""
        words = f"{num(factor)} {'φw ' if slender else ''}f'c = {num(factor)}{slender} × {fc} = {num(f.limit, 2)} MPa"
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


def _loads_table(e: Explained) -> None:
    web = e.shear is not None
    pick = (0, 2, 3, 4, 5) if web else (0, 4, 5)
    names = {0: "N|kN", 2: "V|kN", 3: "T|kNm", 4: "M_y|kNm", 5: "M_z|kNm"}
    rows = [(s.name, num(s.factor), *(_whole(s.forces[k]) for k in pick), c.show(s.normal), *([c.show(s.shear)] if web else []))
            for s in e.loads]
    total = ("Jumlah", "", *(_whole(e.total[k]) for k in pick), c.show(sum(s.normal for s in e.loads)),
             *([c.show(sum(s.shear for s in e.loads))] if web else []))
    c.plain_table(["Beban", "Faktor", *(names[k] for k in pick), "σ|MPa", *(["τ|MPa"] if web else [])], [*rows, total],
                  chosen=len(rows))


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


def _detail(r: Results, segment: Segment, title: str) -> None:
    f = segment.worst
    e = r.explain(f)
    with ui.row().classes("items-start gap-2 no-wrap"):
        ui.icon("check_circle" if f.ok else "cancel", color="positive" if f.ok else "negative", size="xs").classes("mt-0.5")
        c.rich(f"{title} {c.show(f.demand)} MPa, batasnya {c.show(f.limit)} MPa: "
               + (f"tersisa {c.show(f.reserve)} MPa." if f.ok else f"terlampaui {c.show(-f.reserve)} MPa.")
               + f" Penyebabnya {f.cause}, di sta {num(f.station, 2)}, {f.place} (elemen {f.element} ujung {f.end}).", "text-sm").mark("uraian")
    c.drawing(stress_drawings.stress_section(e), f"Titik yang dicek di stasiun {num(f.station, 2)}, {f.place}")
    c.section_title("Batas")
    for text in _limit_text(e, r.project.checks):
        c.rich(text, "text-sm")
    c.section_title("Tegangan lentur dan aksial di titik ini" if f.kind == "principal" else "Hitungan")
    _bending_steps(e)
    if e.shear:
        _shear_steps(e)
    c.section_title("Gaya setiap beban, sudah dikali faktornya")
    _loads_table(e)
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


def build_tab(state: dict[str, Any], tab: str) -> None:
    """``tab``: "lentur" atau "web"."""
    kinds = BENDING if tab == "lentur" else WEB

    def content() -> None:
        r = SESSION.results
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

        def pick(name: str) -> None:
            if name in {s.name for s in rows}:
                client = ui.context.client        # grafik atau tabel yang diklik ikut terhapus saat digambar ulang
                state["segmen"] = name
                redraw()
                client.run_javascript(_SHOW_DETAIL)

        def change(key: str) -> Any:
            def apply(e: Any) -> None:
                state[f"{tab}-{key}"] = e.value
                state.pop("segmen", None)         # mulai dari yang terburuk lagi
                redraw()
            return apply

        ui.run_javascript(_SHOW_ROW)
        _overview(r, checked, choices, chosen, kind, rows, picked, change, pick)
        _table(rows, picked, kind, pick)
        with c.card(f"Rincian {segment_title(picked.name)}", "calculate", f"{num(picked.start, 2)}–{num(picked.end, 2)} m. Potongan yang "
                    "paling dekat dengan batasnya di segmen ini.", "rincian-tegangan"):
            _detail(r, picked, KINDS[kind])

    redraw = c.live(content, "w-full gap-5")


def _overview(r: Results, checked: Checked, choices: dict[State, list[Kind]], chosen: State, kind: Kind, rows: list[Segment],
              picked: Segment, change: Any, pick: Any) -> None:
    along, worst = checked.along(chosen, kind), checked.worst(chosen, kind)
    options = {s: STATES[s][0] + (" (terlampaui)" if any(not checked.worst(s, k).ok for k in found) else "") for s, found in choices.items()}
    with c.card("Sepanjang jembatan", "show_chart"):
        with ui.row().classes("w-full items-center gap-x-4 gap-y-2"):
            ui.select(options, value=chosen, label="Keadaan", on_change=change("keadaan")).classes("grow min-w-[260px] max-w-[460px]").mark(
                "pilih-keadaan")
            if len(choices[chosen]) > 1:
                ui.toggle({k: BENDING[k] for k in choices[chosen]}, value=kind, on_change=change("jenis")).props(
                    'no-caps unelevated padding="4px 12px"').mark("pilih-jenis")
        over = [f for f in along if not f.ok]
        with ui.row().classes("gap-x-8 gap-y-2"):
            c.metric(f"{KINDS[kind]} terburuk", f"{c.show(worst.demand)} MPa", f"batas {c.show(worst.limit)} MPa")
            c.metric("Sisa terkecil", f"{c.show(worst.reserve)} MPa", f"sta {num(worst.station, 2)}, {worst.cause}")
            c.metric("Melewati batas", f"{len(over)} dari {len(along)}", "sambungan dan batas elemen")
        found = checked.select(chosen, kind)
        chart = charts.stress_chart(LINES.get(kind, FIBRES), chart_runs(rows, found), [(s.name, s.start, s.end) for s in rows], picked.name,
                                    [(p.id, p.station) for p in r.project.piers], {"tension": "Tarik (MPa)", "compression": "Tekan (MPa)"}.get(
                                        kind, "Principal tarik (MPa)"), shell.dark())
        c.chart(chart, f"{'' if kind == 'principal' else 'Tegangan '}{KINDS[kind]}, {STATES[chosen][0]}", "h-80",
                lambda e: pick(e.name) if e.component_type == "markArea" else None).mark("grafik-tegangan")
        words = {"tension": "Nilai negatif berarti serat itu tertekan. ", "compression": "Nilai negatif berarti serat itu tertarik. "}.get(
            kind, "Garis putus di bagian pejal, yang webnya tidak dicek. ")
        ui.label(words + "Setiap titik menampilkan stage atau kombinasi yang paling dekat dengan batasnya. Klik satu segmen untuk "
                 "melihat rinciannya.").classes("teks-bantu")


def _table(rows: list[Segment], picked: Segment, kind: Kind, pick: Any) -> None:
    head = ("Segmen", "Stasiun|m", "Letak", f"{'Principal' if kind == 'principal' else BENDING[kind]}|MPa", "Batas|MPa", "Sisa|MPa",
            "Stage atau kombinasi")
    left = (0, 2, 6)
    out = ["<div class='tabel-wadah tabel-tinggi'><table class='tabel pilihan'><thead><tr>",
           *(c.table_head(h, k in left) for k, h in enumerate(head)), "</tr></thead><tbody>"]
    for s in rows:
        f = s.worst
        place = f.place.removesuffix(" dari muka dek").replace("web ", "")
        cells = (f"<button type='button'>{html.escape(segment_title(s.name))}</button>", c.show(f.station), place, c.show(f.demand),
                 c.show(f.limit), c.show(f.reserve), html.escape(f.cause))
        kinds = " ".join(w for w, on in (("terpilih", s is picked), ("lewat", not f.ok)) if on)
        out.append(f"<tr class='{kinds}' data-segmen='{html.escape(s.name, quote=True)}'>")
        out += [f"<td class='{'kiri' if k in left else ''}{' salah' if k in (3, 5) and not f.ok else ''}'>{v}</td>" for k, v in enumerate(cells)]
        out.append("</tr>")
    out.append("</tbody></table></div>")
    with c.card("Per segmen", "table_rows", "Potongan yang paling dekat dengan batasnya di setiap segmen. Klik satu baris untuk rinciannya."):
        ui.html("".join(out), sanitize=False).classes("w-full simbol").on("click", lambda e: pick(str(e.args)), js_handler=_PICK).mark(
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
                  [(title, *("-" if f is None else f"{c.show(f.demand)} / {c.show(f.limit)}" for f in row)) for title, row in shown],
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


# --- batas -------------------------------------------------------------------------------------------

#: Batas tarik selama konstruksi: lentur dan principal, dikali akar f'c.
STRICT, LOOSE = (0.50, 0.29), (0.58, 0.33)
_FIELDS: tuple[tuple[str, str, str | None, str | None, str | None], ...] = (
    ("Tendon baru ditarik", "5.9.2.3.1", "stressing_compression", "stressing_tension", "stressing_principal"),
    ("Stage lain selama konstruksi, dan kombinasi a–f", "5.12.5.3.3", "construction_compression", "construction_tension",
     "construction_principal"),
    ("Layan, beban tetap", "5.9.2.3.2a", "permanent_compression", None, None),
    ("Layan I", "5.9.2.3.2a", "service_compression", None, None),
    ("Layan III", "5.9.2.3.2b, 5.9.2.3.3", None, "service_tension", "service_principal"))


def _loads_choice() -> None:
    def read(p: Project) -> str:
        now = p.checks.construction_tension, p.checks.construction_principal
        return {STRICT: "ketat", LOOSE: "longgar"}.get(now, "lain")

    def write(p: Project, value: str) -> None:
        if value != "lain":
            p.checks.construction_tension, p.checks.construction_principal = STRICT if value == "ketat" else LOOSE

    c.choice("Batas tarik selama konstruksi", None, {"ketat": "Ketat: 0,50 dan 0,29 √f'c", "longgar": "Longgar: 0,58 dan 0,33 √f'c",
                                                     "lain": "Menurut isian di bawah"}, read=read, write=write).classes("w-80").mark("batas-tarik")
    ui.label("Yang longgar berlaku bila \"Other Loads\" di Tabel 5.12.5.3.3-1 ikut. Buku acuan mengartikannya sebagai A dan AI, yang "
             "tidak ada di kombinasi a–f, jadi bawaannya yang ketat. Teks AASHTO juga menyebut rangkak, susut, dan suhu.").classes("teks-bantu")


def _limits_now() -> None:
    checks, fc = SESSION.project.checks, SESSION.project.materials.box.fc
    young = strength(checks, fc, 0) if checks.mature_age > 0 else fc

    def row(title: str, now: Limits) -> tuple[str, ...]:
        return (title, *(c.show(v) for v in now))
    c.plain_table(["Batasnya sekarang", "Tekan|MPa", "Tarik|MPa", "Principal|MPa"], [
        row(f"Tendon baru ditarik, f'c {num(young)} MPa", limits(checks, "stressing", young)),
        row(f"Konstruksi, f'c {num(young)} MPa", limits(checks, "construction", young)),
        row(f"Konstruksi sesudah {num(checks.mature_age)} hari, f'c {num(fc)} MPa", limits(checks, "construction", fc)),
        row(f"Layan, beban tetap, f'c {num(fc)} MPa", limits(checks, "permanent", fc)),
        row("Layan I, bila φw = 1", limits(checks, "service1", fc)),
        row("Layan III", limits(checks, "service3", fc))])


#: Batas tendon: isiannya, pengalinya, dan pengali itu di material strand.
_STRANDS: tuple[tuple[When, str, str], ...] = (("jacking", "strand_jacking", "fpy"), ("anchor", "strand_anchor", "fpu"),
                                               ("along", "strand_along", "fpu"), ("effective", "strand_service", "fpy"))


def _strand_limits() -> None:
    def now(when: When) -> str:
        strand = SESSION.project.materials.strand
        return c.show(strand_limits(SESSION.project.checks, strand.fpu, strand.fpy)[when], 0)

    with c.table(["Keadaan tendon", "<Pasal", "Koefisien", "<Dikali", "Batas|MPa"], left=1):
        for when, name, base in _STRANDS:
            with ui.element("tr"):
                with c.cell("kiri kalimat"):
                    ui.label(WHEN[when])
                with c.cell("kiri"):
                    ui.label(CLAUSE)
                with c.cell():
                    c.number(path=f"checks.{name}", hint=f"Koefisien tendon, {WHEN[when]}")
                with c.cell("kiri"):
                    c.rich("f_py" if base == "fpy" else "f_pu")
                with c.cell():
                    c.live_label(lambda when=when: now(when))


def build_limits() -> None:
    def restore() -> None:
        c.attempt(lambda p: setattr(p, "checks", StressChecks()), "Batas kembali ke nilai bawaan")

    with c.card("Batas tegangan", "rule", "AASHTO LRFD 2020 dalam MPa. Di beton, tekan dikali f'c; tarik dan principal dikali √f'c."):
        _loads_choice()
        with c.table(["Keadaan", "<Pasal", "Tekan|× f'c", "Tarik lentur|× √f'c", "Principal di web|× √f'c"], left=1):
            for title, clause, *names in _FIELDS:
                with ui.element("tr"):
                    with c.cell("kiri kalimat"):
                        ui.label(title)
                    with c.cell("kiri"):
                        ui.label(clause)
                    for name, word in zip(names, ("tekan", "tarik lentur", "principal")):
                        with c.cell():
                            if name:
                                c.number(path=f"checks.{name}", hint=f"Koefisien {word}, {title}")
                            else:
                                ui.label("-")
        with c.fields(190):
            c.number("Tarik layan terbesar", "checks.service_tension_max", unit="MPa")
            c.number("f'c muda / f'c", "checks.early_strength", hint="Kuat tekan sebelum umur di sebelahnya, saat tendon ditarik")
            c.number("f'c penuh sejak umur", "checks.mature_age", unit="hari")
        c.section_title("Tebal web yang hilang karena ducting")
        with c.fields(190):
            c.number("Sebelum grouting", "checks.open_duct", unit="× ⌀", hint="Bagian diameter ducting, AASHTO 5.7.2.1")
            c.number("Sesudah grouting", "checks.grouted_duct", unit="× ⌀", hint="Bagian diameter ducting, AASHTO 5.7.2.1")
        c.live(_limits_now)
        c.section_title("Tegangan tendon")
        _strand_limits()
        ui.label("Mengganti batas tidak perlu analisis ulang.").classes("teks-bantu")
        c.button("Kembalikan ke bawaan", "restart_alt", restore).mark("batas-bawaan")


