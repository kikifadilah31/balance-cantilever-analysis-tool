"""Isi lembar A3: precamber dan setting satu bagian dek, atau target di akhir satu stage. Dari ``pcc/export/precamber_sheet.py``."""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import numpy as np

from bcat import __version__
from bcat.precamber.export.scope import PARTS, Scope, forms_of, has_levels, precamber_of, scale, scope, shown_stages, table_of, text
from bcat.precamber.export.sheet import EDGE, FORM, GREY, MAIN, Line, Profile, Row, Sheet
from bcat.precamber.geometry import AXIS, POINTS, Precamber
from bcat.stages.plan import CODE_NAMES


def conditions(x: Precamber, part: str) -> list[bool]:
    """Lembar lokal, lalu lembar global bila elevasi rencananya ada."""
    return [False, True] if part == "DZ" and has_levels(x) else [False]


def _known(x: Precamber, s: Scope) -> tuple[np.ndarray, np.ndarray, set[int]]:
    """Form sebelum dicor ``[joint, 3]`` dan equipment deflection setiap joint, keduanya terhadap rencana dalam mm; serta joint yang belum diisi."""
    form, equipment, empty = np.full((len(s.rows), len(POINTS)), np.nan), np.full(len(s.rows), np.nan), set()
    place = {x.deck.nodes[i]: k for k, i in enumerate(s.rows)}
    for found in x.settings:
        if (k := place.get(found.node)) is not None:
            form[k], equipment[k] = 1000 * found.above, 1000 * (found.equipment or 0.0)
            if found.equipment is None:
                empty.add(k)
    return form, equipment, empty


def _sides(label: str, values: np.ndarray, digits: int, always: bool = False) -> list[Row]:
    """As dek saja, atau ketiga titiknya bila berbeda."""
    known = values[np.isfinite(values).all(axis=1)]
    if always or known.size and np.abs(known - known[:, [AXIS]]).max() > (0.05 if digits == 1 else 5e-4):
        return [Row(f"{label}, {name}", values[:, k], digits, k == AXIS) for k, name in enumerate(POINTS)]
    return [Row(label, values[:, AXIS], digits, True)]


def _profile(x: Precamber, s: Scope, title: str, shift: np.ndarray, level: np.ndarray, written: np.ndarray, digits: int, plan: str = "elevasi rencana") -> Profile:
    rules = x.deck.project.precamber
    flat = " Kemiringan rencana tidak diperbesar." if np.ptp(level) > 1e-9 else ""
    depth = np.array([x.deck.sections.at(x.joints[i].station).dims.depth for i in s.rows])
    return Profile(title, shift * rules.sheet_scale / 1000, level - level.min(), [text(v, digits) if rules.sheet_values else "" for v in written],
                   depth, f"Tinggi box sebenarnya, digambar dari centerline-nya. Garis putus-putus: {plan}. Selisihnya diperbesar {text(rules.sheet_scale, 0)} kali.{flat}")


def _sheet(x: Precamber, s: Scope, origin: str, **rest) -> Sheet:
    joints = [x.joints[i] for i in s.rows]
    name = " ".join(x.deck.project.info.name.split()) or "Tanpa nama"
    if any(row.label.endswith(POINTS[0]) for row in rest["rows"]):
        rest["notes"] = [*rest["notes"], "Kiri dan kanan bila melihat ke stasiun naik, di tepi dek."]
    if left := sum(not on for on in x.tables.included):
        rest["notes"] = [*rest["notes"], f"{left} stage tidak ikut dihitung dalam precamber."]
    return Sheet(axis=s.axis, x=s.x, segments=[j.segment for j in joints], nodes=[str(j.node) for j in joints], bands=s.bands, piers=s.piers,
                 footer="  |  ".join(filter(None, (name, origin, f"bcat {__version__}"))), **rest)


def _title(kind: str, s: Scope, part: str, level: bool) -> str:
    state = " GLOBAL (elevasi, m)" if level else " LOKAL" if part == "DZ" else ""
    return f"{kind} {part}{state}, {s.name.upper() if s.pier is None else f'PIER {s.name}'}"


