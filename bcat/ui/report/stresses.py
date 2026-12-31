"""Bab 7: tegangan beton di setiap keadaan, contoh hitungan di tempat yang menentukan, dan tegangan tendon."""

from __future__ import annotations

import math
from itertools import pairwise

import numpy as np

from bcat.analysis.check import KINDS, STATES, Finding, Kind, State
from bcat.analysis.explain import Explained
from bcat.analysis.tendon import WHEN, strand_limits
from bcat.report import charts
from bcat.report.paper import NOT_OK, Paper, bad, see, tex
from bcat.segmentation.issues import num
from bcat.ui import stress_drawings
from bcat.ui.components import show
from bcat.ui.pages.stress import limit_text
from bcat.ui.report.tools import drawing, issues, ok, piers, q, segment, signed, unit
from bcat.ui.results import Results

_COLORS = {"compression": charts.BLUE, "tension": charts.ORANGE, "principal": charts.GREEN}


def _pair(f: Finding | None):
    if f is None:
        return None
    text = f"{show(f.value)} / {show(f.bound)}"
    return text if f.ok else bad(text)


def share(f: Finding) -> float:
    """Terhadap batasnya; 0 bila tegangannya berlawanan, misalnya tekan di pengecekan tarik."""
    return max(0.0, f.demand) / f.limit if f.limit else math.inf


def worst(r: Results, state: State | None = None, kind: Kind | None = None) -> Finding | None:
    """Yang rasionya terbesar. Batas pierhead dan box bisa berbeda, jadi ini belum tentu yang sisanya paling kecil dalam MPa."""
    return max(r.stresses.checked.select(state, kind), key=share, default=None)


def governing(r: Results) -> list[Finding]:
    """Yang dihitung lengkap: lentur dan principal yang paling mendekati atau paling melewati batasnya."""
    picked = [worst(r, kind=k) for k in KINDS]
    return [f for f in picked if f is not None]


def _curve(r: Results, state: str, kind: str) -> tuple[list[float], list[float], list[float]]:
    x, y, limit = [], [], []
    rows = [f for f in r.stresses.checked.along(state, kind) if f.model == worst(r, state, kind).model]
    for a, b in pairwise([*rows, None]):
        x.append(a.station)
        y.append(a.value)
        limit.append(a.bound)
        if b is not None and b.station - a.station > 10:            # bagian yang tidak diperiksa
            x.append(a.station)
            y.append(math.nan)
            limit.append(math.nan)
    return x, y, limit


def _bending(p: Paper, e: Explained) -> None:
    parts, s, t = e.parts, e.section, e.total
    p.step("Akibat gaya aksial", tex("sigma_N = N\\/A"), tex(f"sigma_N = ({q(t[0], 0)} times 10^(-3))\\/{q(s.area, 3)} = {signed(parts['N'].at_once, 3)}" + unit("MPa")))
    p.step("Akibat momen terhadap sumbu mendatar", tex("sigma_(M y) = -(M_y (y - y_0))\\/I_y"),
           tex(f"sigma_(M y) = ({q(-t[4], 0)} times 10^(-3) dot {q(e.y - s.y, 3)})\\/{q(s.iy, 3)} = {signed(parts['My'].at_once, 3)}" + unit("MPa")))
    p.step("Akibat momen terhadap sumbu tegak", tex("sigma_(M z) = -(M_z (x - x_0))\\/I_z"),
           tex(f"sigma_(M z) = ({q(-t[5], 0)} times 10^(-3) dot {q(e.x - s.x, 3)})\\/{q(s.iz, 3)} = {signed(parts['Mz'].at_once, 3)}" + unit("MPa")))
    heat = parts["heat"].stacked
    if abs(heat) > 1e-9:
        p.step("Akibat gradien suhu, swaimbang", tex(f"sigma_T = {signed(heat, 3)}" + unit("MPa")))
    once = sum(parts[k].at_once for k in ("N", "My", "Mz", "heat"))
    p.step("Tegangan bila gaya total bekerja sekaligus di penampang akhir", tex(f"sigma = {signed(once, 3)}" + unit("MPa")))
    p.step("Tegangan yang dipakai", tex(f"sigma = {signed(e.normal, 3)}" + unit("MPa")))
    p.text("Tegangan yang dipakai menjumlahkan setiap kenaikan gaya dengan sifat penampang saat itu: tendon yang sudah ditarik dan modulus beton menurut umurnya.")


