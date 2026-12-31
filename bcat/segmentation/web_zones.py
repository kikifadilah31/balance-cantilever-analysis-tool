"""Ruas tebal web yang bisa diubah: satu nilai tebal, dan semua tempatnya di isian halaman Penampang.

Pembagian ruasnya mengikuti isian pengguna. Pier table tidak termasuk; bila tebalnya diisi bersama segmen di sebelahnya,
isian itu dipisah dulu tanpa mengubah bentuknya. Segmen peralihan ikut kedua ruas di sebelahnya, dan pier atau bentang yang
isiannya sama tetap sama.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, NamedTuple

import numpy as np

from bcat.project.model import (MainPier, Project, SegmentThickness, Span, Thickness, ThicknessByDistance, ThicknessBySegment,
                                ThicknessPoint, segment_name)
from bcat.segmentation.issues import num
from bcat.segmentation.layout import TOL, Layout, build_layout
from bcat.segmentation.profile import DeckSections

_SAME = 1e-9
_DEFAULT = -1                     # nomor isian "segmen lain"


class _Place(NamedTuple):
    """Satu isian tebal web di data proyek."""
    owner: Literal["pier", "span"]
    index: int                    # di project.piers atau project.spans
    entry: int                    # nomor baris isiannya, atau _DEFAULT
    field: Literal["start", "end", "thickness", "default"]


@dataclass(frozen=True)
class WebZone:
    """Satu tebal web yang berlaku di satu ruas."""
    name: str
    now: float                    # m
    places: tuple[_Place, ...]


def _table_edge(project: Project, layout: Layout, pier: int) -> float:
    """Jarak dari as pier ke ujung pier table."""
    at = project.piers[pier].station
    return max(abs(s - at) for b in layout.blocks if b.pier == pier and b.index == 0 and b.kind in ("core", "end") for s in (b.start, b.end))


def _split_segments(rule: ThicknessBySegment) -> ThicknessBySegment:
    """Isian yang sama dengan pier table di barisnya sendiri."""
    rows, table = [], rule.at(0.0, 0, 0.0)
    for s in rule.segments:
        if s.first:
            rows.append(s)
        elif s.end is not None:                   # pier table yang tebalnya berubah tidak disentuh
            return rule
        elif s.last:
            rows.append(SegmentThickness(first=1, last=s.last, start=s.start))
    return ThicknessBySegment(default=rule.default, segments=[SegmentThickness(first=0, last=0, start=table), *rows])


def _split_points(rule: ThicknessByDistance, edge: float, first: float) -> ThicknessByDistance:
    """Isian yang sama dengan satu titik di ujung pier table. ``first``: ujung segmen pertama, dipakai bila di luar pier table
    tidak ada titik lagi."""
    points = list(rule.points)
    if not any(abs(p.distance - edge) <= TOL for p in points):
        points.append(ThicknessPoint(distance=edge, thickness=rule.at(edge)))
    if not any(p.distance > edge + TOL for p in points):
        points.append(ThicknessPoint(distance=first, thickness=rule.at(first)))
    return ThicknessByDistance(points=sorted(points, key=lambda p: p.distance))


def split_at_tables(project: Project, layout: Layout) -> Project:
    """Salinan proyek yang tebal web pier table-nya punya isian sendiri. Bentuknya sama."""
    out = project.model_copy(deep=True)
    for i, pier in enumerate(out.piers):
        if not isinstance(pier, MainPier) or not pier.segments:
            continue
        rule = pier.profile.web
        if isinstance(rule, ThicknessBySegment):
            pier.profile.web = _split_segments(rule)
        else:
            edge = _table_edge(project, layout, i)
            pier.profile.web = _split_points(rule, edge, edge + pier.segments[0])
    return out


def _spread(indices: Sequence[int]) -> str:
    """``SG01–SG04`` atau ``SG03, SG07–SG08``."""
    runs: list[list[int]] = []
    for k in sorted(indices):
        if runs and k == runs[-1][1] + 1:
            runs[-1][1] = k
        else:
            runs.append([k, k])
    return ", ".join(segment_name(a) if a == b else f"{segment_name(a)}–{segment_name(b)}" for a, b in runs)


def _by_segment(rule: ThicknessBySegment, count: int) -> list[tuple[str, float, list[tuple[int, str]]]]:
    """Nama ruas, tebal, dan tempatnya di isian itu, dari pier ke ujung lengan."""
    owner = {k: next((j for j, s in enumerate(rule.segments) if s.first <= k <= s.last), _DEFAULT) for k in range(count + 1)}
    moving = {j for j, s in enumerate(rule.segments) if s.end is not None}
    zones: dict[object, tuple[list[int], float, list[tuple[int, str]]]] = {}
    for k in range(1, count + 1):
        if (j := owner[k]) not in moving:
            value, field = (rule.default, "default") if j == _DEFAULT else (rule.segments[j].start, "start")
            zones.setdefault(j, ([], value, [(j, field)]))[0].append(k)
    names = {key: _spread(covered) for key, (covered, *_) in zones.items()}
    for k in range(1, count + 1):
        if (j := owner[k]) not in moving:
            continue
        row = rule.segments[j]
        for beside, value, field in ((k - 1, row.start, "start"), (k + 1, row.end, "end")):
            if beside == 0:                       # menempel ke pier table
                if abs(value - rule.at(0.0, 0, 1.0)) <= _SAME:
                    continue
            elif beside <= count:
                near = owner[beside]
                if near in zones and abs(zones[near][1] - value) <= _SAME:
                    zones[near][2].append((j, field))
                    continue
                if near in moving and field == "start" and (key := ("end", near)) in zones and abs(zones[key][1] - value) <= _SAME:
                    zones[key][2].append((j, field))
                    names[key] = f"batas {segment_name(beside)} dan {segment_name(k)}"
                    continue
            zones[field, j] = ([k], value, [(j, field)])
            names[field, j] = f"{segment_name(k)}, sisi {'pier' if field == 'start' else 'ujung lengan'}"
    order = sorted(zones, key=lambda key: (min(zones[key][0]), str(key)))
    return [(names[key], zones[key][1], zones[key][2]) for key in order]


def _by_distance(rule: ThicknessByDistance, beyond: float) -> list[tuple[str, float, list[tuple[int, str]]]]:
    """Setiap titik yang lebih jauh dari ``beyond`` adalah satu ruas."""
    free = [k for k, p in enumerate(rule.points) if p.distance > beyond + TOL]
    out = []
    for k in free:
        at = num(rule.points[k].distance)
        name = f"sampai {at} m" if k == 0 else f"mulai {at} m" if k == len(rule.points) - 1 else f"di {at} m"
        out.append((name, rule.points[k].thickness, [(k, "thickness")]))
    return out


def web_text(value: float) -> str:
    """Tebal web untuk dibaca: dua angka di belakang koma, atau tiga bila kelipatannya lebih kecil."""
    return f"{value:.{2 if abs(value * 100 - round(value * 100)) < 1e-6 else 3}f}".replace(".", ",")


def web_zones(project: Project, layout: Layout) -> tuple[WebZone, ...]:
    """Ruas di seluruh jembatan. ``project`` dari :func:`split_at_tables`."""
    found: list[tuple[str, float, list[_Place]]] = []

    def gather(owner: Literal["pier", "span"], rules: list[tuple[int, str, object, Thickness, list]], kind: str) -> None:
        for alike in dict.fromkeys(repr(mark) for _, _, mark, *_ in rules):                # isian yang sama tetap sama
            same = [r for r in rules if repr(r[2]) == alike]
            names = ", ".join(r[1] for r in same)
            for name, value, places in same[0][4]:
                found.append((f"{names} {kind}{name}", value, [_Place(owner, i, j, field) for i, *_ in same for j, field in places]))

    piers = [(i, p.id, (p.profile.web, len(p.segments)), p.profile.web, _by_segment(p.profile.web, len(p.segments))
              if isinstance(p.profile.web, ThicknessBySegment) else _by_distance(p.profile.web, _table_edge(project, layout, i)))
             for i, p in enumerate(project.piers) if isinstance(p, MainPier) and p.segments]
    gather("pier", piers, "")
    spans = [(i, f"S{i + 1:02d}", s.sgcw_web, s.sgcw_web, _by_distance(s.sgcw_web, -1.0))
             for i, s in enumerate(project.spans) if s.sgcw_web is not None and any(b.kind == "sgcw" and b.span == i for b in layout.blocks)]
    gather("span", spans, "SGCW ")
    return tuple(WebZone(name, value, tuple(places)) for name, value, places in found)


def _rule(project: Project, place: _Place) -> Thickness:
    owner = project.piers[place.index] if place.owner == "pier" else project.spans[place.index]
    return owner.sgcw_web if isinstance(owner, Span) else owner.profile.web


def set_webs(project: Project, zones: Sequence[WebZone], values: Sequence[float]) -> None:
    """Tulis tebal setiap ruas ke isiannya. ``project`` dari :func:`split_at_tables`."""
    for zone, value in zip(zones, values, strict=True):
        for place in zone.places:
            rule = _rule(project, place)
            row = rule if place.entry == _DEFAULT else rule.segments[place.entry] if isinstance(rule, ThicknessBySegment) else rule.points[place.entry]
            setattr(row, place.field, value)


def web_thickness(sections: DeckSections, station: float, side: Literal["before", "after"]) -> float:
    """Tebal web tegak lurus di satu stasiun; ``side`` memilih sisi sambungannya."""
    hits = [b for b in sections.layout.blocks if b.start - TOL <= station <= b.end + TOL]
    return sections.dims_in_block(hits[0] if side == "before" else hits[-1], station).web


def web_shares(project: Project, zones: Sequence[WebZone], places: Sequence[tuple[float, Literal["before", "after"]]]) -> np.ndarray:
    """``[tempat, ruas]``: bagian setiap ruas di tebal web satu tempat. Nol semua = tebalnya tidak bisa diubah di sini."""
    def read(values: Sequence[float]) -> np.ndarray:
        trial = project.model_copy(deep=True)
        set_webs(trial, zones, values)
        sections = DeckSections(trial, layout)
        return np.array([web_thickness(sections, *place) for place in places])

    layout, now = build_layout(project), [z.now for z in zones]
    first = read(now)
    out = [(read([v + 0.1 * (k == j) for k, v in enumerate(now)]) - first) / 0.1 for j in range(len(zones))]
    return np.round(np.array(out).reshape(len(zones), len(places)).T, 9)
