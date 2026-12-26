"""Gambar SVG kantilever terpanjang dengan semua beban konstruksinya. Tanpa NiceGUI."""

from __future__ import annotations

from collections.abc import Callable

from bcat.loads.construction import Arm, Construction
from bcat.project.model import Project
from bcat.segmentation.issues import num
from bcat.segmentation.layout import TOL
from bcat.segmentation.profile import DeckSections
from bcat.substructure.geometry import pier_side
from bcat.ui.drawings import _HALO, W, _block_shape, _force, _glyph, _hatched, _line, _pier, _span_dimension, _text, _traveller
from bcat.ui.load_drawings import _svg, _uniform

COLOR = {"DIFF": "var(--seri-2)", "CLL": "var(--seri-1)", "WUP": "var(--seri-1)", "CEQ": "var(--seri-3)", "U": "var(--bahaya)",
         "A": "var(--bahaya)", "EWK": "var(--seri-3)", "EQK": "var(--seri-2)"}
_BOLD = f'font-weight="600" {_HALO}'
_SIDE = 172.0                     # ruang di luar ujung lengan untuk tulisan gaya terpusat


def cantilever_view(project: Project, sections: DeckSections, found: Construction, i: int, seismic: bool) -> str:
    """Satu pier. Kiri = DS. Beban di segmen yang sedang dicor digambar di tempatnya, walau di model bekerja di ujung
    segmen sebelumnya."""
    pier, heavy, light = project.piers[i], found.arm(i, True), found.arm(i, False)
    s, left = found.settings, min(heavy.end, light.end)
    scale = (W - 2 * _SIDE) / abs(heavy.end - light.end)

    def x(station: float) -> float:
        return _SIDE + (station - left) * scale

    shapes = [(b, _block_shape(sections, b)) for b in sections.layout.blocks if b.pier == i and b.kind in ("core", "end", "segment")]
    deepest = max(d for _, (_, depth, _, _) in shapes for d in depth)
    vertical, top = min(130 / deepest, 24.0), 236.0
    low, ground = top + deepest * vertical, top + deepest * vertical + 92
    core = abs(heavy.root - heavy.axis)

    def soffit(station: float) -> float:
        b, (stations, depth, _, _) = next(v for v in shapes if v[0].start - TOL <= station <= v[0].end + TOL)
        near = min(range(len(stations)), key=lambda k: abs(stations[k] - station))
        return top + depth[near] * vertical

    out = _pier(pier_side(project, i), lambda v: x(pier.station + v), soffit(pier.station), vertical, ground)[0]
    for b, (stations, depth, _, _) in shapes:
        ring = [(x(b.start), top), (x(b.end), top), *((x(v), top + d * vertical) for v, d in zip(reversed(stations), reversed(depth)))]
        wet = b.kind == "segment" and b.index == len(pier.segments)
        points = " ".join(f"{a:.1f},{c:.1f}" for a, c in ring)
        fill, dashed = ("none", 'stroke-dasharray="4 3"') if wet else ("var(--beton)", "")
        out.append(f'<polygon points="{points}" fill="{fill}" stroke="var(--beton-tepi)" stroke-width="1" {dashed}/>')
        if wet:
            out.append(_hatched(ring, 6))
    out += _distributed(found, heavy, light, x, low)
    for a in (heavy, light):
        out += _tip(a, s.impact, x, top, soffit(a.end))
    if found.wind:
        a, b = found.wind.range
        level = top + 20
        marks = [x(left + (k + 0.5) * abs(heavy.end - light.end) / 14) for k in range(14)]
        out += [f'<g fill="none" stroke="{COLOR["EWK"]}" stroke-width="1.8" pointer-events="none"><circle cx="{v:.1f}" cy="{level:.1f}" r="5.5"/>'
                f'<circle cx="{v:.1f}" cy="{level:.1f}" r="1.4" fill="{COLOR["EWK"]}"/></g>' for v in marks]
        out.append(_text(x(light.end) + light.outward * 14, level + 5, f"EWK {num(a, 2)}–{num(b, 2)} kN/m", 14,
                         "start" if light.outward > 0 else "end", _BOLD))
    if seismic:
        at = x(pier.station) + heavy.outward * 74
        word = at + heavy.outward * 34
        out += [_force(at, ground - 18, at + 26, ground - 18, COLOR["EQK"]), _force(at, ground - 18, at - 26, ground - 18, COLOR["EQK"]),
                _force(at, ground - 18, at, ground - 44, COLOR["EQK"]), _force(at, ground - 18, at, ground + 8, COLOR["EQK"]),
                _text(word, ground - 13, "EQK arah X dan Y, EQK_Z tegak", 14, "start" if heavy.outward > 0 else "end", _BOLD)]
    # Ukuran memanjang di bawah.
    y = ground + 36
    for a in (heavy, light):
        inner, tip, end = x(a.root), x(a.tip), x(a.end)
        out += [_span_dimension(*sorted((inner, tip)), y, f"{num(abs(a.tip - a.root))} m, sudah keras", 14),
                _span_dimension(*sorted((tip, end)), y, "", 14), *(_line(v, low + 30, v, y + 5, 'stroke-dasharray="4 3" opacity="0.7"') for v in (inner, tip, end)),
                _text((tip + end) / 2, y - 9, f"{a.last} {num(a.pour)} m", 14, extra=_HALO)]
    out += [_span_dimension(x(pier.station - core), x(pier.station + core), y, f"{num(2 * core)} m", 14),
            _line(x(pier.station), 34, x(pier.station), top, 'stroke-dasharray="8 3 2 3" pointer-events="none"'),
            f'<rect x="{x(pier.station) - 22:.1f}" y="8" width="44" height="24" rx="12" fill="var(--permukaan)" stroke="var(--redup)"/>',
            _text(x(pier.station), 25, pier.id, 14, extra='font-weight="600"')]
    for a, name in ((heavy, "Lengan berat"), (light, "Lengan ringan")):
        out.append(_text((x(a.axis) + x(a.end)) / 2, 25, f"{name} ({a.side})", 16, extra='font-weight="600"'))
    note = "EWK searah Y global, hampir tegak lurus gambar. " if found.wind else ""
    out.append(_text(34, y + 30, f"{note}Arsiran: beton basah di traveller, belum menjadi elemen; di model bebannya bekerja di ujung segmen sebelumnya.",
                     14, "start", 'class="redup"'))
    return _svg(W, y + 42, f"Beban konstruksi di {pier.id}", out)