def _shear(p: Paper, e: Explained) -> None:
    w, v, t, s = e.shear, e.parts["V"].stacked, e.parts["T"].stacked, e.section
    height, width, wall = w.cell
    turn = "-" if t * e.total[3] < 0 else ""
    p.step("Tegangan geser akibat V", tex("tau_V = (V Q)\\/(I_y b)"),
           tex(f"tau_V = ({q(e.total[2], 0)} times 10^(-3) dot {q(w.first_moment, 3)})\\/({q(s.iy, 3)} dot {q(w.width, 3)}) = {signed(v, 3)}" + unit("MPa")))
    p.step("Tegangan geser akibat torsi", tex("tau_T = T\\/(2 A_0 t)"),
           tex(f"tau_T = {turn}({q(e.total[3], 0)} times 10^(-3))\\/(2 dot {q(height, 3)} dot {q(width, 3)} dot {q(wall, 3)}) = {signed(t, 3)}" + unit("MPa")))
    if w.ducts:
        p.step("Tebal web bersih", tex('t_"net" = t - eta phi_"duct"'),
               tex(f't_"net" = {q(w.thickness, 3)} - {q(w.share)} dot {q(w.ducts, 3)} = {signed(w.net, 3)}' + unit("m")), clause="AASHTO LRFD 2020 Ps. 5.9.2.3.3")
    p.step("Tegangan geser di tebal bersih", tex(f'tau = {q(v, 3)} dot {q(w.web_width, 3)}\\/{q(w.net, 3)} + {q(t, 3)} dot {q(wall, 3)}\\/{q(w.net, 3)} = {signed(w.after_ducts, 3)}'
                                                 + unit("MPa")))
    p.step("Tegangan principal tarik", tex("sigma_1 = sigma\\/2 + sqrt((sigma\\/2)^2 + tau^2)"),
           tex(f"sigma_1 = {q(e.normal / 2, 3)} + sqrt({q(e.normal / 2, 3)}^2 + {q(w.after_ducts, 3)}^2) = {signed(e.finding.value, 3)}" + unit("MPa")))


