"""Kelompok Segmentasi: lengan setiap pier dengan tabelnya, SGCW dan closure, rekapitulasi beton, dan penampang di setiap sambungan."""

from __future__ import annotations

import math

import numpy as np
from ezdxf.enums import TextEntityAlignment as Align

from bcat.drawing.plates import parts
from bcat.drawing.plates.board import AREA, SMALL, Column, Plate, Spec, fitting, mm, split, table_rows
from bcat.drawing.plates.parts import Same, Source, fixed
from bcat.project.model import MainPier, segment_name
from bcat.segmentation.check import whole_volume
from bcat.segmentation.issues import num

_ARM = (Column("Segmen", 20), Column("Panjang mm", 17), Column("Sta. awal DS", 22), Column("Sta. awal US", 22), Column("Tinggi awal mm", 17),
        Column("Tinggi akhir mm", 17), Column("Pelat bawah awal mm", 22), Column("Web awal mm", 17), Column("Volume m³", 18, "right"),
        Column("Berat basah kN", 20, "right"), Column("Terhadap kapasitas", 22, "right"))
_ROW, _SIZE = 4.8, 2.0
_JOINTS_PER_PLATE = 9


def specs(source: Source) -> list[Spec]:
    out = []
    for i, pier in parts.main_piers(source.project):
        rows = _arm_rows(source, i, pier)
        most = table_rows(_ARM, 112.0, row=_ROW, size=_SIZE)
        for k, some in enumerate(split(rows, most)):
            part = f" ({k + 1})" if len(rows) > most else ""
            out.append(Spec(f"Segmentasi lengan {pier.id}{part}", lambda p, i=i, some=some: _arm(p, source, i, some)))
    out.append(Spec("SGCW, closure, dan rekapitulasi beton", lambda p: _others(p, source)))
    same = parts.same_sections(source.geometry.joints)
    pages = split(same, _JOINTS_PER_PLATE)
    for k, some in enumerate(pages, 1):
        out.append(Spec(f"Penampang di sambungan ({k} dari {len(pages)})", lambda p, some=some: _joints(p, source, some, same)))
    return out


# --- lengan ----------------------------------------------------------------------------------------------

def _arm_rows(source: Source, i: int, pier: MainPier) -> list[tuple]:
    g, half, out = source.geometry, pier.core_length / 2, []
    blocks = {(b.side, b.index, b.kind): b for b in g.layout.blocks if b.pier == i}
    for r in source.arms[pier.id].rows:
        b = blocks.get(("US", r.index, "segment" if r.index else "end")) or blocks[None, 0, "core"]
        first, last = (g.sections.dims_in_block(b, s) for s in ((b.start, b.end)))
        out.append(("SGPT ujung" if not r.index else segment_name(r.index), mm(r.length), fixed(pier.station - half - r.s0, 3),
                    fixed(pier.station + half + r.s0, 3), mm(first.depth), mm(last.depth), mm(first.bottom), mm(first.web),
                    fixed(r.volume, 2), fixed(r.wet_weight, 0), "" if r.capacity_ratio is None else f"{fixed(100 * r.capacity_ratio, 1)}%"))
    return out


