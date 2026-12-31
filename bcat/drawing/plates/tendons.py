"""Kelompok Tendon: skematik, daftar tendon, potongan ducting, dan koordinat di setiap sambungan."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from ezdxf.enums import TextEntityAlignment as Align

from bcat.drawing.geometry import Joint
from bcat.drawing.plates import parts
from bcat.drawing.plates.board import AREA, SMALL, Column, Plate, Spec, fitting, mm, split, table_rows, text_width
from bcat.drawing.plates.parts import Source, fixed
from bcat.drawing.sheets import TENDON_LAYER
from bcat.segmentation.layout import TOL
from bcat.tendon.plan import DeckTendon, duct_at, path_length

STRESSED = {"both": "Kedua ujung", "start": "Sta. kecil", "end": "Sta. besar"}
KIND = {"cantilever": "Kantilever", "top": "Bentang, pelat atas", "bottom": "Bentang, pelat bawah"}
_LIST = (Column("Tendon", 26, "left"), Column("Letak", 34, "left"), Column("Buah", 10), Column("Strand", 12), Column("Sta. awal", 18), Column("Sta. akhir", 18),
         Column("Panjang m", 17, "right"), Column("Gaya tarik per tendon kN", 24, "right"), Column("Ditarik dari", 20), Column("Stage", 38, "left"),
         Column("Hari", 12, "right"))
_PER_TABLE = 18


@dataclass(frozen=True)
class Pair:
    """Tendon kiri dan cerminannya di kanan."""
    tendon: DeckTendon            # yang kiri
    length: float

    @property
    def number(self) -> str:
        """``T05`` atau ``B03``."""
        return self.tendon.label.split()[1]


def pairs(source: Source) -> list[Pair]:
    return [Pair(t, path_length(path)) for t, path, _ in source.geometry.tendons if t.side == "L"]


def specs(source: Source) -> list[Spec]:
    found = pairs(source)
    if not found:
        return []
    out = [Spec("Skematik tendon", lambda p: _schematic(p, source, found))]
    tables = split(found, table_rows(_LIST, AREA[3] - AREA[1] - 22))
    for k, some in enumerate(tables, 1):
        out.append(Spec("Daftar tendon" + (f" ({k} dari {len(tables)})" if len(tables) > 1 else ""), lambda p, some=some: _list(p, source, some)))
    same = same_ducts(source)
    pages = split(same, 4)
    for k, some in enumerate(pages, 1):
        out.append(Spec(f"Letak ducting di sambungan ({k} dari {len(pages)})", lambda p, some=some: _ducts(p, source, some, same)))
    for title, some in _groups(source, found):
        out.append(Spec(f"Koordinat tendon {title}", lambda p, title=title, some=some: _coordinates(p, source, title, some)))
    return out


# --- skematik -----------------------------------------------------------------------------------------------

def _schematic(p: Plate, source: Source, found: Sequence[Pair]) -> None:
    """Setiap pasang satu garis menurut stasiunnya. Nomor yang sama di pier atau bentang lain sejajar."""
    g, piers = source.geometry, source.project.piers
    first, last = min(g.layout.deck_start, piers[0].station), max(g.layout.deck_end, piers[-1].station)
    scale = fitting(last - first, AREA[2] - AREA[0] - 16)
    unit = scale / 1000.0
    upper, lower = {}, {}                         # nomor tendon ke barisnya
    for x in found:
        if x.tendon.kind == "bottom":
            lower.setdefault(x.number, len(lower))
        else:
            upper.setdefault((x.tendon.kind != "cantilever", x.number), 0)
    upper = {key: k for k, key in enumerate(sorted(upper))}
    high, low = max(max(b.levels) for b in g.blocks), min(min(b.at_axis(True)) for b in g.blocks)
    room = AREA[3] - AREA[1] - 34 - (high - low) / unit
    pitch = min(4.6, room / max(1, len(upper) + len(lower) + 1)) * unit
    size = max(0.9, min(1.7, 0.42 * pitch / unit))
    top, foot = high + 3 * unit + pitch * len(upper), low - 3 * unit - pitch * (len(lower) - 1)
    window = first - 8 * unit, foot - 4 * unit, last + 8 * unit, top + 12 * unit
    wide, tall = (window[2] - window[0]) / unit, (window[3] - window[1]) / unit
    v = p.view(window, scale, ((AREA[0] + AREA[2] - wide) / 2, AREA[3] - tall), "SKEMATIK TENDON",
               "Mendatar menurut stasiun; jarak tegak antar garis tidak berskala")
    parts.deck_elevation(v, g.blocks, voids=False)
    parts.pier_axes(v, g, top + 3 * unit, low - 1.5 * unit)
    for x in found:
        t = x.tendon
        y = high + 3 * unit + pitch * (len(upper) - 1 - upper[t.kind != "cantilever", x.number]) if t.kind != "bottom" else \
            low - 3 * unit - pitch * lower[x.number]
        layer = TENDON_LAYER[t.kind]
        v.line((t.start, y), (t.end, y), layer)
        for at, pulled in ((t.start, t.stressing in ("both", "start")), (t.end, t.stressing in ("both", "end"))):
            inward = 1 if at == t.start else -1
            d = 0.28 * pitch
            v.line((at, y - d), (at, y + d), layer)
            if pulled:                            # segitiga = ujung yang ditarik
                v.fill([(at, y - d), (at, y + d), (at + inward * 1.6 * d, y)], layer)
        name, long = " ".join(t.label.split()[1:]), (t.end - t.start - 3.2 * 0.28 * pitch) / unit
        if text_width(name, size) > long:         # tendon terpendek di skala kecil: nomornya saja
            name = name.split()[0]
        text = name + (f"  2 × {source.project.materials.tendon.strands} strand" if (t.end - t.start) / unit > 48 else "")
        v.text(text, ((t.start + t.end) / 2, y + 0.75 * size * unit), size)
    p.notes(["Setiap garis mewakili dua tendon: kiri dan kanan as box.", "Segitiga di ujung garis = ujung yang ditarik. Ujung tanpa segitiga adalah angkur mati.",
             "Nama tendon kantilever diikuti segmen angkurnya, bila muat."], (AREA[0] + 2, AREA[3] - tall - 6), 110.0)


# --- daftar --------------------------------------------------------------------------------------------------

def jacking_force(source: Source) -> float:
    """Gaya tarik satu tendon di dongkrak, kN."""
    m = source.project.materials
    return m.strand.jacking_stress * m.strand.area * m.tendon.strands / 1000


def stressed_at(source: Source) -> dict[str, tuple[str, float]]:
    """Stage dan hari setiap group tendon ditarik."""
    return {name: (s.stage.name, s.stage.day) for s in source.states for name in s.new_tendons}


def _list(p: Plate, source: Source, some: Sequence[Pair]) -> None:
    m, when = source.project.materials, stressed_at(source)
    force = jacking_force(source)
    rows = []
    for x in some:
        t = x.tendon
        stage, day = when.get(t.group, ("", None))
        rows.append((t.label, KIND[t.kind], 2, m.tendon.strands, fixed(t.start, 3), fixed(t.end, 3), fixed(x.length, 3), fixed(force, 0), STRESSED[t.stressing],
                     stage, "" if day is None else fixed(day, 0)))
    x0 = (AREA[0] + AREA[2] - sum(c.width for c in _LIST)) / 2
    low = p.table((x0, AREA[3] - 1), _LIST, rows, "Daftar tendon")
    s = m.strand
    p.notes([f"Tendon {m.tendon.name}, {m.tendon.strands} strand {s.name}, luas {fixed(s.area, 1)} mm² per strand, f_pu {fixed(s.fpu, 0)} MPa. "
             f"Diameter ducting {mm(m.tendon.duct)} mm.",
             f"Gaya tarik di dongkrak = {fixed(s.jacking_ratio, 2)} f_pu × luas tendon. Panjang antar angkur, belum termasuk strand untuk dongkrak.",
             "Panjang ulur tidak ada di gambar ini."], (x0, low - 3), 300.0)


# --- potongan ducting ------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Ducts:
    """Sambungan yang ukuran box dan letak ductingnya sama. Kemiringan deknya boleh berbeda."""
    joints: tuple[Joint, ...]
    passing: tuple[DeckTendon, ...]               # di sambungan pertama, sisi kiri


def passing(source: Source, station: float) -> list[DeckTendon]:
    """Tendon kiri yang ada di satu stasiun, termasuk yang berangkur tepat di sana."""
    return [t for t, _, _ in source.geometry.tendons if t.side == "L" and t.start - TOL <= station <= t.end + TOL]


def spot(t: DeckTendon, station: float) -> tuple[float, float]:
    """y dari as box dan kedalaman dari muka pelatnya, m."""
    at = np.array([station])
    return float(duct_at(t, 0, at)[0]), float(duct_at(t, 1, at)[0])


def same_ducts(source: Source) -> list[Ducts]:
    found: dict[tuple, list[Joint]] = {}
    for j in source.geometry.joints:
        here = passing(source, j.station)
        if here:
            d = j.section.dims
            key = (j.section.solid, tuple(np.round(d.values(), 4)),
                   tuple(sorted((t.kind, *np.round(spot(t, j.station), 4), t.label.split()[1]) for t in here)))
            found.setdefault(key, []).append(j)
    return [Ducts(tuple(x), tuple(passing(source, x[0].station))) for x in found.values()]


def _short(name: str) -> str:
    """``P2 DS SG05 | P2 DS SG04`` menjadi ``P2 DS SG05|SG04``."""
    left, _, right = name.partition(" | ")
    a, b = left.rpartition(" "), right.rpartition(" ")
    return f"{left}|{b[2]}" if right and a[0] == b[0] else re.sub(r" \| ", "|", name)


def _ducts(p: Plate, source: Source, some: Sequence[Ducts], every: Sequence[Ducts]) -> None:
    g = source.geometry
    boxes = [parts.section_box(d.joints[0].section) for d in every]
    wide, high, low = max(b[2] - b[0] for b in boxes), max(b[3] for b in boxes), min(b[1] for b in boxes)
    cell_w, cell_h = (AREA[2] - AREA[0]) / 2, (AREA[3] - AREA[1]) / 2
    scale = max(fitting(wide, cell_w - 34), fitting(high - low, cell_h - 38))
    unit, duct = scale / 1000.0, source.project.materials.tendon.duct
    half, tall = (cell_w - 4) / 2 * unit, cell_h - 15
    for k, one in enumerate(some):
        x, y = AREA[0] + (k % 2) * cell_w + 2, AREA[3] - (k // 2 + 1) * cell_h + 13
        joint = one.joints[0]
        s, station = joint.section, joint.station
        up = high + 14 * unit
        v = p.view((-half, up - tall * unit, half, up), scale, (x, y))
        parts.outline(v, s)
        top = parts.section_box(s)[3]
        v.dimension((parts.section_box(s)[2], 0), (parts.section_box(s)[2], -s.dims.depth), (parts.section_box(s)[2] + 6 * unit, 0), 90)
        v.line((0, high + 3 * unit), (0, -s.dims.depth - 3 * unit), "BC_AS")
        spots: dict[bool, list[tuple[float, float, str, str]]] = {True: [], False: []}
        for t, path, _ in g.tendons:
            if t.start - TOL <= station <= t.end + TOL:
                a, b = (float(np.interp(station, path[:, 0], path[:, i])) for i in (1, 2))
                v.circle((a, b), duct / 2, TENDON_LAYER[t.kind])
                if t.side == "L":                 # yang kanan cerminannya
                    end = min(abs(station - t.start), abs(station - t.end)) < TOL
                    spots[t.kind == "bottom"].append((a, b, t.label.split()[1] + ("*" if end else ""), TENDON_LAYER[t.kind]))
        for below, marks in spots.items():
            _labels(v, marks, below, -s.dims.depth if below else top)
        row = some[k // 2 * 2:k // 2 * 2 + 2]
        room = 14 if any(t.kind == "bottom" for d in row for t in d.passing) else 5
        y = max(y, y + tall - (up + max(d.joints[0].section.dims.depth for d in row)) / unit - room)     # dekat di bawah gambarnya
        middle = x + (cell_w - 4) / 2
        title = ", ".join(dict.fromkeys(_short(j.name) for j in one.joints))
        title = title if text_width(title, 2.0) < 1.5 * (cell_w - 8) else f"{_short(joint.name)}, dan {len(one.joints) - 1} sambungan lain"
        p.text(title, (middle, y - 1.5), parts.label_height(title, cell_w - 8, 2.2))
        stations = "Sta. " + "; ".join(fixed(j.station, 3) for j in one.joints)
        p.text(stations, (middle, y - 4.8), parts.label_height(stations, cell_w - 8, SMALL))
        text = f"Skala 1:{scale}. {2 * len(one.passing)} tendon. Dilihat ke arah stasiun turun."
        if any("*" in m[2] for marks in spots.values() for m in marks):
            text += " * = diangkur di sini."
        p.text(text, (middle, y - 7.6), SMALL)


def _labels(v, marks: list[tuple[float, float, str, str]], below: bool, edge: float) -> None:
    """Nama tendon di luar box, tegak, dengan garis ke ductingnya. Jaraknya dibuat cukup supaya tidak bertumpuk."""
    if not marks:
        return
    unit, gap = v.paper(1), v.paper(2.3)
    marks = sorted(marks)
    xs: list[float] = []
    for a, *_ in marks:
        xs.append(max(a, xs[-1] + gap) if xs else a)
    shift = sum(x - m[0] for x, m in zip(xs, marks)) / len(xs)                # tengah kelompoknya tetap di atas ductingnya
    side = -1 if below else 1
    knee, end = edge + side * 2.5 * unit, edge + side * 6 * unit
    for x, (a, b, name, layer) in zip(xs, marks):
        x -= shift
        v.poly([(a, b), (a, edge + side * 0.6 * unit), (x, knee), (x, end)], "BC_SELIMUT")
        v.text(name, (x, end + side * 0.5 * unit), 1.5, Align.MIDDLE_RIGHT if below else Align.MIDDLE_LEFT, 90)


# --- koordinat ---------------------------------------------------------------------------------------------------

def _groups(source: Source, found: Sequence[Pair]) -> list[tuple[str, list[Pair]]]:
    """Tendon kantilever per pier dan tendon bentang per bentang, paling banyak ``_PER_TABLE`` pasang per lembar."""
    groups: dict[str, list[Pair]] = {}
    for x in found:
        groups.setdefault(x.tendon.label.split()[0], []).append(x)
    out = []
    for name, some in groups.items():
        pages = split(some, _PER_TABLE)
        out += [(name + (f" ({k} dari {len(pages)})" if len(pages) > 1 else ""), list(page)) for k, page in enumerate(pages, 1)]
    return out


def _coordinates(p: Plate, source: Source, title: str, some: Sequence[Pair]) -> None:
    """Baris sambungan, kolom tendon; isinya jarak dari as box dan kedalaman dari muka pelat."""
    first, last = min(x.tendon.start for x in some), max(x.tendon.end for x in some)
    stations = {}
    for j in source.geometry.joints:
        if first - TOL <= j.station <= last + TOL:
            stations.setdefault(round(j.station, 6), _short(j.name))
    for x in some:                                # angkur yang tidak di sambungan
        for at in (x.tendon.start, x.tendon.end):
            stations.setdefault(round(at, 6), f"Angkur {x.number}")
    width = min(19.0, (AREA[2] - AREA[0] - 58) / len(some))
    columns = [Column("Sambungan", 38, "left"), Column("Sta.", 18), *(Column(" ".join(x.tendon.label.split()[1:]), width) for x in some)]
    rows = []
    for at in sorted(stations):
        cells = []
        for x in some:
            t = x.tendon
            inside = t.start - TOL <= at <= t.end + TOL
            y, z = spot(t, at) if inside else (0.0, 0.0)
            end = inside and min(abs(at - t.start), abs(at - t.end)) < TOL
            cells.append(f"{mm(abs(y))} / {mm(z)}{'*' if end else ''}" if inside else "")
        rows.append((stations[at], fixed(at, 3), *cells))
    space = AREA[3] - AREA[1] - 24
    row = max(2.4, min(4.4, (space - 10) / len(rows)))
    size = min(SMALL, 0.62 * row)
    x0 = (AREA[0] + AREA[2] - sum(c.width for c in columns)) / 2
    low = p.table((x0, AREA[3] - 1), columns, rows, f"Koordinat tendon {title}, mm: jarak dari as box / kedalaman", row, size)
    bottom = any(x.tendon.kind == "bottom" for x in some)
    top = any(x.tendon.kind != "bottom" for x in some)
    where = " dan ".join(t for t, on in (("dari muka atas dek untuk tendon di pelat atas", top), ("dari sisi bawah box untuk tendon di pelat bawah", bottom)) if on)
    p.notes([f"Kedalaman diukur ke as ducting, {where}.", "Tendon kiri dan kanan as box simetris, jadi jaraknya ditulis sekali. * = angkur."],
            (x0, low - 3), 300.0)
