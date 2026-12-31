"""Bab 8: reaksi dasar pier, gaya bearing, dan lendutan beban hidup."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from bcat.analysis.deflection import CLAUSE
from bcat.analysis.foundation import GROUP, PIER_FORCES, Row
from bcat.report import charts
from bcat.report.paper import Paper, Raw, bad
from bcat.segmentation.issues import num
from bcat.substructure.articulation import articulation
from bcat.ui.components import show
from bcat.ui.pages.reaction_details import bearing_summary
from bcat.ui.report.tools import issues, ok, piers
from bcat.ui.results import CHECKS, UPLIFT, Results

_AXIAL, _BENDING = PIER_FORCES.index("F_AXIAL"), (PIER_FORCES.index("M_LONG"), PIER_FORCES.index("M_TRANS"))
_UNITS = tuple(f"{name} ({'kN' if name[0] == 'F' else 'kNm'})" for name in PIER_FORCES)


def _strongest(rows: Sequence[Row]) -> list[Row]:
    """Aksial terbesar dan terkecil, lalu momen terbesar di kedua arah."""
    found = [max(rows, key=lambda x: x.forces[_AXIAL]), min(rows, key=lambda x: x.forces[_AXIAL]), *(max(rows, key=lambda x: abs(x.forces[k])) for k in _BENDING)]
    return list({x.name: x for x in found}.values())


def _bases(p: Paper, r: Results) -> None:
    found = r.foundation(False, True)
    p.section("Reaksi di dasar pier")
    p.text("Gaya di satu baris bekerja bersamaan, di sumbu pier: memanjang searah stasiun naik, melintang ke kiri, dan aksial ke atas. Yang dicetak adalah "
           "kombinasi dengan aksial terbesar, aksial terkecil, dan momen terbesar di kedua arah.")
    for base in found.bases:
        p.table(["Pengecekan", "Kombinasi", *_UNITS],
                [(check.title if not k else "", x.name, *(show(float(v), 0) for v in x.forces))
                 for check in found.checks if len(check.names) for k, x in enumerate(_strongest(found.rows(check, base.pier)))],
                f"Reaksi di dasar pier {base.pier}", left=(0, 1), widths=("auto", "auto", *["1fr"] * 6), size=7.5,
                note=f"Construction stage dihitung sampai akhir {found.stage}. EKSTREM hanya memuat {' dan '.join(r.base_targets) or 'semua target gempa'}.")


def _bearings(p: Paper, r: Results) -> None:
    if not r.bearing_names:
        return
    p.section("Gaya bearing")
    p.text("Gaya setiap bearing diringkas untuk setiap pengecekan. Tipe bearing menunjukkan arah yang ditahannya.")
    rows: list[list[str | Raw | None]] = []
    for check in CHECKS:
        if (found := bearing_summary(r, check, False, None)) is None:
            continue
        for k, (name, (_, b), (cells, pulled)) in enumerate(zip(r.bearing_names, r.bearing_places, found[1])):
            values = ["-" if np.isnan(v) else show(float(v), 0) for v, _ in cells]
            rows.append([found[0].partition(",")[0].capitalize() if not k else "", name, articulation(b), bad(values[0]) if pulled else values[0], *values[1:]])
    p.table(["Pengecekan", "Bearing", "Tipe", "Tarik (kN)", "Tekan (kN)", "Long (kN)", "Trans (kN)"], rows, "Gaya bearing terbesar", left=(0, 1, 2),
            widths=("auto", "auto", "auto", *["1fr"] * 4),
            note="Setiap angka dicari sendiri-sendiri di semua kombinasi pengecekan itu. Tekan negatif; long dan trans nilai mutlaknya. Arah yang bebas ditulis 0.")
    issues(p, r.bearing_issues, "Tidak ada bearing yang tertarik selama konstruksi.")
    if any(x[3] and isinstance(x[3], Raw) for x in rows):
        p.text(f"Yang merah: bearing tertarik lebih dari {num(UPLIFT)} kN di kombinasi itu, jadi perlu penahan angkat.")


def _deflections(p: Paper, r: Results) -> None:
    p.section("Lendutan beban hidup")
    found, ratio = r.live_deflections, num(r.project.checks.live_deflection)
    if found is None:
        issues(p, r.deflection_issues, "Tidak dihitung, karena beban lalu lintasnya belum diisi atau hasil per bebannya belum dibaca.")
        return
    p.text(f"Beban BTR atau satu truk dengan FBD, yang lebih besar, tanpa faktor. Batasnya L/{ratio} dengan L jarak kedua titik belok.")
    p.table(["Bentang", "Beban", "Lendutan (mm)", "Stasiun (m)", "L (m)", f"L/{ratio} (mm)", "Rasio", "Status"],
            [(x.span, "satu truk" if x.truck else x.load, show(1000 * x.value, 1), show(x.station), show(x.length), show(1000 * x.limit, 1), show(x.use, 3), ok(x.ok))
             for x in found.spans], "Lendutan beban hidup setiap bentang", left=(0, 1), note=f"{CLAUSE}.")
    order = np.argsort(found.stations, kind="stable")
    x = np.asarray(found.stations)[order].tolist()
    p.figure(charts.along([charts.Line("BTR atau satu truk", x, (-1000 * found.checked[order]).tolist()),
                           charts.Line("BTR + BGT, pembanding", x, (-1000 * found.lane[order]).tolist(), charts.MUTED, True)], piers(r), "mm", 2.1, True),
             "svg", "Lendutan terbesar akibat beban hidup, turun negatif")
    issues(p, r.deflection_issues, "Lendutan di semua bentang memenuhi batasnya.")


def reactions(p: Paper, r: Results) -> None:
    p.chapter("Reaksi dan perpindahan")
    if r.response is None or r.response.loads is None:
        p.text("Reaksi setiap beban belum dibaca di hasil analisis ini. Tekan Baca hasil di halaman Hasil Analisis.")
        return
    p.text("Bab ini memuat reaksi untuk perencanaan fondasi, gaya untuk pemilihan bearing, dan lendutan dek akibat beban hidup.")
    _bases(p, r)
    _bearings(p, r)
    _deflections(p, r)


# --- lampiran --------------------------------------------------------------------------------------------

def reaction_tables(p: Paper, r: Results) -> None:
    p.chapter("Reaksi dasar pier")
    if r.response is None or r.response.loads is None:
        p.text("Reaksi setiap beban belum dibaca di hasil analisis ini.")
        return
    p.text("Sumbu GROUP: X ke bawah, dan yang ditulis adalah beban di atas tiang, yaitu kebalikan reaksi.")
    found = r.foundation(False, True)
    for base in found.bases:
        for title, heads, values in (
                ("sumbu pier", _UNITS, lambda x: x.forces),
                ("sumbu GROUP", tuple(f"{name} ({'kN' if name[0] == 'F' else 'kNm'})" for name, *_ in GROUP), lambda x: x.group)):
            p.section(f"{base.pier}, {title}")
            p.table(["Pengecekan", "Kasus", "Kombinasi", *heads],
                    [(check.title, x.case.replace("_", " "), x.name, *(show(float(v), 0) for v in values(x)))
                     for check in found.checks if len(check.names) for x in found.rows(check, base.pier)],
                    f"Reaksi di dasar pier {base.pier}, {title}",
                    left=(0, 1, 2), widths=("auto", "auto", "auto", *["1fr"] * 6), size=7.5)