def example(p: Paper, r: Results, f: Finding) -> None:
    e = r.explain(f)
    name = f"{KINDS[f.kind][0].lower()}{KINDS[f.kind][1:]}"
    p.section(f"Contoh hitungan {name}, {STATES[f.state][0][0].lower()}{STATES[f.state][0][1:]}")
    p.text(f"Rasio {name} terbesar terjadi di stasiun {num(f.station, 2)} m, {e.place[0].lower()}{e.place[1:]}, akibat {f.cause}. Potongan ini adalah elemen {f.element} ujung {f.end} "
           "di model Civil NX.")
    drawing(p, stress_drawings.stress_section(e), f"Tegangan di penampang stasiun {num(f.station, 2)} m akibat {f.cause}")
    stage = e.situation.stage
    model = r.solved[f.model].model
    p.part("Gaya dalam")
    columns = (0, 2, 3, 4, 5) if e.shear else (0, 4, 5)
    heads = {0: "N (kN)", 2: "V (kN)", 3: "T (kNm)", 4: "M_y (kNm)", 5: "M_z (kNm)"}
    shown = [s for s in e.loads if np.abs(np.asarray(s.forces)).max() * abs(s.factor) > 0.05 or abs(s.normal) > 5e-4]
    p.table(["Beban", "Faktor", *(heads[k] for k in columns), "σ (MPa)", *(["τ (MPa)"] if e.shear else [])],
            [*((s.name, num(float(s.factor), 3), *(show(float(s.forces[k]), 0) for k in columns), show(float(s.normal), 3),
                *([show(float(s.shear), 3)] if e.shear else [])) for s in shown),
             ("Jumlah", "", *(show(float(e.total[k]), 0) for k in columns), show(e.normal, 3),
              *([show(e.parts["V"].stacked + e.parts["T"].stacked, 3)] if e.shear else []))],
            f"Gaya dalam {f.cause} yang sudah dikali faktornya", size=8, total=True,
            note=f"Construction stage dihitung sampai akhir {model.stages[stage].name}. Tarik positif.")
    p.part("Sifat penampang")
    p.table(["Penampang", "A (m²)", "y_0 (m)", "x_0 (m)", "I_y (m⁴)", "I_z (m⁴)"],
            [(name, show(float(s.area), 3), show(float(s.y), 3), show(float(s.x), 3), show(float(s.iy), 3), show(float(s.iz), 3))
             for name, s in (("Kotor", e.found.cut.gross), ("Dengan tendon", e.section))], f"Sifat penampang di stasiun {num(f.station, 2)} m")
    p.part("Tegangan lentur dan aksial" if e.shear else "Tegangan")
    p.text(f"Titik yang diperiksa berada di x = {show(e.x, 3)} m dan y = {show(e.y, 3)} m.")
    _bending(p, e)
    if e.shear:
        p.part("Tegangan geser dan principal")
        _shear(p, e)
    p.part("Pemeriksaan")
    p.text("Batasnya ditentukan sebagai berikut:")
    p.bullets(limit_text(e, r.project.checks))
    sign = "<=" if f.ok else ">"
    p.step("Nilai terhadap batasnya", tex(f"|{signed(f.value)}| {sign} {q(abs(f.bound), 2)}{unit('MPa')}, quad \"rasio\" = {q(share(f), 3)}"), ok=f.ok)


def _strands(p: Paper, r: Results) -> None:
    found, checks, strand = r.strands[0], r.project.checks, r.project.materials.strand
    p.section("Tegangan tendon")
    if found is None or not found.findings:
        p.text("Tabel tendon belum dibaca di hasil analisis ini.")
        return
    labels = {t.name: t.label for t in r.tendons.tendons}
    worst = [min((f for f in found.findings if f.when == w), key=lambda f: f.reserve) for w in WHEN]
    p.text("Tegangan tendon diperiksa sejak ditarik sampai masa layan. Tabel berikut memuat tendon yang paling dekat dengan batasnya di setiap keadaan.")
    p.table(["Keadaan", "Tendon", "Tegangan (MPa)", "Batas (MPa)", "Rasio", "Status"],
            [(WHEN[f.when], "semua" if f.when == "jacking" else labels[f.tendon], show(f.value, 0), show(f.limit, 0), show(f.value / f.limit, 3), ok(f.ok))
             for f in worst], "Tegangan tendon terhadap batasnya", left=(0, 1), widths=("1fr", *["auto"] * 5))
    issues(p, r.strand_issues, "Semua tendon memenuhi batasnya, dan M_kap dengan f_pe hasil analisis tetap melebihi momennya.")
    stations = r.solved[""].forces.stations.ravel()
    last = found.deck.stress[-1].ravel()
    limit = strand_limits(checks, strand.fpu, strand.fpy)["effective"]
    guess = r.project.prestress.fpe_ratio * strand.fpu
    ends = [float(stations.min()), float(stations.max())]
    p.figure(charts.along([charts.Line("f_pe rata-rata", stations.tolist(), last.tolist()), charts.Line("Batas layan", ends, [limit] * 2, charts.RED, True),
                           charts.Line("Taksiran di bab Tendon", ends, [guess] * 2, charts.MUTED, True)], piers(r), "f_pe (MPa)"), "svg",
             "Tegangan efektif tendon sesudah semua kehilangan, rata-rata tendon yang lewat")


