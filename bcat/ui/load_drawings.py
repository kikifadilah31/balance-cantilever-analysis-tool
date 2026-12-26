"""Gambar SVG halaman Pembebanan: beban mati, lajur dan pola lalu lintas, angin, suhu, dan penurunan. Tanpa NiceGUI."""

from __future__ import annotations

import html
import math
from collections.abc import Callable, Sequence

import numpy as np

from bcat.loads.permanent import dead_parts
from bcat.loads.thermal import profile, strips
from bcat.loads.traffic import Bend, Traffic, spans_text
from bcat.loads.wind import Wind
from bcat.project.model import Barrier, DeadLoads, EdgeBarrier, Project, ThermalLoads, TrafficLoads
from bcat.segmentation.issues import num
from bcat.segmentation.layout import bearing_station
from bcat.segmentation.profile import DeckSections, Section
from bcat.sni.loads.lane_d import HasilPola, lebar_lajur_m
from bcat.substructure.geometry import pier_side
from bcat.ui.drawings import (_HALO, NARROW, PAD, W, _block_shape, _force, _glyph, _line, _line_elements, _pier, _plan,
                              _restraint, _soffit, _span_dimension, _spread, _text, _with_piers)

#: Warna tiap beban, sama di semua gambar halaman ini.
COLOR = {"MA": "var(--seri-2)", "BTR": "var(--seri-1)", "BGT": "var(--seri-2)", "TB": "var(--seri-3)", "TR": "var(--bahaya)",
         "EWS": "var(--seri-1)", "EWL": "var(--seri-3)", "naik": "var(--bahaya)", "turun": "var(--seri-1)", "ES": "var(--seri-2)"}
ASPHALT = "var(--beton-tepi)"
_WIDTH, _MARGIN = 960.0, 74.0


class _Across:
    """Penampang dengan muka dek di ``deck``. Dilihat ke arah stasiun turun, jadi y positif di kanan."""

    def __init__(self, section: Section, deck: float, reach: float = 0.0, below: float | None = None):
        outer = section.outer
        self.half, self.deck, self.section = max(float(np.abs(outer[:, 0]).max()), reach), deck, section
        self.scale = (_WIDTH - 2 * _MARGIN) / (2 * self.half)
        self.cut = below is not None              # hanya bagian atas box, sampai ``below`` di bawah muka dek
        self.bottom = self.z(float(outer[:, 1].min()) if below is None else -below)

    def y(self, v: float) -> float:
        return _WIDTH / 2 + v * self.scale

    def z(self, v: float) -> float:
        return self.deck - v * self.scale

    def box(self) -> str:
        rings = "".join("M" + "L".join(f"{self.y(a):.1f},{self.z(b):.1f}" for a, b in ring) + "Z" for ring in self.section.rings)
        clip = f'<clipPath id="atas"><rect x="0" y="0" width="{_WIDTH:g}" height="{self.bottom:.1f}"/></clipPath>' if self.cut else ""
        cut = 'clip-path="url(#atas)"' if self.cut else ""
        return clip + (f'<path d="{rings}" fill="var(--beton)" fill-rule="evenodd" stroke="var(--beton-tepi)" stroke-width="1.6" '
                       f'stroke-linejoin="round" {cut}/>')

    def rect(self, a: float, b: float, low: float, high: float, style: str, tip: str = "") -> str:
        hover = f' data-tip="{html.escape(tip)}"' if tip else ""
        return (f'<rect x="{self.y(a):.1f}" y="{self.z(high):.1f}" width="{(b - a) * self.scale:.1f}" '
                f'height="{(high - low) * self.scale:.1f}" {style}{hover}/>')

    def _solid(self, ring: Sequence[tuple[float, float]], style: str, name: str, b: Barrier | EdgeBarrier) -> str:
        points = " ".join(f"{self.y(a):.1f},{self.z(v):.1f}" for a, v in ring)
        tip = f"{name}\nLuas {num(b.area)} m²\nBerat {num(b.weight)} kN/m"
        return f'<polygon points="{points}" {style} stroke-linejoin="round" data-tip="{html.escape(tip)}"/>'

    def barriers(self, dead: DeadLoads, style: str) -> list[str]:
        """Barrier tepi menurut bentuknya, dan beban lain sebagai kotak dengan luas dan tinggi menurut isian."""
        half, out = float(np.ptp(self.section.outer[:, 0])) / 2, []
        for sign in dead.edge.signs if dead.edge else ():
            ring = [(sign * (half - a), v) for a, v in dead.edge.outline]
            out.append(self._solid(ring, style, f"Barrier {'kiri' if sign > 0 else 'kanan'}", dead.edge))
        for b in dead.barriers:
            a = b.area / b.height / 2
            out.append(self._solid([(b.y - a, 0), (b.y + a, 0), (b.y + a, b.height), (b.y - a, b.height)], style, b.name, b))
        return out

    def close(self, out: Sequence[str], label: str) -> str:
        axis = _line(self.y(0), 8, self.y(0), self.bottom + 8, 'stroke-dasharray="8 3 2 3" pointer-events="none"')
        foot = self.bottom + 28
        words = "Ukuran dalam m. Dilihat ke arah stasiun turun (DS)." + (" Bagian bawah box tidak digambar." if self.cut else "")
        note = _text(_MARGIN, foot, words, 13, "start", 'class="redup"')
        return (f'<svg viewBox="0 0 {_WIDTH:g} {foot + 8:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
                f'aria-label="{label}">{axis}{"".join(out)}{note}</svg>')


def _uniform(a: float, b: float, high: float, low: float, color: str, gap: float = 34.0) -> str:
    """Beban merata: garis atas dengan panah ke bawah."""
    count = max(2, round((b - a) / gap) + 1)
    return _glyph(f"M{a:.1f},{high:.1f}H{b:.1f}", color, 1.6) + "".join(
        _force(v, high, v, low, color, 1.4) for v in np.linspace(a, b, count))


def _reach(section: Section, dead: DeadLoads) -> float:
    """Jarak terjauh dari as yang harus terlihat."""
    edge = float(np.abs(section.outer[:, 0]).max()) + (dead.edge.overhang if dead.edge else 0.0)
    return max([edge, *(abs(b.y) + b.area / b.height / 2 for b in dead.barriers)])