def precamber_sheet(x: Precamber, s: Scope, part: str = "DZ", level: bool = False, origin: str = "") -> Sheet:
    """``level``: kondisi global, elevasinya sendiri. ``origin``: asal hasilnya, di kaki lembar."""
    _, unit, digits = scale(part)
    value = precamber_of(x, part)[s.rows]
    base = dict(title=_title("PRECAMBER", s, part, level), subtitle="", origin=origin)
    if part != "DZ":
        profile = _profile(x, s, f"Profil box dengan precamber {PARTS[part]}", value, np.zeros(len(value)), value, digits,
                           "letak rencana") if part[0] == "D" else None
        return _sheet(x, s, **base, rows=[Row(f"Precamber {part} ({unit})", value, digits, True)],
                      lines=[Line(f"Precamber {part}", value, MAIN, digits, written=True), Line("Lendutan akhir", -value, GREY, digits, dashed=True)],
                      unit=f"{part} ({unit})", profile=profile, notes=["Sumbu global, sama dengan Civil NX."])
    form, equipment, empty = _known(x, s)
    rise, plan, setout = 1000 * x.rise[s.rows], x.deck.plan[s.rows], x.setout[s.rows]
    tools = Row("Equipment deflection (mm)", equipment, 1, empty=empty)
    notes = ["Set-out: elevasi muka dek sesudah segmennya dicor. Form: muka form di ujung depannya sebelum dicor."
             + (" Closure disetel di tengahnya, lihat tabel Setting di Excel." if s.pier is None and x.closures else "")]
    if empty:
        notes.append("* Equipment deflection belum diisi, dihitung 0.")
    if level:
        return _sheet(x, s, **base, rows=[Row("Precamber di as (mm)", rise[:, AXIS]), Row("Elevasi rencana di as (m)", plan[:, AXIS], 3),
                                          *_sides("Set-out (m)", setout, 3), tools, *_sides("Form sebelum dicor (m)", plan + form / 1000, 3)],
                      lines=[Line("Set-out di as", setout[:, AXIS], MAIN, 3, written=True),
                             Line("Form sebelum dicor", plan[:, AXIS] + form[:, AXIS] / 1000, FORM, 3, marks=True),
                             Line("Elevasi rencana di as", plan[:, AXIS], GREY, 3, dashed=True)],
                      unit="Elevasi (m)", zero=False, notes=notes,
                      profile=_profile(x, s, "Profil box dengan elevasi set-out di as dek", rise[:, AXIS], plan[:, AXIS], setout[:, AXIS], 3))
    rows = _sides("Precamber (mm)", rise, 1)
    lines = [Line("Precamber di as" if len(rows) > 1 else "Precamber", rise[:, AXIS], MAIN, written=True)]
    if len(rows) > 1:
        lines += [Line(f"Precamber di tepi {POINTS[k]}", rise[:, k], EDGE, dashed=k == 0, dotted=k == 2) for k in (0, 2)]
    return _sheet(x, s, **base, rows=[*rows, tools, *_sides("Form di atas rencana (mm)", form, 1)],
                  lines=[*lines, Line("Form sebelum dicor", form[:, AXIS], FORM, marks=True),
                         Line("Lendutan akhir", -rise[:, AXIS], GREY, dashed=True)],
                  unit="DZ (mm)", notes=notes,
                  profile=_profile(x, s, "Profil box dengan precamber di as dek", rise[:, AXIS], np.zeros(len(rise)), rise[:, AXIS], 1))


