"""Bab 10: precamber, setting traveller, dan closure."""

from __future__ import annotations

import numpy as np

from bcat.precamber.geometry import AXIS, POINTS, Precamber, Setting
from bcat.report import charts
from bcat.report.paper import Paper
from bcat.segmentation.issues import num
from bcat.ui.components import show
from bcat.ui.report.tools import Row, issues, ok, piers
from bcat.ui.results import Results


def _name(r: Results, x: Precamber, i: int) -> str:
    j = x.joints[i]
    return j.segment if j.pier is None else f"{r.project.piers[j.pier].id} {j.segment}"


def limits(r: Results) -> list[Row]:
    """Precamber terbesar dan selisih closure terbesar terhadap batasnya."""
    if (x := r.precamber) is None:
        return []
    rules, rise = r.project.precamber, x.rise[:, AXIS]
    k = int(np.abs(rise).argmax())
    most = abs(float(rise[k]))
    out: list[Row] = [("Precamber", f"{show(1000 * float(rise[k]), 1)} mm", f"{num(1000 * rules.largest)} mm", most / rules.largest,
                       f"sta {show(float(x.deck.stations[k]))}", most <= rules.largest + 1e-12)]
    if x.closures:
        g = max(x.closures, key=lambda g: np.abs(g.after).max())
        gap = float(np.abs(g.after).max())
        out.append(("Selisih elevasi closure", f"{show(1000 * gap, 1)} mm", f"{num(1000 * rules.closure_gap)} mm", gap / rules.closure_gap,
                    g.cast.title, gap <= rules.closure_gap + 1e-12))
    return out


def precamber(p: Paper, r: Results) -> None:
    x, rules = r.precamber, r.project.precamber
    p.chapter("Precamber")
    p.text("Precamber adalah kebalikan lendutan yang terkumpul sejak setiap joint dipasang sampai sesudah rangkak jangka panjang. Positif berarti dek dibuat "
           "lebih tinggi daripada rencana.")
    issues(p, x.issues, "Precamber dan selisih elevasi semua closure memenuhi batasnya.")
    p.section("Precamber di as dek")
    rise, at = 1000 * x.rise[:, AXIS], x.deck.stations.tolist()
    k = int(np.abs(rise).argmax())
    p.text(f"Precamber terbesar {show(float(rise[k]), 1)} mm di {_name(r, x, k)}, stasiun {show(at[k])} m. Batasnya {num(1000 * rules.largest)} mm.")
    p.figure(charts.along([charts.Line("Precamber", at, rise.tolist())], piers(r), "mm", 2.4, True), "svg", "Precamber sepanjang as dek")
    p.section("Setting traveller")
    p.text("Form disetel di elevasi set-out dikurangi lendutan kantilever saat betonnya dicor dan lendutan alatnya sendiri. Set-out = elevasi rencana + precamber.")
    _settings(p, x, [s for s in x.settings if s.cast.kind == "segment"], "Setting traveller setiap segmen", False)
    missing = sum(s.equipment is None for s in x.settings)
    if missing:
        p.box("note", "Lendutan alat", [f"Lendutan alat di {missing} dari {len(x.settings)} tempat belum diisi dan dihitung 0."])
    if x.closures:
        p.section("Closure")
        limit = 1000 * rules.closure_gap
        p.text(f"Selisih elevasi kedua ujung, kanan dikurangi kiri, terhadap garis rencana. Yang dibatasi adalah selisih selama beton basahnya bekerja, {num(limit)} mm.")
        p.table(["Closure", "Sebelum dicor, as (mm)", *(f"Beton basah bekerja, {name} (mm)" for name in POINTS), "Status"],
                [(g.cast.title, show(1000 * g.before[AXIS], 1), *(show(float(1000 * v), 1) for v in g.after), ok(bool(np.abs(1000 * g.after).max() <= limit + 1e-9)))
                 for g in x.closures], "Selisih elevasi kedua ujung closure")


def _settings(p: Paper, x: Precamber, found: list[Setting], caption: str, full: bool) -> None:
    names = x.tables.stages
    heads = ["Yang dicor", "Form disetel di", "Sta (m)", "Precamber (mm)", "DZ kantilever (mm)", "Lendutan alat (mm)", "Form di atas rencana (mm)"]
    more = [*(f"Form {name} (m)" for name in POINTS)] if full else []
    p.table([*heads, *more],
            [(s.cast.title if s.cast.kind == "segment" else f"{s.cast.title}, {s.where}", names[s.cast.placed], show(s.station), show(1000 * (s.setout - s.plan)[AXIS], 1),
              show(1000 * s.sag[AXIS], 1), None if s.equipment is None else show(1000 * s.equipment, 1), show(float(1000 * s.above[AXIS]), 1),
              *([show(float(v), 3) for v in s.form] if full else [])) for s in found], caption, left=(0, 1), widths=("auto", "auto", *["1fr"] * (len(heads) + len(more) - 2)), size=8)


# --- lampiran --------------------------------------------------------------------------------------------

def precamber_tables(p: Paper, r: Results) -> None:
    x = r.precamber
    p.chapter("Precamber")
    p.section("Set-out setiap joint")
    p.table(["Segmen", "Node", "Sta (m)", "Dari as pier (m)", "Precamber (mm)", "Elevasi rencana (m)", *(f"Set-out {name} (m)" for name in POINTS)],
            [(_name(r, x, i), str(j.node), show(j.station, 3), None if j.local is None else show(j.local, 3), show(1000 * x.rise[i, AXIS], 1), show(x.deck.plan[i, AXIS], 3),
              *(show(float(v), 3) for v in x.setout[i])) for i, j in enumerate(x.joints)], "Set-out setiap joint", size=7.5)
    p.section("Form semua pengecoran")
    _settings(p, x, x.settings, "Elevasi form semua pengecoran", True)
    p.section("Lendutan kumulatif setiap stage")
    dz = 1000 * x.tables.accumulated[..., 2]
    p.table(["Stage", "DZ terkecil (mm)", "di sta (m)", "DZ terbesar (mm)", "di sta (m)"],
            [(name, *(show(float(v), k) for v, k in ((np.nanmin(row), 1), (x.deck.stations[np.nanargmin(row)], 2), (np.nanmax(row), 1), (x.deck.stations[np.nanargmax(row)], 2))))
             for name, row in zip(x.tables.stages, dz) if not np.isnan(row).all()], "Lendutan kumulatif terkecil dan terbesar setiap stage", size=7.5)