def _upright(x: float, high: float, low: float, text: str, right: bool = True, size: float = 14) -> str:
    """Ukuran tegak dengan tulisannya di samping garis."""
    ticks = "".join(_line(x - 3, v + 3, x + 3, v - 3, 'style="stroke-width:1.2"') for v in (high, low))
    return _line(x, high, x, low) + ticks + _text(x + (8 if right else -8), (high + low) / 2 + 5, text, size,
                                                  "start" if right else "end", _HALO)


def barrier_view(section: Section, edge: EdgeBarrier) -> str:
    """Satu barrier di tepi dek. Setiap ukurannya bernama sama dengan isiannya."""
    width, top, foot = 760.0, 62.0, 52.0
    scale = min(270 / (edge.height + edge.drop), 190 / edge.base_width)
    left = 300.0                                  # tepi dek; ruang di kirinya untuk ukuran

    def x(inward: float) -> float:
        return left + inward * scale

    def y(height: float) -> float:
        return top + (edge.height - height) * scale

    half = float(section.outer[:, 0].max())
    slab = float(-min(section.outer[np.abs(section.outer[:, 0] - half) < 1e-6][:, 1]))      # tebal di tepi dek
    low, right = y(-max(edge.drop, slab)), 610.0
    ring = "M" + "L".join(f"{x(half - a):.1f},{y(b):.1f}" for a, b in section.outer) + "Z"
    shape = " ".join(f"{x(a):.1f},{y(b):.1f}" for a, b in edge.outline)
    inner, upper, knee = edge.base_width - edge.overhang, edge.top_width - edge.overhang, edge.foot_height + edge.slope_height
    out = [f'<clipPath id="tepi"><rect x="0" y="0" width="{right:g}" height="{low + 14:.1f}"/></clipPath>',
           f'<path d="{ring}" fill="var(--beton)" stroke="var(--beton-tepi)" stroke-width="1.4" clip-path="url(#tepi)"/>',
           f'<polygon points="{shape}" fill="var(--beton-gelap)" stroke="var(--beton-tepi)" stroke-width="1.8" stroke-linejoin="round"/>',
           _line(x(0), y(0), x(0), low + foot, 'stroke-dasharray="4 3"'),
           _line(x(-edge.overhang), y(-edge.drop), x(-edge.overhang), low + foot, 'stroke-dasharray="4 3"'),
           _line(x(inner), y(0), x(inner), low + foot, 'stroke-dasharray="4 3"'),
           _span_dimension(x(-edge.overhang), x(upper), y(edge.height) - 14, f"Lebar atas {num(edge.top_width)}", 14),
           _span_dimension(x(-edge.overhang), x(inner), low + foot - 4, "", 14),
           _text(x(inner) + 8, low + foot + 1, f"Lebar bawah {num(edge.base_width)}", 14, "start")]
    if edge.overhang:
        level = low + 22
        out += [_span_dimension(x(-edge.overhang), x(0), level, "", 14),
                _text(x(-edge.overhang) - 8, level + 5, f"Lewat tepi dek {num(edge.overhang)}", 14, "end")]
    near, far = x(inner) + 18, x(inner) + 178
    for a, b, name in ((edge.foot_height, 0.0, "Tinggi kaki"), (knee, edge.foot_height, "Tinggi miring")):
        if a - b > 1e-9:
            out.append(_upright(near, y(a), y(b), f"{name} {num(a - b)}"))
    out += [_line(x(inner) + 4, y(edge.foot_height), near + 6, y(edge.foot_height), 'opacity="0.6"'),
            _line(x(upper) + 4, y(knee), near + 6, y(knee), 'opacity="0.6"'),
            _line(x(upper) + 4, y(edge.height), far + 6, y(edge.height), 'opacity="0.6"'),
            _upright(far, y(edge.height), y(0), f"Tinggi barrier {num(edge.height)}")]
    if edge.drop:
        side = x(-edge.overhang) - 18
        out += [_line(side - 6, y(0), x(-edge.overhang) - 4, y(0), 'opacity="0.6"'),
                _line(side - 6, y(-edge.drop), x(-edge.overhang) - 4, y(-edge.drop), 'opacity="0.6"'),
                _upright(side, y(0), y(-edge.drop), f"Turun di sisi dek {num(edge.drop)}", False)]
    at = x(edge.inward), y(edge.centroid_height)
    out += [f'<circle cx="{at[0]:.1f}" cy="{at[1]:.1f}" r="5" fill="{COLOR["MA"]}" stroke="var(--permukaan)" stroke-width="1.6"/>',
            _text(x(-edge.overhang) - 18, at[1] - 4, "Titik berat", 14, "end"),
            _text(x(-edge.overhang) - 18, at[1] + 14, f"{num(abs(edge.inward))} {'di dalam' if edge.inward > 0 else 'di luar'} tepi", 14, "end"),
            _line(x(-edge.overhang) - 12, at[1] - 2, at[0] - 6, at[1] - 2)]
    note = f"Ukuran dalam m. Luas {num(edge.area)} m², berat {num(edge.weight)} kN/m di satu tepi. Tepi lain adalah cerminnya."
    bottom = low + foot + 24
    out.append(_text(20, bottom, note, 13, "start", 'class="redup"'))
    return (f'<svg viewBox="0 0 {width:g} {bottom + 10:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Bentuk barrier">{"".join(out)}</svg>')


