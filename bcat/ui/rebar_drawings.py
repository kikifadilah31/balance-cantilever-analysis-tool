"""Gambar SVG tulangan box: potongan satu segmen dengan tulangan terpasangnya, diagram hitungannya, dan arti isian pengaturannya."""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence

from bcat.project.model import Bars, Materials, RebarRules, RebarZone
from bcat.rebar.batch import Installed
from bcat.rebar.detail import bars_text
from bcat.rebar.gather import CutData, Force
from bcat.rebar.places import faces, place
from bcat.report.box import pictures
from bcat.segmentation.issues import num
from bcat.ui.drawings import _HALO, _line, _text
from bcat.ui.stress_drawings import WIDE, _concrete, _Panel, _scale, _svg

LONG, ACROSS, BAD = "var(--seri-2)", "var(--seri-1)", "var(--bahaya)"
_MM = 1000.0


def _dots(p: _Panel, places: Sequence[tuple[float, float]], bars: Bars, color: str) -> str:
    size = max(1.5, bars.diameter / 2 / _MM * p.scale * 1.25)
    shift = 0.9 * size if bars.count > 1 else 0.0
    return "".join(f'<circle class="batang" cx="{p.x(x) + d:.1f}" cy="{p.y(y):.1f}" r="{size:.1f}" fill="{color}"/>'
                   for x, y in places for d in ((-shift, shift) if shift else (0.0,)))


def _path(p: _Panel, points: Sequence[tuple[float, float]], color: str, width: float = 1.6, extra: str = "") -> str:
    return (f'<polyline points="{" ".join(f"{p.x(x):.1f},{p.y(y):.1f}" for x, y in points)}" fill="none" stroke="{color}" '
            f'stroke-width="{width:g}" stroke-linejoin="round" {extra}/>')


def section(cut: CutData, bars: Installed, rules: RebarRules, wrong: Collection[RebarZone] = ()) -> str:
    """Potongan melintang dengan tulangan terpasang. ``wrong``: bagian yang tidak memenuhi, berwarna merah."""
    p = _Panel(cut.cut, 0.0, 74.0, _scale(cut.cut, 500.0, 250.0))
    x0, _, x1, _ = cut.cut.outline.bounds
    p = p._replace(left=(WIDE - (x1 - x0) * p.scale) / 2)
    out, placed = _concrete(p), place(cut, bars, rules)

    def color(zone: RebarZone, usual: str) -> str:
        return BAD if zone in wrong else usual

    out += [_path(p, [*hoop, hoop[0]], color("stirrup", ACROSS)) for hoop in placed.hoops]
    out += [_path(p, leg, color("stirrup", ACROSS), 1.1) for leg in placed.legs]
    out += [_path(p, line, color(zone, ACROSS), 2.0) for zone, line in placed.across.items()]
    out += [_dots(p, spots, bars[zone], color(zone, LONG)) for zone, spots in placed.along.items()]
    return _svg(_labels(p, cut, bars, wrong, out), "Potongan melintang dan tulangan terpasangnya", out)


