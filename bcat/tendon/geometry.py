"""Tendon 3D geometry: local X (STA-relative), Y (straight/curve), Z.

Replicates the Excel pipeline (X_CORD / Y_CORD_* / Z_CORD), validated against
golden output. All maths is float64 numpy.
"""

from __future__ import annotations

import math

import numpy as np

from bcat.tendon.models import Tendon, TendonNode, POSITION_TOP, POSITION_BOTTOM, CURVE_ROUND

# Merging the two independently-rounded arc grids (Y and Z) leaves near-
# coincident / too-close points that MIDAS rejects ("Errors detected while
# calculating the profile of Tendon ..."). After building the full 3D path we
# decimate it so no two consecutive points are closer than this in 3D (a value
# safely above MIDAS's spline tolerance, small enough to keep the arc smooth).
_MIN_SEG_3D = 0.05


def _decimate_3d(x: np.ndarray, y: np.ndarray, z: np.ndarray, min_gap: float):
    """Greedily drop points within ``min_gap`` (3D) of the last kept one; always
    keep the first and last (the tendon anchors)."""
    n = len(x)
    if n < 3:
        return x, y, z
    keep = [0]
    for i in range(1, n - 1):
        j = keep[-1]
        if math.dist((x[i], y[i], z[i]), (x[j], y[j], z[j])) >= min_gap:
            keep.append(i)
    j = keep[-1]
    if math.dist((x[-1], y[-1], z[-1]), (x[j], y[j], z[j])) < min_gap and len(keep) > 1:
        keep[-1] = n - 1                 # snap last kept to the true endpoint
    else:
        keep.append(n - 1)
    idx = np.asarray(keep)
    return x[idx], y[idx], z[idx]


def active_nodes(tendon: Tendon, nodes: dict[int, TendonNode]) -> list[int]:
    """Node ids the tendon is 'alive' on: node_start <= id <= node_end."""
    lo, hi = min(tendon.node_start, tendon.node_end), max(tendon.node_start, tendon.node_end)
    return [nid for nid in sorted(nodes) if lo <= nid <= hi]


def _dedupe(pts: list[tuple[float, float]], eps: float = 1e-9) -> list[tuple[float, float]]:
    """Drop consecutive near-coincident points (e.g. a zero-length straight run)."""
    out = [pts[0]]
    for p in pts[1:]:
        if math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > eps:
            out.append(p)
    return out