def dead_view(section: Section, dead: DeadLoads) -> str:
    """Penampang dengan aspal dan barrier. Setiap ukurannya bernama sama dengan isiannya."""
    beside = [p for p in dead_parts(dead, float(np.ptp(section.outer[:, 0])))][bool(dead.asphalt):]
    sides = [sorted((p for p in beside if (p.y < 0) == left), key=lambda p: abs(p.y)) for left in (True, False)]
    heights = {**{b.y: b.height for b in dead.barriers}, **({p.y: dead.edge.height for p in beside[:len(dead.edge.signs)]} if dead.edge else {})}
    levels, tall = max(map(len, sides)), max(heights.values(), default=0.0)
    first = 34.0 if dead.asphalt else 10.0
    f = _Across(section, 0.0, _reach(section, dead))
    crest = first + 26 * levels + 46             # puncak tertinggi, dengan tempat panah beratnya
    f = _Across(section, crest + max(tall * f.scale, 74.0), f.half)
    out = [f.box(), *f.barriers(dead, 'fill="var(--beton-gelap)" stroke="var(--beton-tepi)" stroke-width="1.4"')]
    if dead.asphalt:
        a, thick = dead.asphalt_width / 2, dead.asphalt_thickness
        out.append(f.rect(-a, a, 0, thick, f'fill="{ASPHALT}"', f"Aspal\n{num(dead.asphalt)} kN/m"))
        top = f.z(thick)
        out += [_uniform(f.y(-a) + 24, f.y(a) - 24, top - 32, top - 2, COLOR["MA"]),
                _text(f.y(-f.half / 2 if any(abs(p.y) < 0.25 * f.half for p in beside) else 0.0), top - 39,
                      f"Aspal {num(dead.asphalt)} kN/m", 14, extra=f'font-weight="600" {_HALO}')]      # menghindari median
        at, inside = f.y(0.18 * f.half), f.z(-section.dims.top) + 34       # tulisannya di rongga box
        out += [_line(at, f.z(thick / 2), at, inside - 14, 'style="stroke:var(--tinta)"'),
                _text(at, inside, f"Tebal aspal {num(thick)}", 14, extra=_HALO)]
        out.append(_span_dimension(f.y(-a), f.y(a), 26, f"Lebar aspal {num(dead.asphalt_width)}", 14, f.y(0) + 90))
    for left, side in zip((True, False), sides):
        inward, anchor = (1, "start") if left else (-1, "end")
        for k, p in enumerate(side):
            x, crown, level = f.y(p.y), f.z(heights[p.y]), first + 26 * (k + 1)
            out += [_line(x, level - 4, x, crown - 34, 'opacity="0.6"'),
                    _span_dimension(min(x, f.y(0)), max(x, f.y(0)), level, f"y {num(p.y)}", 14),
                    _force(x, crown - 32, x, crown - 2, COLOR["MA"], 2.4),
                    _text(x + inward * 10, crown - 12, f"{num(p.weight)} kN/m", 14, anchor, f'font-weight="600" {_HALO}')]
    return f.close(out, "Aspal dan barrier")


def lane_view(section: Section, dead: DeadLoads, traffic: TrafficLoads, found: Traffic, p: HasilPola) -> str:
    """Lajur, lebar yang dibebani, dan tinggi gaya rem serta sentrifugal di penampang."""
    # Tabel 11 memberi lajur yang lebih sempit dari lebar nominalnya bila jumlahnya baru saja bertambah.
    lane, high = min(lebar_lajur_m(), traffic.roadway_width / found.lanes), traffic.force_height
    reach = max(_reach(section, dead), max(traffic.roadway_width, traffic.loaded_width) / 2)
    f = _Across(section, 0.0, reach)
    block = max(high, 1.2)
    f = _Across(section, 112 + block * f.scale, reach, 1.2)
    out = [f.box(), *f.barriers(dead, 'fill="none" stroke="var(--redup)" stroke-dasharray="4 3"')]
    for k in range(found.lanes):
        a = (k - found.lanes / 2) * lane
        used = k < found.braking_lanes
        style = (f'fill="{COLOR["TB"]}" fill-opacity="0.22" stroke="{COLOR["TB"]}"' if used else
                 'fill="var(--permukaan)" fill-opacity="0.4" stroke="var(--redup)"')
        out.append(f.rect(a + 0.06, a + lane - 0.06, 0, block, style, f"Lajur {k + 1}, digambar selebar {num(lane)} m"))
        out.append(_text(f.y(a + lane / 2), f.z(0) - 12, f"Lajur {k + 1}", 14, extra='pointer-events="none"'))
    a, top = traffic.loaded_width / 2, f.z(block)
    out += [_uniform(f.y(-a), f.y(a), top - 32, top - 5, COLOR["BTR"]),
            _span_dimension(f.y(-traffic.roadway_width / 2), f.y(traffic.roadway_width / 2), 26,
                            f"Lebar bersih {num(traffic.roadway_width)}", 14, f.y(0) + 100),
            _span_dimension(f.y(-a), f.y(a), 54, f"Lebar lajur D {num(traffic.loaded_width)}", 14, f.y(0) + 100),
            _text(f.y(0), top - 40, f"BTR {num(p.w_btr_kn_per_m)} kN/m", 14, extra=f'font-weight="600" {_HALO}')]
    level, at = f.z(high), f.y(0)
    side = 1 if found.bend_load(found.patterns[-1]) > 0 else -1           # y positif di kanan gambar
    if found.curved:
        out += [_force(at, level, at + side * 70, level, COLOR["TR"], 2.8),
                _text(at + side * 78, level + 5, "TR", 14, "start" if side > 0 else "end", f'font-weight="600" {_HALO}')]
    out += [f'<circle cx="{at:.1f}" cy="{level:.1f}" r="8" fill="var(--permukaan)" stroke="{COLOR["TB"]}" stroke-width="2.4"/>',
            f'<circle cx="{at:.1f}" cy="{level:.1f}" r="2.6" fill="{COLOR["TB"]}"/>',
            _text(at - side * 14, level + 5, "TB", 14, "end" if side > 0 else "start", f'font-weight="600" {_HALO}')]
    if high:
        out += [_line(at, level + 8, at, f.z(0)), _line(at - 5, f.z(0), at + 5, f.z(0)),
                _text(at - side * 8, (level + f.z(0)) / 2 + 5, f"Tinggi gaya {num(high)}", 14, "end" if side > 0 else "start", _HALO)]
    return f.close(out, "Lajur di penampang")


def _deck(project: Project, sections: DeckSections, x: Callable[[float], float], top: float, vertical: float, foot: float) -> list[str]:
    """Dek dan pier tampak samping, tanpa ukuran."""
    shapes = [(b, _block_shape(sections, b)) for b in sections.layout.blocks]
    out = []
    for i, p in enumerate(project.piers):
        y0 = top + _soffit(shapes, bearing_station(project, i)) * vertical
        out += _pier(pier_side(project, i), lambda v, at=p.station: x(at + v), y0, vertical, foot)[0]
        out.append(f'<rect x="{x(p.station) - 20:.1f}" y="6" width="40" height="22" rx="11" fill="var(--permukaan)" stroke="var(--redup)"/>')
        out.append(_text(x(p.station), 21.5, p.id, 13, extra='font-weight="600"'))
    edge = [(x(sections.layout.deck_start), top), (x(sections.layout.deck_end), top)]
    edge += [(x(s), top + d * vertical) for _, (stations, depth, _, _) in reversed(shapes)
             for s, d in zip(reversed(stations), reversed(depth))]
    out.append(f'<polygon points="{" ".join(f"{a:.1f},{b:.1f}" for a, b in edge)}" fill="var(--beton)" '
               'stroke="var(--beton-tepi)" stroke-width="1"/>')
    return out


