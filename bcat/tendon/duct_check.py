"""Cek ducting: jarak antar-ducting dan selimut ke muka beton.

Jarak antar-ducting diperiksa di sepanjang tendon. Selimut hanya di bagian lurus, karena di
segmen angkur tendon keluar ke blister, yang bukan bagian dari penampang box.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

import numpy as np
import shapely

from bcat.project.model import Project
from bcat.segmentation.issues import Issue, num
from bcat.segmentation.layout import TOL, Layout
from bcat.segmentation.profile import DeckSections, Section
from bcat.tendon.plan import DeckTendon

STEPS = 10                        # bagian yang diperiksa di antara dua node


@dataclass(frozen=True)
class DuctIssue(Issue):
    """Temuan ducting beserta tempatnya, supaya bisa ditandai di gambar."""
    station: float
    tendons: tuple[str, ...]                      # nama satu tendon, atau dua yang terlalu dekat
    side: Literal["before", "after"] = "after"    # ruas yang diperiksa bila tepat di sambungan


def nearest(dy: np.ndarray, dz: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Jarak terkecil dua tendon di setiap ruas antara dua titik, dan letaknya di ruas itu (0 sampai 1).

    Selisih letaknya dianggap lurus di antara dua titik, jadi tendon yang bersilangan di antara
    keduanya tetap tertangkap. Ruas terakhir hanya titik ujungnya. Tak hingga bila salah satu
    tendon tidak ada di titik itu."""
    ey, ez = (np.diff(d, axis=-1, append=d[..., -1:]) for d in (dy, dz))
    ey, ez = np.where(np.isnan(ey) | np.isnan(ez), 0.0, (ey, ez))
    length = ey * ey + ez * ez
    t = np.clip(-(dy * ey + dz * ez) / np.where(length > 0, length, 1.0), 0.0, 1.0)
    gap = np.hypot(dy + t * ey, dz + t * ez)
    return np.where(np.isnan(gap), np.inf, gap), t


def _place(layout: Layout, station: float) -> str:
    block = next(b for b in layout.blocks if b.start - TOL <= station <= b.end + TOL)
    return f"{block.name.split('_', 1)[1]} (stasiun {num(station, 2)})"


def _cm(value: float) -> str:
    return f"{num(value * 100, 1)} cm"


def _spacing(project: Project, layout: Layout, tendons: list[DeckTendon], paths: Mapping[str, np.ndarray],
             stations: np.ndarray) -> list[DuctIssue]:
    duct, clear = project.materials.tendon.duct, project.ducts.spacing
    s = np.unique(np.concatenate([np.linspace(a, b, STEPS, endpoint=False)
                                  for a, b in zip(stations, stations[1:])] + [stations[-1:]]))
    points = np.full((len(tendons), len(s), 2), np.nan)
    for t, tendon in enumerate(tendons):
        path = paths[tendon.name]
        on = (s >= tendon.start - TOL) & (s <= tendon.end + TOL)
        for k in (0, 1):
            points[t, on, k] = np.interp(s[on], path[:, 0], path[:, k + 1])
    worst: dict[tuple[str, str], tuple[float, float, tuple[str, str]]] = {}
    for i in range(len(tendons) - 1):
        gaps, along = nearest(*np.moveaxis(points[i + 1:] - points[i], 2, 0))
        at = gaps.argmin(axis=1)
        for j, k in enumerate(at):
            gap = float(gaps[j, k])
            if gap < duct + clear - 1e-6:
                key = tendons[i].label, tendons[i + 1 + j].label
                if gap < worst.get(key, (np.inf,))[0]:
                    station = float(s[k] + along[j, k] * (s[min(k + 1, len(s) - 1)] - s[k]))
                    worst[key] = gap, station, (tendons[i].name, tendons[i + 1 + j].name)
    out = []
    for (a, b), (gap, station, names) in worst.items():
        pair = f"{a} kiri dan kanan" if a == b else f"{a} dan {b}"
        if gap < duct - 1e-6:
            out.append(DuctIssue("error", pair, f"Ducting bertabrakan di {_place(layout, station)}: jarak as {_cm(gap)}, "
                                                f"diameter {_cm(duct)}.", station, names))
        else:
            out.append(DuctIssue("warning", pair, f"Jarak bersih ducting {_cm(gap - duct)} di {_place(layout, station)}, "
                                                  f"kurang dari {_cm(clear)}.", station, names))
    return out


def _sections(sections: DeckSections, station: float) -> dict[Literal["before", "after"], Section]:
    before, after = sections.at(station, "before"), sections.at(station)
    return {"after": after} if before is after else {"before": before, "after": after}


def _cover(project: Project, sections: DeckSections, tendons: list[DeckTendon],
           paths: Mapping[str, np.ndarray], stations: np.ndarray) -> list[DuctIssue]:
    radius, cover = project.materials.tendon.duct / 2, project.ducts.cover
    worst: dict[str, tuple[float, float, str, Literal["before", "after"]]] = {}
    for station in map(float, stations):
        here = [t for t in tendons if t.straight[0] - TOL <= station <= t.straight[1] + TOL]
        if not here:
            continue
        points = shapely.points([[np.interp(station, paths[t.name][:, 0], paths[t.name][:, k]) for k in (1, 2)]
                                 for t in here])
        for side, section in _sections(sections, station).items():
            box = shapely.Polygon(section.outer, section.rings[1:])
            depth = shapely.distance(points, box.boundary)
            depth = np.where(shapely.contains(box, points), depth, -depth) - radius
            for t, d in zip(here, depth):
                if d < cover - 1e-6 and d < worst.get(t.label, (np.inf,))[0]:
                    worst[t.label] = float(d), station, t.name, side
    out = []
    for label, (d, station, name, side) in worst.items():
        place = _place(sections.layout, station)
        level, text = (("error", f"Tepi ducting {_cm(-d)} di luar beton di {place}.") if d < 0 else
                       ("warning", f"Selimut ducting {_cm(d)} di {place}, kurang dari {_cm(cover)}."))
        out.append(DuctIssue(level, label, text, station, (name,), side))
    return out


def duct_issues(project: Project, sections: DeckSections, tendons: list[DeckTendon],
                paths: Mapping[str, np.ndarray], stations: list[float]) -> list[DuctIssue]:
    """Satu temuan untuk setiap tendon atau pasangan tendon, di tempat terburuknya."""
    if not tendons:
        return []
    s = np.asarray(stations, dtype=float)
    return (_spacing(project, sections.layout, tendons, paths, s)
            + _cover(project, sections, tendons, paths, s))