def _straight_arc_transition(A: tuple[float, float], P: tuple[float, float],
                             radius: float, n_arc: int = 8) -> list[tuple[float, float]]:
    """One anchor->plateau transition as a straight run then a circular arc.

    Standard PT-tendon geometry: from the anchor ``A=(xa, va)`` the tendon runs
    **straight**, then curves onto the flat plateau along a circular arc of the
    given ``radius`` (m), **tangent to the horizontal plateau** at ``P=(xp, vp)``
    (so no kink where the ramp meets the plateau). Both ``A`` and ``P`` stay
    exact; the straight length adjusts to fit.

    ``radius`` is clamped to ``Rmax = (L^2 + dv^2) / (2|dv|)`` — the radius at
    which the tangent length is zero, i.e. a single arc passing straight through
    the anchor. So an over-large radius just gives the smoothest arc that still
    hits the anchor exactly; ``radius -> 0`` degenerates to the straight ramp.

    Returns points ordered A -> P (increasing or decreasing x depending on side).
    Falls back to the straight segment ``[A, P]`` for degenerate/failed inputs.
    """
    xa, va = float(A[0]), float(A[1])
    xp, vp = float(P[0]), float(P[1])
    L = xp - xa
    dv = va - vp
    if radius <= 0 or abs(dv) < 1e-12 or abs(L) < 1e-12:
        return [(xa, va), (xp, vp)]

    s = math.copysign(1.0, dv)
    r_max = (L * L + dv * dv) / (2.0 * abs(dv))
    r = min(radius, r_max)
    if r <= 1e-9:
        return [(xa, va), (xp, vp)]

    cx, cy = xp, vp + s * r                        # centre (radius CP is vertical)
    dx, dy = xa - cx, va - cy                       # anchor relative to centre
    d = math.hypot(dx, dy)
    if d < r - 1e-9:                                # anchor inside circle -> straight
        return [(xa, va), (xp, vp)]
    phi = math.atan2(dy, dx)
    alpha = math.acos(max(-1.0, min(1.0, r / d)))   # 0 when tangent length is 0
    psi = math.atan2(vp - cy, xp - cx)              # angle of P from centre (vertical)
    ascending = L > 0

    # Both tangent branches can be x-monotonic; the correct (gentle) one is the
    # one with the SMALLEST arc sweep — the other loops the anchor the long way.
    best_pts, best_sweep = None, None
    for sgn in (1.0, -1.0):
        theta_t = phi + sgn * alpha
        tx, ty = cx + r * math.cos(theta_t), cy + r * math.sin(theta_t)
        dth = psi - theta_t                         # shortest sweep T -> P
        while dth <= -math.pi:
            dth += 2 * math.pi
        while dth > math.pi:
            dth -= 2 * math.pi
        pts = [(xa, va), (tx, ty)]
        for k in range(1, n_arc):
            th = theta_t + dth * k / n_arc
            pts.append((cx + r * math.cos(th), cy + r * math.sin(th)))
        pts.append((xp, vp))
        pts = _dedupe(pts)
        xs = [p[0] for p in pts]
        mono = (all(xs[i + 1] >= xs[i] - 1e-9 for i in range(len(xs) - 1)) if ascending
                else all(xs[i + 1] <= xs[i] + 1e-9 for i in range(len(xs) - 1)))
        if mono and (best_sweep is None or abs(dth) < best_sweep):
            best_pts, best_sweep = pts, abs(dth)
    if best_pts is not None:
        return best_pts
    return [(xa, va), (xp, vp)]                      # no valid tangent -> straight


def _round_profile(cps: list[tuple[float, float]], radius: float,
                   n_arc: int = 8) -> list[tuple[float, float]]:
    """Round both anchor->plateau ramps of a tendon profile with straight+arc.

    ``cps`` is the 4-point control polygon
    ``[A_L=(x0,v_end), P_L=(x_rs,v_straight), P_R=(x_re,v_straight), A_R=(x_last,v_end)]``
    (same shape for the Y profile and the optional Z-base profile). Each ramp
    ``anchor <-> plateau`` becomes a straight run + circular arc tangent to the
    plateau (see ``_straight_arc_transition``); the flat plateau ``P_L->P_R`` is
    left as-is. Anchors and plateau points stay exact.

    Returns a denser list of (x, value) points. Falls back to ``cps`` if the
    result is not monotonic in x (degenerate input).
    """
    if radius <= 0 or len(cps) != 4:
        return [(float(x), float(v)) for x, v in cps]

    a_l, p_l, p_r, a_r = cps
    left = _straight_arc_transition(a_l, p_l, radius, n_arc)          # A_L -> P_L
    right = _straight_arc_transition(a_r, p_r, radius, n_arc)         # A_R -> P_R
    out = left + list(reversed(right))                               # ...P_L, P_R...

    xs = [p[0] for p in out]
    if any(xs[i + 1] < xs[i] for i in range(len(xs) - 1)):
        return [(float(x), float(v)) for x, v in cps]   # degenerate -> unrounded
    return out


