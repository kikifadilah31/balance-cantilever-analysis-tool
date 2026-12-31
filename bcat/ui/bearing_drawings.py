"""Denah skematik bearing: letak, artikulasi, dan gaya setiap bearing."""

from __future__ import annotations

import html
from bisect import bisect_right
from collections.abc import Sequence
from typing import NamedTuple

from bcat.project.model import Bearing, MainPier, Project
from bcat.segmentation.issues import num
from bcat.segmentation.layout import Layout, bearing_station
from bcat.substructure.geometry import on_bearings
from bcat.substructure.articulation import KINDS, articulation
from bcat.ui.drawings import _HALO, _hatched, _line, _text

WIDE, _SIDE, _TOP = 960.0, 62.0, 58.0
_LABEL = 142.0                    # ruang untuk tulisan gaya di kanan pier terakhir, px
_HALF = 9.0                       # setengah sisi simbol bearing, px
_APART = 128.0                    # jarak terkecil di antara dua pier, px
#: Lebar kolom bila ukurannya belum diisi, m.
_COLUMN = 6.0


class Force(NamedTuple):
    """Gaya satu bearing di denah."""
    lines: tuple[str, ...]        # yang pertama gaya vertikalnya; kosong = belum bekerja
    pulled: bool = False


def _arrow(x: float, y: float, dx: int, dy: int) -> str:
    """Panah keluar dari simbol ke arah yang bebas."""
    a, b = _HALF + 2, _HALF + 15
    tip, back = (x + dx * b, y + dy * b), (x + dx * (b - 6), y + dy * (b - 6))
    return (_line(x + dx * a, y + dy * a, *back, 'stroke="var(--tinta)" stroke-width="1.8"')
            + f'<polygon fill="var(--tinta)" points="{tip[0]:.1f},{tip[1]:.1f} {back[0] + 4 * dy:.1f},{back[1] + 4 * dx:.1f} '
              f'{back[0] - 4 * dy:.1f},{back[1] - 4 * dx:.1f}"/>')


def _symbol(x: float, y: float, longitudinal: bool, transverse: bool, pulled: bool = False, tip: str = "") -> str:
    """Kotak bearing dengan panah ke setiap arah yang bebas. ``longitudinal`` dan ``transverse``: ditahan."""
    out = [] if longitudinal else [_arrow(x, y, -1, 0), _arrow(x, y, 1, 0)]
    out += [] if transverse else [_arrow(x, y, 0, -1), _arrow(x, y, 0, 1)]
    more = f' data-tip="{html.escape(tip)}"' if tip else ""
    out.append(f'<rect class="bearing" x="{x - _HALF:.1f}" y="{y - _HALF:.1f}" width="{2 * _HALF:g}" height="{2 * _HALF:g}" rx="2" '
               f'fill="var(--{"bahaya" if pulled else "seri-2"})" stroke="var(--tinta)" stroke-width="{2.4 if longitudinal and transverse else 1.2}"'
               f'{more}/>')
    return "".join(out)


