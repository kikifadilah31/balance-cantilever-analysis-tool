"""Daftar kelompok gambar dan cara membuatnya."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Callable
from typing import NamedTuple

from bcat.drawing.plates import general, piers, rebar, segments, stages, tendons
from bcat.drawing.plates.board import Kop, PlateSet, Spec, pdf
from bcat.drawing.plates.parts import Source
from bcat.project.model import ReportSettings


class Group(NamedTuple):
    title: str
    code: str                     # di nomor gambar
    about: str
    build: Callable[[Source], list[Spec]]


GROUPS: dict[str, Group] = {
    "umum": Group("Umum", "UM", "Tampak memanjang, denah, dan penampang tipikal", general.specs),
    "segmentasi": Group("Segmentasi", "SG", "Lengan setiap pier, SGCW, closure, dan penampang di setiap sambungan", segments.specs),
    "tahapan": Group("Tahapan", "TH", "Gambar setiap langkah pelaksanaan dan jadwal construction stage", stages.specs),
    "tendon": Group("Tendon", "TD", "Skematik, daftar tendon, letak ducting, dan koordinat di setiap sambungan", tendons.specs),
    "tulangan": Group("Tulangan box", "TL", "Potongan dan tampak web setiap segmen, daftar tulangan, dan rekapitulasinya", rebar.specs),
    "pier": Group("Pier dan bearing", "PR", "Ukuran kolom dan pierhead, letak dan tipe bearing", piers.specs),
}


def plate_set(source: Source, key: str, settings: ReportSettings) -> PlateSet:
    """``settings``: isian kop terbaru; bisa lebih baru dari proyek di ``source``, karena mengubahnya tidak menghitung ulang."""
    group = GROUPS[key]
    return PlateSet(key, group.title, Kop.of(source.project.info, settings, group.code), tuple(group.build(source)))


def archive(sets: list[PlateSet], stem: str, report: Callable[[float], None] | None = None) -> bytes:
    """DXF dan PDF semua kelompok dalam satu ZIP."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for k, s in enumerate(sets):
            def inside(part: float, k: int = k) -> None:
                if report:
                    report((k + part) / len(sets))
            z.writestr(f"{stem}_gambar_{s.key}.dxf", s.dxf())
            z.writestr(f"{stem}_gambar_{s.key}.pdf", pdf([s], inside))
    return out.getvalue()