def tendon_coords(tendon: Tendon, nodes: dict[int, TendonNode],
                  vertical_curve: bool = False) -> dict:
    """Compute per-node (x, y, z) for one tendon.

    Args:
        vertical_curve: if True, Z also curves at the anchors — interpolating
            from ``z_blister`` (at the ends) to ``z_input`` (over the plateau),
            using the same control points as Y. If False (default, = the Excel
            behaviour), Z stays at the ducting value ``z_input``.

    ``y_end_finish``/``z_blister_finish`` (when set) override the anchor value
    used at the FAR end (``node_end`` side) instead of reusing ``y_end``/
    ``z_blister`` — for tendons whose far end lands on a support with no ramp
    distance (``node_radius_end == node_end``) and should stay flush with the
    ducting value there rather than jump to the start's anchor value.

    When ``tendon.radius > 0`` and the tendon is curved, the anchor<->plateau
    transitions of Y (and, with ``vertical_curve``, the Z base) are rounded with
    circular arcs (see ``_round_profile``); extra points are inserted so the
    profile is smooth. The returned ``x``/``y``/``z`` are then longer than the
    node list, while ``nodes`` still holds the active node ids (for the MCT
    header / element range). With ``radius == 0`` the old one-point-per-node
    behaviour is reproduced exactly.

    An **external** tendon (``tendon.path`` set) ignores all of the above: its
    geometry IS the control-point path (anchor → deviators → anchor), used
    verbatim with no densification, since that polyline is exactly what MIDAS
    should receive. See :func:`_path_coords`.

    Returns dict with 'nodes' (list[int]), 'x','y','z' (np.ndarray) and 'r'
    (per-point MIDAS deviation radius; all zero unless an external path set it).
    Raises ValueError if the tendon has no active nodes.
    """
    ids = active_nodes(tendon, nodes)
    if not ids:
        raise ValueError(f"Tendon {tendon.name!r}: no nodes in range "
                         f"{tendon.node_start}..{tendon.node_end}.")

    if tendon.path:
        return _path_coords(tendon, nodes, ids)

    sta0 = nodes[ids[0]].sta
    x_nodes = np.array([nodes[n].sta - sta0 for n in ids], dtype=float)
    round_it = tendon.is_curved and tendon.radius > 0

    y_far = tendon.y_end_finish if tendon.y_end_finish is not None else tendon.y_end
    z_far = tendon.z_blister_finish if tendon.z_blister_finish is not None else tendon.z_blister

    # Curve control points (shared by the Y curve and the optional Z curve).
    if tendon.is_curved:
        r_lo, r_hi = sorted((tendon.node_radius_start, tendon.node_radius_end))
        # A tendon can overlap the node table (so it has active nodes) while its
        # radius nodes fall outside it — e.g. a default design aimed at a longer
        # bridge. Say so instead of raising a bare KeyError deep in the maths.
        absent = [n for n in (r_lo, r_hi) if n not in nodes]
        if absent:
            raise ValueError(f"Tendon {tendon.name!r}: radius node(s) {absent} are not "
                             "in the node table (design spans past the bridge?).")
        x_rs, x_re = nodes[r_lo].sta - sta0, nodes[r_hi].sta - sta0
        cps_y = [(x_nodes[0], tendon.y_end), (x_rs, tendon.y_straight),
                 (x_re, tendon.y_straight), (x_nodes[-1], y_far)]
        poly_y = _round_profile(cps_y, tendon.radius) if round_it else cps_y

    z_curve = vertical_curve and tendon.is_curved and (
        tendon.z_blister != tendon.z_input or z_far != tendon.z_input)
    if z_curve:
        cps_z = [(x_nodes[0], tendon.z_blister), (x_rs, tendon.z_input),
                 (x_re, tendon.z_input), (x_nodes[-1], z_far)]
        poly_z = _round_profile(cps_z, tendon.radius) if round_it else cps_z

    # --- x grid ---
    # When rounding, gather the arc-concentrated points from the Y (and Z)
    # profiles plus node stations. The two arcs' points interleave into near-
    # coincident pairs; these are removed AFTER building the 3D path, by 3D
    # decimation (below), which is robust to any node spacing. radius=0 keeps
    # the exact node grid (old path).
    if round_it:
        parts = [x_nodes, np.array([p[0] for p in poly_y], dtype=float)]
        if z_curve:
            parts.append(np.array([p[0] for p in poly_z], dtype=float))
        x = np.unique(np.concatenate(parts))
    else:
        x = x_nodes

    # --- Y: straight (constant) or the (possibly rounded) transition curve ---
    if tendon.is_curved:
        y = np.interp(x, [p[0] for p in poly_y], [p[1] for p in poly_y])
    else:
        y = np.full(len(x), tendon.y_straight, dtype=float)

    # --- Z base: constant ducting Z, or a vertical curve blister->ducting ---
    if z_curve:
        z_base = np.interp(x, [p[0] for p in poly_z], [p[1] for p in poly_z])
    else:
        z_base = np.full(len(x), tendon.z_input, dtype=float)

    # --- add superelevation (TOP) or the bottom-slab profile (BOTTOM) ---
    # Both terms are defined per node; interpolate them onto the (denser) grid
    # so the bridge profile stays linear between stations. Any other position
    # (EXTERNAL) keeps Z absolute — no bridge-profile term at all.
    if tendon.position == POSITION_TOP:
        term = np.array([tendon.y_straight * nodes[n].gradient_pct / 100.0
                         for n in ids], dtype=float)
    elif tendon.position == POSITION_BOTTOM:
        term = np.array([nodes[n].z_bottom_slab for n in ids], dtype=float)
    else:
        term = np.zeros(len(ids), dtype=float)
    z = z_base + np.interp(x, x_nodes, term)

    # Drop near-coincident points (interleaved Y/Z arc grids) — MIDAS rejects
    # them; done in 3D so it's independent of node spacing.
    if round_it:
        x, y, z = _decimate_3d(x, y, z, _MIN_SEG_3D)

    return {"nodes": ids, "x": x, "y": y, "z": z, "r": np.zeros(len(x), dtype=float)}