def bearing_plan(project: Project, layout: Layout, half: float, places: Sequence[tuple[int, Bearing]], names: Sequence[str],
                 forces: Sequence[Force]) -> str:
    """Dek dilihat dari atas, stasiun naik ke kanan. ``half``: setengah lebar dek, m. ``places``: pier dan isian setiap bearing."""
    piers = project.piers
    first, last = min(layout.deck_start, piers[0].station), max(layout.deck_end, piers[-1].station)
    lines = [bearing_station(project, i) if on_bearings(p) else p.station for i, p in enumerate(piers)]
    marks = [first, *(v for v in lines if first + 1e-6 < v < last - 1e-6), last]
    # Bentang yang pendek dilebarkan supaya tulisan gayanya muat.
    ends, wide = (marks[1] - first, last - marks[-2]), WIDE - _SIDE - _LABEL
    least = [0.0 if (k == 0 and ends[0] < 10) or (k == len(marks) - 2 and ends[1] < 10) else _APART for k in range(len(marks) - 1)]
    spare = max(wide - sum(least), 0.0) / (last - first)
    steps = [low + (b - a) * spare for low, a, b in zip(least, marks, marks[1:])]
    places_x = [_SIDE]
    for step in steps:
        places_x.append(places_x[-1] + step * wide / sum(steps))
    beside: dict[int, list[float]] = {}
    for i, b in places:
        beside.setdefault(i, []).append(b.y)
    gaps = [b - a for ys in beside.values() for a, b in zip(sorted(ys), sorted(ys)[1:]) if b - a > 1e-6]
    across = min(max(84 / half, 66 / min(gaps, default=half)), 190 / half)
    middle, foot = _TOP + half * across, _TOP + 2 * half * across

    def x(station: float) -> float:
        k = min(max(bisect_right(marks, station) - 1, 0), len(steps) - 1)
        return places_x[k] + (station - marks[k]) / (marks[k + 1] - marks[k]) * (places_x[k + 1] - places_x[k])

    left, right = x(layout.deck_start), x(layout.deck_end)
    out = [f'<rect x="{left:.1f}" y="{_TOP:.1f}" width="{right - left:.1f}" height="{foot - _TOP:.1f}" fill="var(--netral)" '
           'stroke="var(--beton-tepi)" stroke-width="1.4"/>',
           _line(left - 14, middle, right + 14, middle, 'stroke="var(--redup)" stroke-dasharray="10 4 3 4"'),
           _text(left - 20, _TOP + 12, "kiri", 11, "end", 'class="redup"'), _text(left - 20, foot - 4, "kanan", 11, "end", 'class="redup"')]
    for i, pier in enumerate(piers):
        resting, column = on_bearings(pier), pier.column
        tall = (column.width if column else _COLUMN) * across / 2
        if resting:
            at, tall = x(bearing_station(project, i)), max([tall, *(abs(y) * across + 30 for y in beside.get(i, ()))])
            boxes, style = [(at - 21, at + 21)], 'fill="var(--beton)"'
        else:
            at, reach = x(pier.station), 5.0
            legs = [at - 8, at + 8] if isinstance(pier, MainPier) and pier.kind == "twin_wall" else [at]
            boxes, style = [(v - reach, v + reach) for v in legs], 'fill="var(--beton-gelap)"'
        tall = min(tall, foot - middle - 4)
        for a, b in boxes:
            out.append(f'<rect x="{a:.1f}" y="{middle - tall:.1f}" width="{b - a:.1f}" height="{2 * tall:.1f}" {style} stroke="var(--beton-tepi)" '
                       'stroke-width="1"/>')
            if not resting:
                out.append(_hatched([(a, middle - tall), (b, middle - tall), (b, middle + tall), (a, middle + tall)], 7.0))
        out += [_text(at, 24, html.escape(pier.id), 14, extra='font-weight="700"'),
                _text(at, 41, f"sta {num(bearing_station(project, i) if resting else pier.station, 2)}", 11, extra='class="redup"')]
        if not resting:
            out.append(_text(at, foot + 16, "menyatu dengan dek", 11, extra='class="redup"'))
    for (i, b), name, force in zip(places, names, forces):
        at, level = x(bearing_station(project, i)), middle - b.y * across
        tip = "\n".join([name, ", ".join(KINDS[b.fixed_longitudinal, b.fixed_transverse]), f"{num(abs(b.y))} m di {'kiri' if b.y > 0 else 'kanan'} as dek", *force.lines])
        drawn = _symbol(at, level, b.fixed_longitudinal, b.fixed_transverse, force.pulled, tip)
        out.append(drawn if force.lines else f'<g opacity="0.45">{drawn}</g>')
        lines = [(f"{name.partition(' ')[2].capitalize()}, {articulation(b)}", 11, 'class="redup"'), *((text, 13 if k == 0 else 11, "") for k, text in enumerate(
            force.lines or ("belum bekerja",)))]
        for k, (text, size, extra) in enumerate(lines):
            strong = 'font-weight="700"' + (' fill="var(--bahaya)" style="fill:var(--bahaya)"' if force.pulled else "") if k == 1 and force.lines else extra
            # Tulisan bertema halo memakai atribut style; yang berwarna tidak diberi halo.
            out.append(_text(at + 30, level + 4 + 14 * (k - (len(lines) - 1) / 2), html.escape(text), size, "start",
                             strong if "style" in strong else f"{strong} {_HALO}"))

    held = {(b.fixed_longitudinal, b.fixed_transverse) for _, b in places}
    at, level = _SIDE + 22, foot + 48
    for key, words in KINDS.items():
        if key in held:
            title = ", ".join(words)
            out += [_symbol(at, level, *key), _text(at + 32, level + 4, title, 12, "start")]
            at += 84 + 6.4 * len(title)
    out.append(_text(right, level + 4, "stasiun naik →", 12, "end", 'class="redup"'))
    return (f'<svg viewBox="0 0 {WIDE:g} {level + 32:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Denah bearing, artikulasi, dan '
            f'gayanya">{"".join(out)}</svg>')