def stresses(p: Paper, r: Results) -> None:
    p.chapter("Tegangan")
    if r.stresses.failure:
        p.text(f"Tegangan tidak bisa dihitung: {r.stresses.failure}")
        return
    p.text("Tegangan beton dihitung dari gaya dalam hasil MIDAS Civil NX dengan sifat penampang menurut umur betonnya, lalu dibandingkan dengan batas di ", see("limits") if "criteria" not in r.project.report.skipped else
           "AASHTO LRFD", ". Tarik positif.")
    p.section("Tegangan yang menentukan")
    p.text(see("stress-worst"), " merangkum tegangan dengan rasio terbesar di setiap keadaan. Angka pertama adalah tegangannya dan angka kedua batasnya.")
    rows = [(title, clause, [worst(r, state, k) for k in KINDS]) for state, (title, clause) in STATES.items()]
    p.table(["Keadaan", *(f"{name} / batas (MPa)" for name in ("Tekan", "Tarik lentur", "Principal")), "Pasal AASHTO", "Status"],
            [(title, *map(_pair, row), clause, ok(all(f.ok for f in row if f))) for title, clause, row in rows if any(row)],
            "Tegangan yang menentukan di setiap keadaan", key="stress-worst", left=(0, 4), widths=("1fr", "auto", "auto", "auto", "auto", "auto"), size=8)
    issues(p, r.stress_issues, "Semua tegangan beton memenuhi batasnya.")
    for state, (title, _) in STATES.items():
        if not (some := [k for k in KINDS if worst(r, state, k)]):
            continue
        p.section(title)
        p.text("Rasio terbesarnya:")
        p.bullets([f"{KINDS[k]}: {show(f.value)} MPa dengan batas {show(f.bound)} MPa, rasio {show(share(f), 3)}, di stasiun {show(f.station)} m akibat {f.cause}."
                   for k in some if (f := worst(r, state, k))])
        for kind in some:
            x, y, limit = _curve(r, state, kind)
            p.figure(charts.along([charts.Line(KINDS[kind], x, y, _COLORS[kind]), charts.Line("Batas", x, limit, charts.RED, True)], piers(r), "MPa", 2.1, True),
                     "svg", f"{title}: {KINDS[kind][0].lower()}{KINDS[kind][1:]}")
    for f in governing(r):
        example(p, r, f)
    _strands(p, r)
    if r.stresses.compared:
        widest = max(r.stresses.compared, key=lambda x: x.gap)
        p.section("Perbandingan dengan Civil NX")
        p.text(f"Di {len({(x.control.cause, x.control.element, x.control.end) for x in r.stresses.compared})} potongan yang menentukan, tegangan di laporan ini "
               f"dibandingkan dengan tabel Beam Stresses (PSC) Civil NX. Selisih terbesarnya {show(widest.gap, 3)} MPa.")


# --- lampiran --------------------------------------------------------------------------------------------

def stress_tables(p: Paper, r: Results) -> None:
    from bcat.ui.pages.stress import segments
    p.chapter("Tegangan setiap segmen")
    found = r.stresses.checked
    for state, (title, _) in STATES.items():
        for kind, name in KINDS.items():
            if not (some := found.select(state, kind)):
                continue
            p.section(f"{title}, {name[0].lower()}{name[1:]}")
            worst = [(s.name, f) for s in segments(r, some, lambda f: -share(f)) if (f := s.worst)]
            marked = ["Status"] if any(not f.ok for _, f in worst) else []          # kolom tanda hanya bila ada isinya
            p.table(["Segmen", "Stasiun (m)", "Tegangan (MPa)", "Batas (MPa)", "Rasio", "Penyebab", *marked],
                    [(segment(name), show(f.station), show(f.value), show(f.bound), show(share(f), 3), f.cause,
                      *([None if f.ok else NOT_OK] if marked else [])) for name, f in worst],
                    f"{title}, {name[0].lower()}{name[1:]} di setiap segmen",
                    left=(0, 5), widths=(*["1fr"] * 5, "1.4fr", *("auto" for _ in marked)), size=8)
