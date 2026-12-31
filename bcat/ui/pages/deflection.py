"""Kartu lendutan beban hidup di tab Perpindahan: setiap bentang terhadap batas L/800."""

from __future__ import annotations

import math

from nicegui import ui

from bcat.analysis.deflection import CLAUSE, SpanDeflection
from bcat.segmentation.issues import num
from bcat.ui import charts, shell
from bcat.ui import components as c
from bcat.ui.results import Results
from bcat.ui.state import SESSION


def _limit_line(spans: tuple[SpanDeflection, ...], stations: tuple[float, ...]) -> list[tuple[float, float]]:
    """Batas setiap bentang di antara titik beloknya, dalam mm ke bawah; putus di luarnya."""
    out: list[tuple[float, float]] = []
    for s in spans:
        level = -s.limit * 1000
        out += [(s.start, math.nan), (s.start, level), *((x, level) for x in stations if s.start < x < s.end), (s.end, level), (s.end, math.nan)]
    return out


def build(r: Results) -> None:
    ratio = num(SESSION.project.checks.live_deflection)
    with c.card("Lendutan beban hidup", "swap_vert", f"Batas L/{ratio}, dengan L di antara titik belok. {CLAUSE}."):
        found, issues = r.live_deflections, r.deflection_issues
        if found is None and issues:
            c.issue_list(issues)
            return
        if found is None:
            ui.label("Beban lalu lintas belum diisi, jadi belum ada lendutan yang bisa dicek.").classes("teks-sub").mark("tanpa-lendutan")
            return
        c.issue_list(issues, f"Semua bentang memenuhi batas L/{ratio}.")
        c.plain_table(["Bentang", "<Beban", "Lendutan|mm", "Stasiun|m", "L|m", "Batas|mm", "Terpakai", "BTR + BGT|mm, pembanding"],
                      [(s.span, f"Satu truk\ndari {s.load}" if s.truck else s.load, c.show(s.value * 1000, 1), c.show(s.station), c.show(s.length, 1),
                        c.show(s.limit * 1000, 1), f"{c.show(s.use * 100, 0)}%", f"{c.show(s.lane * 1000, 1)}\n{s.lane_load}") for s in found.spans],
                      left=2, wrong=lambda i, k: k in (2, 6) and not found.spans[i].ok).mark("tabel-lendutan")
        lines = [("Satu truk atau BTR", "one", list(zip(found.stations, (-found.checked * 1000).tolist()))),
                 ("BTR + BGT, pembanding", "two", list(zip(found.stations, (-found.lane * 1000).tolist()))),
                 (f"Batas L/{ratio}", "ink", _limit_line(found.spans, found.stations))]
        c.chart(charts.deck_chart(lines, [(p.id, p.station) for p in r.project.piers], "DZ (mm)", " mm", 1, (), shell.dark(), dashed=(lines[2][0],)),
                "Lendutan beban hidup", "h-80").mark("grafik-lendutan")
        ui.label("Garisnya terbesar dari semua pola beban di setiap titik, negatif berarti turun. Garis batas dimulai dan berakhir di titik "
                 "belok, tempat momen akibat beban itu berganti tanda; di ujung jembatan dimulai dari bearing.").classes("teks-bantu")
        ui.label("Yang dicek adalah yang lebih besar dari satu truk dengan FBD atau BTR saja. Satu truk tidak punya load case sendiri, jadi dihitung "
                 "dari BGT di bentang itu menurut beratnya, dengan semua gandar di satu titik. BTR + BGT hanya pembanding.").classes("teks-bantu")