def _fillet_corner(a, b, c, radius: float, n_arc: int = 8):
    """Circular fillet of the corner at ``b``, tangent to both legs ``b→a`` and
    ``b→c``. Returns the arc points (tangent point on ``b→a`` … tangent point on
    ``b→c``), or ``None`` when there is nothing to round.

    This reproduces MIDAS's own **Round** curve type, which its manual defines as
    "the circle which forms tangents to the straight lines connecting the points
    defining the tendon profile" — so exporting the result under SPLINE gives the
    same geometry Round would have, without depending on a curve type that some
    MIDAS builds reject.

    Standard polyline corner rounding, done in **3D**: the two legs span a plane
    and the arc lies in it, so a deviator that kinks in both the transverse and
    the vertical direction is handled in one go. Tangent length from the vertex
    is ``T = R / tan(θ/2)`` (θ = interior angle), clamped to half the shorter leg
    so two adjacent fillets can never overlap — the effective radius is reduced
    instead of overrunning.

    The arc itself is generated by spherical interpolation between the two
    tangent radii, which keeps it exactly in the corner's plane and needs no
    rotation-axis sign bookkeeping.
    """
    v1, v2 = a - b, c - b
    l1, l2 = float(np.linalg.norm(v1)), float(np.linalg.norm(v2))
    if radius <= 0 or l1 < 1e-9 or l2 < 1e-9:
        return None
    u1, u2 = v1 / l1, v2 / l2
    theta = math.acos(float(np.clip(np.dot(u1, u2), -1.0, 1.0)))
    if theta > math.pi - 1e-6 or theta < 1e-6:
        return None                      # already straight, or doubling back
    half = theta / 2.0
    t = min(radius / math.tan(half), 0.5 * min(l1, l2))
    r_eff = t * math.tan(half)
    if r_eff < 1e-9:
        return None
    bis = u1 + u2
    nb = float(np.linalg.norm(bis))
    if nb < 1e-12:
        return None
    p1, p2 = b + u1 * t, b + u2 * t
    centre = b + (bis / nb) * (r_eff / math.sin(half))
    x1, x2 = p1 - centre, p2 - centre
    omega = math.acos(float(np.clip(np.dot(x1, x2) / (r_eff * r_eff), -1.0, 1.0)))
    if omega < 1e-9:
        return None
    pts = [p1]
    for k in range(1, n_arc):
        s = k / n_arc
        pts.append(centre + (math.sin((1 - s) * omega) * x1
                             + math.sin(s * omega) * x2) / math.sin(omega))
    pts.append(p2)
    return pts