def _labels(p: _Panel, cut: CutData, bars: Installed, wrong: Collection[RebarZone], out: list[str]) -> float:
    """Nama tulangan di sekeliling gambarnya, dengan garis penunjuk. Mengembalikan tinggi gambarnya."""
    x0, _, x1, _ = cut.cut.outline.bounds
    low, high = cut.middle
    left, right = faces(cut, -1), faces(cut, 1)
    middle, axis = (low + high) / 2, cut.axis

    def note(zone: RebarZone, x: float, y: float, anchor: str = "middle", what: str = "") -> None:
        bad = zone in wrong
        text = f"{what}{bars_text(zone, bars.get(zone))}" if bars.get(zone) else f"{what}tidak perlu"
        style = f'font-weight="600" fill="{BAD}" style="fill:{BAD}"' if bad else ('font-weight="600"' if bars.get(zone) else 'class="redup"')
        out.append(_text(x, y, text, 12.5, anchor, style))

    def title(text: str, x: float, y: float, anchor: str = "middle") -> None:
        out.append(_text(x, y, text, 11, anchor, 'class="redup"'))

    top, foot = p.top - 8, p.foot
    cant = p.x((x0 + left(high)[0]) / 2)
    title("Pelat atas, kantilever", cant, top - 44)
    note("top_cant", cant, top - 28)
    out.append(_line(cant, top - 23, cant, p.y(cut.upright((x0 + left(high)[0]) / 2)[1]) + 5))
    title("Pelat atas, dalam sel", p.x(axis), top - 44)
    note("top_cell", p.x(axis), top - 28)
    out.append(_line(p.x(axis), top - 23, p.x(axis), p.y(high) + 5))
    lead = p.x(axis + 0.3 * (right(high)[0] - axis) + 0.9)
    title("Torsi melintang", p.x((right(high)[0] + x1) / 2), top - 44)
    note("at_top", p.x((right(high)[0] + x1) / 2), top - 28)
    end = p.x((right(high)[0] + x1) / 2)
    out.append(f'<polyline points="{end:.1f},{top - 23:.1f} {end:.1f},{top - 14:.1f} {lead:.1f},{top - 14:.1f} {lead:.1f},{p.y(high) + 3:.1f}" '
               'fill="none" stroke="var(--redup)" stroke-width="0.8"/>')
    for zone, face, side, anchor in (("web_left", left, -1, "end"), ("web_right", right, 1, "start")):
        x = p.x(face(middle)[0])
        out.append(_line(x - side * 4, p.y(middle), x + side * 34, p.y(middle)))
        title("Web, memanjang", x + side * 40, p.y(middle) - 9, anchor)
        note(zone, x + side * 40, p.y(middle) + 6, anchor)
    title("Sengkang setiap web", p.x(axis), p.y(middle) - 6)
    note("stirrup", p.x(axis), p.y(middle) + 10)
    for side, face in ((-1, left), (1, right)):
        out.append(_line(p.x(axis) + side * 62, p.y(middle), p.x(face(middle)[1]) + side * 3, p.y(middle)))
    title("Pelat bawah", p.x(axis) - 70, foot + 24)
    note("bot", p.x(axis) - 70, foot + 40)
    out.append(_line(p.x(axis) - 70, foot + 12, p.x(axis) - 70, foot - 4))
    title("Torsi melintang", p.x(axis) + 70, foot + 24)
    note("at_bot", p.x(axis) + 70, foot + 40)
    out.append(_line(p.x(axis) + 70, foot + 12, p.x(axis) + 70, foot - 3))
    y, x = foot + 66, 150.0
    for mark, text, wide in ((f'<circle cx="{x:.0f}" cy="{y - 4:.0f}" r="3.4" fill="{LONG}"/>', "Memanjang", 110),
                             (f'<line x1="{x + 118:.0f}" y1="{y - 4:.0f}" x2="{x + 134:.0f}" y2="{y - 4:.0f}" stroke="{ACROSS}" stroke-width="2"/>',
                              "Sengkang dan melintang", 0),
                             (f'<circle cx="{x + 306:.0f}" cy="{y - 4:.0f}" r="4" fill="var(--seri-3)" fill-opacity="0.4" stroke="var(--seri-3)"/>',
                              "Ducting tendon", 0)):
        out.append(mark)
    for at, text in ((x + 9, "Memanjang"), (x + 140, "Sengkang dan melintang"), (x + 315, "Ducting tendon")):
        out.append(_text(at, y, text, 11, "start"))
    return y + 10


# --- arti isian -----------------------------------------------------------------------------------------------

def _dimension(x1: float, y1: float, x2: float, y2: float, text: str, tx: float, ty: float, anchor: str = "middle") -> str:
    flat = abs(y1 - y2) < 1e-6
    ticks = "".join(_line(x - 3, y + 3, x + 3, y - 3, 'style="stroke-width:1.2"') for x, y in ((x1, y1), (x2, y2)))
    return _line(x1, y1, x2, y2) + ticks + _text(tx, ty if flat else ty + 4, text, 12, anchor, _HALO)