def _arm(p: Plate, source: Source, i: int, rows: list[tuple]) -> None:
    g = source.geometry
    pier = source.project.piers[i]
    mine = [b for b in g.blocks if b.block.pier == i]
    first, last = mine[0].stations[0], mine[-1].stations[-1]
    scale = fitting(last - first, AREA[2] - AREA[0] - 24)
    unit = scale / 1000.0
    high = max(max(b.levels) for b in mine)
    low = min(min(b.at_axis(True)) for b in mine)
    window = first - 12 * unit, low - 22 * unit, last + 12 * unit, high + 26 * unit
    size = (window[2] - window[0]) / unit, (window[3] - window[1]) / unit
    at = (AREA[0] + AREA[2] - size[0]) / 2, AREA[3] - size[1]
    v = p.view(window, scale, at, f"SEGMENTASI LENGAN {pier.id}", "Potongan di as box, ukuran dalam mm")
    parts.deck_elevation(v, mine)
    parts.pier_elevation(v, g, i, low - 7 * unit)
    parts.pier_axes(v, g, high + 17 * unit, low - 9 * unit, i)
    for b in mine:
        a, z = b.stations[0], b.stations[-1]
        middle, wide = (a + z) / 2, (z - a) / unit
        y = float(np.interp(middle, b.stations, [(t + u) / 2 for t, u in zip(b.at_axis(False), b.at_axis(True))]))
        text = parts.block_label(b)
        if b.block.kind == "end":                 # nama pier table cukup sekali, di intinya
            continue
        flat = wide >= 7
        v.text(text, (middle, y), parts.label_height(text, wide - 1 if flat else 12.0), turn=0 if flat else 90)
    joints = sorted({s for b in mine for s in (b.stations[0], b.stations[-1])})
    levels = {s: z for b in mine for s, z in zip(b.stations, b.levels)}
    close = min(b - a for a, b in zip(joints, joints[1:])) / unit
    for s in joints:
        v.line((s, levels[s] + 0.6 * unit), (s, high + 2.4 * unit), "BC_SAMBUNGAN")
        v.text(fixed(s, 3), (s, high + 3 * unit), min(1.7, max(1.0, 0.75 * close)), Align.MIDDLE_LEFT, 90)
    for a, b in zip(joints, joints[1:]):
        room = (b - a) / unit
        v.dimension((a, low - unit), (b, low - unit), (a, low - (12 if room >= 5 else 15.5) * unit))
    for text, side, b, k in (("LENGAN DS", -1, mine[0], 0), ("LENGAN US", 1, mine[-1], -1)):
        v.text(text, ((first if side < 0 else last) - side * 16 * unit, (b.at_axis(True)[k] + low) / 2), 2.4)
    v.dimension((first, low - unit), (pier.station, low - unit), (first, low - 19.5 * unit))
    v.dimension((pier.station, low - unit), (last, low - unit), (first, low - 19.5 * unit))
    for x, b, k in ((first, mine[0], 0), (last, mine[-1], -1)):
        v.dimension((x, b.at_axis(True)[k]), (x, b.at_axis(False)[k]), (x + (-9 if k == 0 else 9) * unit, 0), 90)
    core = next(b for b in mine if b.block.kind == "core")
    v.dimension((core.stations[-1], core.at_axis(True)[-1]), (core.stations[-1], core.at_axis(False)[-1]), (core.stations[-1] + 2.4 * unit, 0), 90)
    top = at[1] - 14
    x = (AREA[0] + AREA[2] - sum(c.width for c in _ARM)) / 2
    bottom = p.table((x, top), _ARM, rows, "Satu lengan; kedua lengan sama", _ROW, _SIZE)
    rules, traveller = source.project.rules, source.project.traveller
    notes = [f"Awal segmen di sisi pier. Berat basah memakai {num(rules.gamma_wet)} kN/m³ dan sudah termasuk beban terpusat di segmennya."]
    if traveller.capacity_kn:
        notes.append(f"Kapasitas traveller {num(traveller.capacity_kn, 0)} kN.")
    p.notes(notes, (x, bottom - 3), 200.0)


# --- SGCW, closure, rekapitulasi --------------------------------------------------------------------------

_CAST = (Column("Segmen", 18), Column("Sta. awal", 18), Column("Sta. akhir", 18), Column("Panjang mm", 15), Column("Volume m³", 15, "right"),
         Column("Berat basah kN", 17, "right"))
_TOTAL = (Column("Bagian", 32, "left"), Column("Panjang m", 18, "right"), Column("Volume m³", 18, "right"), Column("Berat kering kN", 22, "right"))


