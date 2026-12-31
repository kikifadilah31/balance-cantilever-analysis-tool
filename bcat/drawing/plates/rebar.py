"""Kelompok Tulangan box: potongan dan tampak web setiap segmen dengan daftar tulangannya, lalu rekapitulasinya."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from ezdxf.enums import TextEntityAlignment as Align

from bcat.drawing.plates.board import AREA, SMALL, Column, Plate, Spec, View, fitting, split, table_rows, wrap
from bcat.drawing.plates.parts import Source, fixed, label_height
from bcat.rebar.batch import ACROSS, ZONES
from bcat.rebar.detail import bars_text
from bcat.rebar.places import faces, place
from bcat.rebar.segments import CutResult, Segment, wrong_zones
from bcat.rebar.takeoff import Item, deepest, ordered, takeoff
from bcat.segmentation.check import whole_volume
from bcat.segmentation.issues import num

STAMP = "BELUM FINAL: lentur melintang belum termasuk"
_ITEMS = (Column("Bagian", 37, "left"), Column("Tulangan", 23), Column("Jumlah", 12, "right"), Column("Panjang m", 14, "right"),
          Column("Berat kg", 15, "right"))
_ALL = (Column("Segmen", 38, "left"), Column("Pelat atas, kantilever", 24), Column("Pelat atas, dalam sel", 24), Column("Pelat bawah", 24),
        Column("Web kiri", 21), Column("Web kanan", 21), Column("Sengkang setiap web", 29), Column("Torsi pelat atas", 22),
        Column("Torsi pelat bawah", 22), Column("Berat kg", 18, "right"), Column("kg/m³", 14, "right"), Column("Rasio terbesar", 16, "right"),
        Column("Hasil", 23))
_WEIGHT_NOTE = "Berat dari panjang bersih: sambungan lewatan, kait, dan sisa potongan belum termasuk."


@dataclass(frozen=True)
class Drawn:
    """Segmen yang ukuran dan tulangannya sama, digambar sekali."""
    segments: tuple[Segment, ...]
    items: tuple[Item, ...]

    @property
    def one(self) -> Segment:
        return self.segments[0]

    @property
    def weight(self) -> float:
        return sum(i.weight for i in self.items)


def title_of(s: Segment) -> str:
    """``P02_DS_SG05`` menjadi ``P02 DS SG05``."""
    return s.name.replace("_", " ")


def drawn(source: Source) -> list[Drawn]:
    found: dict[tuple, list[Segment]] = {}
    for s in source.rebar.segments if source.rebar else ():
        if s.solid:
            continue
        ends = sorted(tuple(round(v, 2) for v in c.data.box) for c in (ordered(s)[0], ordered(s)[-1]))
        key = (round(s.block.length, 4), round(whole_volume(source.geometry.sections, s.block), 1), tuple(ends), tuple(sorted((z, b.diameter, b.spacing, b.count) for z, b in s.bars.items())))
        found.setdefault(key, []).append(s)
    return [Drawn(tuple(group), tuple(takeoff(group[0], source.rebar.rules))) for group in found.values()]


def specs(source: Source) -> list[Spec]:
    if source.rebar is None:
        return []
    found = drawn(source)
    pages = split(found, 2)
    out = [Spec("Tulangan box " + ", ".join(title_of(d.one) for d in some), lambda p, some=some: _segments(p, source, some), STAMP)
           for some in pages]
    tables = split(source.rebar.segments, table_rows(_ALL, AREA[3] - AREA[1] - 62))
    for k, some in enumerate(tables, 1):
        out.append(Spec("Rekapitulasi tulangan box" + (f" ({k} dari {len(tables)})" if len(tables) > 1 else ""),
                        lambda p, some=some, last=k == len(tables): _summary(p, source, some, last), STAMP))
    return out


# --- satu segmen ------------------------------------------------------------------------------------------------

def _segments(p: Plate, source: Source, some: Sequence[Drawn]) -> None:
    room = (AREA[3] - 9 - AREA[1]) / 2
    cuts = [deepest(d.one).data for d in some]
    bounds = [c.cut.outline.bounds for c in cuts]
    wide, tall = max(b[2] - b[0] for b in bounds), max(b[3] - b[1] for b in bounds)
    long = max(d.one.block.length for d in some)
    table = sum(c.width for c in _ITEMS)
    space = AREA[2] - AREA[0] - table - 4
    scale = max(fitting(tall, room - 34), fitting(wide + long, space - 62))
    unit = scale / 1000.0
    for k, one in enumerate(some):
        top = AREA[3] - 9 - k * room
        s, cut = one.one, deepest(one.one)
        x0, _, x1, _ = cut.data.cut.outline.bounds
        low, high = cut.data.middle
        half = (x1 - x0) / 2 + 22 * unit
        up = max(cut.data.cut.outline.bounds[3], high) + 10 * unit
        name = ", ".join(title_of(x) for x in one.segments)
        p.text(name, (AREA[0], top - 2), min(2.8, label_height(name, 280, 2.8)), Align.MIDDLE_LEFT)
        v = p.view((cut.data.axis - half, up - (room - 17) * unit, cut.data.axis + half, up), scale, (AREA[0], top - 5 - (room - 17)))
        _section(v, source, s, cut)
        x = AREA[0] + 2 * half / unit
        under = max(top - room + 9, top - 5 - (up - low) / unit - 11)          # dekat di bawah gambarnya
        p.text(f"Potongan di sta. {fixed(cut.data.station, 3)}, skala 1:{scale}", (AREA[0] + half / unit, under), SMALL)
        length = s.block.length
        side = p.view((-9 * unit, up - (room - 17) * unit, length + 9 * unit, up), scale, (x, top - 5 - (room - 17)))
        _web(side, source, s, high)
        p.text(f"Tampak samping web, skala 1:{scale}", (x + length / unit / 2 + 9, under), SMALL)
        _items(p, source, one, (AREA[2] - table, top - 6))
        if k:
            p.line((AREA[0], top + 1.5), (AREA[2], top + 1.5), "BC_TABEL")


def _section(v: View, source: Source, s: Segment, cut: CutResult) -> None:
    data, rules = cut.data, source.rebar.rules
    outline = data.cut.outline
    v.poly(list(outline.exterior.coords)[:-1], "BC_SEGMEN", close=True)
    for ring in outline.interiors:
        v.poly(list(ring.coords)[:-1], "BC_RONGGA", close=True)
    for d in data.cut.ducts:
        v.circle((d.x, d.y), d.diameter / 2, "BC_SELIMUT")
    placed, wrong = place(data, s.bars, rules), wrong_zones(s)
    for hoop in placed.hoops:
        v.poly(hoop, "BC_SENGKANG", close=True)
    for leg in placed.legs:
        v.line(*leg, "BC_SENGKANG")
    for line in placed.across.values():
        v.poly(line, "BC_SENGKANG")
    for zone, spots in placed.along.items():
        bars = s.bars[zone]
        radius = max(bars.diameter / 2000, v.paper(0.22))
        for x, y in spots:
            for shift in (-radius, radius) if bars.count > 1 else (0.0,):
                v.circle((x + shift, y), radius, "BC_TULANGAN", solid=True)
    _marks(v, s, cut, wrong)


def _marks(v: View, s: Segment, cut: CutResult, wrong: set) -> None:
    """Tulangan setiap bagian di sekeliling gambarnya. Yang tidak memenuhi berwarna merah."""
    data = cut.data
    x0, _, x1, y1 = data.cut.outline.bounds
    low, high = data.middle
    left, right = faces(data, -1), faces(data, 1)
    middle, axis = low + 0.55 * (high - low), data.axis

    def note(zone, at: tuple[float, float], to: tuple[float, float], align=Align.MIDDLE_CENTER) -> None:
        if zone in s.bars:
            v.text(bars_text(zone, s.bars[zone]), at, 1.7, align, layer="BC_TANDA" if zone in wrong else "BC_TEKS")
            gap = v.paper(1.4)
            start = (at[0], at[1] - np.sign(at[1] - to[1]) * gap) if align == Align.MIDDLE_CENTER else at
            v.line(start, to, "BC_SELIMUT")

    top = y1 + v.paper(8)
    for zone, x in (("top_cant", (x0 + left(high)[0]) / 2), ("top_cell", axis - 0.25 * (right(high)[0] - axis))):
        note(zone, (x, top), (x, data.upright(x)[1] - 0.08))
    if "at_top" in s.bars:
        x = (right(high)[0] + x1) / 2
        note("at_top", (x, top), (right(high)[0] - 0.1, data.upright(right(high)[0] - 0.1)[1] - 0.05))
    for zone, face, side in (("web_left", left, -1), ("web_right", right, 1)):
        x = face(middle)[0]
        note(zone, (x + side * v.paper(5), middle), (x - side * 0.08, middle), Align.MIDDLE_LEFT if side > 0 else Align.MIDDLE_RIGHT)
    note("stirrup", (axis, middle + v.paper(1.2)), (axis, middle))
    v.line((axis, middle), (left(middle)[1] - 0.05, middle), "BC_SELIMUT")
    foot = low - v.paper(6)
    note("bot", (axis - 0.4 * (axis - left(low)[0]), foot), (axis - 0.4 * (axis - left(low)[0]), low + 0.08))
    note("at_bot", (axis + 0.5 * (axis - left(low)[0]), foot), (axis + 0.5 * (axis - left(low)[0]), low + 0.05))
    v.dimension((x1, high), (x1, low), (x1 + v.paper(12), high), 90)


def _web(v: View, source: Source, s: Segment, high: float) -> None:
    """Web dari samping: tinggi box sebenarnya di sepanjang segmen, sengkang, dan batang memanjangnya."""
    rules, cuts = source.rebar.rules, ordered(s)
    start, long, cover = s.block.start, s.block.length, rules.cover / 1000
    at = np.array([c.data.station - start for c in cuts])
    deep = np.array([c.data.middle[1] - c.data.middle[0] for c in cuts])
    xs = np.unique(np.concatenate(([0.0, long], np.clip(at, 0, long))))
    lows = high - np.interp(xs, at, deep)
    v.poly([(0.0, high), (long, high), *zip(xs[::-1], lows[::-1])], "BC_SEGMEN", close=True)
    if tie := s.bars.get("stirrup"):
        step = tie.spacing / 1000
        for x in np.arange(step / 2, long, step):
            v.line((x, high - cover), (x, float(np.interp(x, xs, lows)) + cover), "BC_SENGKANG")
        mid = long / 2 - step / 2
        first = step * round(mid / step) + step / 2
        y = high + v.paper(4)
        v.text(f"{bars_text('stirrup', tie)}", (long / 2, y), 1.7)
        v.line((first, y - v.paper(1.3)), (first, high - cover), "BC_SELIMUT")
    if bars := s.bars.get("web_left"):
        for k, c in enumerate((cuts[0],)):
            spots = place(c.data, s.bars, rules).along["web_left"]
            depth = c.data.middle[1] - c.data.middle[0]
            for part in [(c.data.middle[1] - y) / depth for _, y in spots]:     # mengikuti tinggi boxnya
                v.poly([(x, high - part * float(high - low)) for x, low in zip(xs, lows)], "BC_TULANGAN")
        v.text(bars_text("web_left", bars), (long + v.paper(1.5), high - 0.5 * float(deep[-1])), 1.7, Align.BOTTOM_CENTER, -90)
    foot = float(lows.min()) - v.paper(5)
    v.dimension((0.0, foot + v.paper(1)), (long, foot + v.paper(1)), (0.0, foot))


def _items(p: Plate, source: Source, one: Drawn, at: tuple[float, float]) -> None:
    s = one.one
    rows = []
    for i in one.items:
        what = ZONES[i.zone] if i.zone != "stirrup" else "Sengkang, " + i.what[:1].lower() + i.what[1:]
        size = f"D{num(i.bars.diameter, 0)}-{num(i.bars.spacing, 0)}"
        rows.append((what, size if i.zone in ACROSS else bars_text(i.zone, i.bars), i.number, fixed(i.length, 2), fixed(i.weight, 0)))
    volume = whole_volume(source.geometry.sections, s.block)
    rows.append(("Jumlah satu segmen", "", "", "", fixed(one.weight, 0)))
    low = p.table(at, _ITEMS, rows, "Daftar tulangan satu segmen")
    lines = [f"Beton {fixed(volume, 2)} m³, tulangan {fixed(one.weight / volume, 0)} kg/m³." + (f" Ada {len(one.segments)} segmen seperti ini."
                                                                                              if len(one.segments) > 1 else ""),
             f"Selimut {num(source.rebar.rules.cover, 0)} mm ke sengkang; f_y {num(source.rebar.rules.fy, 0)} MPa.", _WEIGHT_NOTE]
    low = p.notes(lines, (at[0], low - 2), sum(c.width for c in _ITEMS))
    failed = [x for x in one.segments if not x.ok]
    if failed:
        worst = max(failed, key=lambda x: x.worst.worst[0].ratio)
        text = f"TIDAK MEMENUHI: {', '.join(title_of(x) for x in failed)}. {worst.worst.worst[0].name} {num(worst.worst.worst[0].ratio, 2)} kali yang tersedia."
        from_top = low - 2
        for part in wrap(text, sum(c.width for c in _ITEMS) - 2, 1.8):
            p.text(part, (at[0], from_top - 1), 1.8, Align.MIDDLE_LEFT, layer="BC_TANDA")
            from_top -= 3


# --- rekapitulasi -------------------------------------------------------------------------------------------------

def _summary(p: Plate, source: Source, some: Sequence[Segment], last: bool) -> None:
    rows, bad = [], []
    for s in some:
        if s.solid:
            rows.append((title_of(s), *[""] * 10, "", "Solid"))
            continue
        weight = sum(i.weight for i in takeoff(s, source.rebar.rules))
        ratio = s.worst.worst[0].ratio
        if not s.ok:
            bad.append(len(rows))
        rows.append((title_of(s), *(bars_text(z, s.bars[z]) if z in s.bars else "tidak perlu" for z in ZONES), fixed(weight, 0),
                     fixed(weight / whole_volume(source.geometry.sections, s.block), 0), fixed(ratio, 2), "Memenuhi" if s.ok else "Tidak memenuhi"))
    x = (AREA[0] + AREA[2] - sum(c.width for c in _ALL)) / 2
    low = p.table((x, AREA[3] - 9), _ALL, rows, "Tulangan terpasang setiap segmen", bad=bad)
    if not last:
        return
    totals: dict[float, float] = defaultdict(float)
    for s in source.rebar.segments:
        for i in takeoff(s, source.rebar.rules):
            totals[i.bars.diameter] += i.weight
    sizes = sorted(totals)
    columns = (Column("Diameter", 24, "left"), *(Column(f"D{num(d, 0)}", 18, "right") for d in sizes), Column("Jumlah", 20, "right"))
    p.table((x, low - 3), columns, [("Berat, ton", *(fixed(totals[d] / 1000, 1) for d in sizes), fixed(sum(totals.values()) / 1000, 1))],
            "Berat tulangan box seluruh jembatan")
    p.notes([_WEIGHT_NOTE, "Ruas solid belum didesain, jadi tidak ada di berat ini. Di SGPT yang sebagian solid, tulangan bagian berongganya dianggap menerus.",
             "2D32-100 = dua batang per ikat. Sengkang ditulis dengan jumlah kaki di setiap web."],
            (x + sum(c.width for c in columns) + 10, low - 3), 150.0)
