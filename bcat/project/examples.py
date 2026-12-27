"""Kumpulan proyek contoh di menu "Buka proyek contoh".

Yang pertama :func:`~bcat.project.example.example_project`, dari proyek acuan. Lainnya disusun dengan langkah yang sama
seperti di aplikasi: susun dari panjang bentang, lalu segmen dan tendon kantilever dari usulan. Jumlah tendon bentang
ditetapkan sesudah dianalisis di Civil NX.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from bcat.project import edit
from bcat.project.example import example_project
from bcat.project.model import (DECK_END, Alignment, Column, CrossfallPoint, HorizontalElement, LegacySection, Project,
                                PscSection, Section, SpanTendon, VerticalPoint)
from bcat.segmentation.layout import build_layout
from bcat.segmentation.propose import propose as propose_segments
from bcat.tendon.propose import propose as propose_tendons


ROW = 12                          # pasang tendon bawah dalam satu baris
#: Tegangan tarik terhadap f_pu. Dengan 0,75 tegangan di angkur tendon bentang samping sedikit melewati 0,70 f_pu sesudah dikunci.
JACKING = 0.735


@dataclass(frozen=True)
class Example:
    key: str
    title: str
    about: str                                    # yang membedakannya dari contoh lain
    build: Callable[[], Project]


@dataclass(frozen=True)
class _Pier:
    kind: str
    height: float
    length: float = 3.0                           # searah jembatan; Double Pier: satu kaki
    leg_spacing: float | None = None
    start_day: float = 0.0
    width: float = 5.0
    wall: float | None = None


def _middle_tendons(count: int, last: int, near: float) -> list[SpanTendon]:
    """``count`` pasang di pelat bawah bentang tengah, dari yang terpendek. Yang melebihi satu baris di atasnya, di dekat web."""
    above = max(0, count - ROW)
    places = [(k, 0.3) for k in range(above)] + [(k, 0.15) for k in range(count - above)]
    return [SpanTendon(start=(name := f"SG{last - 1 - i:02d}"), end=name, y=round(near - 0.2 * k, 1), z=z, anchor_y=near - 0.102,
                       anchor_z=0.75) for i, (k, z) in enumerate(places)]


def _side_tendons(bottom: int, top: int, last: int, near: float) -> list[SpanTendon]:
    """Bentang samping pertama: ``bottom`` pasang di pelat bawah dan ``top`` pasang di pelat atas."""
    out = [SpanTendon(start=DECK_END, end=f"SG{last - 1 - i:02d}", y=round(near - 0.2 * i, 1), z=0.15, anchor_y=near - 0.102,
                      anchor_z=0.75) for i in range(bottom)]
    return out + [SpanTendon(slab="top", start=DECK_END, end=f"SG{last - i:02d}", y=round(near - 0.2 * (i + 1), 1), z=0.2)
                  for i in range(top)]


def _bridge(name: str, notes: str, spans: Sequence[float], piers: Sequence[_Pier], *, depth: tuple[float, float, float],
            traveller: float, ends: float, middle: int, side: tuple[int, int], sgcw: int,
            alignment: Alignment | None = None, section: Section | None = None, near: float = 2.5, reserve: float = 1.15) -> Project:
    """``depth``: tinggi box di pier dan di ujung lengan, lalu tebal pelat bawah di pier. ``ends``: tinggi kolom Side Pier.
    ``middle`` dan ``side``: pasang tendon di setiap bentang tengah dan samping (bawah, atas). ``near``: y ducting terdekat ke web.
    ``reserve``: M_kap / M selama kantilever; dinaikkan bila serat atas di pier masih tertarik melewati batas saat layan."""
    p = Project()
    p.info.name, p.info.notes, p.traveller.capacity = name, notes, traveller
    p.materials.strand.jacking_ratio, p.tendon_rules.reserve = JACKING, reserve
    p.prestress.tension_limit = 0.0               # desain yang dianalisis di Civil NX memakai batas tanpa tarik
    if section is not None:
        p.section = section
    edit.build_from_spans(p, spans)
    p.alignment = alignment or Alignment()
    for i, given in enumerate(piers, 1):
        pier = p.piers[i]
        pier.profile.depth_pier, pier.profile.depth_tip, pier.profile.bottom_pier = depth
        pier.column = Column(length=given.length, width=given.width, height=given.height, wall=given.wall)
        pier.start_day, pier.leg_spacing = given.start_day, given.leg_spacing
        edit.set_pier_kind(p, i, given.kind)
        edit.set_segments(pier, propose_segments(p, pier.id).options[0].lengths)
    last = len(p.spans) - 1
    for i in (0, last + 1):
        edit.start_pier(p, i)
        p.piers[i].column.height = ends
    for i in (0, last):
        edit.divide_sgcw(p, i, build_layout(p).spans[i].sgcw, sgcw)
    edit.start_loads(p)
    for i in range(1, last):
        p.spans[i].tendons = _middle_tendons(middle, min(len(p.piers[k].segments) for k in (i, i + 1)), near)
    p.spans[0].tendons = _side_tendons(*side, len(p.piers[1].segments), near)
    edit.mirror_span_tendons(p, 0)
    for pier in p.piers[1:-1]:
        pier.cantilever = list(propose_tendons(p, pier.id).chosen.tendons)
    return Project.model_validate(p.model_dump())


def _two_spans() -> Project:
    return _bridge("Contoh 2 bentang", "65 + 65 m, satu kolom tunggal, alinyemen lurus.", (65, 65), [_Pier("single_column", 18.0)],
                   depth=(6.0, 3.0, 0.9), traveller=160, ends=9.0, middle=0, side=(4, 2), sgcw=4)


def _on_bearings() -> Project:
    crest = Alignment(vertical=[VerticalPoint(station=0, elevation=0), VerticalPoint(station=110, elevation=3.3, curve_length=160),
                                VerticalPoint(station=220, elevation=0)],
                      crossfall=[CrossfallPoint(station=0, left=-2, right=-2)])
    return _bridge("Contoh pier dengan bearing", "60 + 100 + 60 m di lengkung vertikal. Dek menumpu pada bearing, dengan fiksasi sementara "
                   "selama kantilever.", (60, 100, 60), [_Pier("bearing", 14.0, 3.5), _Pier("bearing", 14.0, 3.5)],
                   depth=(5.0, 2.6, 0.75), traveller=140, ends=11.0, middle=8, side=(5, 2), sgcw=2, alignment=crest)


def _in_a_curve() -> Project:
    curve = Alignment(start_station=0, start_heading=-13.6, horizontal=[
        HorizontalElement(kind="Clothoid", length=50, radius_end=-400), HorizontalElement(kind="Arc", length=140, radius_start=-400),
        HorizontalElement(kind="Clothoid", length=50, radius_start=-400)],
        crossfall=[CrossfallPoint(station=0, left=2, right=-2), CrossfallPoint(station=50, left=4, right=-4),
                   CrossfallPoint(station=190, left=4, right=-4), CrossfallPoint(station=240, left=2, right=-2)])
    return _bridge("Contoh di tikungan", "65 + 110 + 65 m di busur R 400 m dengan spiral dan superelevasi 4%.", (65, 110, 65),
                   [_Pier("single_column", 25.0), _Pier("single_column", 28.0)], depth=(5.5, 2.8, 0.8), traveller=140, ends=12.0,
                   middle=9, side=(3, 2), sgcw=2, alignment=curve, reserve=1.45)


def _wide_deck() -> Project:
    wide = LegacySection(params=LegacySection().params | {"L1": 3.25, "L2": 3.25, "S1_TOP": 8.5, "S1_BOT": 8.5, "t3": 0.5})
    return _bridge("Contoh dek lebar", "70 + 115 + 70 m, dek 15 m untuk empat lajur, kolom tunggal berongga.", (70, 115, 70),
                   [_Pier("single_column", 30.0, 4.0, width=7.0, wall=0.6)] * 2, depth=(6.5, 3.0, 1.0), traveller=200, ends=15.0, middle=11,
                   side=(5, 2), sgcw=3, section=wide, near=3.6, reserve=1.5)


def _long_span() -> Project:
    return _bridge("Contoh bentang panjang", "100 + 176 + 100 m dengan Double Pier setinggi 40 m.", (100, 176, 100),
                   [_Pier("twin_wall", 40.0, 2.0, 6.0), _Pier("twin_wall", 40.0, 2.0, 6.0)], depth=(10.0, 3.6, 1.4), traveller=250,
                   ends=25.0, middle=14, side=(5, 2), sgcw=3)


def _four_spans() -> Project:
    return _bridge("Contoh 4 bentang PSC-1CELL", "60 + 90 + 90 + 60 m, dek 12 m dengan penampang MIDAS PSC-1CELL.", (60, 90, 90, 60),
                   [_Pier("single_column", 30.0, 2.5), _Pier("single_column", 38.0, 2.5), _Pier("single_column", 32.0, 2.5)], depth=(5.0, 2.7, 0.75),
                   traveller=140, ends=18.0, middle=8, side=(4, 1), sgcw=4, section=PscSection(), reserve=1.4)


def _five_spans() -> Project:
    return _bridge("Contoh 5 bentang", "75 + 3 x 120 + 75 m. Dua pier di tengah menyatu dengan dek, yang di pinggir memakai bearing, dan "
                   "P4 serta P5 mulai 17 hari lebih lambat.", (75, 120, 120, 120, 75),
                   [_Pier("bearing", 12.0, 3.5), _Pier("twin_wall", 25.0, 1.5, 5.5), _Pier("twin_wall", 25.0, 1.5, 5.5, 17.0),
                    _Pier("bearing", 12.0, 3.5, None, 17.0)], depth=(6.0, 3.0, 0.9), traveller=160, ends=9.0, middle=10,
                   side=(5, 2), sgcw=4)


EXAMPLES = (
    Example("acuan", "3 bentang, 75 + 120 + 75 m", "Double Pier, sebagian di busur R 768 m. Proyek acuan aplikasi ini.", example_project),
    Example("dua", "2 bentang, 65 + 65 m", "Satu kolom tunggal, lurus. Paling ringan untuk dicoba.", _two_spans),
    Example("bearing", "3 bentang, 60 + 100 + 60 m", "Pier dengan bearing dan fiksasi sementara, di lengkung vertikal.", _on_bearings),
    Example("tikungan", "3 bentang, 65 + 110 + 65 m", "Di tikungan R 400 m dengan spiral dan superelevasi 4%.", _in_a_curve),
    Example("lebar", "3 bentang, 70 + 115 + 70 m", "Dek lebar 15 m untuk empat lajur, kolom tunggal berongga.", _wide_deck),
    Example("panjang", "3 bentang, 100 + 176 + 100 m", "Bentang panjang dengan Double Pier setinggi 40 m.", _long_span),
    Example("empat", "4 bentang, 60 + 90 + 90 + 60 m", "Dek 12 m dengan penampang PSC-1CELL, kolom tunggal.", _four_spans),
    Example("lima", "5 bentang, 75 + 3 × 120 + 75 m", "Double Pier dan pier dengan bearing, jadwalnya bergeser 17 hari.", _five_spans),
)
