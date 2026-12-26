"""
bcat/box/section_model.py
=========================
One seam for the app's two ways of defining a box-girder cross-section:

* **legacy** -- :class:`~bcat.box.box_girder_logic.BoxGirderParams` (``L1/S1_TOP/
  S1_BOT/L2/depth``, ``t1..t5``, 12 fillets). Fixed 28-node outer / 12-node inner
  topology.
* **psc_1cell** -- :class:`~bcat.box.psc_1cell.PSCBox1Cell`, the raw MIDAS Civil
  *PSC-1CELL* dialog dimensions. Node count is 10-16 outer / 6-16 inner depending
  on which Joint On/Off flags are set.

Both emit rings in the same frame and the same convention (CW, node 1 = left deck
edge, closed), so everything downstream of the coordinate DataFrame is unchanged.

Two things live here:

**1. Role map.** Several places need to know which node means what -- the bottom
centreline (origin of the MIDAS local transform), the deck edges, the web. Those
were 1-based literals in :mod:`bcat.box.schema`, which only hold for the legacy
topology. :class:`SectionRoles` names them instead; the legacy map is built from
the very same ``schema`` constants, so the legacy path is unchanged by
construction.

**2. ``build_rings``.** The sequence "apply variation -> compute polygons ->
apply gradient" was repeated in seven places. It now lives here once and
dispatches on the model, which is what lets the batch section-property sweep and
every other caller support both models for free.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from bcat.box import schema
from bcat.box.box_girder_logic import (
    BoxGirderParams, ParametricVariation, apply_parametric_variation,
    compute_outer_polygon, compute_inner_polygon, apply_gradient,
)
from bcat.box.psc_1cell import (
    PSCBox1Cell, WEB_BEHAVIORS, WEB_CONSTANT_ANGLE, WEB_CONSTANT_BOTTOM,
    keep_points_apart, psc_rings,
)
from bcat.box.schema import POLYGON_OUTER, POLYGON_INNER

MODEL_LEGACY = "legacy"
MODEL_PSC = "psc_1cell"
MODELS = (MODEL_LEGACY, MODEL_PSC)

MODEL_LABELS = {
    MODEL_LEGACY: "Legacy parametric (L1/S1/depth + fillets)",
    MODEL_PSC: "MIDAS PSC-1CELL (HO/BO/HI/BI + joints)",
}

_TOL = 1e-6


@dataclass(frozen=True)
class SectionRoles:
    """Which 1-based node number plays each engineering role in a section ring.

    Node NUMBERS, matching the ``Node`` column of the coordinate DataFrame (so
    ``ref_outer = 20`` means ``Outer-20``). Names follow the meaning, not the
    position -- note ``outer_bot_left`` is the web-TOP corner in the legacy map
    too (the shear check wants the web band, not the soffit).
    """

    ref_outer: int                 # bottom centreline: origin of the MIDAS local transform
    outer_top_left: int
    outer_top_right: int
    outer_top_center: int
    inner_bot_left: int
    inner_bot_center: int
    outer_bot_left: int
    outer_bot_right: int
    outer_web_left: int
    inner_web_left: int
    outer_web_right: int
    inner_web_right: int
    grad_pivot_outer: int
    grad_left_outer: tuple[int, ...]
    grad_right_outer: tuple[int, ...]
    grad_left_inner: tuple[int, ...]
    grad_right_inner: tuple[int, ...]


# Built FROM bcat.box.schema so there is still one source for the legacy numbers.
LEGACY_ROLES = SectionRoles(
    ref_outer=schema.NODE_REF_OUTER,
    outer_top_left=schema.NODE_OUTER_TOP_LEFT,
    outer_top_right=schema.NODE_OUTER_TOP_RIGHT,
    outer_top_center=schema.NODE_OUTER_TOP_CENTER,
    inner_bot_left=schema.NODE_INNER_BOT_LEFT,
    inner_bot_center=schema.NODE_INNER_BOT_CENTER,
    outer_bot_left=schema.NODE_OUTER_BOT_LEFT,
    outer_bot_right=schema.NODE_OUTER_BOT_RIGHT,
    outer_web_left=schema.NODE_OUTER_WEB_LEFT,
    inner_web_left=schema.NODE_INNER_WEB_LEFT,
    outer_web_right=schema.NODE_OUTER_WEB_RIGHT,
    inner_web_right=schema.NODE_INNER_WEB_RIGHT,
    grad_pivot_outer=schema.GRADIENT_PIVOT_OUTER,
    grad_left_outer=schema.GRADIENT_LEFT_OUTER,
    grad_right_outer=schema.GRADIENT_RIGHT_OUTER,
    grad_left_inner=schema.GRADIENT_LEFT_INNER,
    grad_right_inner=schema.GRADIENT_RIGHT_INNER,
)


# ---------------------------------------------------------------------------
# PSC roles -- located by their KNOWN coordinates, so they are exact
# ---------------------------------------------------------------------------
def _nearest(ring: np.ndarray, point: tuple[float, float]) -> int:
    """1-based index of the ring node closest to ``point``."""
    d = np.hypot(ring[:, 0] - point[0], ring[:, 1] - point[1])
    return int(np.argmin(d)) + 1


def psc_roles(sec: PSCBox1Cell) -> SectionRoles:
    """Exact role map for a PSC-1CELL section.

    Every role point has a coordinate that follows straight from the dimensions,
    so each is found by matching that coordinate in the finished ring rather than
    by guessing at the contour -- no heuristics, and it stays right whichever
    joints are on.

    The web pair mirrors what the legacy map does: the outer web-TOP corner
    against the widest point of the void, i.e. the two nodes that bound the web
    where it starts. (``ref/SPEC_PSC_1CELL.md`` 11 has a sharper, MIDAS-validated
    formula for web thickness as a horizontal cut -- worth adopting for BOTH
    models one day, but that would change legacy output, so not here.)
    """
    sec = keep_points_apart(sec)                     # what psc_rings draws
    outer, inner = psc_rings(sec)
    o, i = outer[:-1], (inner[:-1] if len(inner) else inner)   # drop closing dup

    H, Btop = sec.H, sec.Btop
    y_web_top = -(sec.HO1 + sec.HO2)                 # outer cantilever -> web
    x_web_top = sec.BO2 + sec.BO3
    y_void_wide = -(sec.HI1 + sec.HI2)               # widest point of the void
    y_void_corner = -(sec.HI1 + sec.HI2 + sec.HI3)   # void web -> bottom haunch

    o_top_l = _nearest(o, (-Btop, 0.0))
    o_top_r = _nearest(o, (Btop, 0.0))
    o_web_l = _nearest(o, (-x_web_top, y_web_top))
    o_web_r = _nearest(o, (x_web_top, y_web_top))
    i_web_l = _nearest(i, (-sec.BI1, y_void_wide)) if len(i) else 1
    i_web_r = _nearest(i, (sec.BI1, y_void_wide)) if len(i) else 1

    # Cross-slope, structural analogue of the legacy rule ("only the deck
    # surface, the cantilevers and the web-TOP corners tilt; the lower web and
    # the bottom slab stay level"): everything at or above the web top on the
    # outer chain, and at or above the widest void point on the inner chain.
    # NOTE: derived here, not from the spec -- MIDAS's PSC dialog has no
    # superelevation field at all.
    def _tilt_set(ring, y_limit, sign):
        if not len(ring):
            return ()
        xs, ys = ring[:, 0], ring[:, 1]
        keep = (ys >= y_limit - _TOL) & ((xs < -_TOL) if sign < 0 else (xs > _TOL))
        return tuple(int(k) + 1 for k in np.flatnonzero(keep))

    return SectionRoles(
        ref_outer=_nearest(o, (0.0, -H)),
        outer_top_left=o_top_l,
        outer_top_right=o_top_r,
        outer_top_center=_nearest(o, (0.0, 0.0)),
        inner_bot_left=_nearest(i, (-sec.BI3, y_void_corner)) if len(i) else 1,
        inner_bot_center=_nearest(i, (sec.BI3, y_void_corner)) if len(i) else 1,
        # Same as the web nodes, exactly as the legacy map has it.
        outer_bot_left=o_web_l,
        outer_bot_right=o_web_r,
        outer_web_left=o_web_l,
        inner_web_left=i_web_l,
        outer_web_right=o_web_r,
        inner_web_right=i_web_r,
        grad_pivot_outer=_nearest(o, (0.0, 0.0)),
        grad_left_outer=_tilt_set(o, y_web_top, -1),
        grad_right_outer=_tilt_set(o, y_web_top, +1),
        grad_left_inner=_tilt_set(i, y_void_wide, -1),
        grad_right_inner=_tilt_set(i, y_void_wide, +1),
    )


def roles_of(base) -> SectionRoles:
    """Role map for a section definition (build side, where the model is known)."""
    return psc_roles(base) if isinstance(base, PSCBox1Cell) else LEGACY_ROLES


# ---------------------------------------------------------------------------
# Consume side: roles for a coordinate DataFrame
# ---------------------------------------------------------------------------
def ring_sizes(coord_df) -> tuple[int, int]:
    """(outer, inner) node count of the first section in ``coord_df``."""
    if coord_df is None or len(coord_df) == 0:
        return (0, 0)
    first = coord_df[coord_df["NO"] == coord_df["NO"].iloc[0]]
    n_out = int((first["Polygon"] == POLYGON_OUTER).sum())
    n_inn = int((first["Polygon"] == POLYGON_INNER).sum())
    return n_out, n_inn


LEGACY_RING_SIZES = (schema.OUTER_NODE_COUNT + 1, schema.INNER_NODE_COUNT + 1)


def roles_for(coord_df, section_cfg: dict | None = None) -> SectionRoles:
    """Role map for the section that produced ``coord_df``.

    Rings of the legacy size (29 outer / 13 inner) always get
    :data:`LEGACY_ROLES` -- the historic path, untouched. Otherwise, if the
    project's ``section`` config describes a PSC-1CELL section whose ring sizes
    match the data, that section's exact roles are used.

    Anything else falls back to :data:`LEGACY_ROLES`, which is the assumption the
    app has always made. Call :func:`roles_warning` alongside it: pages surface
    that text so an unidentifiable section is flagged rather than silently
    yielding wrong MIDAS numbers.
    """
    sizes = ring_sizes(coord_df)
    if sizes == LEGACY_RING_SIZES:
        return LEGACY_ROLES
    sec = psc_from_config(section_cfg)
    if sec is not None:
        roles = psc_roles(sec)
        outer, inner = psc_rings(sec)
        if (len(outer), len(inner)) == sizes:
            return roles
    return LEGACY_ROLES


def roles_warning(coord_df, section_cfg: dict | None = None) -> str | None:
    """Human-readable warning when the roles could not be pinned down.

    ``None`` means the section was identified and the derived quantities (MIDAS
    Z offset / shear check / web thickness, tendon bottom-slab level) are sound.
    """
    sizes = ring_sizes(coord_df)
    if sizes == (0, 0) or sizes == LEGACY_RING_SIZES:
        return None
    sec = psc_from_config(section_cfg)
    if sec is not None and (lambda r: (len(r[0]), len(r[1])))(psc_rings(sec)) == sizes:
        return None
    return (
        f"This coordinate data has {sizes[0]} outer / {sizes[1]} inner nodes per "
        f"section, which matches neither the legacy section "
        f"({LEGACY_RING_SIZES[0]}/{LEGACY_RING_SIZES[1]}) nor the PSC-1CELL "
        "section in the loaded project. Falling back to the legacy node roles, so "
        "derived values (MIDAS Z offset, shear-check position, web thickness, and "
        "the tendon bottom-slab level) may be wrong. Regenerate the coordinates on "
        "the Section Generator page, or load the project they came from."
    )


# ---------------------------------------------------------------------------
# Project config <-> section definition
# ---------------------------------------------------------------------------
def psc_from_config(section_cfg: dict | None) -> PSCBox1Cell | None:
    """Build a :class:`PSCBox1Cell` from a project ``section`` config, or None.

    Returns ``None`` unless the config actually selects the PSC model, so
    callers can use it as the "is this a PSC project?" test.
    """
    if not isinstance(section_cfg, dict):
        return None
    if section_cfg.get("model") != MODEL_PSC:
        return None
    psc = section_cfg.get("psc")
    data = dict(psc) if isinstance(psc, dict) else {}
    joints = data.pop("joints", None)
    kw = {k: bool(v) for k, v in joints.items()} if isinstance(joints, dict) else {}
    # Added later than the dimensions: absent (older file) or unknown -> default.
    web = data.pop("web_behavior", None)
    kw["web_behavior"] = web if web in WEB_BEHAVIORS else WEB_CONSTANT_BOTTOM
    try:
        return PSCBox1Cell.from_midas(data, **kw)
    except (KeyError, TypeError):
        return None


def psc_to_config(sec: PSCBox1Cell) -> dict:
    """The ``section["psc"]`` payload for a project file."""
    return {**sec.to_midas(), "joints": sec.joints(),
            "web_behavior": sec.web_behavior}


# ---------------------------------------------------------------------------
# Parametric variation
# ---------------------------------------------------------------------------
def apply_psc_variation(base: PSCBox1Cell, var: ParametricVariation) -> PSCBox1Cell:
    """Apply the shared ``Depth/t1/t2/t3`` deltas to PSC-1CELL dimensions.

    **Same rules as the legacy model** (:func:`~bcat.box.box_girder_logic.
    apply_parametric_variation`): a legacy section converted with
    :mod:`bcat.fem.midas.psc_native` varies into exactly the same shape (pinned by a test).

    ``Depth``
        The outer web keeps its position at deck level and turns: with "Constant
        Bottom Width" the soffit corner stays at ``BO3``, with "Constant Web
        Angle" the slope stays and ``BO3`` follows. ``BO1``/``BO2`` follow the web
        line; the void web stays parallel to its own web.
    ``t_1``
        Thickens the top slab. The top haunch shrinks in proportion, keeping its
        slope, until it is used up.
    ``t_2``
        Thickens the bottom slab and shrinks the bottom haunch likewise. With both
        JI4 and JI5 on, only the part below JI4 shrinks (legacy ``f10``/``f12``);
        the part between the web and JI4 (``f9``/``f11``) keeps its height.
    ``t_3``
        Thickens each web by this much PERPENDICULAR to the web. The haunch slopes
        stay put, so the thicker web eats into them.

    Joint points keep their distance to the web line. A haunch without any joint
    point runs straight to the axis (HI2 without JI1/JI2): there is no corner to
    move, so its height is kept.

    ``HI1+HI2+HI3+HI4+HI5 == H`` holds for any combination. A combination that
    drives the section non-physical is reported by :meth:`PSCBox1Cell.validate`.
    """
    d_h, d_t1, d_t2, d_t3 = var.d_depth, var.d_t1, var.d_t2, var.d_t3
    if not (d_h or d_t1 or d_t2 or d_t3):
        return replace(base)

    # --- outer web line: x = x_bot + slope * (height above the soffit) ---
    H0, H1 = base.H, base.H + d_h
    m0 = base.BO2 / base.HO3 if base.HO3 > 0 else 0.0
    x_deck = base.BO3 + m0 * H0                       # web line at deck level: fixed
    if base.web_behavior == WEB_CONSTANT_ANGLE or H1 <= 0:
        m1 = m0
        bo3 = x_deck - m1 * H1
    else:
        bo3 = base.BO3
        m1 = (x_deck - bo3) / H1

    out = replace(base)
    out.HO3 = base.HO3 + d_h
    out.BO3 = bo3
    out.BO2 = m1 * out.HO3
    out.BO1 = base.Btop - out.BO2 - out.BO3
    if base.JO3:
        kink = base.BO2_1 - m0 * base.HO3_1           # offset from the straight web
        out.HO3_1 = _fit(base.HO3_1, base.HO3, out.HO3)
        out.BO2_1 = kink + m1 * out.HO3_1
    if base.solid:
        return out

    # --- void web line = outer web line minus the web thickness ---
    # The thickness is measured perpendicular to the web and may differ between
    # the two ends of the void web (V1 near the top, V3 near the bottom).
    cos0, cos1 = 1.0 / np.hypot(1.0, m0), 1.0 / np.hypot(1.0, m1)
    h_top, h_bot = base.HI1 + base.HI2, base.HI4 + base.HI5
    t_top = (base.BO3 + m0 * (H0 - h_top) - base.BI1) * cos0
    t_bot = (base.BO3 + m0 * h_bot - base.BI3) * cos0

    def void_web(y, x_bot, m, cos, H, extra):
        """Half-width of the void web line at level ``y`` (extrapolated)."""
        span = H - h_top - h_bot
        r = (-h_top - y) / span if abs(span) > 1e-9 else 0.0
        t = t_top + (t_bot - t_top) * r + extra
        return x_bot + m * (H + y) - t / cos

    def web0(y):
        return void_web(y, base.BO3, m0, cos0, H0, 0.0)

    def web1(y):
        return void_web(y, bo3, m1, cos1, H1, d_t3)

    # --- slabs and haunches ---
    out.HI1 = base.HI1 + d_t1
    out.HI5 = base.HI5 + d_t2

    top0, top1 = -base.HI1, -out.HI1
    top_pts = [(b, h) for on, b, h in ((base.JI1, "BI1_1", "HI2_1"),
                                       (base.JI2, "BI1_2", "HI2_2")) if on]
    if top_pts:
        reach = web0(top0) - getattr(base, top_pts[0][0])
        slope = base.HI2 / reach if reach > 1e-9 else 0.0
        out.HI2 = max(0.0, base.HI2 - d_t1 - slope * d_t3)
        k = out.HI2 / base.HI2 if base.HI2 > 0 else 1.0
        for b, h in top_pts:
            setattr(out, b, max(0.0, web1(top1) - k * (web0(top0) - getattr(base, b))))
            setattr(out, h, k * getattr(base, h))

    floor0, floor1 = -(H0 - base.HI5), -(H1 - out.HI5)
    if base.JI4 and base.JI5:
        low = max(0.0, base.HI4_2 - d_t2)
        k = low / base.HI4_2 if base.HI4_2 > 0 else 1.0
        reach = web0(floor0) - base.BI3_2
        if reach > 0:
            reach = max(0.0, reach - d_t3)
        x5 = web1(floor1) - reach
        out.HI4 = base.HI4 - base.HI4_2 + low
        out.HI4_2 = low
        out.HI4_1 = k * base.HI4_1
        out.BI3_2 = max(0.0, x5)
        out.BI3_1 = max(0.0, x5 - k * (base.BI3_2 - base.BI3_1))
    elif base.JI4 or base.JI5:
        b, h = ("BI3_2", "HI4_2") if base.JI4 else ("BI3_1", "HI4_1")
        out.HI4 = max(0.0, base.HI4 - d_t2)
        k = out.HI4 / base.HI4 if base.HI4 > 0 else 1.0
        setattr(out, b, max(0.0, web1(floor1) - k * (web0(floor0) - getattr(base, b))))
        setattr(out, h, k * getattr(base, h))

    # --- void web: whatever height is left, on the void web line ---
    out.HI3 = H1 - out.HI1 - out.HI2 - out.HI4 - out.HI5
    y1, y3 = -(out.HI1 + out.HI2), floor1 + out.HI4
    out.BI1 = max(0.0, web1(y1))
    out.BI3 = max(0.0, web1(y3))
    if base.JI3:
        kink = base.BI2_1 - web0(-h_top - base.HI3_1)
        out.HI3_1 = _fit(base.HI3_1, base.HI3, out.HI3)
        out.BI2_1 = max(0.0, kink + web1(y1 - out.HI3_1))
    return out


def _fit(sub: float, parent0: float, parent1: float) -> float:
    """Keep a sub-dimension as typed; scale it only if its parent got shorter."""
    if sub <= parent1 or parent0 <= 0:
        return sub
    return max(0.0, sub * parent1 / parent0)


# ---------------------------------------------------------------------------
# The one entry point
# ---------------------------------------------------------------------------
def build_rings(base, var: ParametricVariation | None = None, *,
                clamp: bool = False, grad_left: float = 0.0,
                grad_right: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """Outer and inner rings for one station, for either section model.

    ``base`` is a :class:`~bcat.box.box_girder_logic.BoxGirderParams` (legacy) or a
    :class:`~bcat.box.psc_1cell.PSCBox1Cell` -- its type selects the model, so no
    separate flag can drift out of sync with it.

    Replaces the "apply variation -> compute polygons -> apply gradient" sequence
    that used to be copy-pasted at every call site. Rings come back CLOSED, CW
    and starting at the left deck edge in both models.
    """
    var = var or ParametricVariation()
    roles = roles_of(base)
    if isinstance(base, PSCBox1Cell):
        # like=base: node numbering follows the base section at every station.
        outer, inner = psc_rings(apply_psc_variation(base, var), like=base)
    else:
        p = apply_parametric_variation(base, var, clamp_centerline_crossing=clamp)
        outer, inner = compute_outer_polygon(p), compute_inner_polygon(p)
    return apply_gradient(outer, inner, grad_left, grad_right, roles=roles)


def section_for_config(section_cfg: dict | None, legacy_base: BoxGirderParams):
    """Pick the section definition a project config asks for.

    Falls back to ``legacy_base`` whenever the config does not select PSC, so a
    v1/v2 project file without a ``model`` key keeps behaving exactly as before.
    """
    return psc_from_config(section_cfg) or legacy_base
