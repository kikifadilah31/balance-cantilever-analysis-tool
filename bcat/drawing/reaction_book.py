"""Tabel Excel reaksi dasar pier untuk desain fondasi tiang. Angkanya ditulis penuh; pembulatan hanya di format selnya."""

from __future__ import annotations

import io
from collections.abc import Iterable, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from bcat import __version__
from bcat.analysis.foundation import GROUP, PERMANENT, PIER_FORCES, Check, FoundationLoads, Row
from bcat.drawing.workbook import HEAD

_UNITS = ("kN", "kN", "kN", "kN·m", "kN·m", "kN·m")
_NOTE, _TITLE = Font(italic=True, color="666666"), Font(bold=True, size=13)


def _head(sheet: Worksheet, row: int, first: int, titles: Iterable[str]) -> None:
    for k, title in enumerate(titles, first):
        cell = sheet.cell(row, k, title)
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), HEAD
        cell.alignment = Alignment(horizontal="center", vertical="center")


def _widths(sheet: Worksheet, widths: Sequence[float]) -> None:
    for k, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(k)].width = width


def _all(sheet: Worksheet, found: FoundationLoads) -> None:
    """Kolom B sampai I sama dengan tabel reaksi Civil NX, jadi bisa langsung ditempel ke lembar kerja lain."""
    sheet["A1"] = "Reaksi setiap kombinasi di sumbu global, seperti tabel Reaction di Civil NX. FZ positif ke atas."
    sheet["A1"].font = _NOTE
    _head(sheet, 2, 1, ("Tumpuan", "Node", "Load", *(f"{name}({unit})" for name, unit in zip(("Fx", "Fy", "Fz", "Mx", "My", "Mz"), _UNITS))))
    row = 3
    for check in found.checks:
        for name, values in zip(check.names, check.values):
            for base, forces in zip(found.bases, values):
                for k, value in enumerate((base.pier, base.node, name, *(float(v) for v in forces)), 1):
                    sheet.cell(row, k, value).number_format = "0.000" if k > 3 else "General"
                row += 1
    _widths(sheet, (10, 9, 28, *[14] * 6))
    sheet.freeze_panes, sheet.auto_filter.ref, sheet.print_title_rows = "D3", f"A2:I{row - 1}", "2:2"


def _group_heads(sheet: Worksheet, first: int) -> None:
    """Judul kolom GROUP di baris 3, dengan asal gayanya di baris 2."""
    _head(sheet, 3, first, (f"{name} ({_UNITS[k]})" for name, k, _ in GROUP))
    for column, (_, k, sign) in enumerate(GROUP, first):
        cell = sheet.cell(2, column, f"{'-' if sign < 0 else ''}{PIER_FORCES[k]}")
        cell.font, cell.alignment, cell.data_type = _NOTE, Alignment(horizontal="center"), "s"


def _put(sheet: Worksheet, row: int, first: int, values: Iterable[object]) -> None:
    for k, value in enumerate(values, first):
        sheet.cell(row, k, value).number_format = "0" if isinstance(value, float) else "General"


def _table(sheet: Worksheet, found: FoundationLoads, check: Check, title: str, group: bool) -> list[Row]:
    """Kolom A sampai J: tumpuan, node, kombinasi, dan keenam gaya di sumbu pier atau, bila ``group``, di sumbu GROUP."""
    rows, single = found.rows(check), len(check.names) == 1
    sheet["A1"] = title if single else f"{title}, {len(check.names)} kombinasi"
    sheet["A2"] = "Beban di atas tiang" if group else "Reaksi di sumbu pier" if single else (
        "Terkecil dan terbesar setiap arah, dengan gaya lain di kombinasi yang sama, di sumbu pier")
    sheet["A1"].font, sheet["A2"].font = _TITLE, _NOTE
    _head(sheet, 3, 1, ("Tumpuan", "Node", "OutputCase", "OutputName"))
    if group:
        _group_heads(sheet, 5)
    else:
        _head(sheet, 3, 5, (f"{name} ({unit})" for name, unit in zip(PIER_FORCES, _UNITS)))
    for at, r in enumerate(rows, 4):
        _put(sheet, at, 1, (r.base.pier, r.base.node, r.case or r.name, r.name, *(r.group if group else (float(v) for v in r.forces))))
    _widths(sheet, (10, 9, 13, 28, *[15] * 6))
    sheet.freeze_panes, sheet.auto_filter.ref, sheet.print_title_rows = "E4", f"A3:J{3 + len(rows)}", "1:3"
    return rows


