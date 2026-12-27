"""Tabel Excel dari data proyek: segmen, M_kap, ruas dek, sambungan, tendon, dan stage.

Angkanya ditulis penuh; pembulatan hanya di format selnya. Setiap tabel satu lembar dengan satu
baris judul, supaya bisa langsung disaring atau dirujuk dari lembar lain.
"""

from __future__ import annotations

import io
import math
import re
from collections.abc import Iterable, Mapping, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from bcat import __version__
from bcat.drawing.geometry import BridgeGeometry, edge_r, edge_l
from bcat.project.model import MainPier, segment_name
from bcat.segmentation.check import ArmCheck, block_volume
from bcat.stages.plan import Schedule
from bcat.stages.state import describe
from bcat.tendon.capacity import ArmCapacity
from bcat.tendon.plan import path_length

HEAD = PatternFill("solid", fgColor="1F4E79")
KIND = {"core": "Inti pier table", "end": "SGPT", "segment": "Segmen", "closure": "Closure", "sgcw": "SGCW"}
TENDON = {"cantilever": "Kantilever", "bottom": "Bentang, pelat bawah", "top": "Bentang, pelat atas"}
STRESSED = {"both": "Kedua ujung", "start": "Ujung awal", "end": "Ujung akhir"}
_CONTROL = re.compile(r"[\x00-\x1f]+")

Column = tuple[str, str, float]   # judul, format angka, lebar


def _fill(sheet: Worksheet, columns: Sequence[Column], rows: Iterable[Sequence]) -> None:
    for k, (title, _, width) in enumerate(columns, 1):
        cell = sheet.cell(1, k, title)
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), HEAD
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        sheet.column_dimensions[get_column_letter(k)].width = width
    sheet.row_dimensions[1].height = 32
    for r, row in enumerate(rows, 2):
        for k, (value, (_, style, _)) in enumerate(zip(row, columns, strict=True), 1):
            if value is None:
                continue
            cell = sheet.cell(r, k)
            if isinstance(value, str):            # nama yang diawali "=" bukan rumus
                cell.value, cell.data_type = _CONTROL.sub(" ", value), "s"
            else:
                cell.value, cell.number_format = value, style
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = sheet.dimensions


def _segments(g: BridgeGeometry, arms: Mapping[str, ArmCheck]) -> Iterable[Sequence]:
    for pier in g.project.piers:
        if not isinstance(pier, MainPier) or pier.id not in arms:
            continue
        half = pier.core_length / 2
        for r in arms[pier.id].rows:
            yield (pier.id, segment_name(r.index) if r.index else "SGPT", r.length, pier.station - half - r.s0, pier.station + half + r.s0,
                   r.volume, r.centroid, r.wet_weight, r.capacity_ratio, r.own, r.traveller, r.wet, r.moment,
                   r.casting, r.casting_name or None)


def _capacities(capacities: Mapping[str, ArmCapacity]) -> Iterable[Sequence]:
    for pier, found in capacities.items():
        for j in found.joints:
            yield (pier, j.name if j.index else "SGPT", j.anchored, j.passing, j.depth, j.stage, j.moment, j.capacity,
                   j.reserve, j.top_tension.value, j.top_tension.stage, j.bottom_compression.value,
                   j.bottom_compression.stage)


def _blocks(g: BridgeGeometry) -> Iterable[Sequence]:
    for part in g.blocks:
        b, points = part.block, part.stations
        first, last = (g.sections.in_block(b, s) for s in (b.start, b.end))
        # Per elemen, karena tebal SGCW berubah dan bagian solidnya berhenti di tengah ruas.
        amount = sum(block_volume(g.sections, b, s, e) for s, e in zip(points, points[1:]))
        solid = math.fsum(points[p.last] - points[p.first] for p in part.parts if p.solid)
        yield (b.name, KIND[b.kind], b.start, b.end, b.length, solid or None, first.dims.depth, last.dims.depth,
               first.props.area, last.props.area, amount, amount * g.project.rules.gamma_dry)


def _joints(g: BridgeGeometry) -> Iterable[Sequence]:
    for joint, f in zip(g.joints, g.frames([j.station for j in g.joints])):
        d, p, points = joint.section.dims, joint.section.props, []
        for y, z in (edge_l(joint.section.outer), (0.0, 0.0), edge_r(joint.section.outer)):
            points += [float(v) for v in f.at(0.0, y, f.z + z)]
        yield (joint.name, joint.station, "Solid" if joint.section.solid else "Berongga", d.depth, d.top, d.bottom, d.web, p.area, p.inertia, p.ct, p.cb, *points)


def _tendons(g: BridgeGeometry) -> Iterable[Sequence]:
    m = g.project.materials
    for t, path, _ in g.tendons:
        long = path_length(path)
        strand = m.strand.area * 1e-6 * m.tendon.strands * long * 7850.0
        yield (t.name, TENDON[t.kind], t.group, t.start, t.end, abs(t.y), t.depth, long, m.tendon.strands, strand,
               STRESSED[t.stressing])


