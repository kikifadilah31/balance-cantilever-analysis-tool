"""Kelompok Umum: tampak memanjang dan denah seluruh jembatan, dan penampang tipikal."""

from __future__ import annotations

import math

import numpy as np
from ezdxf.enums import TextEntityAlignment as Align

from bcat.drawing.geometry import deck_axis, edge_l, edge_r
from bcat.drawing.plates import parts
from bcat.drawing.plates.board import AREA, SMALL, Column, Plate, Spec, fitting, table_height
from bcat.drawing.plates.parts import Source
from bcat.project.model import TransitionPier
from bcat.segmentation.issues import num

_PIERS = (Column("Pier", 14), Column("Tipe", 38), Column("Stasiun as", 26), Column("Elevasi muka dek", 26), Column("Kolom, mm", 58),
          Column("Tinggi kolom mm", 24), Column("Elevasi dasar", 26), Column("Bearing", 18))
_ROW, _SIZE = 4.8, 2.0
#: Tinggi keterangan di sekeliling tampak memanjang dan denah, mm.
_AROUND = 46.0 + 10.0 + 14.0 + 22.0
KIND = {"twin_wall": "Double Pier", "single_column": "Single Pier", "bearing": "Pier dengan bearing"}


def specs(source: Source) -> list[Spec]:
    return [Spec("Tampak memanjang dan denah", lambda p: _bridge(p, source)),
            Spec("Penampang tipikal", lambda p: _sections(p, source))]


def _bridge(p: Plate, source: Source) -> None:
    g, piers = source.geometry, source.project.piers
    first, last = min(g.layout.deck_start, piers[0].station), max(g.layout.deck_end, piers[-1].station)
    room, plan = AREA[2] - AREA[0], _plan_box(source)
    foot = min([*(x.z[0] for x in g.prisms), *(min(b.at_axis(True)) for b in g.blocks)])
    high = max(max(b.levels) for b in g.blocks)
    span, table = max(last - first, plan[2] - plan[0]), table_height(_PIERS, len(piers), row=_ROW, size=_SIZE)
    # Yang menentukan skalanya: lebar lembar, atau tinggi keduanya bila piernya tinggi atau jembatannya melengkung.
    scale = max(fitting(span, room - 18), fitting(high - foot + plan[3] - plan[1], AREA[3] - AREA[1] - _AROUND - table - 8))
    mm = scale / 1000.0
    wide, middle = span + 18 * mm, (first + last) / 2
    window = middle - wide / 2, foot - 27 * mm, middle + wide / 2, high + 19 * mm
    left = AREA[0] + (room - wide / mm) / 2
    spare = (AREA[3] - AREA[1] - _AROUND - table - (high - foot + plan[3] - plan[1]) / mm) / 3
    at = left, AREA[3] - spare / 2 - (window[3] - window[1]) / mm
    v = p.view(window, scale, at, "TAMPAK MEMANJANG", "Potongan di as box, ukuran dalam mm")
    parts.deck_elevation(v, g.blocks, voids=scale <= 1000)
    parts.pier_elevation(v, g)
    axis = high + 7 * mm
    parts.pier_axes(v, g, axis, foot - 20 * mm)
    for i, (x, f) in enumerate(zip(piers, g.frames([x.station for x in piers], beyond=True))):
        side = -1 if i == len(piers) - 1 else 1
        where, align = (x.station + side * 5.2 * mm, Align.MIDDLE_LEFT if side > 0 else Align.MIDDLE_RIGHT)
        for k, text in enumerate((("EJ" if isinstance(x, TransitionPier) else KIND[x.kind]), f"Sta. {parts.station(x.station)}",
                                  f"El. {parts.level(f.z)}")):
            v.text(text, (where, axis + (6.4 - 2.4 * k) * mm), SMALL, align)
    v.chain([x.station for x in piers], foot - 15 * mm, foot - 7 * mm)
    for i, (a, b) in enumerate(zip(piers, piers[1:])):
        name = "SIDE SPAN" if any(isinstance(x, TransitionPier) for x in (a, b)) else "MAIN SPAN"
        v.text(name, ((a.station + b.station) / 2, foot - 17.4 * mm), SMALL)
    v.dimension((g.layout.deck_start, foot - 17 * mm), (g.layout.deck_end, foot - 17 * mm), (first, foot - 23 * mm))
    v.text("PANJANG DEK", (middle, foot - 25.4 * mm), SMALL)
    for i, x in enumerate(piers):
        own = [q for q in g.prisms if q.pier == i and q.part == "kolom"]
        if own:
            inward = -1 if i == len(piers) - 1 else 1
            if scale > 1000 and i in (0, len(piers) - 1):
                inward = -inward                  # di skala kecil angkanya bertemu tulisan closure
            q = max(own, key=lambda q: inward * q.stations[0])
            face = q.stations[1 if inward > 0 else 0]
            v.dimension((face, q.z[0]), (face, q.z[1]), (face + inward * 4 * mm, 0), 90)
    for b in g.blocks:                            # tingginya di skala ini terlalu kecil untuk garis ukur
        if b.block.kind in ("closure", "core"):
            core = b.block.kind == "core"
            x = b.stations[0] - 1.5 * mm if core else (b.stations[0] + b.stations[-1]) / 2
            depth = float(np.interp(x, b.stations, np.subtract(b.at_axis(False), b.at_axis(True))))
            low = float(np.interp(x, b.stations, b.at_axis(True)))
            text = f"H {num(1000 * depth, 0)}"
            if core:
                v.text(text, (x, low - 2 * mm), SMALL, Align.MIDDLE_RIGHT)
            else:
                v.text("CL", (x, low - 2 * mm), SMALL)
                v.text(text, (x, low - 4.4 * mm), SMALL)
    low = _plan(p, source, scale, plan, at[1] - 10 - spare)
    rows = [_pier_row(source, i) for i in range(len(piers))]
    x = (AREA[0] + AREA[2] - sum(c.width for c in _PIERS)) / 2
    p.table((x, min(low - 12, AREA[1] + table + max(0.0, spare / 2))), _PIERS, rows, "Data pier", _ROW, _SIZE)