def _loaded_spans(project: Project, p: HasilPola, x: Callable[[float], float], y: float) -> list[str]:
    out = []
    for k, (a, b) in enumerate(zip(project.piers, project.piers[1:]), 1):
        on = k in p.bentang_terbeban
        out += ["<g>" if on else '<g opacity="0.55">',
                _span_dimension(x(a.station), x(b.station), y, f"{num(b.station - a.station)} m" + (", dibebani" if on else ""), 13), "</g>"]
    return out


def pattern_view(project: Project, sections: DeckSections, found: Traffic, p: HasilPola) -> str:
    """Tampak samping satu pola: bentang yang dibebani, BTR, BGT, dan gaya rem pada tingginya di atas dek."""
    layout, piers, traffic = sections.layout, project.piers, project.loads.traffic
    s0, s1 = _with_piers(layout.deck_start, layout.deck_end, [pier_side(project, i) for i in range(len(piers))])
    scale = (W - PAD - 116) / (s1 - s0)           # di kanan ada ukuran Tinggi gaya

    def x(station: float) -> float:
        return PAD + (station - s0) * scale

    deepest = max(d for b in layout.blocks for d in _block_shape(sections, b)[1])
    height = traffic.force_height
    # Box dan tinggi gaya memakai skala tegak yang sama, cukup besar supaya gaya rem berada di atas panah BTR.
    vertical = min(max(100 / deepest, 32 / height if height else 0.0), 160 / deepest)
    lift = min(height * vertical, 120.0)
    top = 112.0 + lift
    level, foot = top - lift, top + deepest * vertical + 34
    low = min(20.0, max(12.0, lift - 12))         # tinggi panah BTR
    out = _deck(project, sections, x, top, vertical, foot)
    middle = [f for *_, f in p.p_tb_per_bentang]
    bold, last = f'font-weight="600" {_HALO}', 0.0
    words = top - low - 7 if traffic.braking == "point" else level - 9          # panah TB yang merata menutupi letak pertama
    for k, (number, at) in enumerate(zip(p.bentang_terbeban, found.points(p))):
        a, b = (min(max(piers[n].station, layout.deck_start), layout.deck_end) for n in (number - 1, number))
        out += [_uniform(x(a) + 3, x(b) - 3, top - low, top - 2, COLOR["BTR"], 26),
                _force(x(at), level - 50, x(at), top - 2, COLOR["BGT"], 4),
                _text(x(at), level - 56, f"BGT {num(p.p_bgt_kn)} kN", 14, extra=bold),
                _text((x(a) + x(at)) / 2 - 2, words, f"BTR {num(p.w_btr_kn_per_m)} kN/m", 14, extra=bold)]
        if traffic.braking == "point":
            out += [_force(x(at), level, x(at) + 72, level, COLOR["TB"], 4),
                    f'<circle cx="{x(at):.1f}" cy="{level:.1f}" r="4.5" fill="{COLOR["TB"]}" stroke="var(--permukaan)" stroke-width="1.4"/>',
                    _text(x(at) + 9, level - 9, f"TB {num(middle[k])} kN", 14, "start", bold)]
            last = x(at) + 78
        else:
            count = max(2, round((x(b) - x(a)) / 40))
            steps = np.linspace(x(a) + 3, x(b) - 3, count + 1)
            out += [_force(u, level, v - 5, level, COLOR["TB"], 2.6) for u, v in zip(steps, steps[1:])]
            out.append(_text(x(at) + 9, level - 9, f"TB {num(p.w_tb_per_garis)} kN/m", 14, "start", bold))
            last = x(b)
        edge = x(b)
    if lift:
        side = edge + 16
        out += [_line(last, level, side + 6, level, 'stroke-dasharray="4 3"'), _line(edge - 2, top, side + 6, top),
                _upright(side, level, top, f"Tinggi gaya {num(height)}")]
    y = foot + 26
    out += _loaded_spans(project, p, x, y)
    ratio = vertical / scale
    note = (f"Ukuran dalam m. Gaya rem TB bekerja {num(height)} m di atas muka dek. Kanan = stasiun naik (US). "
            f"Arah tegak digambar {num(ratio, 1)} kali arah memanjang.")
    out.append(_text(PAD, y + 22, note, 13, "start", 'class="redup"'))
    return (f'<svg viewBox="0 0 {W:g} {y + 32:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Beban lalu lintas {spans_text(p.bentang_terbeban)}">{"".join(out)}</svg>')