def _others(p: Plate, source: Source) -> None:
    g, project = source.geometry, source.project
    top, sides = AREA[3], [s for s, rows in source.sgcw.items() if rows]
    if sides:
        groups = [[b for b in g.blocks if b.block.span == s] for s in sides]
        groups = [sorted(x, key=lambda b: b.stations[0]) for x in groups]
        scale = fitting(max(x[-1].stations[-1] - x[0].stations[0] for x in groups), (AREA[2] - AREA[0]) / len(sides) - 34)
        unit = scale / 1000.0
        heads = [max(max(b.levels) for b in x) - min(min(b.at_axis(True)) for b in x) for x in groups]
        tall = max(heads) / unit + 40
        x = AREA[0]
        for s, some in zip(sides, groups):
            a, z = some[0].stations[0], some[-1].stations[-1]
            high, low = max(max(b.levels) for b in some), min(min(b.at_axis(True)) for b in some)
            window = a - 13 * unit, low - 20 * unit, z + 13 * unit, low - 20 * unit + tall * unit
            wide = (window[2] - window[0]) / unit
            share = (AREA[2] - AREA[0]) / len(sides)
            v = p.view(window, scale, (x + (share - wide) / 2, top - tall), f"SGCW DAN CLOSURE S{s + 1:02d}", "Potongan di as box")
            parts.deck_elevation(v, some)
            end = 0 if s == 0 else len(project.piers) - 1
            for pier, at, bottom, up in g.bearings:
                if pier == end:
                    v.line((at, bottom[2]), (at, up[2]), "BC_BEARING")
            stops = [some[0].stations[0], *(b.stations[-1] for b in some)]
            v.chain(stops, low - 8 * unit, low - unit)
            v.dimension((stops[0], low - unit), (stops[-1], low - unit), (stops[0], low - 14 * unit))
            for b in some:
                middle, name = (b.stations[0] + b.stations[-1]) / 2, parts.block_label(b)
                room = (b.stations[-1] - b.stations[0]) / unit
                y = float(np.interp(middle, b.stations, [(t + u) / 2 for t, u in zip(b.at_axis(False), b.at_axis(True))]))
                v.text(name, (middle, y), parts.label_height(name, room - 1.5, 2.2))
            for at in stops:
                v.line((at, high + unit), (at, high + 2.4 * unit), "BC_SAMBUNGAN")
                v.text(fixed(at, 3), (at, high + 3 * unit), SMALL, Align.MIDDLE_LEFT, 90)
            for at, b, k in ((stops[0], some[0], 0), (stops[-1], some[-1], -1)):
                v.dimension((at, b.at_axis(True)[k]), (at, b.at_axis(False)[k]), (at + (-7 if k == 0 else 7) * unit, 0), 90)
            x += share
        top -= tall + 14
    x, lowest = AREA[0] + 2, top
    volumes = {b.block.name: whole_volume(source.geometry.sections, b.block) for b in g.blocks}
    rows = [(f"S{s + 1:02d} {r.name}", fixed(r.block.start, 3), fixed(r.block.end, 3), mm(r.block.length), fixed(r.volume, 2), fixed(r.wet_weight, 0))
            for s in sides for r in source.sgcw[s]]
    rows += [(f"S{b.block.span + 1:02d} CL", fixed(b.block.start, 3), fixed(b.block.end, 3), mm(b.block.length), fixed(volumes[b.block.name], 2),
              fixed(volumes[b.block.name] * project.rules.gamma_wet, 0)) for b in g.blocks if b.block.kind == "closure"]
    space = top - AREA[1] - 16
    for k, some in enumerate(split(rows, table_rows(_CAST, space))):
        lowest = min(lowest, p.table((x, top), _CAST, some, "SGCW dan closure" if not k else "Lanjutan"))
        x += sum(c.width for c in _CAST) + 6
    names = {"core": "Pier table", "end": "Pier table", "segment": "Segmen", "sgcw": "SGCW", "closure": "Closure"}
    found: dict[str, list[float]] = {}
    for b in g.blocks:
        kind = names[b.block.kind]
        where = f"{kind} {project.piers[b.block.pier].id}" if b.block.pier is not None else kind
        length, volume = found.setdefault(where, [0.0, 0.0])
        found[where] = [length + b.block.length, volume + volumes[b.block.name]]
    gamma = project.rules.gamma_dry
    total = [math.fsum(v[k] for v in found.values()) for k in (0, 1)]
    recap = [(name, fixed(a, 3), fixed(b, 1), fixed(b * gamma, 0)) for name, (a, b) in (*found.items(), ("Jumlah", total))]
    if x + sum(c.width for c in _TOTAL) > AREA[2]:
        x, top = AREA[0] + 2, lowest - 5
    low = p.table((x, top), _TOTAL, recap, "Rekapitulasi beton dek")
    p.notes([f"Berat kering memakai {num(gamma)} kN/m³. Volume termasuk bagian solid, tetapi belum termasuk blister dan diafragma lain."],
            (x, low - 3), sum(c.width for c in _TOTAL))


# --- penampang ----------------------------------------------------------------------------------------------

def joint_title(same: Same) -> str:
    first = same.names[0]
    return first if len(same.names) == 1 else f"{first}, dan {len(same.names) - 1} sambungan lain"


def _joints(p: Plate, source: Source, some: list[Same], every: list[Same]) -> None:
    boxes = [parts.section_box(s.section) for s in every]
    wide, low, high = max(b[2] - b[0] for b in boxes), min(b[1] for b in boxes), max(b[3] for b in boxes)
    cell_w, cell_h = (AREA[2] - AREA[0]) / 3, (AREA[3] - AREA[1]) / 3
    scale = max(fitting(wide, cell_w - 38), fitting(high - low, cell_h - 36))
    unit = scale / 1000.0
    half = (cell_w - 4) / 2 * unit
    up = high + 9 * unit
    size = cell_h - 19
    for k, one in enumerate(some):
        col, row = k % 3, k // 3
        x, y = AREA[0] + col * cell_w + 2, AREA[3] - (row + 1) * cell_h + 17
        v = p.view((-half, up - size * unit, half, up), scale, (x, y))
        deepest = max(o.section.dims.depth for o in some[3 * row:3 * row + 3])
        y = max(y, y + size - (up + deepest) / unit - 5)                      # keterangan sebaris, dekat di bawah gambarnya
        parts.outline(v, one.section)
        parts.section_dimensions(v, one.section)
        v.line((0, high + 3 * unit), (0, one.section.outer[:, 1].min() - 3 * unit), "BC_AS")
        d, middle = one.section.dims, x + (cell_w - 4) / 2
        p.text(joint_title(one), (middle, y - 1.5), parts.label_height(joint_title(one), cell_w - 8, 2.2))
        stations = f"{one.stations} m"
        p.text(stations, (middle, y - 5), parts.label_height(stations, cell_w - 8, SMALL))
        text = "Solid" if one.section.solid else f"Pelat atas {mm(d.top)}, pelat bawah {mm(d.bottom)}, web {mm(d.web)}"
        p.text(f"Skala 1:{scale}. Tinggi {mm(d.depth)}. {text}. A = {fixed(one.section.props.area, 3)} m²", (middle, y - 8), SMALL)

