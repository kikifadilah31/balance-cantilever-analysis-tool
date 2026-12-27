"""Letak titik dek di alinyemen horizontal dan vertikal, memakai mesin generator lama."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from bcat.box.alignment_logic import generate_layout_from_stations
from bcat.box.vertical_alignment import VPI, VerticalAlignment
from bcat.project.model import Alignment, HorizontalElement
from bcat.segmentation.issues import Issue, error, num

TOL = 1e-6


@dataclass(frozen=True)
class Placement:
    station: float
    x: float
    y: float
    z: float
    heading: float                # sudut dari mesin lama: pi/2 = searah sumbu x


def vertical_line(alignment: Alignment) -> VerticalAlignment:
    """Garis kelandaian dari titik-titik vertikalnya, diurutkan menurut stasiun."""
    points = sorted(alignment.vertical, key=lambda v: v.station)
    return VerticalAlignment([VPI(v.station, v.elevation, v.curve_length) for v in points])


def element_problem(element: HorizontalElement) -> str:
    """Radius yang tidak bisa dihitung, atau yang dihitung keliru, oleh mesin alinyemen; kosong bila benar."""
    name = {"Clothoid": "Clothoid", "Cubic Parabola": "Parabola kubik"}.get(element.kind)
    start, end = element.radius_start, element.radius_end
    if name is None:
        return ""
    if not start and not end:
        return f"{name} memerlukan radius awal atau radius akhir."
    if element.kind == "Clothoid" and start == end:
        return "radius awal dan akhir Clothoid sama. Pakai jenis Busur."
    if element.kind == "Cubic Parabola" and start and end:
        return ("Parabola kubik hanya untuk peralihan dari atau ke garis lurus. Isi 0 di salah satu radiusnya, "
                "atau pakai Clothoid.")
    return ""


def alignment_issues(alignment: Alignment, deck_start: float, deck_end: float) -> list[Issue]:
    out = [error("Alinyemen", f"Elemen {i}: {text}") for i, e in enumerate(alignment.horizontal, 1)
           if (text := element_problem(e))]
    if alignment.horizontal:
        start = deck_start if alignment.start_station is None else alignment.start_station
        end = start + math.fsum(e.length for e in alignment.horizontal)
        if start > deck_start + TOL or end < deck_end - TOL:
            out.append(error("Alinyemen", f"Alinyemen horizontal {num(start)}–{num(end)} tidak mencakup "
                                          f"seluruh dek {num(deck_start)}–{num(deck_end)}."))
    if alignment.vertical:
        out += [error("Alinyemen", text) for text in vertical_line(alignment).validate()]
    return out


def place(alignment: Alignment, stations: Sequence[float], deck_start: float = 0.0) -> list[Placement]:
    """Koordinat setiap stasiun. Stasiun di luar alinyemen horizontal adalah kesalahan."""
    turn = math.radians(alignment.start_heading)
    placed = _place(alignment, stations, deck_start)
    if not turn:
        return placed
    c, s = math.cos(turn), math.sin(turn)
    return [Placement(p.station, p.x * c - p.y * s, p.x * s + p.y * c, p.z, p.heading - turn)
            for p in placed]


def covered(alignment: Alignment, deck_start: float) -> tuple[float, float]:
    """Stasiun awal dan akhir alinyemen horizontal; tanpa elemen, garisnya lurus tanpa ujung."""
    if not alignment.horizontal:
        return -math.inf, math.inf
    start = deck_start if alignment.start_station is None else alignment.start_station
    return start, start + math.fsum(e.length for e in alignment.horizontal)


def trace(alignment: Alignment, stations: Sequence[float], deck_start: float = 0.0) -> list[Placement]:
    """Seperti :func:`place`, tetapi garisnya diteruskan lurus di luar alinyemen. Untuk gambar."""
    lo, hi = covered(alignment, deck_start)
    inside = [min(max(s, lo), hi - 1e-9) for s in stations]
    out = []
    for s, near, p in zip(stations, inside, place(alignment, inside, deck_start)):
        on = 0.0 if abs(s - near) <= TOL else s - near
        out.append(Placement(s, p.x + on * math.sin(p.heading), p.y + on * math.cos(p.heading), p.z, p.heading))
    return out


def _place(alignment: Alignment, stations: Sequence[float], deck_start: float) -> list[Placement]:
    heights = vertical_line(alignment).elevation(list(stations))
    start = deck_start if alignment.start_station is None else alignment.start_station
    if not alignment.horizontal:
        return [Placement(s, s - start, 0.0, float(z), math.pi / 2) for s, z in zip(stations, heights)]
    rows = [{"linetype": e.kind, "linelength": e.length, "linerads": e.radius_start,
             "linerade": e.radius_end} for e in alignment.horizontal]
    local = [0.0 if abs(s - start) <= TOL else s - start for s in stations]
    found = {r["station"]: r for r in generate_layout_from_stations(rows, local)}
    out = []
    for s, d, z in zip(stations, local, heights):
        r = found[d]
        if d < 0 or not r["valid"]:
            raise ValueError(f"stasiun {s:g} di luar alinyemen horizontal")
        out.append(Placement(s, float(r["x"]), float(r["y"]), float(z), float(r["angle"])))
    return out