def bend_view(project: Project, sections: DeckSections, found: Traffic, p: HasilPola) -> str:
    """Denah satu pola: gaya sentrifugal di ruas dek yang melengkung, menjauhi pusat lengkungnya."""
    layout, bends = sections.layout, found.bends(p)
    elements = _line_elements(project, layout.deck_start, layout.deck_end)
    out_left = any(b.load > 0 for b in bends)
    reach, room = 36.0, 84.0                      # panah di luar tepi dek, dan ruang sampai tulisannya
    f = _plan(project, sections, elements, [v for b in bends for v in b[:2]], 50.0 + (room - 22 if out_left else 0.0),
              (max(24.0, reach) if out_left else 24.0, max(24.0, reach)))
    out = f.deck(elements)

    def covered_by_arrows(station: float) -> bool:
        """Panah ke kiri ada di dekat as pier ini, jadi namanya ditulis di sisi kanan."""
        at = f.line[f.index(station)]
        return any(b.load > 0 and np.hypot(*(f.line[f.index(b.start):f.index(b.end) + 1] - at).T).min() < 30 for b in bends)

    below = {pier.id for pier in project.piers if covered_by_arrows(pier.station)}
    largest = max((abs(b.load) for b in bends), default=1.0)
    labels: dict[int, list[tuple[float, float, Bend]]] = {1: [], -1: []}
    for b in bends:
        side, i, k = 1 if b.load > 0 else -1, f.index(b.start), f.index(b.end) + 1
        edge = f.upper if side > 0 else f.lower
        tips = edge + side * f.normal * reach * (0.45 + 0.55 * abs(b.load) / largest)
        tip = (f"Gaya sentrifugal\nStasiun {num(b.start)}–{num(b.end)}\n{num(abs(b.load))} kN/m ke {'kiri' if side > 0 else 'kanan'}"
               f"\nR {num(b.radius)} m")
        out.append(f'<polygon points="{f.points([*f.line[i:k], *tips[i:k][::-1]])}" fill="{COLOR["TR"]}" fill-opacity="0.12" '
                   f'data-tip="{html.escape(tip)}"/>')
        length = float(np.hypot(*np.diff(f.line[i:k], axis=0).T).sum())
        for s in np.linspace(b.start, b.end, max(2, round(length / 24) + 1)):
            a, z = (np.array([np.interp(s, f.stations, rows[:, c]) for c in (0, 1)]) for rows in (f.line, tips))
            out.append(_force(*a, *z, COLOR["TR"], 1.6))
        out.append(f'<polyline points="{f.points(f.line[i:k])}" fill="none" stroke="{COLOR["TR"]}" stroke-width="2.6" pointer-events="none"/>')
        middle = f.index((b.start + b.end) / 2)
        level = tips[i:k, 1].min() if side > 0 else tips[i:k, 1].max()
        labels[side].append((float(tips[middle, 0]), float(level), b))
    out += f.piers(project.piers, below)
    foot = float(f.lower[:, 1].max()) + (40 if below else 16)
    for side, found_labels in labels.items():
        if not found_labels:
            continue
        found_labels.sort(key=lambda v: v[0])
        lines = [(f"TR {num(abs(b.load))} kN/m ke {'kiri' if side > 0 else 'kanan'}",
                  f"R {num(b.radius)} m, stasiun {num(b.start, 2)}–{num(b.end, 2)}") for *_, b in found_labels]
        wide = max(7.4 * len(words) for pair in lines for words in pair) + 16
        places = _spread([v[0] for v in found_labels], wide)
        shift = max(0.0, 12 + wide / 2 - places[0]) or min(0.0, NARROW - 12 - wide / 2 - places[-1])
        y = min(v[1] for v in found_labels) - 28 if side > 0 else max(v[1] for v in found_labels) + 20
        for place, (first, second) in zip(places, lines):
            out += [_text(place + shift, y, first, 14, extra=f'font-weight="600" {_HALO}'), _text(place + shift, y + 17, second, 12.5, extra=_HALO)]
        foot = max(foot, y + 24)
    out += f.sides()
    ends = [float(f.line[f.index(pier.station), 0]) for pier in project.piers]
    y = foot + 26
    if min(np.diff(ends), default=0) > 90:        # tidak berlaku untuk dek yang berbelok balik
        out += _loaded_spans(project, p, lambda s: float(f.line[f.index(s), 0]), y)
        y += 24
    note = [f"TR menjauhi pusat lengkung dan bekerja {num(project.loads.traffic.force_height)} m di atas muka dek."
            if bends else "Pola ini tidak membebani bagian yang melengkung, jadi TR nol.",
            "Kiri dan kanan bila melihat ke stasiun naik, ke arah kanan gambar."
            + (f" Lengkung dek digambar {num(f.zoom, 1)} kali." if f.zoom > 1 else "")]
    out += [_text(24, y + 17 * n, words, 12.5, "start", 'class="redup"') for n, words in enumerate(note)]
    return (f'<svg viewBox="0 0 {NARROW:g} {y + 27:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="Gaya sentrifugal {spans_text(p.bentang_terbeban)}">{"".join(out)}</svg>')


# --- angin --------------------------------------------------------------------------------

def _svg(width: float, height: float, label: str, out: Sequence[str]) -> str:
    return (f'<svg viewBox="0 0 {width:g} {height:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-label="{label}">{"".join(out)}</svg>')


def _picked(project: Project, start: float, end: float) -> list[float]:
    """Tempat angka ditulis: ujung dek, pier utama, dan tengah bentang di antara pier utama."""
    inner = [p.station for p in project.piers[1:-1]]
    return [start, *sorted([*inner, *((a + b) / 2 for a, b in zip(inner, inner[1:]))]), end]