def _pier_row(source: Source, i: int) -> tuple:
    g, x = source.geometry, source.project.piers[i]
    f = g.frames([x.station], beyond=True)[0]
    own = [q for q in g.prisms if q.pier == i and q.part == "kolom"]
    c = x.column
    size = "" if c is None else f"{num(1000 * c.length, 0)} × {num(1000 * c.width, 0)}" + (f", dinding {num(1000 * c.wall, 0)}" if c.wall else "")
    legs = getattr(x, "kind", "") == "twin_wall"
    return (x.id, "Pier ujung (EJ)" if isinstance(x, TransitionPier) else KIND[x.kind], parts.station(x.station), parts.level(f.z),
            ("2 × " if legs and size else "") + size, num(1000 * c.height, 0) if c else "", parts.level(min(q.z[0] for q in own)) if own else "",
            len(x.bearings) or "")


def _turned(source: Source):
    """Koordinat denah diputar supaya tali busur deknya mendatar."""
    g = source.geometry
    axis = g.edge(deck_axis)[:, :2]
    a, b = axis[0], axis[-1]
    turn = math.atan2(b[1] - a[1], b[0] - a[0])
    c, s = math.cos(-turn), math.sin(-turn)

    def local(points) -> np.ndarray:
        d = np.atleast_2d(np.asarray(points, dtype=float))[:, :2] - a
        return np.column_stack([d[:, 0] * c - d[:, 1] * s, d[:, 0] * s + d[:, 1] * c])
    return local, turn


def _plan_box(source: Source) -> tuple[float, float, float, float]:
    local, _ = _turned(source)
    points = np.vstack([local(source.geometry.edge(e)) for e in (edge_l, edge_r)])
    return *points.min(axis=0), *points.max(axis=0)