def _distributed(found: Construction, heavy: Arm, light: Arm, x: Callable[[float], float], low: float) -> list[str]:
    """DIFF, CLL, dan WUP di atas dan di bawah dek."""
    s, out = found.settings, []
    if s.differential:
        base = 92.0
        steps = [(e.start, e.end, w) for e, w in zip(heavy.elements, heavy.own) if heavy.outside(e)]
        steps.append((*sorted((heavy.tip, heavy.end)), heavy.wet / heavy.pour))
        steps.sort()
        rise = 34 / max(w for *_, w in steps)
        path = f"M{x(steps[0][0]):.1f},{base:.1f}" + "".join(
            f"L{x(a):.1f},{base - w * rise:.1f}H{x(b):.1f}" for a, b, w in steps) + f"L{x(steps[-1][1]):.1f},{base:.1f}Z"
        out.append(f'<path d="{path}" fill="{COLOR["DIFF"]}" fill-opacity="0.25" stroke="{COLOR["DIFF"]}" stroke-width="1.6"/>')
        weights = [w * s.differential for *_, w in steps]
        out.append(_text((x(heavy.root) + x(heavy.end)) / 2, base - 40,
                         f"DIFF {num(s.differential * 100)}% berat sendiri, {num(min(weights), 1)}–{num(max(weights), 1)} kN/m", 14, extra=_BOLD))
    for a, value, high in ((heavy, s.live, 26.0), (light, s.live_light, 26.0 * min(1.4, max(0.45, s.live_light / (s.live or 1))))):
        if value:
            at, base = sorted((x(a.axis), x(a.end))), 150.0
            out += [_uniform(at[0] + 3, at[1] - 3, base - high, base, COLOR["CLL"], 28),
                    _text(sum(at) / 2, base - high - 7, f"CLL {num(value)} kPa = {num(value * found.width, 2)} kN/m", 14, extra=_BOLD)]
    if s.uplift:
        at, base = sorted((x(light.axis), x(light.end))), low + 6
        steps = [at[0] + 3 + k * (at[1] - at[0] - 6) / 13 for k in range(14)]
        out.append(_glyph(f"M{at[0] + 3:.1f},{base + 24:.1f}H{at[1] - 3:.1f}", COLOR["WUP"], 1.6))
        out += [_force(v, base + 24, v, base + 2, COLOR["WUP"], 1.4) for v in steps]
        out.append(_text((x(light.root) + x(light.end)) / 2, base + 42, f"WUP {num(s.uplift)} kPa = {num(s.uplift * found.width, 2)} kN/m ke atas", 14, extra=_BOLD))
    return out


def _tip(a: Arm, impact: float, x: Callable[[float], float], top: float, soffit: float) -> list[str]:
    """Traveller dan gaya terpusat di segmen yang sedang dicor, dengan tulisannya di luar ujung lengan."""
    out = [_traveller(x(a.tip), x(a.end), top, soffit, "Traveller")]
    outward, anchor = a.outward, "start" if a.outward > 0 else "end"
    word, at, high, down = x(a.end) + outward * 14, x(a.tip) + outward * a.wet_arm * abs(x(1) - x(0)), top - 78, top - 26
    rows: list[str] = []
    if a.traveller:
        out.append(_force(at - 7, high, at - 7, down, COLOR["CEQ"], 3))
        rows.append(f"CEQ {num(a.traveller, 1)} kN")
    if a.heavy:
        out.append(_force(at + 7, high, at + 7, down, COLOR["A"], 3))
        rows.append(f"A {num(a.wet, 1)} kN")
        if impact:
            rows.append(f"AI {num(impact * a.wet, 1)} kN")
    else:
        out.append(_force(at + 7, down, at + 7, high, COLOR["U"], 3))
        rows.append(f"U {num(a.wet, 1)} kN ke atas")
    for k, text in enumerate(rows):
        out.append(_text(word, high + 10 + 19 * k, text, 14, anchor, _BOLD))
    return out
