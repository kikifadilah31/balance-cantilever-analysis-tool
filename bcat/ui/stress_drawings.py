"""Gambar SVG satu potongan yang dicek: letak titiknya di penampang, dan tegangannya di sepanjang tinggi box."""

from __future__ import annotations

import html

from bcat.analysis.explain import Explained
from bcat.analysis.stress import CORNERS
from bcat.segmentation.issues import num
from bcat.ui.drawings import _HALO, _hatched, _line, _text

WIDE, TOP = 760.0, 56.0
SIDES = (("kiri", "var(--seri-1)"), ("kanan", "var(--seri-2)"))
AXIS = {"compression": "Tekan (MPa)", "tension": "Tarik (MPa)", "principal": "Principal tarik (MPa)"}


def stress_section(e: Explained) -> str:
    """Penampang di kiri dan diagram tegangan di kanan, dengan skala tegak yang sama."""
    cut, f = e.found.cut, e.finding
    outer, inner = cut.shape.outer, cut.shape.inner
    left, right = float(outer[:, 0].min()), float(outer[:, 0].max())
    high, low = float(outer[:, 1].max()), float(outer[:, 1].min())
    scale = min(420 / (right - left), 330 / (high - low))
    x0, a, b = 20.0, 500.0, WIDE - 40              # tepi kiri penampang, dan tepi diagramnya

    def x(v: float) -> float:
        return x0 + (v - left) * scale

    def y(v: float) -> float:
        return TOP + (high - v) * scale

    color = "var(--tinta)" if f.ok else "var(--bahaya)"
    rings = [ring for ring in (outer, inner) if len(ring)]
    path = "".join("M" + "L".join(f"{x(p):.1f},{y(q):.1f}" for p, q in ring) + "Z" for ring in rings)
    out = [f'<path d="{path}" fill="var(--beton)" fill-rule="evenodd" stroke="var(--beton-tepi)" stroke-width="1.6" '
           'stroke-linejoin="round"/>']
    if cut.shape.solid:
        out.append(_hatched([(x(p), y(q)) for p, q in outer[:-1]], 12.0))
    for d in cut.ducts:
        out.append(f'<circle cx="{x(d.x):.1f}" cy="{y(d.y):.1f}" r="{max(d.diameter / 2 * scale, 2):.1f}" fill="var(--seri-3)" '
                   f'fill-opacity="0.4" stroke="var(--seri-3)" stroke-width="1.2" data-tip="Ducting {num(d.diameter * 1000, 0)} mm, '
                   f'{num(-d.y, 2)} m dari muka dek"/>')
    axis, end = y(e.section.y), x(right) + 14
    out.append(f'<line x1="{x0 - 8:.1f}" y1="{axis:.1f}" x2="{end:.1f}" y2="{axis:.1f}" stroke="var(--redup)" stroke-width="1.2" '
               'stroke-dasharray="10 4 3 4"/>')
    out.append(_text(x(0), axis - 5, "sumbu netral", 12, extra=f'class="redup" {_HALO}'))

    # Diagram tegangan: nol, batas, dan nilainya selalu di dalam gambar.
    values = [*e.demand, 0.0, f.limit]
    span = max(values) - min(values)
    lo, hi = min(values) - 0.06 * span, max(values) + 0.22 * span     # ruang untuk angkanya di kanan

    def v(value: float) -> float:
        return a + (value - lo) / (hi - lo) * (b - a)

    base = y(low)
    out.append(_line(v(0), TOP, v(0), base, 'style="stroke-width:1.2"') + _text(v(0), base + 16, "0", 12))
    out.append(f'<line x1="{v(f.limit):.1f}" y1="{TOP - 12:.1f}" x2="{v(f.limit):.1f}" y2="{base:.1f}" stroke="var(--tinta)" '
               'stroke-width="1.6" stroke-dasharray="6 4"/>')
    out.append(_text(v(f.limit), TOP - 17, f"batas {num(f.limit, 2)}", 12))
    out.append(_text((a + b) / 2, base + 34, AXIS[f.kind], 12, extra='class="redup"'))
    first = len(CORNERS) if f.kind == "principal" else 0
    for side, (name, paint) in enumerate(SIDES):
        points = range(first + side, len(cut.x), 2) if first else ((0, 3), (1, 2))[side]
        line = sorted(((cut.y[p], e.demand[p - first]) for p in points), reverse=True)
        out.append(f'<polyline points="{" ".join(f"{v(s):.1f},{y(z):.1f}" for z, s in line)}" fill="none" stroke="{paint}" '
                   'stroke-width="2"/>')
        out += [f'<circle cx="{v(s):.1f}" cy="{y(z):.1f}" r="3" fill="{paint}" data-tip="{"Web" if first else "Sisi"} {name}, '
                f'{num(-z, 2)} m dari muka dek\n{num(s, 2)} MPa"/>' for z, s in line]
        x1 = a + 92 * side
        out.append(f'<line x1="{x1:.1f}" y1="14" x2="{x1 + 18:.1f}" y2="14" stroke="{paint}" stroke-width="2"/>'
                   + _text(x1 + 23, 18, f"{'web' if first else 'sisi'} {name}", 12, "start"))
    here = x(e.x), y(e.y)
    spot = v(f.demand), here[1]
    out.append(f'<line x1="{here[0]:.1f}" y1="{here[1]:.1f}" x2="{spot[0]:.1f}" y2="{spot[1]:.1f}" stroke="{color}" '
               'stroke-width="1" stroke-dasharray="3 3"/>')
    out += [f'<circle cx="{p:.1f}" cy="{q:.1f}" r="6" fill="{color}" stroke="var(--permukaan)" stroke-width="2"/>' for p, q in (here, spot)]
    out.append(_text(spot[0] + 11, here[1] + 5, num(f.demand, 2), 14, "start", f'font-weight="700" {_HALO}'))
    label = html.escape(f"Letak titik yang dicek, {f.place}, dan tegangannya di sepanjang tinggi box")
    return (f'<svg viewBox="0 0 {WIDE:g} {base + 44:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{label}">'
            f'{"".join(out)}</svg>')