def _plan(p: Plate, source: Source, scale: int, box: tuple[float, float, float, float], top: float) -> float:
    """Hasilnya tepi bawah gambarnya di kertas."""
    g, mm = source.geometry, scale / 1000.0
    local, turn = _turned(source)
    window = box[0] - 8 * mm, box[1] - 9 * mm, box[2] + 8 * mm, box[3] + 5 * mm
    wide, high = (window[2] - window[0]) / mm, (window[3] - window[1]) / mm
    at = AREA[0] + (AREA[2] - AREA[0] - wide) / 2, top - high
    v = p.view(window, scale, at, "DENAH", "Tali busur dek digambar mendatar" if source.project.alignment.horizontal else "")
    for edge, layer in ((edge_l, "BC_SEGMEN"), (edge_r, "BC_SEGMEN"), (deck_axis, "BC_AS")):
        v.poly(local(g.edge(edge)), layer)
    left, right = g.edge(edge_r), g.edge(edge_l)
    index = {s: k for k, s in enumerate(g.stations)}
    for b in g.layout.blocks:
        if b.kind in ("closure", "sgcw"):
            for s in (b.start, b.end):
                v.line(*local([left[index[s]], right[index[s]]]), "BC_SAMBUNGAN")
    for q in g.prisms:
        v.poly(local([q.frame.at(a, c, 0.0) for a, c in q.outline()]), "BC_PIER", close=True, dashed=True)
    for _, _, bottom, _ in g.bearings:
        v.circle(local([bottom])[0], 0.25, "BC_BEARING")
    reach = float(np.abs(g.blocks[0].rings[0][:, 0]).max())
    piers = source.project.piers
    for x, f in zip(piers, g.frames([x.station for x in piers], beyond=True)):
        v.line(*local([f.at(0, -reach - 4 * mm, 0), f.at(0, reach + 3 * mm, 0)]), "BC_AS")
        v.text(x.id, local([f.at(0, -reach - 5.6 * mm, 0)])[0], 2.2)
    for a, b in zip(piers, piers[1:]):
        f = g.frames([(a.station + b.station) / 2], beyond=True)[0]
        v.text(f"{num(1000 * (b.station - a.station), 0)}", local([f.at(0, -reach - 3 * mm, 0)])[0], SMALL,
               turn=math.degrees(math.atan2(f.s, f.c) - turn))
    return at[1]


def _sections(p: Plate, source: Source) -> None:
    """Penampang di muka pier table dan di tengah bentang terpanjang."""
    g, project = source.geometry, source.project
    dead = project.loads.dead if project.loads else None
    i, pier = max(parts.main_piers(project), key=lambda x: x[1].profile.depth_pier)
    face = pier.station + pier.root_length
    closures = [b for b in g.layout.blocks if b.kind == "closure"]
    middle = max(closures, key=lambda b: project.piers[b.span + 1].station - project.piers[b.span].station)
    shown = [(f"PENAMPANG DI AWAL SG01, {pier.id}", g.sections.hollow(face, "after"), face),
             (f"PENAMPANG DI CLOSURE S{middle.span + 1:02d}", g.sections.hollow((middle.start + middle.end) / 2), (middle.start + middle.end) / 2)]
    boxes = [parts.section_box(s) for _, s, _ in shown]
    wide = max(b[2] - b[0] for b in boxes)
    barrier = dead.edge.height if dead and dead.edge else 0.3
    tall = sum(b[3] - b[1] for b in boxes) + 2 * barrier
    room = AREA[3] - AREA[1] - 80
    scale = max(fitting(wide, AREA[2] - AREA[0] - 90), fitting(tall, room))
    mm, top = scale / 1000.0, AREA[3] - 2
    for (title, s, at), box in zip(shown, boxes):
        side, up, down = wide / 2 + 28 * mm, box[3] + barrier + 16 * mm, box[1] - 10 * mm
        window = -side, down, side, up
        high = (up - down) / mm
        v = p.view(window, scale, ((AREA[0] + AREA[2]) / 2 - side / mm, top - high), title, f"Sta. {parts.station(at)}, dilihat ke arah stasiun turun")
        parts.outline(v, s)
        parts.furniture(v, s, dead)
        parts.section_dimensions(v, s, full=True, clear=4 * mm if dead and dead.edge else 0.0)
        v.line((0, box[3] + barrier + 15 * mm), (0, box[1] - 9 * mm), "BC_AS")
        v.text("AS BOX", (2 * mm, box[3] + barrier + 14 * mm), SMALL, Align.MIDDLE_LEFT)
        for sign in (-1, 1):
            edge = box[0] if sign < 0 else box[2]
            top_y = float(s.outer[np.argmin(np.abs(s.outer[:, 0] - edge) - 1e-6 * s.outer[:, 1])][1])
            fall = 100 * (top_y if abs(top_y) > 1e-9 else 0.0) / abs(edge)
            v.text(f"{num(fall, 2)}%", (edge / 2, box[3] + max(barrier + 2 * mm, 16.5 * mm)), SMALL)
        top -= high + 13
