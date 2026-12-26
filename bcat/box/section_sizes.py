"""Ukuran penampang box untuk hitungan geser dan titik tegangan, dari titik-titik sudutnya.

Dipakai saat menulis model dan saat menghitung tegangan, supaya keduanya memakai ukuran yang sama.

Penampang solid tidak punya rongga. Ukurannya dihitung seperti box yang rongganya menyusut sampai habis: kedua pelat dan
kedua web bertemu di tengah.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import shapely

from bcat.box.schema import POLYGON_INNER, POLYGON_OUTER, node_key
from bcat.box.section_model import LEGACY_ROLES, SectionRoles
from bcat.box.section_properties import build_polygon

SHEAR_ABOVE_SOFFIT = 0.02         # m; titik cek geser bawah di penampang solid, sedekat di atas pelat bawah box

Point = tuple[float, float]


@dataclass(frozen=True)
class Sizes:
    corners: tuple[Point, Point, Point, Point]    # dek kiri, dek kanan, bawah kanan, bawah kiri
    shear_check: tuple[float, float]              # batas bawah dan atas daerah web, dari sisi bawah box
    size: tuple[float, ...]                       # HT, BT (antar-as dinding sel), lalu T1, T2 (tebal pelat)
    web: float                                    # tebal satu web


def cut_width(poly, axis: int, level: float) -> float:
    """Lebar beton pada potongan mendatar (``axis=1``) atau tegak (``axis=0``)."""
    x0, y0, x1, y1 = poly.bounds
    line = [(x0 - 1, level), (x1 + 1, level)] if axis else [(level, y0 - 1), (level, y1 + 1)]
    return poly.intersection(shapely.LineString(line)).length


def _solid_size(poly) -> tuple[tuple[float, ...], float]:
    """HT, BT, T1, T2, dan tebal satu web."""
    x0, y0, x1, y1 = poly.bounds
    depth, width = cut_width(poly, 0, (x0 + x1) / 2), cut_width(poly, 1, (y0 + y1) / 2)
    return tuple(round(v, 6) for v in (depth / 2, width / 2, depth / 2, depth / 2)), round(width / 2, 6)


def ring_nodes(outer: Sequence[Point], inner: Sequence[Point]) -> tuple[dict, dict]:
    """Kedua garis tertutup dalam bentuk yang dibaca fungsi di bawah: menurut nomor penampang (0) dan nomor titik."""
    nodes = {node_key(name, i): point for name, ring in ((POLYGON_OUTER, outer), (POLYGON_INNER, inner))
             for i, point in enumerate(ring[:-1], 1)}
    return {0: {"Outer": list(outer), "Inner": list(inner)}}, {0: nodes}


def measure(outer: Sequence[Point], inner: Sequence[Point], roles: SectionRoles) -> Sizes:
    """``outer`` dan ``inner`` tertutup; ``inner`` kosong bila solid."""
    rings, nodes = ring_nodes(outer, inner)
    bottom = min(y for _, y in outer)
    soffit = [x for x, y in outer if abs(y - bottom) < 1e-3]
    low, _, high = calc_shear_chk_pos(nodes, 0, roles)[::-1]
    if inner:
        size, web = tuple(section_design_size(rings, nodes, 0, roles)), calc_web_thick(nodes, 0, roles)[0]
    else:
        low, (size, web) = SHEAR_ABOVE_SOFFIT, _solid_size(build_polygon(outer, inner))
    return Sizes((outer[roles.outer_top_left - 1], outer[roles.outer_top_right - 1], (max(soffit), bottom), (min(soffit), bottom)),
                 (low, high), size, web)


def calc_shear_chk_pos(node_data, no, roles=LEGACY_ROLES):
    """Shear-check position [bottom, 0, top] relative to the reference point.

    Spans the web band: from just below the web top to just above the inner
    bottom slab. ``roles`` says which nodes those are.
    """
    ref_x, ref_y = node_data[no].get(node_key(POLYGON_OUTER, roles.ref_outer), (0, 0))
    y_inner_12 = node_data[no].get(node_key(POLYGON_INNER, roles.inner_bot_left), (0, 0))[1] - ref_y
    y_inner_6 = node_data[no].get(node_key(POLYGON_INNER, roles.inner_bot_center), (0, 0))[1] - ref_y
    y_outer_26 = node_data[no].get(node_key(POLYGON_OUTER, roles.outer_bot_left), (0, 0))[1] - ref_y
    y_outer_14 = node_data[no].get(node_key(POLYGON_OUTER, roles.outer_bot_right), (0, 0))[1] - ref_y
    val1 = round(min(y_outer_26, y_outer_14) - 0.01, 6)
    val2 = round(max(y_inner_12, y_inner_6) + 0.02, 6)
    return [val1, 0, val2]


def calc_web_thick(node_data, no, roles=LEGACY_ROLES):
    """Web thickness = max distance across each web; returns [val, val].

    Measured between the outer web-top corner and the widest point of the void.
    ``roles`` says which nodes those are.
    """
    def get_dist(k1, k2):
        p1 = node_data[no].get(k1)
        p2 = node_data[no].get(k2)
        if p1 and p2:
            return math.sqrt((p1[0] - p2[0]) ** 2 + (p1[1] - p2[1]) ** 2)
        return 0.0

    d1 = get_dist(node_key(POLYGON_OUTER, roles.outer_web_left), node_key(POLYGON_INNER, roles.inner_web_left))
    d2 = get_dist(node_key(POLYGON_OUTER, roles.outer_web_right), node_key(POLYGON_INNER, roles.inner_web_right))
    val = round(max(d1, d2), 6)
    return [val, val]


# ---------------------------------------------------------------------------
# HT, BT, T1, T2 -- MIDAS "Param. for Design" (used for the shear strength)
# ---------------------------------------------------------------------------
_SIZE_FALLBACK = [0.1, 0.1, 0.1, 0.1]   # what was always sent before; used only
                                        # when the geometry cannot be measured


def _ring_cross(points, axis: int, value: float) -> list[float]:
    """Where a closed ring crosses the line ``coord[axis] == value``.

    Returns the OTHER coordinate of every crossing (y for a vertical line,
    x for a horizontal one). A vertex lying exactly on the line is reported by
    both of its edges; callers only take extremes or nearest values, so the
    duplicate is harmless.
    """
    other = 1 - axis
    out = []
    n = len(points)
    for k in range(n):
        a, b = points[k], points[(k + 1) % n]
        da, db = a[axis] - value, b[axis] - value
        if da == 0 and db == 0:
            out += [a[other], b[other]]
        elif da * db <= 0 and da != db:
            t = da / (da - db)
            out.append(a[other] + t * (b[other] - a[other]))
    return out


def slab_axis_cut(outer_pts, inner_pts):
    """Slab thicknesses on the section axis: ``(axis_x, y_top, y_soffit, T1, T2)``.

    ``y_top`` / ``y_soffit`` are the outer ring's top and bottom on the axis
    (``x`` = middle of the outer ring's extent -- a symmetric section's
    centreline). Returns ``None`` when the axis misses the void.
    """
    if len(outer_pts) < 3 or len(inner_pts) < 3:
        return None
    xs = [p[0] for p in outer_pts]
    axis = 0.5 * (min(xs) + max(xs))
    out_v = _ring_cross(outer_pts, 0, axis)
    in_v = _ring_cross(inner_pts, 0, axis)
    if not out_v or not in_v:
        return None
    t1 = max(out_v) - max(in_v)
    t2 = min(in_v) - min(out_v)
    if t1 <= 0 or t2 <= 0:
        return None
    return axis, max(out_v), min(out_v), t1, t2


def web_cuts(outer_pts, inner_pts, y_web_top, y_web_bot, samples=21):
    """Horizontal cuts through both webs at ``samples`` levels strictly inside
    the web zone: ``[(y, out_l, in_l, in_r, out_r), ...]``.

    ``out_l`` / ``out_r`` are the outer face right next to the void wall -- not
    the cantilever tip, which a cut can also hit if the web starts below the
    deck soffit.
    """
    span = y_web_top - y_web_bot
    cuts = []
    for k in range(samples):
        y = y_web_bot + span * (k + 1) / (samples + 1)
        xin = _ring_cross(inner_pts, 1, y)
        xout = _ring_cross(outer_pts, 1, y)
        if len(xin) < 2 or len(xout) < 2:
            continue
        in_l, in_r = min(xin), max(xin)
        out_l = max((x for x in xout if x < in_l), default=None)
        out_r = min((x for x in xout if x > in_r), default=None)
        if out_l is None or out_r is None:
            continue
        cuts.append((y, out_l, in_l, in_r, out_r))
    return cuts


def _fit_line(pts):
    """Least-squares ``x = x0 + slope * (y - y0)`` through ``[(y, x), ...]``;
    returns ``(y0, x0, slope)``."""
    ys = [p[0] for p in pts]
    xs_ = [p[1] for p in pts]
    n = len(ys)
    my, mx = sum(ys) / n, sum(xs_) / n
    syy = sum((y - my) ** 2 for y in ys)
    slope = sum((y - my) * (x - mx) for y, x in zip(ys, xs_)) / syy if syy else 0.0
    return my, mx, slope


def web_axes(outer_pts, inner_pts, y_web_top, y_web_bot, samples=21):
    """Best-fit left / right web centrelines, each ``(y0, x0, slope)`` with
    ``x(y) = x0 + slope * (y - y0)`` (slope = dx/dy). ``None`` if unmeasurable.

    A web centreline is the midpoint between the outer and the void face at
    each cut of :func:`web_cuts`, fitted with a straight line. Exact for a
    straight web; for a kinked web (PSC-1CELL with JI3/JO3) it is the best fit.
    """
    if y_web_top <= y_web_bot:
        return None
    cuts = web_cuts(outer_pts, inner_pts, y_web_top, y_web_bot, samples)
    if len(cuts) < 2:
        return None
    left = _fit_line([(c[0], 0.5 * (c[1] + c[2])) for c in cuts])
    right = _fit_line([(c[0], 0.5 * (c[4] + c[3])) for c in cuts])
    return left, right


def axis_x(line, y):
    """x of a :func:`web_axes` line at level ``y``."""
    y0, x0, slope = line
    return x0 + slope * (y - y0)


def calc_design_size(outer_pts, inner_pts, y_web_top, y_web_bot, samples=21):
    """``[HT, BT, T1, T2]`` of a single-cell box, as MIDAS's PSC Viewer draws them.

    * **T1 / T2** -- top / bottom slab thickness on the section axis.
    * **HT** -- top-slab centreline to bottom-slab centreline.
    * **BT** -- FULL distance between the left and right web centrelines,
      measured at the bottom-slab centreline (the inclined web axis in the
      viewer is extended down to that line).

    The web centrelines are :func:`web_axes` (sampled strictly inside the web
    zone: ``y_web_top`` = widest point of the void, ``y_web_bot`` = the void's
    web-to-bottom-haunch corner), extended to the bottom-slab centreline. For a
    kinked web it is the best-fit axis -- a derived choice, the MIDAS manual
    only points at the drawing.

    Translation-invariant, so raw or reference-shifted points both work.
    Returns ``None`` when it cannot be measured (no void, degenerate cut).
    """
    cut = slab_axis_cut(outer_pts, inner_pts)
    if cut is None or y_web_top <= y_web_bot:
        return None
    _axis, y_top, y_soffit, t1, t2 = cut
    y_top_cl = y_top - t1 / 2.0
    y_bot_cl = y_soffit + t2 / 2.0
    ht = y_top_cl - y_bot_cl

    axes = web_axes(outer_pts, inner_pts, y_web_top, y_web_bot, samples)
    if axes is None:
        return None
    bt = axis_x(axes[1], y_bot_cl) - axis_x(axes[0], y_bot_cl)
    if bt <= 0:
        return None
    return [ht, bt, t1, t2]


def section_design_size(sections, node_data, no, roles=LEGACY_ROLES):
    """``[HT, BT, T1, T2]`` for section ``no``, rounded; fallback 0.1 each."""
    try:
        outer = sections[no]["Outer"][:-1]
        inner = sections[no]["Inner"][:-1]
        y_top = node_data[no][node_key(POLYGON_INNER, roles.inner_web_left)][1]
        y_bot = node_data[no][node_key(POLYGON_INNER, roles.inner_bot_left)][1]
        size = calc_design_size(outer, inner, y_top, y_bot)
    except (KeyError, IndexError, ZeroDivisionError):
        size = None
    return [round(float(v), 6) for v in size] if size else list(_SIZE_FALLBACK)
