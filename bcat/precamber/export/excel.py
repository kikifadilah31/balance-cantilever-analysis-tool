"""Buku kerja Excel precamber: Tabel 1, 2, 3 berbentuk christmas tree, precamber setiap joint, setting, dan closure.

Susunannya dari ``pcc/export/excel.py``. Angkanya ditulis penuh; pembulatan hanya di format selnya.
"""

from __future__ import annotations

import io
from collections.abc import Iterable, Sequence

import numpy as np
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from bcat import __version__
from bcat.drawing.workbook import HEAD
from bcat.precamber.export.scope import PARTS, TABLES, precamber_of, scale, table_of
from bcat.precamber.geometry import AXIS, POINTS, Precamber
from bcat.stages.plan import CODE_NAMES

SUB, ACTIVE, FORMS = (PatternFill("solid", fgColor=c) for c in ("DDE6F2", "FCE4D6", "CDEBE0"))
WHITE, BOLD, NOTE = Font(bold=True, color="FFFFFF"), Font(bold=True), Font(italic=True, color="808080")
CENTER, LEFT = Alignment(horizontal="center", vertical="center", wrap_text=True), Alignment(horizontal="left")
_LEAD = 4                         # kolom judul di Tabel 1, 2, 3
MM, M, MRAD = "0.0", "0.000", "0.0000"


class _Page:
    """Satu lembar; selnya ditulis berurutan supaya buku kerja yang besar tetap cepat dibuat."""

    def __init__(self, book: Workbook, title: str, widths: Iterable[float], freeze: str):
        self.sheet: Worksheet = book.create_sheet(title)
        for k, width in enumerate(widths, 1):
            self.sheet.column_dimensions[get_column_letter(k)].width = width
        self.sheet.freeze_panes = freeze

    def cell(self, value: object, style: str = "General", font: Font | None = None, fill: PatternFill | None = None,
             align: Alignment | None = None) -> WriteOnlyCell | None:
        if value is None or isinstance(value, float) and not np.isfinite(value):
            return None
        out = WriteOnlyCell(self.sheet, value=value)
        if isinstance(value, str):                # nama yang diawali "=" bukan rumus
            out.data_type = "s"
        out.number_format = style
        for key, chosen in (("font", font), ("fill", fill), ("alignment", align)):
            if chosen is not None:
                setattr(out, key, chosen)
        return out

    def head(self, titles: Iterable[str]) -> None:
        self.sheet.append([self.cell(t, font=WHITE, fill=HEAD, align=CENTER) for t in titles])


def _tree(book: Workbook, x: Precamber, kind: str, part: str) -> None:
    """Tabel per stage: joint yang sudah ada berwarna, dan baris precamber di bawahnya."""
    number, (_, unit, _), style = list(TABLES).index(kind) + 1, scale(part), MM if part[0] == "D" else MRAD
    page = _Page(book, f"T{number}_{part}", [26, 30, 9, 13, *[9] * len(x.joints)], f"{get_column_letter(_LEAD + 1)}7")
    values, sheet = table_of(x, kind, part), page.sheet
    piers = x.deck.project.piers
    tops = [("PIER", [piers[j.pier].id if j.pier is not None else None for j in x.joints], "General"),
            ("SEGMEN", [j.segment for j in x.joints], "General"), ("NODE", [j.node for j in x.joints], "0"),
            ("STASIUN (m)", [j.station for j in x.joints], M), ("STA LOKAL (m)", [j.local for j in x.joints], M)]
    for k, (label, found, form) in enumerate(tops):
        first = page.cell(f"{TABLES[kind].upper()} DISPLACEMENT {part} ({unit})", font=WHITE, fill=HEAD, align=CENTER) if k == 0 else None
        sheet.append([first, None, None, page.cell(label, font=BOLD, fill=SUB), *(page.cell(v, form, BOLD, SUB, CENTER) for v in found)])
    page.head(["STAGE", "PEKERJAAN", "KODE", "PRECAMBER"])
    forms = 1000 * x.forms[..., AXIS] if kind == "target" and part == "DZ" else None
    for k, name in enumerate(x.tables.stages):
        on = bool(x.tables.included[k])
        font = None if on else NOTE
        row = [page.cell(name, font=font), page.cell("; ".join(CODE_NAMES[c] for c in x.codes[k]), font=font),
               page.cell(" + ".join(x.codes[k]), font=font), page.cell("ikut" if on else "tidak ikut", font=font)]
        for i, v in enumerate(values[k]):
            if np.isfinite(v):
                row.append(page.cell(float(v), style, font, ACTIVE))
            else:
                row.append(page.cell(float(forms[k, i]), style, font, FORMS) if forms is not None and np.isfinite(forms[k, i]) else None)
        sheet.append(row)
    sheet.append([page.cell(f"PRECAMBER ({unit})", font=WHITE, fill=HEAD), *(page.cell("", fill=HEAD) for _ in range(_LEAD - 1)),
                  *(page.cell(float(v), style, BOLD, SUB) for v in precamber_of(x, part))])
    if forms is not None:
        sheet.append([])
        sheet.append([page.cell("Hijau: ujung form traveller di as dek, sebelum dicor di stage TRV dan sesudah dicor di stage WCT.", font=NOTE)])
    sheet.merged_cells.add("A1:C5")


def _list(book: Workbook, title: str, columns: Sequence[tuple[str, str, float]], rows: Iterable[Sequence]) -> None:
    page = _Page(book, title, [c[2] for c in columns], "B2")
    page.head(c[0] for c in columns)
    count = 1
    for count, row in enumerate(rows, 2):
        page.sheet.append([page.cell(v, form) for v, (_, form, _) in zip(row, columns, strict=True)])
    page.sheet.row_dimensions[1].height = 44
    page.sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{count}"


