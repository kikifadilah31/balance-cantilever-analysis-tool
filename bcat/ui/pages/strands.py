"""Bagian halaman Hasil Analisis: tegangan tendon terhadap batasnya, dan f_pe hasil analisis terhadap taksirannya."""

from __future__ import annotations

from typing import Any

import numpy as np
from nicegui import ui

from bcat.analysis.tendon import WHEN, TendonFinding, When, strand_limits
from bcat.segmentation.issues import num
from bcat.ui import charts, shell
from bcat.ui import components as c
from bcat.ui.pages import limits
from bcat.ui.pages.stress import no_result
from bcat.ui.results import Results, Strands
from bcat.ui.state import SESSION

KIND = {"cantilever": "Kantilever", "bottom": "Bawah", "top": "Atas"}
#: Kolom tabel per tendon. Saat ditarik tidak ikut, karena nilainya sama di semua tendon.
_SHOWN: tuple[When, ...] = ("anchor", "along", "effective")


def _limits(r: Results, found: Strands) -> None:
    worst = {w: min((f for f in found.findings if f.when == w), key=lambda f: f.reserve) for w in WHEN}
    labels = {t.name: t.label for t in r.tendons.tendons}
    with c.card("Tegangan tendon terhadap batasnya", "rule", "AASHTO LRFD 2020 Ps. 5.9.2.2. Nilai terbesar di setiap tendon."):
        c.issue_list([i for i in r.strand_issues if i.where == "Tegangan tendon"], "Semua tendon memenuhi batas.")
        with ui.row().classes("gap-x-8 gap-y-2").mark("batas-tendon"):
            for when, f in worst.items():
                c.metric(WHEN[when], f"{c.show(f.value, 0)} MPa", f"batas {c.show(f.limit, 0)} MPa"
                         + ("" if when == "jacking" else f", {labels[f.tendon]}"))
        pairs: dict[str, dict[When, TendonFinding]] = {}
        for f in found.findings:                  # L dan R satu pasang; yang lebih dekat dengan batasnya
            row = pairs.setdefault(labels[f.tendon], {})
            if f.when not in row or f.reserve < row[f.when].reserve:
                row[f.when] = f
        kinds = {t.label: KIND[t.kind] for t in r.tendons.tendons}
        rows = list(pairs.items())
        c.plain_table(["Tendon", "Jenis", *(f"{WHEN[w]}|MPa" for w in _SHOWN), "Sisa ke batas|MPa"],
                      [(label, kinds[label], *(c.show(row[w].value, 0) for w in _SHOWN), c.show(min(row[w].reserve for w in _SHOWN), 0))
                       for label, row in rows], left=2, tall=True,
                      wrong=lambda i, k: 2 <= k < 5 and not rows[i][1][_SHOWN[k - 2]].ok or k == 5 and any(not rows[i][1][w].ok for w in _SHOWN))
        ui.label("Sesudah dikunci: sesudah gesekan, selip angkur, dan pemendekan beton saat tendon itu ditarik. Layan: sesudah semua "
                 "kehilangan di stage terakhir, belum termasuk tambahan tegangan akibat beban lalu lintas. Batasnya bisa diganti di "
                 "kartu paling bawah.").classes("teks-bantu")


def _ends(r: Results) -> tuple[int | None, int]:
    """Stage tepat sebelum rangkak jangka panjang, dan stage terakhir."""
    stages = r.solved[""].model.stages
    late = next((k for k, s in enumerate(stages) if any(e.kind == "long_term" for e in s.events)), 0)
    return (late - 1 if late else None), len(stages) - 1


