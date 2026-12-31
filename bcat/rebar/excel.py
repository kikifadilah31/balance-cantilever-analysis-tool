"""Buku kerja Excel tulangan box: per segmen, kebutuhan per potongan, pengecekan, dan semua kombinasinya."""

from __future__ import annotations

import io
from collections.abc import Iterable, Sequence
from math import isfinite

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from bcat import __version__
from bcat.drawing.workbook import HEAD
from bcat.rebar.batch import ACROSS, ZONES
from bcat.rebar.detail import bars_text, scope_note
from bcat.rebar.gather import CutData
from bcat.rebar.segments import CutResult, RebarDesign, top_need

_WHITE, _RED, _NOTE, _BOLD = Font(bold=True, color="FFFFFF"), Font(bold=True, color="C00000"), Font(italic=True, color="666666"), Font(bold=True)
_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
_TYPED = PatternFill("solid", fgColor="FFF2CC")
_N0, _N2, _N3 = "#,##0", "0.00", "0.000"
_PLACE = [("Segmen", 14, "@"), ("Model", 16, "@"), ("Elemen", 9, "0"), ("Ujung", 8, "@"), ("Stasiun (m)", 11, _N2)]


class _Sheet:
    """Satu lembar yang ditulis berurutan, supaya belasan ribu baris tetap cepat."""

    def __init__(self, book: Workbook, title: str, columns: Sequence[tuple[str, float, str]], freeze: str = "B2"):
        self.sheet = book.create_sheet(title)
        self.formats = [form for *_, form in columns]
        for k, (_, width, _) in enumerate(columns, 1):
            self.sheet.column_dimensions[get_column_letter(k)].width = width
        self.sheet.freeze_panes = freeze
        self.sheet.append([self._cell(name, "@", _WHITE, HEAD, _CENTER) for name, *_ in columns])
        self.last, self.count = get_column_letter(len(columns)), 1

    def _cell(self, value: object, form: str, font: Font | None = None, fill: PatternFill | None = None,
              align: Alignment | None = None) -> WriteOnlyCell | None:
        if value is None or value == "" or isinstance(value, float) and not isfinite(value):
            return None
        out = WriteOnlyCell(self.sheet, value=value)
        if isinstance(value, str):                # teks yang diawali "=" bukan rumus
            out.data_type = "s"
        else:
            out.number_format = form
        for key, chosen in (("font", font), ("fill", fill), ("alignment", align)):
            if chosen is not None:
                setattr(out, key, chosen)
        return out

    def row(self, values: Iterable[object], bad: Iterable[int] = (), typed: Iterable[int] = ()) -> None:
        bad, typed = set(bad), set(typed)
        self.sheet.append([self._cell(v, f, _RED if k in bad else None, _TYPED if k in typed else None)
                           for k, (v, f) in enumerate(zip(values, self.formats))])
        self.count += 1

    def close(self) -> None:
        self.sheet.auto_filter.ref = f"A1:{self.last}{self.count}"


def _place(cut: CutData, titles: dict[str, str]) -> list[object]:
    return [cut.segment.replace("_", " "), titles.get(cut.model, cut.model), cut.element, cut.end, cut.station]


def _segments(book: Workbook, d: RebarDesign) -> None:
    page = _Sheet(book, "Tulangan", [("Segmen", 14, "@"), ("Dari (m)", 10, _N2), ("Sampai (m)", 10, _N2), *((name, 17, "@") for name in ZONES.values()),
                                     ("Rasio terbesar", 10, _N3), ("Syaratnya", 30, "@"), ("Kombinasi", 26, "@"), ("Stasiun (m)", 11, _N2),
                                     ("Keterangan", 60, "@")])
    zones = list(ZONES)
    for s in d.segments:
        head = [s.name.replace("_", " "), s.block.start, s.block.end]
        if s.solid:
            page.row([*head, *[None] * (len(zones) + 4), "Solid, tidak dihitung"])
            continue
        check, found = s.worst.worst
        notes = [f"{name} {c.ratio:.2f} kali".replace(".", ",") for name, (_, c, _) in s.failed.items()]
        notes += [f"{ZONES[z]}: {text}" for z, text in s.layout.items()]
        page.row([*head, *(bars_text(z, s.bars.get(z)) for z in zones), check.ratio, check.name, found.force.name, s.worst.data.station,
                  "; ".join(notes)], [3 + len(zones)] if not check.ok else [], [3 + zones.index(z) for z in s.typed])
    page.close()


def _needs(book: Workbook, d: RebarDesign, titles: dict[str, str]) -> None:
    page = _Sheet(book, "Kebutuhan", [*_PLACE, *((f"{name} ({'mm²/mm' if z in ACROSS else 'mm²'})", 14, _N3 if z in ACROSS else _N0)
                                                 for z, name in ZONES.items()), *((f"Penentu {name.lower()}", 24, "@") for name in ZONES.values())])
    for cut in d.cuts:
        found = [top_need(cut, z) for z in ZONES]
        page.row([*_place(cut.data, titles), *(n.amount if n else 0.0 for n in found), *(n.cause if n else None for n in found)])
    page.close()