def _smooth_path(pts, radii, n_arc: int = 8):
    """Round every interior vertex that carries a radius (anti-kink).

    ``pts`` is the (n, 3) control polygon and ``radii`` the per-point radius;
    anchors (first/last) are never rounded. Returns the densified (m, 3) array,
    or the input unchanged when nothing was rounded or the result would stop
    advancing in x (which the MCT profile requires).
    """
    if len(pts) < 3 or not any(r > 0 for r in radii[1:-1]):
        return pts
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        arc = _fillet_corner(pts[i - 1], pts[i], pts[i + 1], float(radii[i]), n_arc)
        out.extend(arc if arc is not None else [pts[i]])
    out.append(pts[-1])
    arr = np.asarray(out, dtype=float)
    if np.any(np.diff(arr[:, 0]) <= 0):
        return pts                        # degenerate -> keep the sharp polyline
    return arr


def _path_coords(tendon: Tendon, nodes: dict[int, TendonNode], ids: list[int]) -> dict:
    """Geometry of an EXTERNAL tendon: its control-point path, used verbatim.

    The path is ``anchor_start -> deviator(s) -> anchor_end``; the tendon runs
    straight between consecutive points. Points are ordered by station.

    How the deviator corner is smoothed depends on ``curve_type``:

    * ``CURVE_SPLINE`` (default) — each deviator is rounded **here**, by a real
      circular fillet of the user's radius (:func:`_fillet_corner`), and the
      densified polyline is what MIDAS receives. The straight runs stay straight
      because the arc leaves each tangent point along the leg direction, so the
      spline through them has no kink and no radius guesswork.
    * ``CURVE_ROUND`` — the raw corner points are emitted with their radius in
      the MCT ``R`` field and MIDAS does the rounding. Kept for completeness;
      some MIDAS builds reject this curve type on import.

    Z is taken as given (absolute), matching ``POSITION_EXTERNAL``: an external
    tendon hangs in the box void and follows neither the deck cross-slope nor
    the bottom-slab profile. ``nodes`` (the active node ids) is still returned
    for the MCT element range.
    """
    missing = [p.node_id for p in tendon.path if p.node_id not in nodes]
    if missing:
        raise ValueError(f"Tendon {tendon.name!r}: path node(s) {missing} are not "
                         "in the node table.")
    if len(tendon.path) < 2:
        raise ValueError(f"Tendon {tendon.name!r}: an external path needs at least "
                         "a start and an end anchor.")

    pts = sorted(tendon.path, key=lambda p: nodes[p.node_id].sta)
    sta0 = nodes[ids[0]].sta
    xyz = np.array([[nodes[p.node_id].sta - sta0, p.y, p.z] for p in pts], dtype=float)
    if np.any(np.diff(xyz[:, 0]) <= 0):
        raise ValueError(f"Tendon {tendon.name!r}: path points must sit on distinct "
                         "stations (two points share a station).")
    radii = [p.radius for p in pts]

    if tendon.curve_type == CURVE_ROUND:
        # Leave the corners sharp and hand MIDAS the radii to round them.
        return {"nodes": ids, "x": xyz[:, 0], "y": xyz[:, 1], "z": xyz[:, 2],
                "r": np.array(radii, dtype=float)}

    # Round the deviators ourselves, then emit a smooth polyline with no R
    # (MIDAS would ignore R under SPLINE anyway). Drop near-coincident points —
    # MIDAS rejects those when calculating the profile.
    sm = _smooth_path(xyz, radii)
    if len(sm) > len(xyz):
        x, y, z = _decimate_3d(sm[:, 0], sm[:, 1], sm[:, 2], _MIN_SEG_3D)
    else:
        x, y, z = sm[:, 0], sm[:, 1], sm[:, 2]
    return {"nodes": ids, "x": x, "y": y, "z": z,
            "r": np.zeros(len(x), dtype=float)}