def settings(rules: RebarRules) -> str:
    """Sudut bawah satu web dari depan, dan webnya dari samping, dengan ukuran yang diisi."""
    out = []
    k = 0.62                                      # px per mm; skematis, jarak kecil dibuat terbaca
    # kiri: potongan melintang sudut web dan pelat bawah
    x, y, web, slab, high, wide = 150.0, 34.0, 250.0, 150.0, 220.0, 330.0
    out.append(f'<path d="M{x},{y}h{web * k:.0f}v{high - slab * k:.0f}h{wide - web * k:.0f}v{slab * k:.0f}h{-wide:.0f}z" fill="var(--beton)" '
               'stroke="var(--beton-tepi)" stroke-width="1.4"/>')
    c = 40 * k
    foot = y + high
    legs = max(2, rules.legs)
    for i in range(legs):
        at = x + c + i * (web * k - 2 * c) / (legs - 1)
        out.append(f'<path d="M{at:.1f},{y + 2:.0f}V{foot - c:.1f}" stroke="{ACROSS}" stroke-width="2" fill="none"/>')
    out.append(f'<path d="M{x + c:.1f},{foot - c:.1f}H{x + wide - 4:.1f}" stroke="{ACROSS}" stroke-width="2" fill="none"/>')
    step, bar = 100 * k, c + 7
    row = [x + c + 7 + i * step for i in range(int((wide - c - 16) // step) + 1)]
    out += [f'<circle cx="{v:.1f}" cy="{foot - bar:.1f}" r="5" fill="{LONG}"/>' for v in row]
    side = [foot - bar - (i + 1) * step for i in range(2)]
    out += [f'<circle cx="{x + bar:.1f}" cy="{v:.1f}" r="5" fill="{LONG}"/>' for v in side]
    out.append(_dimension(x - 14, foot - c, x - 14, foot, f"selimut {num(rules.cover, 0)}", x - 20, foot - c / 2, "end"))
    end = x + wide + 16
    out.append(_dimension(end, foot - bar, end, foot, f"titik berat {num(rules.steel_depth, 0)}", end + 7, foot - bar / 2, "start"))
    out.append(_dimension(row[2], foot + 16, row[3], foot + 16, f"spasi pelat {num(rules.slab_spacing, 0)}", (row[2] + row[3]) / 2, foot + 34))
    out.append(_dimension(x - 14, side[1], x - 14, side[0], f"spasi web {num(rules.web_spacing, 0)}", x - 20, (side[0] + side[1]) / 2, "end"))
    out.append(_text(x + web * k / 2, y - 10, f"{rules.legs} kaki per web", 12))
    # kanan: web dari samping
    x, wide = 590.0, 130.0
    out.append(f'<path d="M{x},{y}h{wide}v{high}h{-wide}z" fill="var(--beton)" stroke="var(--beton-tepi)" stroke-width="1.4"/>')
    ties = [x + 16 + i * step * 0.5 for i in range(4)]
    out += [f'<path d="M{v:.1f},{y + 8:.0f}V{foot - c:.1f}" stroke="{ACROSS}" stroke-width="2" fill="none"/>' for v in ties]
    out += [f'<path d="M{x + 2:.1f},{v:.1f}H{x + wide - 2:.1f}" stroke="{LONG}" stroke-width="2.4" fill="none"/>' for v in (*side, foot - bar)]
    out.append(_dimension(ties[1], foot + 16, ties[2], foot + 16, f"spasi sengkang {num(rules.stirrup_spacing, 0)}", (ties[1] + ties[2]) / 2, foot + 34))
    out.append(_text(x + wide / 2, y - 10, "Web dari samping", 12))
    return _svg(foot + 48, "Arti ukuran tulangan yang diisi, mm", out)


# --- diagram hitungan -------------------------------------------------------------------------------------------

#: Kelompok langkah di :func:`bcat.rebar.detail.explain`, lalu gambarnya: judul dan artinya.
_DIAGRAMS: dict[str, tuple[str, str, str]] = {
    "section": ("Penampang dan tendon", "Penampang yang dihitung", "Penampang yang disederhanakan untuk hitungan, berskala. Merah: tendon, hijau: tulangan lentur, lingkaran: "
                "ducting di web."),
    "flexure": ("Lentur", "Regangan dan gaya saat lentur", "Dari kiri: daerah tekan dan garis netral c, regangan, lalu blok tegangan persegi setinggi a dengan gaya tekan dan tariknya. "
                "Tingginya berskala, lebarnya tidak."),
    "strain": ("Lentur", "Kompatibilitas regangan", "Regangan dan tegangan setiap lapis tendon dan tulangan, dengan c yang membuat gaya tarik sama dengan gaya tekan."),
    "shear": ("Geser", "Web dan sengkangnya", "Tampak samping web dengan tinggi efektif, sudut retak, dan spasi sengkangnya, lalu potongan webnya."),
    "torsion": ("Torsi", "Sel penahan torsi", "Aliran geser berputar di dinding sel. A_o dan p_h: luas dan keliling di garis tengah dinding; A_cp dan p_c: luas dan keliling luar; "
                "b_e: tebal dinding efektif.")}
#: Warna lembar hitung menjadi warna tema.
_THEME = {"'#222'": "'var(--tinta)'", "'#777'": "'var(--redup)'", "'#999'": "'var(--redup)'", "'#d9dee5'": "'var(--beton)'", "'white'": "'var(--permukaan)'",
          "'#c0392b'": "'var(--bahaya)'", "'#2e7d32'": "'var(--baik)'", "'#1f5fa8'": "'var(--tekan)'", "'#a9c8ee'": "'var(--sambung)'",
          "'#cfe2f7'": "'var(--tekan)' fill-opacity='.2'", "'#fbe3cc'": "'var(--seri-2)' fill-opacity='.22'"}


def _themed(svg: str, key: str) -> str:
    """Untuk layar: warnanya mengikuti tema, hurufnya huruf halaman, dan panah serta arsirnya bernama sendiri."""
    for old, new in _THEME.items():
        svg = svg.replace(old, new)
    svg = re.sub(r" font-family='[^']*'", "", svg).replace("baseline-shift='sub'", "baseline-shift='-22%'")        # peramban menurunkan "sub" terlalu jauh
    return re.sub(r"(id='|url\(#)(arr|hat)\b", rf"\1\2-{key}", svg)


def diagrams(cut: CutData, force: Force, bars: Installed, rules: RebarRules, materials: Materials) -> dict[str, list[tuple[str, str, str]]]:
    """Judul, gambar, dan arti setiap diagram menurut kelompok langkahnya. Gambarnya sama dengan di lembar hitung."""
    out: dict[str, list[tuple[str, str, str]]] = {}
    for key, svg in pictures(cut, force, bars, rules, materials).items():
        group, title, meaning = _DIAGRAMS[key]
        out.setdefault(group, []).append((title, _themed(svg, key), meaning))
    return out
