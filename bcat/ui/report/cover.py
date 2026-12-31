"""Sampul bawaan: jembatan yang didesain sendiri sebagai gambar cetak biru. Dipakai bila pengguna tidak mengunggah gambar sampul."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

import numpy as np

from bcat.substructure.geometry import pier_side
from bcat.ui.results import Results

WIDE, HIGH = 210.0, 297.0         # kertas A4, mm
Point = tuple[float, float]


def _path(points: Iterable[Point], close: bool = False) -> str:
    return "M" + "L".join(f"{x:.2f},{y:.2f}" for x, y in points) + ("Z" if close else "")


def _line(points: Sequence[Point], width: float, opacity: float, more: str = "") -> str:
    return f'<path d="{_path(points)}" fill="none" stroke="#fff" stroke-width="{width}" stroke-opacity="{opacity}" {more}/>'


def _side(r: Results, left: float, scale: float, top: float, fill: float, stroke: float) -> list[str]:
    """Tampak samping berskala benar mulai stasiun ``left``; muka dek di ``top``."""
    out, right = [], left + WIDE / scale
    stations = [i for i in range(len(r.project.piers)) if left - 20 < r.project.piers[i].station < right + 20]
    for i in stations:
        side, at = pier_side(r.project, i), r.project.piers[i].station
        soffit = top + scale * r.sections.at(min(max(at, r.layout.deck_start + 1e-3), r.layout.deck_end - 1e-3)).dims.depth
        for part in side.parts:
            a, b = ((at + v - left) * scale for v in part.along)
            y0, y1 = (soffit + v * scale for v in part.drop)
            out.append(f'<path d="{_path([(a, y0), (b, y0), (b, y1), (a, y1)], True)}" fill="url(#beton)" fill-opacity="{fill}" stroke="#fff" stroke-width="{stroke}"/>')
    for b in r.layout.blocks:
        if b.end < left or b.start > right:
            continue
        s = np.linspace(b.start, b.end, 9)
        low = [((x - left) * scale, top + scale * r.sections.in_block(b, float(x), "before" if k == 8 else "after").dims.depth) for k, x in enumerate(s)]
        shape = [(low[0][0], top), (low[-1][0], top), *reversed(low)]
        out.append(f'<path d="{_path(shape, True)}" fill="url(#beton)" fill-opacity="{fill}" stroke="#fff" stroke-width="{stroke}" stroke-linejoin="round"/>')
    return out


def _spans(r: Results, left: float, scale: float, top: float) -> list[str]:
    """Garis ukuran bentang di atas tampak samping yang kecil."""
    at = [(p.station - left) * scale for p in r.project.piers]
    out = [_line([(at[0], top), (at[-1], top)], 0.2, 0.8)]
    return out + [_line([(x, top - 1.6), (x, top + 1.6)], 0.2, 0.8) for x in at]


def cover(r: Results) -> bytes:
    fine = [_line([(x, 0), (x, HIGH)], 0.12, 0.13 if k % 5 == 0 else 0.055) for k, x in enumerate(np.arange(0, WIDE + 1, 6))]
    fine += [_line([(0, y), (WIDE, y)], 0.12, 0.13 if k % 5 == 0 else 0.055) for k, y in enumerate(np.arange(0, HIGH + 1, 6))]
    out = ['<rect width="210" height="297" fill="url(#latar)"/>', *fine]
    if r.main_piers and r.sections:
        middle = r.main_piers[(len(r.main_piers) - 1) // 2]
        reach = max(middle.arm_length, 20.0)
        scale = WIDE / (1.45 * reach)                 # satu lengan penuh dan sebagian lengan lainnya
        out += _side(r, middle.station - 0.42 * reach, scale, 128.0, 0.55, 0.28)
        whole = r.layout.deck_end - r.layout.deck_start
        small = 170.0 / whole
        left = r.layout.deck_start - 20.0 / small
        out += _spans(r, left, small, 236.0)
        out += _side(r, left, small, 241.0, 0.0, 0.18)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDE:g} {HIGH:g}" width="{WIDE:g}mm" height="{HIGH:g}mm"><defs>'
            '<linearGradient id="latar" x1="0" y1="0" x2="0.35" y2="1"><stop offset="0" stop-color="#2a6cb5"/><stop offset="0.5" stop-color="#144989"/>'
            '<stop offset="1" stop-color="#0a2547"/></linearGradient>'
            '<linearGradient id="beton" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#dcebff"/><stop offset="1" stop-color="#5f93cf"/></linearGradient>'
            f'</defs>{"".join(out)}</svg>').encode()