def _extremes(sheet: Worksheet, found: FoundationLoads, check: Check) -> None:
    """Gaya di sumbu pier, lalu masukan GROUP di sebelah kanannya."""
    rows = _table(sheet, found, check, check.title, False)
    sheet["L1"] = "UNTUK INPUT GROUP"
    sheet["L1"].font = _TITLE
    _head(sheet, 3, 12, ("OutputCase",))
    _group_heads(sheet, 13)
    for at, r in enumerate(rows, 4):
        _put(sheet, at, 12, (f"{r.case}_{r.name}" if r.case else r.name, *r.group))
    _widths(sheet, (10, 9, 13, 28, *[15] * 6, 4, 34, *[13] * 6))


def _about(sheet: Worksheet, found: FoundationLoads, name: str, title: str, contents: Sequence[tuple], notes: Sequence[tuple]) -> None:
    """``contents``: isi berkasnya; ``notes``: yang perlu diperhatikan, sesudah letak dan sumbu pier."""
    lines: list[tuple] = [
        (title,), ("Proyek", name or "Tanpa nama"),
        ("Hasil construction stage", f"akhir stage {found.stage}"),
        ("Reaksi akibat tendon", f"tidak diikutkan di {', '.join(found.loose)} (bearing dipasang sesudah tendon ditarik)" if found.loose
         else "ikut di semua pier"),
        ("Dibuat dengan", f"bcat {__version__}"), (), *contents, (),
        ("Letak dan sumbu pier",), ("Tumpuan", "Node", "X (m)", "Y (m)", "Z (m)", "Sudut sumbu pier dari X global (°)"),
        *((b.pier, b.node, *b.at, b.angle) for b in found.bases), (),
        ("Yang perlu diperhatikan",),
        ("Sumbu pier", "F_LONG searah stasiun naik, F_TRANS ke kiri bila melihat ke stasiun naik, F_AXIAL ke atas. Momen menurut kaidah tangan kanan."),
        *notes, ("Letak gaya", "Di node dasar kolom. Berat pilecap dan tanah di atasnya belum termasuk.")]
    for r, line in enumerate(lines, 1):
        for k, value in enumerate(line, 1):
            cell = sheet.cell(r, k, value)
            if isinstance(value, str):
                cell.data_type = "s"              # nama yang diawali "=" bukan rumus
            elif isinstance(value, float):
                cell.number_format = "0.000"
        if len(line) == 1:
            sheet.cell(r, 1).font = _TITLE
        elif line and line[0] in ("Lembar", "Tumpuan"):
            _head(sheet, r, 1, line)
    _widths(sheet, (30, 14, 14, 14, 14, 36))


_GROUP_AXES = ("Sumbu GROUP", "X ke bawah, Y searah stasiun naik, Z ke kiri. Yang ditulis adalah beban di atas tiang, yaitu kebalikan reaksi.")


def reaction_book(found: FoundationLoads, name: str) -> bytes:
    """Semua pengecekan. ``name``: nama proyek."""
    book = Workbook()
    book.active.title = "Keterangan"
    contents = [("Lembar", "Isi"), ("Reaksi", "Setiap kombinasi di bawah ini, di sumbu global. Kolom B sampai I sama dengan tabel reaksi Civil NX"),
                *((c.title, "Berat sendiri, prategang, rangkak, susut, dan beban mati tambahan, semua berfaktor 1,0" if c.title == PERMANENT
                   else f"{len(c.names)} kombinasi, {c.names[0]} sampai {c.names[-1]}") for c in found.checks)]
    _about(book.active, found, name, "Reaksi dasar pier untuk fondasi tiang", contents,
           [_GROUP_AXES, ("Gempa", "EKSTREM dan ASD memakai target gempa yang ditandai untuk fondasi, bila ada.")])
    _all(book.create_sheet("Reaksi"), found)
    for check in found.checks:
        _extremes(book.create_sheet(check.title), found, check)
    return _saved(book)


def forces_book(found: FoundationLoads, name: str, title: str, about: str, group: bool) -> bytes:
    """Satu tabel saja, untuk semua pier: gaya bersamaan di sumbu pier atau, bila ``group``, masukan GROUP. Yang ditulis pengecekan
    terakhir di ``found``; ``title`` sebutannya, dan ``about`` keterangannya."""
    book, check, what = Workbook(), found.checks[-1], "Input GROUP" if group else "Gaya bersamaan"
    book.active.title = what
    _table(book.active, found, check, f"{what}, {title}", group)
    notes = [_GROUP_AXES] if group else []
    if len(check.names) > 1:
        notes.append(("OutputCase", "Menurut reaksi di sumbu pier: Fx untuk F_LONG, Fy untuk F_TRANS, dan Fz untuk F_AXIAL, begitu juga momennya."))
    _about(book.create_sheet("Keterangan"), found, name, f"{what} di dasar pier", [("Kombinasi", about)], notes)
    return _saved(book)


def _saved(book: Workbook) -> bytes:
    for sheet in book.worksheets:
        sheet.page_setup.orientation, sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = "landscape", 1, 0
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()