def _three(title: str, unit: str, form: str) -> list[tuple[str, str, float]]:
    return [(f"{title} {name} ({unit})", form, 13) for name in POINTS]


def _joints(book: Workbook, x: Precamber) -> None:
    others = [part for part in PARTS if part != "DZ"]
    columns = [("Pier", "General", 8), ("Segmen", "General", 10), ("Node", "0", 8), ("Stasiun (m)", M, 12), ("Stasiun lokal (m)", M, 12),
               *_three("Precamber DZ", "mm", MM), *((f"Precamber {p} ({scale(p)[1]})", MM if p[0] == "D" else MRAD, 13) for p in others),
               *_three("Elevasi rencana", "m", M), *_three("Set-out", "m", M)]
    piers = x.deck.project.piers
    _list(book, "Precamber", columns,
          ([piers[j.pier].id if j.pier is not None else None, j.segment, j.node, j.station, j.local, *map(float, 1000 * x.rise[i]),
            *(float(precamber_of(x, p)[i]) for p in others), *map(float, x.deck.plan[i]), *map(float, x.setout[i])] for i, j in enumerate(x.joints)))


def _settings(book: Workbook, x: Precamber) -> None:
    names = x.tables.stages
    columns = [("Yang dicor", "General", 18), ("Letak", "General", 13), ("Form disetel di stage", "General", 26), ("Dicor di stage", "General", 26),
               ("Node", "0", 8), ("Stasiun (m)", M, 12), ("Berat dicor (kN)", "#,##0", 11), ("Precamber as (mm)", MM, 12),
               ("DZ kantilever as (mm)", MM, 13), ("Equipment deflection (mm)", MM, 13), *_three("Form di atas rencana", "mm", MM),
               *_three("Elevasi rencana", "m", M), *_three("Form sebelum dicor", "m", M), *_three("Set-out sesudah dicor", "m", M)]
    _list(book, "Setting", columns,
          ([s.cast.title, s.where, names[s.cast.placed], names[s.cast.poured], s.node, s.station, s.cast.weight, float(1000 * (s.setout - s.plan)[AXIS]),
            float(1000 * s.sag[AXIS]), "belum diisi" if s.equipment is None else 1000 * s.equipment, *map(float, 1000 * s.above),
            *map(float, s.plan), *map(float, s.form), *map(float, s.setout)] for s in x.settings))


def _closures(book: Workbook, x: Precamber) -> None:
    columns = [("Closure", "General", 14), ("Beton basah di stage", "General", 26), ("Ujung kiri sebelum dicor (mm)", MM, 14),
               ("Ujung kanan sebelum dicor (mm)", MM, 14), *_three("Selisih sebelum dicor,", "mm", MM), *_three("Selisih selama beton basah,", "mm", MM)]
    _list(book, "Closure", columns, ([g.cast.title, x.tables.stages[g.cast.poured], *map(float, 1000 * g.ends[:, AXIS]), *map(float, 1000 * g.before),
                                      *map(float, 1000 * g.after)] for g in x.closures))


def workbook(x: Precamber, origin: str = "") -> bytes:
    book = Workbook(write_only=False)
    info = book.active
    info.title = "Info"
    empty = sum(s.equipment is None for s in x.settings)
    rows = [("Proyek", " ".join(x.deck.project.info.name.split()) or "Tanpa nama"), ("Asal", origin), ("Dibuat dengan", f"bcat {__version__}"), ("", ""),
            ("Tabel 1, Current", "Lendutan yang terjadi di stage itu saja."),
            ("Tabel 2, Accumulative", "Jumlah Tabel 1 sejak joint dipasang, dari stage yang ikut precamber."),
            ("Precamber", "-Tabel 2 di stage terakhir. Positif berarti dek dibuat lebih tinggi daripada rencana."),
            ("Tabel 3, Target", "Precamber + Tabel 2: letak yang diharapkan di akhir stage itu, terhadap elevasi rencana."),
            ("Set-out", "Elevasi rencana + precamber, sesudah dicor."),
            ("Form sebelum dicor", "Set-out - DZ kantilever saat dicor - equipment deflection. Turun ditulis negatif."),
            ("Kiri dan kanan", "Tepi dek bila melihat ke stasiun naik."), ("Sumbu", "DX, DY, DZ, RX, RY di sumbu global Civil NX."), ("", ""),
            ("Stage yang tidak ikut", ", ".join(n for n, on in zip(x.tables.stages, x.tables.included) if not on) or "Tidak ada"),
            ("Equipment deflection", f"{empty} letak form belum diisi, dihitung 0." if empty else "Semua sudah diisi.")]
    for k, (name, value) in enumerate(rows, 1):
        for column, content in ((1, name), (2, value)):
            cell = info.cell(k, column)
            cell.value, cell.data_type = content, "s"
        info.cell(k, 1).font = BOLD
    info.column_dimensions["A"].width, info.column_dimensions["B"].width = 26, 110
    _joints(book, x)
    _settings(book, x)
    _closures(book, x)
    for part in PARTS:
        for kind in TABLES:
            _tree(book, x, kind, part)
    _list(book, "Stage", [("Nomor", "0", 8), ("Stage", "General", 28), ("Kode", "General", 14), ("Pekerjaan", "General", 44), ("Ikut precamber", "General", 12)],
          ([k, name, " + ".join(x.codes[k]), "; ".join(CODE_NAMES[c] for c in x.codes[k]), "ya" if x.tables.included[k] else "tidak"]
           for k, name in enumerate(x.tables.stages)))
    _list(book, "Peringatan", [("Bagian", "General", 22), ("Isi", "General", 130)], ([i.where, i.message] for i in x.issues))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