def target_sheet(x: Precamber, s: Scope, stage: int, part: str = "DZ", level: bool = False, origin: str = "") -> Sheet:
    """Letak yang diharapkan di akhir satu stage: segmen yang sudah dicor, dan form yang sudah disetel."""
    _, unit, digits = scale(part)
    value, before = table_of(x, "target", part)[stage, s.rows], precamber_of(x, part)[s.rows]
    names = "; ".join(CODE_NAMES[code].lower() for code in x.codes[stage])
    base = dict(title=_title("TARGET", s, part, level), subtitle=f"Akhir stage {x.tables.stages[stage]}: {names}", origin=origin)
    shown = f"Target {part} di akhir stage"
    if part != "DZ":
        profile = (_profile(x, s, shown, value, np.zeros(len(value)), value, digits, "letak rencana") if part[0] == "D" and np.isfinite(value).any() else None)
        return _sheet(x, s, **base, rows=[Row(f"Target {part} ({unit})", value, digits, True)],
                      lines=[Line(f"Target {part}", value, MAIN, digits, written=True), Line(f"Precamber {part}", before, GREY, digits, dashed=True)],
                      unit=f"{part} ({unit})", profile=profile, notes=["Sumbu global, sama dengan Civil NX."])
    target, plan = 1000 * x.target[stage, s.rows], x.deck.plan[s.rows]
    form = np.where(np.isfinite(target), np.nan, 1000 * x.forms[stage, s.rows])
    phase = _phase(x, stage)
    notes = ["Target: letak muka dek yang diharapkan di akhir stage ini."]
    waiting = {c.key for c in x.casts if c.kind == "segment" and c.placed <= stage < c.poured and c.key not in x.deck.project.precamber.equipment}
    if waiting and np.isfinite(form).any():
        notes.append("Equipment deflection segmen yang formnya disetel belum diisi, dihitung 0.")
    has_form = np.isfinite(form).any()
    if level:
        rows, lines = [Row("Target di as (mm)", target[:, AXIS]), Row("Elevasi rencana di as (m)", plan[:, AXIS], 3),
                       *_sides("Elevasi target (m)", plan + target / 1000, 3)], [Line("Elevasi target di as", plan[:, AXIS] + target[:, AXIS] / 1000, MAIN, 3, written=True)]
        if has_form:
            rows += _sides(f"Form {phase} (m)", plan + form / 1000, 3)
            lines.append(Line(f"Form {phase}", plan[:, AXIS] + form[:, AXIS] / 1000, FORM, 3, marks=True, written=True))
        lines.append(Line("Elevasi rencana di as", plan[:, AXIS], GREY, 3, dashed=True))
        written, digits, ground = plan[:, AXIS] + target[:, AXIS] / 1000, 3, plan[:, AXIS]
    else:
        rows, lines = _sides("Target (mm)", target, 1), [Line("Target di as", target[:, AXIS], MAIN, written=True)]
        if has_form:
            rows += _sides(f"Form {phase} (mm)", form, 1)
            lines.append(Line(f"Form {phase}", form[:, AXIS], FORM, marks=True, written=True))
        lines.append(Line("Precamber di as", before, GREY, dashed=True))
        written, ground = target[:, AXIS], np.zeros(len(target))
    profile = _profile(x, s, "Profil box yang sudah terpasang, di as dek", target[:, AXIS], ground, written, digits) if np.isfinite(target).any() else None
    return _sheet(x, s, **base, rows=rows, lines=lines, unit="Elevasi (m)" if level else "DZ (mm)", zero=not level, notes=notes, profile=profile)


def _phase(x: Precamber, stage: int) -> str:
    """Form di stage itu sebelum dicor (TRV), sesudah dicor (WCT), atau keduanya bila pier-piernya tidak serempak."""
    segments = [c for c in x.casts if c.kind == "segment"]
    found = [name for name, on in (("sebelum dicor", any(c.placed <= stage < c.poured for c in segments)),
                                   ("sesudah dicor", any(c.poured <= stage < c.cast for c in segments))) if on]
    return " atau ".join(found)


def target_stages(x: Precamber, s: Scope, codes: Sequence[str]) -> list[int]:
    """Stage yang ada nilainya di bagian ini."""
    on, forms = x.tables.active[:, s.rows].any(axis=1), np.isfinite(forms_of(x)[:, s.rows]).any(axis=1)
    return [k for k in shown_stages(x, codes) if on[k] or forms[k]]


def book(x: Precamber, pier: int | None, part: str, codes: Sequence[str], origin: str = "") -> Iterator[Sheet]:
    """Lembar precamber, lalu lembar target setiap stage; lokal dan global berurutan."""
    s, levels = scope(x, pier), conditions(x, part)
    yield from (precamber_sheet(x, s, part, level, origin) for level in levels)
    for k in target_stages(x, s, codes):
        yield from (target_sheet(x, s, k, part, level, origin) for level in levels)