def _summary(sheet: Worksheet, g: BridgeGeometry, schedule: Schedule, blocks: list, tendons: list) -> None:
    p = g.project
    rows = [("Proyek", p.info.name or "Tanpa nama", ""), ("Pier", ", ".join(x.id for x in p.piers), ""),
            ("Bentang antar as", " + ".join(f"{b.station - a.station:g}" for a, b in zip(p.piers, p.piers[1:])), "m"),
            ("Panjang dek", g.layout.deck_length, "m"), ("Volume beton dek", sum(b[10] for b in blocks), "m³"),
            ("Berat dek", sum(b[11] for b in blocks), "kN"), ("Jumlah tendon", len(tendons), ""),
            ("Panjang tendon", sum(t[7] for t in tendons), "m"), ("Berat strand", sum(t[9] for t in tendons), "kg"),
            ("Jumlah stage", len(schedule.stages), ""), ("Lama pelaksanaan", schedule.construction_end, "hari"),
            ("Kapasitas traveller", p.traveller.capacity_kn, "kN"),
            ("Berat isi beton basah", p.rules.gamma_wet, "kN/m³"), ("Berat isi beton keras", p.rules.gamma_dry, "kN/m³"),
            ("Dibuat dengan", f"bcat {__version__}", "")]
    _fill(sheet, [("Data", "@", 26), ("Nilai", "#,##0.###", 34), ("Satuan", "@", 10)], rows)
    sheet.auto_filter.ref = None
    for r in range(2, len(rows) + 2):
        sheet.cell(r, 2).alignment = Alignment(horizontal="left", wrap_text=True, vertical="top")
    note = sheet.cell(len(rows) + 3, 1, "Panjang tendon dihitung antar angkur, belum termasuk strand untuk jacking. "
                                        "Volume dek termasuk bagian solid, tetapi belum termasuk blister dan "
                                        "diafragma lain. L dan R menurut gambar "
                                        "penampang, yang dilihat ke arah stasiun turun.")
    note.font = Font(italic=True, color="666666")


def workbook(g: BridgeGeometry, schedule: Schedule, arms: Mapping[str, ArmCheck],
             capacities: Mapping[str, ArmCapacity]) -> bytes:
    """``arms`` dan ``capacities``: cek lengan dan M_kap per ID pier utama."""
    book = Workbook()
    m3, whole, ratio = "0.000", "#,##0", "0.0%"
    summary = book.active
    summary.title = "Ringkasan"
    blocks, tendons = list(_blocks(g)), list(_tendons(g))
    _summary(summary, g, schedule, blocks, tendons)
    for title, columns, rows in (
        ("Segmen", [("Pier", "@", 8), ("Segmen", "@", 10), ("Panjang (m)", m3, 11), ("Stasiun awal DS (m)", m3, 13),
                    ("Stasiun awal US (m)", m3, 13), ("Volume (m³)", m3, 11), ("Titik berat dari awal (m)", m3, 14),
                    ("Berat basah (kN)", "#,##0.0", 12), ("Terhadap kapasitas", ratio, 12),
                    ("Momen berat sendiri (kNm)", whole, 14), ("Momen traveller (kNm)", whole, 12),
                    ("Momen beton basah (kNm)", whole, 12), ("Berat sendiri + traveller (kNm)", whole, 15),
                    ("Terbesar saat pengecoran (kNm)", whole, 15), ("Yang dicor", "@", 13)], _segments(g, arms)),
        ("M_kap", [("Pier", "@", 8), ("Potongan", "@", 10), ("Tendon baru", "0", 10), ("Tendon lewat", "0", 10),
                   ("d_p (m)", m3, 9), ("Tahap yang menentukan", "@", 22), ("Momen (kNm)", whole, 12),
                   ("M_kap (kNm)", whole, 12), ("M_kap / M", m3, 10), ("Serat atas paling tarik (MPa)", "0.00", 14),
                   ("Tahapnya", "@", 22), ("Serat bawah paling tekan (MPa)", "0.00", 14), ("Tahapnya", "@", 22)],
         _capacities(capacities)),
        ("Ruas dek", [("Ruas", "@", 18), ("Jenis", "@", 17), ("Stasiun awal (m)", m3, 12), ("Stasiun akhir (m)", m3, 12),
                      ("Panjang (m)", m3, 11), ("Bagian solid (m)", m3, 11), ("Tinggi awal (m)", m3, 11), ("Tinggi akhir (m)", m3, 11),
                      ("Luas awal (m²)", "0.0000", 11), ("Luas akhir (m²)", "0.0000", 11), ("Volume (m³)", m3, 11),
                      ("Berat keras (kN)", "#,##0.0", 12)], blocks),
        ("Sambungan", [("Sambungan", "@", 30), ("Stasiun (m)", m3, 11), ("Penampang", "@", 11), ("Tinggi (m)", m3, 10), ("Pelat atas (m)", m3, 10),
                       ("Pelat bawah (m)", m3, 10), ("Web (m)", m3, 10), ("Luas (m²)", "0.0000", 10),
                       ("Inersia (m⁴)", "0.0000", 10), ("Ke serat atas (m)", "0.0000", 10),
                       ("Ke serat bawah (m)", "0.0000", 10),
                       *((f"{where} {axis} (m)", m3, 11) for where in ("Tepi L", "As", "Tepi R") for axis in "XYZ")],
         _joints(g)),
        ("Tendon", [("Tendon", "@", 24), ("Jenis", "@", 21), ("Group beban", "@", 19), ("Stasiun awal (m)", m3, 11),
                    ("Stasiun akhir (m)", m3, 11), ("Jarak dari as box (m)", m3, 11), ("Dari muka pelat (m)", m3, 11),
                    ("Panjang (m)", m3, 11), ("Strand", "0", 8), ("Berat strand (kg)", "#,##0.0", 11), ("Ditarik dari", "@", 13)], tendons),
        ("Stage", [("Stage", "@", 30), ("Hari mulai", "0.##", 10), ("Lama (hari)", "0.##", 10), ("Pekerjaan", "@", 80)],
         [(s.name, s.day, s.duration, describe(g.project, s.events)) for s in schedule.stages]),
    ):
        sheet = book.create_sheet(title)
        _fill(sheet, columns, rows)
        sheet.page_setup.orientation, sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = "landscape", 1, 0
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.print_title_rows = "1:1"
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()