def _checks(book: Workbook, d: RebarDesign, titles: dict[str, str]) -> None:
    page = _Sheet(book, "Cek terpasang", [*_PLACE, ("Syarat", 34, "@"), ("Pasal", 16, "@"), ("Kombinasi penentu", 26, "@"), ("Perlu", 12, "#,##0.00"),
                                          ("Tersedia", 12, "#,##0.00"), ("Satuan", 9, "@"), ("Rasio", 9, _N3), ("Hasil", 12, "@")])
    for cut in d.cuts:
        for name in dict.fromkeys(k.name for c in cut.checked for k in c.checks):
            check, found = cut.governing(name)
            page.row([*_place(cut.data, titles), name, check.clause, found.force.name, check.demand, check.capacity, check.unit, check.ratio,
                      "memenuhi" if check.ok else "tidak memenuhi"], () if check.ok else (11, 12))
    page.close()


def _runs(book: Workbook, cuts: Sequence[CutResult], titles: dict[str, str]) -> None:
    names = list(dict.fromkeys(k.name for cut in cuts for c in cut.checked for k in c.checks))
    page = _Sheet(book, "Semua kombinasi", [
        *_PLACE, ("Kombinasi", 26, "@"), ("N (kN)", 11, _N0), ("V (kN)", 11, _N0), ("T (kNm)", 11, _N0), ("M (kNm)", 12, _N0),
        ("V_u − V_p (kN)", 11, _N0), ("φ V_n (kN)", 11, _N0), ("φ M_n (kNm)", 12, _N0),
        ("φ T_n (kNm)", 11, _N0), ("Torsi diabaikan di bawah (kNm)", 13, _N0),
        ("A_s lentur perlu (mm²)", 12, _N0), ("A_v/s geser perlu (mm²/mm)", 12, _N3), ("A_t/s torsi perlu (mm²/mm)", 12, _N3),
        *((f"Rasio {name[:1].lower()}{name[1:]}", 12, _N3) for name in names)], "G2")
    first = len(_PLACE) + 13
    for cut in cuts:
        place = _place(cut.data, titles)
        for need, c in zip(cut.needs, cut.checked):
            ratios = {k.name: k for k in c.checks}
            f = c.force
            page.row([*place, f.name, f.N, f.V, f.T, f.M, c.shear[0], c.shear[1], c.moment[1], c.torsion[1], c.torsion[2], need.flexure, need.shear,
                      need.torsion, *(ratios[n].ratio if n in ratios else None for n in names)],
                     [first + k for k, n in enumerate(names) if n in ratios and not ratios[n].ok])
    page.close()


def _about(book: Workbook, d: RebarDesign, name: str, origin: str) -> None:
    sheet, rules = book.create_sheet("Tentang"), d.rules
    sheet.column_dimensions["A"].width, sheet.column_dimensions["B"].width = 30, 110
    lines = [("Tulangan box", name), ("Dibuat dengan", f"bcat {__version__}"), ("Gaya dari", origin), ("", ""), ("Cakupan", scope_note()), ("", ""),
             ("Lembar Tulangan", "Tulangan terpasang setiap segmen, sesudah dicek ke semua kombinasi. Sel kuning diisi sendiri, sisanya usulan bcat."),
             ("Lembar Kebutuhan", "Kebutuhan terbesar setiap bagian di setiap potongan, dan kombinasi yang menentukannya. "
              "Sengkang web untuk satu kaki luar, yang memikul bagian gesernya dan seluruh torsi."),
             ("Lembar Cek terpasang", "Rasio terbesar setiap syarat dengan tulangan terpasang. Rasio di atas 1 berarti tidak memenuhi."),
             ("Lembar Semua kombinasi", "Gaya, kapasitas, dan rasio setiap kombinasi di setiap potongan."), ("", ""),
             ("Penulisan tulangan", "D25-100 = satu batang D25 setiap 100 mm; 2D25-100 = dua batang diikat; 2 kaki D19-100 = kaki sengkang per web."),
             ("Prosedur geser", "Box segmental, AASHTO LRFD 2020 Ps. 5.12.5.3.8" if rules.procedure == "segmental" else "Umum, AASHTO LRFD 2020 Ps. 5.7.3"),
             ("Faktor reduksi", f"Lentur {rules.flexure_phi:g}, geser dan torsi {rules.shear_phi:g}, Ekstrem {rules.extreme_phi:g}".replace(".", ",")),
             ("Mutu", f"Tulangan f_y {rules.fy:g} MPa, beton f'c {d.materials.box.fc:g} MPa, strand f_pu {d.materials.strand.fpu:g} MPa".replace(".", ",")),
             ("Gaya terfaktor", "Bersamaan dari kombinasi yang sama. Prategang primer tidak ikut, karena tendonnya dihitung sebagai tahanan.")]
    for a, b in lines:
        row = []
        for text, font in ((a, _BOLD), (b, None)):
            cell = WriteOnlyCell(sheet, value=text or None)
            if text:
                cell.data_type, cell.alignment = "s", Alignment(wrap_text=True, vertical="top")
            if font:
                cell.font = font
            row.append(cell)
        sheet.append(row)


def workbook(design: RebarDesign, titles: dict[str, str], name: str = "", origin: str = "") -> bytes:
    """``titles``: sebutan setiap model menurut kuncinya."""
    book = Workbook(write_only=True)
    _segments(book, design)
    _needs(book, design, titles)
    _checks(book, design, titles)
    _runs(book, design.cuts, titles)
    _about(book, design, name, origin)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