def _along(r: Results, found: Strands) -> None:
    before, last = _ends(r)
    strand, checks = r.project.materials.strand, r.project.checks
    stations, guess = r.solved[""].forces.stations.ravel(), r.project.prestress.fpe_ratio * strand.fpu
    limit = strand_limits(checks, strand.fpu, strand.fpy)["effective"]
    names = [("Sesudah rangkak jangka panjang", "one", last), *([("Saat struktur selesai", "two", before)] if before is not None else [])]
    lines = [(name, color, list(zip(stations.tolist(), found.deck.stress[k].ravel().tolist()))) for name, color, k in names]
    with c.card("f_pe sepanjang jembatan", "show_chart", "Rata-rata semua tendon yang lewat di setiap potongan."):
        with ui.row().classes("gap-x-8 gap-y-2"):
            for name, _, k in names:
                here = found.deck.stress[k]
                c.metric(name, f"{c.show(float(np.nanmin(here)), 0)}–{c.show(float(np.nanmax(here)), 0)} MPa", "terkecil sampai terbesar")
            c.metric("Batas layan", f"{c.show(limit, 0)} MPa", f"{num(checks.strand_service)} × fpy")
            c.metric("Taksiran di halaman Tendon", f"{c.show(guess, 0)} MPa", f"{num(r.project.prestress.fpe_ratio)} × fpu")
        c.chart(charts.deck_chart(lines, [(p.id, p.station) for p in r.project.piers], "fpe (MPa)", " MPa", 0,
                                  [("Batas layan", limit), ("Taksiran", guess)], shell.dark()),
                "f_pe sepanjang jembatan", "h-80").mark("grafik-fpe")
        ui.label("Batas layan berlaku untuk setiap tendon sesudah semua kehilangan; cek per tendon ada di tabel di atas. Garisnya terputus "
                 "di tempat yang tidak dilewati tendon. Nilainya naik turun karena jumlah tendon yang lewat berbeda di setiap "
                 "sambungan.").classes("teks-bantu")


def _capacity(r: Results, found: Strands, state: dict[str, Any], redraw: Any) -> None:
    piers = {name: name for name, joints in found.joints.items() if joints}
    if not piers:
        return
    if state.get("pier") not in piers:
        state["pier"] = next(iter(piers))

    def pick(e: Any) -> None:
        state["pier"] = e.value
        redraw()

    joints = found.joints[state["pier"]]
    guess = r.project.prestress.fpe_ratio * r.project.materials.strand.fpu
    with c.card("M_kap dengan f_pe hasil analisis", "balance", "Cek kantilever di halaman Tendon, dihitung ulang dengan f_pe di potongan dan "
                "tahapnya sendiri."):
        if len(piers) > 1:
            ui.toggle(piers, value=state["pier"], on_change=pick).props('no-caps unelevated padding="4px 12px"').mark("pilih-pier-fpe")
        c.issue_list([i for i in r.strand_issues if i.where == f"M_kap {state['pier']}"],
                     "M_kap tetap melebihi momen di semua potongan dan semua tahap.")
        c.plain_table(["Potongan", "Tahap yang menentukan", "Lengan", "f_pe taksiran|MPa", "f_pe analisis|MPa", "M_kap / M|taksiran",
                       "M_kap / M|analisis"],
                      [(j.name, j.stage, j.side, c.show(guess, 0), c.show(j.stress, 0), c.show(j.assumed), c.show(j.found)) for j in joints],
                      left=3, wrong=lambda i, k: k == 5 and joints[i].assumed < 1 - 1e-9 or k == 6 and joints[i].found < 1 - 1e-9)
        c.rich("Dari kedua lengan diambil yang M_kap / M-nya lebih kecil; DS ke arah stasiun kecil, US ke arah stasiun besar. Bila f_pe "
               "analisis lebih besar daripada taksirannya, cek di halaman Tendon aman.", "teks-bantu")


def build_tab(state: dict[str, Any]) -> None:
    def content() -> None:
        r = SESSION.results
        found, issues = r.strands
        if found is None:
            with c.card():
                if issues:
                    c.issue_list(issues)
                elif "" in r.solved:
                    ui.label("Model ini tidak punya tendon.").classes("teks-sub")
                else:
                    no_result("tegangan tendonnya")
            return
        if found.findings:
            _limits(r, found)
        else:
            with c.card("Tegangan tendon terhadap batasnya", "rule"):
                ui.label("Hasil ini belum memuat tabel tendon dari Civil NX. Jalankan analisis lagi untuk mengeceknya.").classes(
                    "teks-sub").mark("tanpa-tabel-tendon")
        _along(r, found)
        _capacity(r, found, state, lambda: redraw())

    redraw = c.live(content, "w-full gap-5")
    limits.strands()
