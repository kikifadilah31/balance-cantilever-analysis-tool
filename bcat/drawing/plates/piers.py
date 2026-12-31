"""Kelompok Pier dan bearing: ukuran kolom dan pierhead, letak dan tipe bearing. Tulangan dan fondasinya tidak digambar."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from ezdxf.enums import TextEntityAlignment as Align

from bcat.drawing.geometry import Prism
from bcat.drawing.plates import parts
from bcat.drawing.plates.board import AREA, SMALL, Column, Plate, Spec, View, fitting, mm
from bcat.drawing.plates.general import KIND
from bcat.drawing.plates.parts import Source, fixed
from bcat.project.model import TransitionPier
from bcat.substructure.articulation import CODES, KINDS, articulation

_BEARINGS = (Column("Bearing", 16), Column("y dari as dek mm", 24, "right"), Column("Tipe", 22), Column("Arah", 38, "left"),
             Column("El. bawah", 22, "right"), Column("El. atas", 22, "right"))
_LEVELS = (Column("Bagian", 40, "left"), Column("Elevasi m", 24, "right"))


def specs(source: Source) -> list[Spec]:
    return [Spec(f"Pier {x.id}", lambda p, i=i: _pier(p, source, i)) for i, x in enumerate(source.project.piers)]


def _pier(p: Plate, source: Source, i: int) -> None:
    g, x = source.geometry, source.project.piers[i]
    mine = [q for q in g.prisms if q.pier == i]
    columns, heads = [q for q in mine if q.part == "kolom"], [q for q in mine if q.part == "pierhead"]
    seats = [b for b in g.bearings if b[0] == i]
    if not mine:
        p.text("Ukuran pier ini belum diisi.", ((AREA[0] + AREA[2]) / 2, (AREA[1] + AREA[3]) / 2), 3.0)
        return
    at = seats[0][1] if seats else sum(columns[0].stations) / 2           # dek tepat di atas tumpuannya
    section = g.sections.at(at, "before" if at > g.layout.blocks[-1].end - 1e-6 else "after")
    box = parts.section_box(section)
    deck = g.frames([at], beyond=True)[0].z
    base, high = min(q.z[0] for q in columns), deck + box[3]
    a0, a1 = min(q.stations[0] for q in mine) - x.station, max(q.stations[1] for q in mine) - x.station
    long = a1 - a0
    wide = max(box[2] - box[0], *(q.across[1] - q.across[0] for q in mine))
    reach = 3.0                                   # dek yang ikut digambar di tampak samping, di luar piernya
    left_space, right_space = 150.0, 218.0
    scale = max(fitting(high - base, AREA[3] - AREA[1] - 100), fitting(long + 2 * reach, left_space - 44), fitting(wide, right_space - 44))
    unit = scale / 1000.0
    floor, top = base - 11 * unit, high + 16 * unit
    tall = (top - floor) / unit
    y = AREA[3] - tall
    # dari samping: searah jembatan
    first, last = x.station + a0, x.station + a1
    middle = (first + last) / 2
    v = p.view((middle - left_space / 2 * unit, floor, middle + left_space / 2 * unit, top), scale, (AREA[0], y), "TAMPAK SAMPING", "Searah jembatan")
    _side(v, source, i, first - reach, last + reach)
    parts.pier_axes(v, g, high + 6 * unit, base - 2 * unit, only=i)
    # dari depan: melintang
    axis = (box[0] + box[2]) / 2
    f = p.view((axis - right_space / 2 * unit, floor, axis + right_space / 2 * unit, top), scale, (AREA[0] + left_space + 4, y), "TAMPAK DEPAN",
               "Dilihat ke arah stasiun turun")
    _front(f, section, deck, columns, heads, seats, g, x)
    # denah
    low = y - 14
    room = low - AREA[1] - 10
    plan = max(scale, fitting(wide + 6, 190.0), fitting(long, room - 14))
    pu = plan / 1000.0
    c0, c1 = min(q.across[0] for q in mine), max(q.across[1] for q in mine)
    seat, first_seat = max((b[1] - x.station for b in seats), default=a1), min((b[1] - x.station for b in seats), default=a0)
    view = (c0 - 22 * pu, -max(a1, seat) - 8 * pu, c1 + 22 * pu, -min(a0, first_seat) + 9 * pu)
    size = (view[2] - view[0]) / pu, (view[3] - view[1]) / pu
    d = p.view(view, plan, (AREA[0] + 4, low - size[1]), "DENAH", "Stasiun naik ke bawah" + ("; pierhead dan kolom" if heads else ""))
    _plan(d, mine, seats, g, x)
    tx, ty = max(AREA[0] + size[0] + 14, AREA[2] - 150), low
    if x.bearings and seats:
        rows = []
        for k, (b, (_, _, bottom, up)) in enumerate(zip(x.bearings, seats), 1):
            rows.append((f"{k}", mm(b.y), articulation(b), KINDS[b.fixed_longitudinal, b.fixed_transverse][1].capitalize(),
                         parts.level(float(bottom[2])), parts.level(float(up[2]))))
        ty = p.table((tx, ty), _BEARINGS, rows, "Bearing") - 3
    rows = [("Muka dek di as pier", parts.level(g.frames([x.station], beyond=True)[0].z))]
    rows += [("Atas pierhead", parts.level(heads[0].z[1]))] if heads else []
    rows += [("Atas kolom", parts.level(max(q.z[1] for q in columns))), ("Dasar kolom", parts.level(base))]
    p.table((tx, ty), _LEVELS, rows, "Elevasi")
    c = x.column
    kind = "pier ujung (EJ)" if isinstance(x, TransitionPier) else KIND[x.kind]
    text = [f"Pier {x.id}, {kind}, as di sta. {parts.station(x.station)}.",
            f"Volume beton kolom {fixed(sum(_volume(q) for q in columns), 1)} m³" + (f", pierhead {fixed(sum(_volume(q) for q in heads), 1)} m³." if heads else "."),
            "Tulangan, landasan bearing, dan fondasi tidak ada di gambar ini."]
    if x.bearings:
        text.insert(1, CODES + " y positif = kiri bila melihat ke stasiun naik.")
    if c and c.wall:
        text.insert(1, f"Kolom berongga, tebal dinding {mm(c.wall)} mm.")
    p.notes(text, (tx + 68, ty), AREA[2] - tx - 68)


def _volume(q: Prism) -> float:
    a, b = q.along[1] - q.along[0], q.across[1] - q.across[0]
    hollow = (a - 2 * q.wall) * (b - 2 * q.wall) if q.wall else 0.0
    return (a * b - hollow) * (q.z[1] - q.z[0])


def _side(v: View, source: Source, i: int, a: float, b: float) -> None:
    """Pier dari samping dengan dek di atasnya, dipotong di kedua ujungnya."""
    g, unit = source.geometry, v.paper(1)
    parts.pier_elevation(v, g, only=i)
    for block in g.blocks:
        s = np.array(block.stations)
        lo, hi = max(a, s[0]), min(b, s[-1])
        if hi - lo < 1e-6:
            continue
        xs = np.unique(np.concatenate(([lo, hi], s[(s > lo) & (s < hi)])))
        up, down = np.interp(xs, s, block.at_axis(False)), np.interp(xs, s, block.at_axis(True))
        v.poly([*zip(xs, up), *reversed(list(zip(xs, down)))], "BC_SEGMEN", close=True)
    mine = [q for q in g.prisms if q.pier == i]
    columns = sorted((q for q in mine if q.part == "kolom"), key=lambda q: q.stations[0])
    base = min(q.z[0] for q in columns)
    stops = [e for q in columns for e in q.stations]
    v.chain(stops, base - 6 * unit, base)
    side = max(q.stations[1] for q in mine)
    last = columns[-1]
    v.dimension((last.stations[1], last.z[0]), (last.stations[1], last.z[1]), (side + 7 * unit, 0), 90)
    for q in mine:
        if q.part == "pierhead":
            v.dimension((q.stations[1], q.z[0]), (q.stations[1], q.z[1]), (side + 7 * unit, 0), 90)
            if q.stations[0] < columns[0].stations[0]:
                v.dimension((q.stations[0], q.z[0]), (q.stations[1], q.z[0]), (0, q.z[0] - 6 * unit))
    left = min(q.stations[0] for q in mine) - 5 * unit
    parts.level_mark(v, left, base, -1)
    beside = left if any(q.part == "pierhead" for q in mine) else min(left, a - 2 * unit)     # tanpa pierhead, dek ada di ketinggian ini
    parts.level_mark(v, beside, max(q.z[1] for q in columns), -1)


def _front(v: View, section, deck: float, columns: Sequence[Prism], heads: Sequence[Prism], seats, g, pier) -> None:
    unit = v.paper(1)
    parts.outline(v, section, (0.0, deck))
    for q in (columns[0], *heads):
        (a, b), (low, up) = q.across, q.z
        v.poly([(a, low), (a, up), (b, up), (b, low)], "BC_PIER", close=True)
        if q.wall:
            for x in (a + q.wall, b - q.wall):
                v.line((x, low), (x, up), "BC_RONGGA")
    c = columns[0]
    v.dimension((c.across[0], c.z[0]), (c.across[1], c.z[0]), (0, c.z[0] - 6 * unit))
    v.line((0, deck + 5 * unit), (0, c.z[0] - 2 * unit), "BC_AS")
    v.text("AS DEK", (0, deck + 7 * unit), SMALL)
    for q in heads:
        v.dimension((q.across[0], q.z[0]), (q.across[1], q.z[0]), (0, q.z[0] - 6 * unit))
    if seats:
        ys = [_across(g, s) for s in seats]
        for (_, _, bottom, up), y in zip(seats, ys):
            half = 0.35
            v.poly([(y - half, bottom[2]), (y + half, bottom[2]), (y + half, up[2]), (y - half, up[2])], "BC_BEARING", close=True)


def _across(g, seat) -> float:
    """y bearing dari as dek."""
    _, station, bottom, _ = seat
    return g.frames([station], beyond=True)[0].local(bottom[0], bottom[1])[1]


def _plan(v: View, mine: Sequence[Prism], seats, g, pier) -> None:
    """Dari atas: melintang mendatar, sisi kanannya sama dengan tampak depan, jadi stasiun naik ke bawah."""
    unit = v.paper(1)
    for q in mine:
        shift = q.frame.station - pier.station
        v.poly([(c, -a - shift) for a, c in q.outline()], "BC_PIER", close=True)
        if q.wall:
            v.poly([(c, -a - shift) for a, c in q.outline(q.wall)], "BC_RONGGA", close=True)
    c0, c1 = min(q.across[0] for q in mine), max(q.across[1] for q in mine)
    low, high = pier.station - max(q.stations[1] for q in mine), pier.station - min(q.stations[0] for q in mine)
    v.line((c0 - 4 * unit, 0), (c1 + 4 * unit, 0), "BC_AS")
    v.line((0, low - 3 * unit), (0, high + 3 * unit), "BC_AS")
    v.text(f"AS {pier.id}", (c0 - 5 * unit, 0), SMALL, Align.MIDDLE_RIGHT)
    columns = sorted((q for q in mine if q.part == "kolom"), key=lambda q: q.stations[0])
    stops = sorted(pier.station - e for q in columns for e in q.stations)
    for a, b in zip(stops, stops[1:]):
        if b - a > 1e-6:
            v.dimension((columns[0].across[1], a), (columns[0].across[1], b), (c1 + 6 * unit, 0), 90)
    if len(columns) > 1:
        middles = [pier.station - sum(q.stations) / 2 for q in columns]
        v.dimension((columns[0].across[1], middles[-1]), (columns[0].across[1], middles[0]), (c1 + 12 * unit, 0), 90)
    q = columns[0]
    v.dimension((q.across[0], low), (q.across[1], low), (0, low - 5 * unit))
    for k, seat in enumerate(seats, 1):
        y, x = _across(g, seat), pier.station - seat[1]
        half = 0.35
        v.poly([(y - half, x - half), (y + half, x - half), (y + half, x + half), (y - half, x + half)], "BC_BEARING", close=True)
        v.text(str(k), (y, x), 1.6)
    if seats:
        line = pier.station - seats[0][1]
        if abs(line) > 0.05:
            v.dimension((c0, 0), (c0, line), (c0 - 3 * unit, 0), 90)
        ys = sorted([0.0, *(_across(g, s) for s in seats)])
        v.chain(ys, max(high, line) + 5 * unit, max(high, line))