def wind_view(project: Project, sections: DeckSections, found: Wind) -> str:
    """Tampak samping bidang yang kena angin, yaitu box dan barrier, dengan besar EWS di bawahnya."""
    layout, piers = sections.layout, project.piers
    s0, s1 = _with_piers(layout.deck_start, layout.deck_end, [pier_side(project, i) for i in range(len(piers))])
    left = 118.0                                  # di kiri ada ukuran elevasi, di kanan tinggi barrier
    scale = (W - left - 148) / (s1 - s0)

    def x(station: float) -> float:
        return left + (station - s0) * scale

    def path(values: Callable[[int, int], float]) -> list[tuple[float, float]]:
        return [(x((e.element.start, e.element.end)[k]), values(n, k)) for n, e in enumerate(found.elements) for k in (0, 1)]

    def nearest(station: float) -> tuple[int, int]:
        return min(((n, k) for n in range(len(found.elements)) for k in (0, 1)),
                   key=lambda at: abs(found.elements[at[0]].element[1 + at[1]] - station))

    tallest = max(h for e in found.elements for h in e.heights)
    vertical = 120 / tallest
    top = 48.0 + found.barrier * vertical         # muka dek
    ground = top + (tallest - found.barrier) * vertical + 46
    out = _deck(project, sections, x, top, vertical, ground)
    # Bidang angin digambar dari tepi atas barrier, setinggi H.
    crest, bold = top - found.barrier * vertical, f'font-weight="600" {_HALO}'
    low = path(lambda n, k: crest + found.elements[n].heights[k] * vertical)
    ring = [(low[0][0], crest), (low[-1][0], crest), *reversed(low)]
    out.append(f'<polygon points="{" ".join(f"{a:.1f},{b:.1f}" for a, b in ring)}" fill="{COLOR["EWS"]}" fill-opacity="0.2" '
               f'stroke="{COLOR["EWS"]}" stroke-width="1.6" pointer-events="none"/>')
    out.append(_line(x(layout.deck_start), top, x(layout.deck_end), top, 'style="stroke:var(--beton-tepi)"'))
    marks = _picked(project, layout.deck_start, layout.deck_end)
    for station in marks:
        n, k = nearest(station)
        height = found.elements[n].heights[k]
        at = min(max(x(station), x(layout.deck_start) + 30), x(layout.deck_end) - 30)
        out.append(_text(at, crest + height * vertical / 2 + 8, f"H {num(height, 2)}", 14, extra=bold))
    side = x(layout.deck_end) + 14
    if found.barrier:
        out += [_line(x(layout.deck_end) + 2, crest, side + 6, crest), _line(x(layout.deck_end) + 2, top, side + 6, top),
                _upright(side, crest, top, f"Tinggi barrier {num(found.barrier)}")]
    side = x(min(layout.deck_start, s0)) - 16
    out += [_line(side - 6, top, x(layout.deck_start) - 2, top, 'opacity="0.6"'), _line(20, ground, W - 60, ground),
            _upright(side, top, ground, f"Elevasi {num(found.sni.z_m)}", False)]
    # Besar EWS di sepanjang dek.
    peak, base = found.range[1], ground + 122
    rise = 70 / peak
    line = path(lambda n, k: base - found.elements[n].loads[k] * rise)
    out += [f'<polygon points="{" ".join(f"{a:.1f},{b:.1f}" for a, b in [(line[0][0], base), *line, (line[-1][0], base)])}" '
            f'fill="{COLOR["EWS"]}" fill-opacity="0.2" stroke="{COLOR["EWS"]}" stroke-width="2" stroke-linejoin="round"/>',
            _line(20, base, W - 60, base), _text(x(layout.deck_start) - 10, base - 22, "EWS", 14, "end", 'font-weight="600"'),
            _text(x(layout.deck_start) - 10, base - 5, "kN/m", 13, "end", 'class="redup"')]
    for station in marks:
        n, k = nearest(station)
        value = found.elements[n].loads[k]
        at = min(max(x(station), x(layout.deck_start) + 26), x(layout.deck_end) - 26)
        out.append(_text(at, base - value * rise - 8, num(value), 14, extra=bold))
    y = base + 34
    for a, b in zip(piers, piers[1:]):
        out.append(_span_dimension(x(a.station), x(b.station), y, f"{num(b.station - a.station)} m", 13))
    ratio = vertical / scale
    out.append(_text(20, y + 24, "Ukuran dalam m. H: tinggi bidang yang kena angin, dari sisi bawah box sampai atas barrier, termasuk miringnya "
                                 f"dek. Arah tegak {num(ratio, 1)} kali arah memanjang.", 13, "start", 'class="redup"'))
    return _svg(W, y + 34, "Tinggi bidang angin", out)


def wind_plan(project: Project, sections: DeckSections, found: Wind) -> str:
    """Denah EWS_P dan EWL_P: semua panahnya searah sumbu Y global, juga di bagian dek yang melengkung."""
    layout = sections.layout
    # Dek berwarna beton semua; lengkungnya cukup di keterangan, supaya tidak rancu dengan warna EWS.
    elements = [(a, b, kind and "Straight", *words) for a, b, kind, *words in _line_elements(project, layout.deck_start, layout.deck_end)]
    gap, reach = 4.0, 64.0                        # dari ujung panah ke tepi dek, dan panah EWS terpanjang
    # Denahnya diputar supaya kedua ujung dek mendatar, jadi sumbu globalnya ikut berputar.
    turn = math.radians(found.angle)
    east, north = np.array([math.cos(turn), math.sin(turn)]), np.array([math.sin(turn), -math.cos(turn)])
    upward = north[1] <= 0                        # Y positif ke atas gambar: anginnya datang dari bawah
    room = gap + reach + 20
    f = _plan(project, sections, elements, [v for e in found.elements for v in e.element[1:]], 50.0 if upward else room + 14,
              (24.0, room) if upward else (room, 44.0))
    load = np.interp(f.stations, [v for e in found.elements for v in e.element[1:]], [v for e in found.elements for v in e.loads])
    edge = f.lower if upward else f.upper
    heads = edge - north * gap
    tails = heads - north * (load / found.range[1] * reach)[:, None]
    i, k = f.ends.start, f.ends.stop

    def at(rows: np.ndarray, station: float) -> np.ndarray:
        return np.array([np.interp(station, f.stations, rows[:, c]) for c in (0, 1)])

    out = f.deck(elements)
    out.append(f'<polygon points="{f.points([*heads[i:k], *tails[i:k][::-1]])}" fill="{COLOR["EWS"]}" fill-opacity="0.16" '
               f'stroke="{COLOR["EWS"]}" stroke-width="1.4" stroke-linejoin="round"/>')
    length = float(np.hypot(*np.diff(f.line[i:k], axis=0).T).sum())
    marks = np.linspace(layout.deck_start, layout.deck_end, max(4, round(length / 26)) + 1)
    half = float(np.hypot(*(f.line[i] - edge[i])))
    out += [_force(*at(tails, s), *at(heads, s), COLOR["EWS"], 1.8) for s in marks]
    out += [_force(*(at(f.line, s) - north * half), *at(f.line, s), COLOR["EWL"], 1.8) for s in (marks[1:] + marks[:-1]) / 2]
    for e in found.elements:                      # keterangan per elemen, di atas panahnya
        a, b = f.index(e.element.start), f.index(e.element.end) + 1
        low, high = map(num, e.loads)
        tip = (f"Elemen {e.element.id}\nStasiun {num(e.element.start)}–{num(e.element.end)}\nEWS {low if low == high else f'{low} → {high}'} kN/m"
               f"\nEWL {num(found.vehicle)} kN/m")
        out.append(f'<polygon points="{f.points([*f.line[a:b], *tails[a:b][::-1]])}" fill="transparent" data-tip="{html.escape(tip)}"/>')
    out += f.piers(project.piers, () if upward else {pier.id for pier in project.piers})
    bold = f'font-weight="600" {_HALO}'
    for station in _picked(project, layout.deck_start, layout.deck_end):
        x, y = at(tails, station) - north * 15
        out.append(_text(min(max(x, 24), NARROW - 24), y + 5, num(float(np.interp(station, f.stations, load))), 14, extra=bold))
    # Sumbu global di kiri keterangan.
    size = 36.0
    y = max(float(tails[i:k, 1].max()) + 30, float(f.lower[i:k, 1].max()) + (30 if upward else 48))
    corner = np.array([24 + max(0.0, -size * min(east[0], north[0])), y + max(0.0, -size * min(east[1], north[1]))])
    for way, name in ((east, "X"), (north, "Y")):
        x, v = corner + way * (size + 10)
        out += [_force(*corner, *(corner + way * size), "var(--tinta)", 1.8), _text(x, v + 4.5, name, 14, extra=bold)]
    note = ["EWS_P dan EWL_P searah sumbu Y global positif di semua elemen. EWS_N dan EWL_N sama besar ke arah sebaliknya.",
            "Panjang panah EWS sebanding dengan besarnya, dalam kN/m."
            + (f" Lengkung dek digambar {num(f.zoom, 1)} kali." if f.zoom > 1 else "")]
    left = max(corner[0] + size * max(east[0], north[0], 0.0) + 30, 24.0)
    out += [_text(left, y + 14 + 17 * n, words, 12.5, "start", 'class="redup"') for n, words in enumerate(note)]
    foot = max(y + 36, float(corner[1] + size * max(east[1], north[1], 0.0)) + 18)
    return _svg(NARROW, foot + 8, "Denah beban angin", out)


