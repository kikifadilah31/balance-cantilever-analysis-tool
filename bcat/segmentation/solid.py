"""Bagian dek yang solid (tanpa rongga): di kedua ujung box, dan di atas setiap kaki pier utama.

Hanya di sini letaknya dihitung. Penampang, volume, model, dan semua gambar membacanya dari
:class:`bcat.segmentation.profile.DeckSections`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from bcat.project.model import MainPier, Project
from bcat.segmentation.issues import Issue, num, warning
from bcat.segmentation.layout import TOL, Layout, bearing_station

#: Titik yang lebih dekat dari ini ke sambungan atau as pier disatukan dengannya, supaya tidak ada elemen yang sangat pendek.
NEAR = 0.25


@dataclass(frozen=True)
class SolidZone:
    start: float                  # stasiun
    end: float
    pier: int                     # indeks di project.piers

    @property
    def length(self) -> float:
        return self.end - self.start


def pier_axes(pier: MainPier) -> list[float]:
    """Stasiun as setiap kaki; kosong bila jarak kaki Double Pier belum diisi."""
    if pier.kind != "twin_wall":
        return [pier.station]
    half = (pier.leg_spacing or 0.0) / 2
    return [pier.station - half, pier.station + half] if half else []


def solid_length(pier: MainPier) -> float:
    """Panjang solid di setiap kaki: isiannya, atau setebal kakinya bila kosong."""
    return pier.solid if pier.solid is not None else pier.column.length if pier.column else 0.0


def _sgcw_length(layout: Layout, span: int) -> float:
    return math.fsum(b.length for b in layout.blocks if b.kind == "sgcw" and b.span == span)


def _wanted(project: Project, layout: Layout, index: int) -> list[tuple[float, float]]:
    """Letak solid satu pier sebelum disatukan dengan sambungan, dipotong di batas ruasnya."""
    pier = project.piers[index]
    if isinstance(pier, MainPier):
        length, half = solid_length(pier), pier.core_length / 2
        return [(max(at - length / 2, pier.station - half), min(at + length / 2, pier.station + half))
                for at in pier_axes(pier)] if length > TOL else []
    first = index == 0
    length = min(pier.solid, _sgcw_length(layout, 0 if first else len(project.spans) - 1))
    if length <= TOL:
        return []
    return [(layout.deck_start, layout.deck_start + length) if first else (layout.deck_end - length, layout.deck_end)]


def solid_zones(project: Project, layout: Layout) -> list[SolidZone]:
    """Semua bagian solid menurut stasiun naik, tanpa yang bertumpuk."""
    if not layout.blocks:
        return []
    fixed = [s for b in layout.blocks for s in (b.start, b.end)]
    for i, pier in enumerate(project.piers):
        fixed += [bearing_station(project, i), *(pier_axes(pier) if isinstance(pier, MainPier) else [])]

    def snap(station: float) -> float:
        near = min(fixed, key=lambda s: abs(s - station))
        return near if abs(near - station) <= NEAR + TOL else station

    out: list[SolidZone] = []
    for i in range(len(project.piers)):
        for start, end in _wanted(project, layout, i):
            start, end = snap(start), snap(end)
            if out and out[-1].pier == i and start <= out[-1].end + TOL:
                out[-1] = SolidZone(out[-1].start, max(end, out[-1].end), i)
            elif end - start > TOL:
                out.append(SolidZone(start, end, i))
    return out


def solid_issues(project: Project, layout: Layout) -> list[Issue]:
    if not layout.blocks:
        return []
    out, used = [], {z.pier for z in solid_zones(project, layout)}
    for i, pier in enumerate(project.piers):
        if not pier.solid:                        # 0 = tanpa solid, kosong = mengikuti kakinya
            continue
        if isinstance(pier, MainPier):
            axes, half = pier_axes(pier), pier.core_length / 2
            if any(abs(at - pier.station) + pier.solid / 2 > half + TOL for at in axes):
                out.append(warning(pier.id, f"Solid {num(pier.solid)} m di atas kaki keluar dari inti pier table, jadi "
                                            "dipotong di muka intinya."))
            missing = bool(axes) and i not in used
        else:
            limit = _sgcw_length(layout, 0 if i == 0 else len(project.spans) - 1)
            if limit <= TOL:
                out.append(warning(pier.id, f"Solid {num(pier.solid)} m di ujung box tidak dipakai, karena bentang ini "
                                            "tidak punya SGCW."))
                continue
            if pier.solid > limit + TOL:
                out.append(warning(pier.id, f"Solid {num(pier.solid)} m di ujung box lebih panjang dari SGCW {num(limit)} m, "
                                            "jadi dipotong di sambungan closure."))
            missing = i not in used
        if missing:
            out.append(warning(pier.id, f"Solid {num(pier.solid)} m terlalu pendek untuk satu elemen, jadi tidak dipakai."))
    return out
