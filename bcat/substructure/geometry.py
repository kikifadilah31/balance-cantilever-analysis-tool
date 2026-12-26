"""Ukuran turunan pier yang dipakai model dan gambarnya."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from bcat.project import edit
from bcat.project.model import MainPier, Project, TransitionPier
from bcat.segmentation.layout import bearing_station

NEAR = 1e-3                       # m; titik yang lebih rapat dari ini dianggap satu
BEARING = 0.7                     # m; panjang bearing di gambar, karena ukurannya tidak diisi


def on_bearings(pier: MainPier | TransitionPier) -> bool:
    return isinstance(pier, TransitionPier) or pier.kind == "bearing"


def pierhead_points(pier: TransitionPier) -> list[float]:
    """y setiap node pierhead dari y terbesar: kedua ujung, as dan muka kolom, bearing, dan tambahannya."""
    cap, column = pier.pierhead, pier.column
    if cap is None or column is None:
        return []
    faces = (pier.column_y - column.width / 2, pier.column_y + column.width / 2)
    wanted = [cap.y_max, cap.y_min, pier.column_y, *(b.y for b in pier.bearings), *cap.nodes, *faces]
    out: list[float] = []
    for y in sorted((y for y in wanted if cap.y_min - NEAR <= y <= cap.y_max + NEAR), reverse=True):
        if not out or out[-1] - y > NEAR:
            out.append(y)
    return out


# --- tampak samping ---------------------------------------------------------------------

@dataclass(frozen=True)
class SidePart:
    """Satu bagian pier dilihat dari samping, m. ``along`` dari stasiun pier, positif ke stasiun naik.
    ``drop``: sisi atas dan sisi bawahnya, diukur ke bawah dari sisi bawah box."""
    kind: Literal["bearing", "pierhead", "column"]
    along: tuple[float, float]
    drop: tuple[float, float]


@dataclass(frozen=True)
class PierSide:
    """Bentuk samping satu pier, dari atas ke bawah. Semua gambar pier memakainya.

    Ukuran yang belum diisi memakai isi awalnya, supaya tipenya tetap terlihat; ``missing``
    menyebutkan yang belum diisi itu."""
    pier: MainPier | TransitionPier
    parts: tuple[SidePart, ...]
    missing: str = ""

    @property
    def columns(self) -> list[SidePart]:
        return [p for p in self.parts if p.kind == "column"]

    @property
    def axes(self) -> list[float]:
        """Letak as setiap kaki dari stasiun pier."""
        return [sum(p.along) / 2 for p in self.columns]

    @property
    def height(self) -> float:
        """Dari sisi bawah box ke dasar pier."""
        return self.parts[-1].drop[1]


def _complete(project: Project, index: int) -> tuple[MainPier | TransitionPier, str]:
    """Pier dengan isi awal untuk ukuran yang masih kosong, dan sebutan yang kosong itu."""
    pier = project.piers[index]
    if pier.column is None:
        missing = "ukuran belum diisi"
    elif isinstance(pier, MainPier) and pier.kind == "twin_wall" and pier.leg_spacing is None:
        missing = "as ke as kaki belum diisi"
    else:
        return pier, ""
    piers = list(project.piers)
    piers[index] = pier.model_copy(deep=True)
    edit.start_pier(project.model_copy(update=dict(piers=piers)), index)
    return piers[index], missing


def pier_side(project: Project, index: int) -> PierSide:
    pier, missing = _complete(project, index)
    column, parts, drop = pier.column, [], 0.0
    if isinstance(pier, MainPier):
        half = pier.leg_spacing / 2 if pier.kind == "twin_wall" else 0.0
        axes, cap = [-half, half] if half else [0.0], None
    else:
        axes, cap = [0.0], pier.pierhead
    if on_bearings(pier):
        line = bearing_station(project, index) - pier.station
        parts.append(SidePart("bearing", (line - BEARING / 2, line + BEARING / 2), (0.0, pier.bearing_height)))
        drop = pier.bearing_height
    if cap:
        parts.append(SidePart("pierhead", (-cap.length / 2, cap.length / 2), (drop, drop + cap.depth)))
        drop += cap.depth
    parts += [SidePart("column", (a - column.length / 2, a + column.length / 2), (drop, drop + column.height)) for a in axes]
    return PierSide(pier, tuple(parts), missing)