def wind_section(sections: DeckSections, dead: DeadLoads, found: Wind) -> str:
    """Penampang dengan letak EWS dan EWL. Ditiup ke kiri jembatan, yaitu ke kanan gambar."""
    middle = found.elements[len(found.elements) // 2]
    section = sections.at((middle.element.start + middle.element.end) / 2)
    height = float(np.ptp(section.outer[:, 1])) + found.barrier
    reach = _reach(section, dead) + 1.9           # tempat panah di kiri dan ukuran di kanan
    crown = max(found.vehicle_height, float(section.outer[:, 1].max()) + found.barrier)
    f = _Across(section, 0.0, reach)
    f = _Across(section, 34 + crown * f.scale, reach)
    half = float(section.outer[:, 0].max())
    edges = {s: float(section.outer[np.abs(section.outer[:, 0] - s * half) < 1e-6][:, 1].max()) for s in (1, -1)}
    out, style = [f.box()], 'fill="none" stroke="var(--redup)" stroke-dasharray="4 3"'
    for sign in dead.edge.signs if dead.edge else ():
        ring = [(sign * (half - a), v + edges[sign]) for a, v in dead.edge.outline]
        out.append(f._solid(ring, style, f"Barrier {'kiri' if sign > 0 else 'kanan'}", dead.edge))
    high, low = float(section.outer[:, 1].max()) + found.barrier, float(section.outer[:, 1].min())
    center, bold = (high + low) / 2, f'font-weight="600" {_HALO}'
    a, b = f.y(-half - 1.75), f.y(-half - 0.5)
    out += [_glyph(f"M{a:.1f},{f.z(high):.1f}V{f.z(low):.1f}", COLOR["EWS"], 1.6)]
    out += [_force(a, v, b, v, COLOR["EWS"], 1.4) for v in np.linspace(f.z(high), f.z(low), 7)]
    out += [_line(f.y(-half - 0.4), f.z(high), f.y(half + 0.9), f.z(high), 'stroke-dasharray="4 3" opacity="0.7"'),
            _line(f.y(-half - 0.4), f.z(low), f.y(half + 0.9), f.z(low), 'stroke-dasharray="4 3" opacity="0.7"'),
            _upright(f.y(half + 0.7), f.z(high), f.z(low), f"H {num(height)}"),
            _force(f.y(0) - 96, f.z(center), f.y(0) - 7, f.z(center), COLOR["EWS"], 3.4),
            f'<circle cx="{f.y(0):.1f}" cy="{f.z(center):.1f}" r="4.5" fill="{COLOR["EWS"]}" stroke="var(--permukaan)" stroke-width="1.4"/>',
            _text(f.y(0) + 12, f.z(center) + 5, "EWS di tengah H", 14, "start", bold),
            _text(f.y(0) + 12, f.z(center) + 23, f"{num(abs(center))} m di {'bawah' if center < 0 else 'atas'} muka dek", 13, "start", _HALO)]
    level = f.z(found.vehicle_height)
    out += [_force(f.y(0) - 96, level, f.y(0) - 7, level, COLOR["EWL"], 3.4),
            f'<circle cx="{f.y(0):.1f}" cy="{level:.1f}" r="4.5" fill="{COLOR["EWL"]}" stroke="var(--permukaan)" stroke-width="1.4"/>',
            _text(f.y(0) - 104, level + 5, f"EWL {num(found.vehicle)} kN/m", 14, "end", bold)]
    if found.vehicle_height:
        out.append(_upright(f.y(0), level + 5, f.z(0), f"Tinggi gaya {num(found.vehicle_height)}"))
    return f.close(out, "Letak beban angin")


# --- suhu dan penurunan -------------------------------------------------------------------

def temperature_view(thermal: ThermalLoads) -> str:
    """Skala suhu: rentang jembatan, suhu saat closure dicor, dan perubahan yang dipakai di model."""
    low, high = thermal.closure_range
    both = 34.0 if high > low else 0.0           # kedua panahnya bertumpuk, jadi masing-masing satu baris
    width, a, b, y = 960.0, 150.0, 810.0, 70.0 + both
    span = max(thermal.highest - thermal.lowest, 1.0)

    def x(t: float) -> float:
        return a + (t - thermal.lowest) / span * (b - a)

    out = [f'<rect x="{a:g}" y="{y - 9:g}" width="{b - a:g}" height="18" rx="9" fill="var(--garis)"/>',
           f'<rect x="{x(low) - 3:.1f}" y="{y - 13:g}" width="{x(high) - x(low) + 6:.1f}" height="26" rx="3" fill="var(--redup)"/>']
    bold = f'font-weight="600" {_HALO}'
    for start, end, name, change, level in ((low, thermal.highest, "EUN_P", thermal.rise, y - 34),
                                            (high, thermal.lowest, "EUN_N", -thermal.drop, y - 34 - both)):
        if change:
            color = COLOR["naik" if change > 0 else "turun"]
            out += [_line(x(start), y - 14, x(start), level - 6), _line(x(end), y - 10, x(end), level - 6),
                    _force(x(start), level, x(end), level, color, 3.4),
                    _text((x(start) + x(end)) / 2, level - 10, f"{name} {'+' if change > 0 else ''}{num(change)} °C", 15, extra=bold)]
    words = f"{num(low)} °C" if low == high else f"{num(low)}–{num(high)} °C"
    out += [_text(a - 12, y - 1, "Suhu minimum", 14, "end"), _text(a - 12, y + 17, f"{num(thermal.lowest)} °C", 14, "end", bold),
            _text(b + 12, y - 1, "Suhu maksimum", 14, "start"), _text(b + 12, y + 17, f"{num(thermal.highest)} °C", 14, "start", bold),
            _text(min(max(x((low + high) / 2), a + 60), b - 60), y + 34, f"Suhu saat closure dicor {words}", 14, extra=bold)]
    return _svg(width, y + 46, "Rentang suhu", out)


def gradient_view(section: Section, thermal: ThermalLoads) -> str:
    """Bagian penampang yang dipanaskan, dan profil suhunya dengan kedalaman yang diperbesar."""
    points, layers = profile(thermal), strips(thermal, section)
    outer, deepest = section.outer, float(-section.outer[:, 1].min())
    scale, left, top = 500 / float(np.ptp(outer[:, 0])), 280.0, 70.0

    def x(v: float) -> float:
        return left + v * scale

    def z(depth: float) -> float:
        return top + depth * scale

    rings = "".join("M" + "L".join(f"{x(a):.1f},{z(-b):.1f}" for a, b in ring) + "Z" for ring in section.rings)
    last = points[-1].depth
    out = [f'<clipPath id="panas"><path d="{rings}" clip-rule="evenodd"/></clipPath>',
           f'<path d="{rings}" fill="var(--beton)" fill-rule="evenodd" stroke="var(--beton-tepi)" stroke-width="1.4"/>',
           '<g clip-path="url(#panas)">']
    for s in layers:
        heat = (s.at_top + s.at_bottom) / 2 / thermal.gradient_top
        out.append(f'<rect x="{x(-8 * deepest):.1f}" y="{z(s.top):.1f}" width="{16 * deepest * scale:.1f}" '
                   f'height="{(s.bottom - s.top) * scale:.1f}" fill="{COLOR["naik"]}" fill-opacity="{0.2 + 0.7 * heat:.2f}"/>')
    out.append("</g>")
    widest = max(s.width for s in layers)
    out.append(_span_dimension(x(-widest / 2), x(widest / 2), top - 16, f"lebar yang dipanaskan {num(widest, 2)}", 14))
    # Profil suhu di kanan, dengan kedalaman yang diperbesar.
    a, high, low = 680.0, 70.0, 270.0
    wide = 190.0 / thermal.gradient_top

    def y(depth: float) -> float:
        return high + depth / last * (low - high)

    shape = [(a, high), *((a + p.temperature * wide, y(p.depth)) for p in points)]
    out += [_line(x(float(outer[:, 0].max())) + 3, z(0), a - 74, high, 'stroke-dasharray="4 3" opacity="0.7"'),
            _line(x(float(outer[:, 0].max())) + 3, z(last), a - 74, low, 'stroke-dasharray="4 3" opacity="0.7"'),
            f'<polygon points="{" ".join(f"{u:.1f},{v:.1f}" for u, v in shape)}" fill="{COLOR["naik"]}" fill-opacity="0.22" '
            f'stroke="{COLOR["naik"]}" stroke-width="2" stroke-linejoin="round"/>',
            _line(a, high - 8, a, low + 14, 'style="stroke:var(--tinta);stroke-width:1.2"')]
    for p, name in zip(points, ("T1", "T2", "")):
        out += [_line(a - 8, y(p.depth), a, y(p.depth)), _text(a - 14, y(p.depth) + 5, f"{num(p.depth * 1000)} mm", 14, "end")]
        words = f"{name} {num(p.temperature)} °C" if name else "0 °C"
        out.append(_text(a + p.temperature * wide + 14, y(p.depth) + 5, words, 14, "start", f'font-weight="600" {_HALO}'))
    foot = max(z(deepest), low) + 34
    out += [_text(a, foot - 8, "Kedalaman dari muka dek", 13, "start", 'class="redup"'),
            _text(20, foot + 14, "Ukuran lebar dalam m. Superelevasi tidak digambar: kedalaman diukur dari muka dek setempat.", 13,
                  "start", 'class="redup"')]
    return _svg(_WIDTH, foot + 24, "Gradien suhu di penampang", out)


def settlement_view(project: Project, sections: DeckSections) -> str:
    """Tampak samping dengan penurunan di dasar setiap pier. Panahnya sebanding dengan penurunannya."""
    layout, piers = sections.layout, project.piers
    s0, s1 = _with_piers(layout.deck_start, layout.deck_end, [pier_side(project, i) for i in range(len(piers))])
    scale = (W - 2 * PAD) / (s1 - s0)

    def x(station: float) -> float:
        return PAD + (station - s0) * scale

    deepest = max(d for b in layout.blocks for d in _block_shape(sections, b)[1])
    vertical, top = 60 / deepest, 44.0
    foot = top + deepest * vertical + 52
    out = _deck(project, sections, x, top, vertical, foot)
    largest = max((p.settlement or 0.0 for p in piers), default=0.0)
    for i, p in enumerate(piers):
        side = pier_side(project, i)
        at = x(p.station + sum(side.columns[0].along + side.columns[-1].along) / 4)
        out.append(_restraint(at, foot, "var(--redup)", p.base is not None))
        if p.settlement:
            reach = 24 + 32 * p.settlement / largest
            out += [_force(at, foot + 18, at, foot + 18 + reach, COLOR["ES"], 4),
                    _line(at - 26, foot + 18 + reach, at + 26, foot + 18 + reach, 'stroke-dasharray="4 3"')]
        words, low = f"{num(p.settlement * 1000)} mm" if p.settlement else "tidak ditinjau", foot + (94 if largest else 32)
        anchor = "start" if at < 60 else "end" if at > W - 60 else "middle"
        out.append(_text(min(max(at, 20), W - 20), low, f"Penurunan {p.id}", 14, anchor))
        out.append(_text(min(max(at, 20), W - 20), low + 18, words, 14, anchor, 'font-weight="600"' if p.settlement else 'class="redup"'))
    return _svg(W, foot + (124 if largest else 62), "Penurunan pier", out)
