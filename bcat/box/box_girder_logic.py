from dataclasses import dataclass, replace
import numpy as np

from bcat.box.schema import (
    GRADIENT_PIVOT_OUTER,
    GRADIENT_LEFT_OUTER, GRADIENT_RIGHT_OUTER,
    GRADIENT_LEFT_INNER, GRADIENT_RIGHT_INNER,
)

# ============================================================
# DATA CLASSES
# ============================================================

@dataclass
class BoxGirderParams:
    """
    Parameter geometris box girder (meter).
    Default values based on user script.
    """
    L1: float = 2.0       # panjang cantilever kiri
    S1_TOP: float = 7.0    # lebar mid slab top
    S1_BOT: float = 4.0    # lebar mid slab bottom
    L2: float = 2.0       # panjang cantilever kanan
    depth: float = 3.0    # tinggi box girder

    t1: float = 0.3       # tebal top slab (inner)
    t2: float = 0.3       # tebal bottom slab (inner)
    t3: float = 0.5       # lebar web
    t4: float = 0.25      # tebal ujung cantilever kiri
    t5: float = 0.25      # tebal ujung cantilever kanan

    # fillet atas & cantilever
    f1_ver: float = 0.3
    f1_hor: float = 1.5
    f2_ver: float = 0.3
    f2_hor: float = 1.5
    f3_ver: float = 0.35
    f3_hor: float = 1.0
    f4_ver: float = 0.35
    f4_hor: float = 1.0

    # fillet bawah
    f9_ver: float = 0.0
    f9_hor: float = 0.6
    f10_ver: float = 0.2
    f10_hor: float = 0.8   # was 0.85: kept bottom haunch within S1_BOT/2 so the
    f11_ver: float = 0.0   # two bottom fillets don't cross the centreline.
    f11_hor: float = 0.6
    f12_ver: float = 0.2
    f12_hor: float = 0.8   # was 0.85 (see f10_hor)

    web_behavior: str = "Constant Bottom Width"

@dataclass
class ParametricVariation:
    """
    Variasi parametris (delta) untuk dimensi utama.
    Nilai akhir = base + delta.
    """
    d_depth: float = 0.0
    d_t1: float = 0.0
    d_t2: float = 0.0
    d_t3: float = 0.0


# ============================================================
# VALIDATION
# ============================================================

def _m(value: float) -> str:
    return f"{value:.3f} m".replace(".", ",")


def validate_params(p: BoxGirderParams) -> list[str]:
    """Check a BoxGirderParams for non-physical / inconsistent geometry.

    Returns a list of human-readable warning strings (empty == OK). These are
    *warnings*, not hard errors — the caller decides whether to block. They
    catch the common input mistakes that would otherwise silently produce a
    self-intersecting or inside-out section.
    """
    warnings: list[str] = []

    # --- Core positive-dimension checks ---
    if p.depth <= 0:
        warnings.append(f"Tinggi (depth) harus lebih besar dari 0; terisi {_m(p.depth)}.")
    if p.S1_TOP <= 0:
        warnings.append(f"S1_TOP harus lebih besar dari 0; terisi {_m(p.S1_TOP)}.")
    if p.S1_BOT < 0:
        warnings.append(f"S1_BOT tidak boleh negatif; terisi {_m(p.S1_BOT)}.")
    for name in ("t1", "t2", "t3"):
        val = getattr(p, name)
        if val <= 0:
            warnings.append(f"Tebal {name} harus lebih besar dari 0; terisi {_m(val)}.")
    if p.L1 < 0:
        warnings.append(f"L1 tidak boleh negatif; terisi {_m(p.L1)}.")
    if p.L2 < 0:
        warnings.append(f"L2 tidak boleh negatif; terisi {_m(p.L2)}.")

    # --- Consistency checks (only meaningful when dims are positive) ---
    if p.S1_TOP > 0 and p.S1_BOT > p.S1_TOP:
        warnings.append(
            f"S1_BOT ({_m(p.S1_BOT)}) lebih lebar dari S1_TOP ({_m(p.S1_TOP)}): "
            "box melebar ke bawah."
        )
    if p.depth > 0 and (p.t1 + p.t2) >= p.depth:
        warnings.append(
            f"t1 + t2 ({_m(p.t1 + p.t2)}) tidak lebih kecil dari depth ({_m(p.depth)}): "
            "tidak ada rongga di antara kedua pelat."
        )
    if p.S1_TOP > 0 and (2.0 * p.t3) >= p.S1_TOP:
        warnings.append(
            f"2 × t3 ({_m(2.0 * p.t3)}) tidak lebih kecil dari S1_TOP ({_m(p.S1_TOP)}): "
            "kedua web bertumpuk di atas."
        )

    # Bottom haunches must not cross the centreline: along each web, the
    # inclined web thickness (t3x) plus the two bottom fillet horizontals must
    # stay within half the bottom-slab width. Otherwise the left/right bottom
    # fillets overlap and the outer polygon self-intersects (MIDAS rejects it
    # with "Section Dimensions incorrectly entered").
    if p.depth > 0 and p.S1_TOP > 0 and p.S1_BOT > 0:
        _dx = (p.S1_TOP - p.S1_BOT) / 2.0
        _cos = np.cos(np.arctan2(_dx, p.depth))
        t3x = p.t3 / _cos if _cos != 0 else p.t3
        right_reach = t3x + p.f11_hor + p.f12_hor
        left_reach = t3x + p.f9_hor + p.f10_hor
        half_bot = p.S1_BOT / 2.0
        if right_reach > half_bot + 1e-9:
            warnings.append(
                f"Haunch bawah kanan (web + f11_hor + f12_hor = {_m(right_reach)}) melebihi "
                f"S1_BOT/2 ({_m(half_bot)}): haunch melewati as box."
            )
        if left_reach > half_bot + 1e-9:
            warnings.append(
                f"Haunch bawah kiri (web + f9_hor + f10_hor = {_m(left_reach)}) melebihi "
                f"S1_BOT/2 ({_m(half_bot)}): haunch melewati as box."
            )

    # --- Fillets must not be negative ---
    for name in (
        "f1_ver", "f1_hor", "f2_ver", "f2_hor", "f3_ver", "f3_hor",
        "f4_ver", "f4_hor", "f9_ver", "f9_hor", "f10_ver", "f10_hor",
        "f11_ver", "f11_hor", "f12_ver", "f12_hor",
    ):
        if getattr(p, name) < 0:
            warnings.append(f"{name} tidak boleh negatif; terisi {_m(getattr(p, name))}.")

    return warnings


# ============================================================
# HELPER FUNCTIONS
# ============================================================

def _safe_slope(x1: float, y1: float, x2: float, y2: float) -> float:
    """Calculate slope safely causing 0 if dx is near zero."""
    dx = x2 - x1
    if abs(dx) < 1e-9:
        return 0.0
    return (y2 - y1) / dx


def _recompute_top_fillets(base: BoxGirderParams, p: BoxGirderParams) -> None:
    """
    Recompute f1 & f2 (fillet top inner) logic.
    Ensures that the new inner top fillets follow the same slope/line as the base
    but are clamped to avoid negative dimensions or crossing nodes.
    """
    S1_TOP = base.S1_TOP

    # -------- f1 (node1-2 inner kiri) --------
    # Base coordinates involved in slope calculation
    x1b = -(S1_TOP / 2.0) + base.t3
    y1b = -base.t1 - base.f1_ver
    x2b = x1b + base.f1_hor
    y2b = -base.t1

    m1 = _safe_slope(x1b, y1b, x2b, y2b)

    # New boundaries based on parametric variations
    x_web_left_new = -(S1_TOP / 2.0) + p.t3
    y_top_new = -p.t1

    # node1' projected to new web line
    x1p = x_web_left_new
    y1p = y1b + m1 * (x1p - x1b)

    # node2' projected to new top slab line
    if abs(m1) > 1e-9:
        x2p = x1b + (y_top_new - y1b) / m1
    else:
        x2p = x2b
    y2p = y_top_new

    f1_ver_ideal = y2p - y1p
    f1_hor_ideal = x2p - x1p

    # Clamp to non-negative
    f1_ver_new = max(0.0, f1_ver_ideal)
    f1_hor_new = max(0.0, f1_hor_ideal)

    if f1_ver_new == 0.0 or f1_hor_new == 0.0:
        p.f1_ver = 0.0
        p.f1_hor = 0.0
    else:
        p.f1_ver = f1_ver_new
        p.f1_hor = f1_hor_new

    # -------- f2 (node4-5 inner kanan) --------
    # Base coordinates
    x4b = (S1_TOP / 2.0) - base.t3 - base.f2_hor
    y4b = -base.t1
    x5b = x4b + base.f2_hor
    y5b = -base.t1 - base.f2_ver

    m2 = _safe_slope(x4b, y4b, x5b, y5b)

    x_web_right_new = (S1_TOP / 2.0) - p.t3
    y_top_new = -p.t1

    # node4' projected
    if abs(m2) > 1e-9:
        x4p = x4b + (y_top_new - y4b) / m2
    else:
        x4p = x4b
    y4p = y_top_new

    # node5' projected
    x5p = x_web_right_new
    y5p = y4b + m2 * (x5p - x4b)

    f2_ver_ideal = y4p - y5p
    f2_hor_ideal = x5p - x4p

    f2_ver_new = max(0.0, f2_ver_ideal)
    f2_hor_new = max(0.0, f2_hor_ideal)

    if f2_ver_new == 0.0 or f2_hor_new == 0.0:
        p.f2_ver = 0.0
        p.f2_hor = 0.0
    else:
        p.f2_ver = f2_ver_new
        p.f2_hor = f2_hor_new


# ============================================================
# CENTRELINE-CROSSING GUARD
# ============================================================

def clamp_centerline(p: BoxGirderParams, gap: float = 0.005) -> tuple[BoxGirderParams, list[str]]:
    """Shrink inner-fillet horizontals so the left/right fillets never cross the
    vertical centreline (x = 0).

    A box-girder is symmetric about x = 0: the left half should keep x ≤ 0 and
    the right half x ≥ 0. When the bottom (or top) fillets are wider than the
    half-width available, their ends cross over and the outer polygon
    self-intersects — which MIDAS rejects ("Section Dimensions incorrectly
    entered"). This trims the offending fillet horizontals so each fillet end
    stops ``gap`` short of the centreline (kept non-zero so points stay
    distinct, avoiding coincident vertices).

    Returns (adjusted copy, list of human-readable changes).
    """
    p = replace(p)
    msgs: list[str] = []
    if p.depth <= 0 or p.S1_TOP <= 0 or p.S1_BOT <= 0:
        return p, msgs

    dx = (p.S1_TOP - p.S1_BOT) / 2.0
    m = dx / p.depth
    _cos = np.cos(np.arctan2(dx, p.depth))
    t3x = p.t3 / _cos if _cos != 0 else p.t3
    limit_bot = (p.S1_BOT / 2.0) - gap

    # --- bottom-right: node19_x = S1_BOT/2 - t3x - f11_hor - f12_hor ---
    reach_r = t3x + p.f11_hor + p.f12_hor
    if reach_r > limit_bot:
        excess = reach_r - limit_bot
        red = min(p.f12_hor, excess); p.f12_hor -= red; excess -= red
        if excess > 1e-12:
            p.f11_hor = max(0.0, p.f11_hor - excess)
        msgs.append("bottom-right fillets (f11_hor/f12_hor) trimmed to clear the centreline")

    # --- bottom-left: node21_x = -S1_BOT/2 + t3x + f9_hor + f10_hor ---
    reach_l = t3x + p.f9_hor + p.f10_hor
    if reach_l > limit_bot:
        excess = reach_l - limit_bot
        red = min(p.f10_hor, excess); p.f10_hor -= red; excess -= red
        if excess > 1e-12:
            p.f9_hor = max(0.0, p.f9_hor - excess)
        msgs.append("bottom-left fillets (f9_hor/f10_hor) trimmed to clear the centreline")

    # --- top inner-left: node2_x = x_in_TL + f1_hor must stay <= -gap ---
    y_in_top = -p.t1
    x_in_TL = -(p.S1_TOP / 2.0) - (y_in_top * m) + t3x
    if x_in_TL + p.f1_hor > -gap:
        p.f1_hor = max(0.0, -gap - x_in_TL)
        if p.f1_hor == 0.0:
            p.f1_ver = 0.0
        msgs.append("top-left fillet (f1_hor) trimmed to clear the centreline")

    # --- top inner-right: node4_x = x_in_TR - f2_hor must stay >= gap ---
    x_in_TR = (p.S1_TOP / 2.0) + (y_in_top * m) - t3x
    if x_in_TR - p.f2_hor < gap:
        p.f2_hor = max(0.0, x_in_TR - gap)
        if p.f2_hor == 0.0:
            p.f2_ver = 0.0
        msgs.append("top-right fillet (f2_hor) trimmed to clear the centreline")

    return p, msgs


# ============================================================
# CORE CALCULATION FUNCTIONS
# ============================================================

def apply_parametric_variation(
    base: BoxGirderParams,
    var: ParametricVariation,
    clamp_centerline_crossing: bool = False,
    clamp_gap: float = 0.005,
) -> BoxGirderParams:
    """
    Apply parametric variations to create a new BoxGirderParams object.
    Logic rules adapted from user script:
    1. Depth variation shifts bottom nodes.
    2. t2 variation reduces bottom fillets (vertical part) & scales horizontal part.
    3. t3 variation (web width) reduces bottom web fillets (horizontal part).
    4. t1 variation shifts top slab and recomputes top fillets to maintain slope.
    """
    p = replace(base)

    # 1. Update global dimensions
    p.depth = base.depth + var.d_depth
    p.t1 = base.t1 + var.d_t1
    p.t2 = base.t2 + var.d_t2
    p.t3 = base.t3 + var.d_t3
    
    # Trapezoidal parametric logic
    new_S1_BOT = base.S1_BOT
    if base.web_behavior == "Constant Web Angle" and base.depth != 0.0:
        dx_dy = (base.S1_TOP - base.S1_BOT) / (2.0 * base.depth)
        new_S1_BOT = base.S1_TOP - 2.0 * (dx_dy * p.depth)
        
    p.S1_TOP = base.S1_TOP
    p.S1_BOT = new_S1_BOT

    # 2. t3 vs fillet bawah hor: f9_hor & f11_hor
    if var.d_t3 >= 0.0:
        # Web gets thicker, eats into fillets
        p.f9_hor = max(0.0, base.f9_hor - var.d_t3)
        p.f11_hor = max(0.0, base.f11_hor - var.d_t3)
    else:
        # Web gets thinner, fillets extend
        p.f9_hor = base.f9_hor - var.d_t3
        p.f11_hor = base.f11_hor - var.d_t3

    # 3. t2: eats fillet f10 & f12 (vertical) + scale horizontal
    f10_ver_new = max(0.0, base.f10_ver - var.d_t2)
    f12_ver_new = max(0.0, base.f12_ver - var.d_t2)

    # Scale horizontal to keep slope
    scale10 = 0.0 if base.f10_ver <= 0.0 else f10_ver_new / base.f10_ver
    scale12 = 0.0 if base.f12_ver <= 0.0 else f12_ver_new / base.f12_ver

    p.f10_ver = f10_ver_new
    p.f10_hor = base.f10_hor * scale10

    p.f12_ver = f12_ver_new
    p.f12_hor = base.f12_hor * scale12

    # 4. Top fillets adjustment
    _recompute_top_fillets(base, p)

    # 5. Optional: keep fillets from crossing the centreline (MIDAS-valid).
    if clamp_centerline_crossing:
        p, _ = clamp_centerline(p, gap=clamp_gap)

    return p


def compute_outer_polygon(params: BoxGirderParams) -> np.ndarray:
    """
    Compute outer polygon coordinates based on BoxGirderParams.
    Returns array of [x, y] coordinates.
    """
    # Unpack parameters for cleaner formula usage
    L1 = params.L1
    S1_TOP = params.S1_TOP
    S1_BOT = params.S1_BOT
    L2 = params.L2
    depth = params.depth
    t2 = params.t2
    t3 = params.t3
    t4 = params.t4
    t5 = params.t5

    f1_hor = params.f1_hor
    f2_hor = params.f2_hor
    f3_ver = params.f3_ver
    f3_hor = params.f3_hor
    f4_ver = params.f4_ver
    f4_hor = params.f4_hor

    f9_ver = params.f9_ver
    f9_hor = params.f9_hor
    f10_ver = params.f10_ver
    f10_hor = params.f10_hor
    f11_ver = params.f11_ver
    f11_hor = params.f11_hor
    f12_ver = params.f12_ver
    f12_hor = params.f12_hor

    dx = (S1_TOP - S1_BOT) / 2.0
    dy = depth
    alpha = np.arctan2(dx, dy) if dy != 0 else 0
    t3_x = t3 / np.cos(alpha) if np.cos(alpha) != 0 else t3
    m = dx / dy if dy != 0 else 0.0

    # Y Coordinates first so we can use them for X
    node1_y = 0.0
    node2_y = 0.0
    node3_y = 0.0
    node4_y = 0.0
    node5_y = 0.0
    node6_y = 0.0
    node7_y = 0.0
    node8_y = 0.0
    node9_y = 0.0
    node10_y = 0.0
    node11_y = 0.0
    node12_y = -t5
    node13_y = -t5
    node14_y = -t5 - f4_ver # Fix: right uses 4
    node15_y = -depth + (t2 + f11_ver + f12_ver)
    node16_y = -depth
    node17_y = -depth
    node18_y = -depth
    node19_y = -depth
    node20_y = -depth
    node21_y = -depth
    node22_y = -depth
    node23_y = -depth
    node24_y = -depth
    node25_y = -depth + (t2 + f9_ver + f10_ver)
    node26_y = -t4 - f3_ver # Fix: left uses 3
    node27_y = -t4
    node28_y = -t4

    # X Coordinates
    node1_x = -((S1_TOP / 2.0) + L1)
    node2_x = -(S1_TOP / 2.0) - f3_hor
    node3_x = -(S1_TOP / 2.0)
    node4_x = node3_x + t3_x
    node5_x = node4_x + f1_hor
    node6_x = 0.0
    node7_x = (S1_TOP / 2.0) - f2_hor - t3_x
    node8_x = node7_x + f2_hor
    node9_x = S1_TOP / 2.0
    node10_x = node9_x + f4_hor
    node11_x = node9_x + L2
    node12_x = node11_x
    node13_x = node10_x
    node14_x = (S1_TOP / 2.0) + (node14_y * m)
    node15_x = (S1_TOP / 2.0) + (node15_y * m)
    node16_x = S1_BOT / 2.0
    node17_x = node16_x - t3_x
    node18_x = node17_x - f11_hor
    node19_x = node18_x - f12_hor
    node20_x = 0.0
    node24_x = -S1_BOT / 2.0
    node23_x = node24_x + t3_x
    node22_x = node23_x + f9_hor
    node21_x = node22_x + f10_hor
    node25_x = -(S1_TOP / 2.0) - (node25_y * m)
    node26_x = -(S1_TOP / 2.0) - (node26_y * m)
    node27_x = -(S1_TOP / 2.0) - f3_hor
    node28_x = node1_x

    x_coords = np.array([
        node1_x, node2_x, node3_x, node4_x, node5_x,
        node6_x, node7_x, node8_x, node9_x, node10_x,
        node11_x, node12_x, node13_x, node14_x, node15_x,
        node16_x, node17_x, node18_x, node19_x, node20_x,
        node21_x, node22_x, node23_x, node24_x, node25_x,
        node26_x, node27_x, node28_x, node1_x
    ])

    # Y coordinates — must be listed in the SAME node order as x_coords
    # (node1..node28, then closing node1). nodes 1-3 all sit at y=0 so the
    # previous out-of-order listing happened to be harmless, but it is fixed
    # here for clarity/correctness.
    y_coords = np.array([
        node1_y, node2_y, node3_y, node4_y, node5_y,
        node6_y, node7_y, node8_y, node9_y, node10_y,
        node11_y, node12_y, node13_y, node14_y, node15_y,
        node16_y, node17_y, node18_y, node19_y, node20_y,
        node21_y, node22_y, node23_y, node24_y, node25_y,
        node26_y, node27_y, node28_y, node1_y
    ])

    return np.column_stack((x_coords, y_coords))


def compute_inner_polygon(params: BoxGirderParams) -> np.ndarray:
    """
    Compute inner polygon coordinates based on BoxGirderParams.
    Returns: array (n, 2) [x, y]
    """
    S1_TOP = params.S1_TOP
    S1_BOT = params.S1_BOT
    depth = params.depth
    t1 = params.t1
    t2 = params.t2
    t3 = params.t3

    dx = (S1_TOP - S1_BOT) / 2.0
    dy = depth
    alpha = np.arctan2(dx, dy) if dy != 0 else 0
    t3_x = t3 / np.cos(alpha) if np.cos(alpha) != 0 else t3
    m = dx / dy if dy != 0 else 0.0

    y_in_top = -t1
    y_in_bot = -depth + t2

    x_out_L_at_top = (-S1_TOP / 2.0) - (y_in_top * m)
    x_in_TL = x_out_L_at_top + t3_x

    x_out_R_at_top = (S1_TOP / 2.0) + (y_in_top * m)
    x_in_TR = x_out_R_at_top - t3_x
    
    x_in_BR = (S1_TOP / 2.0) + (y_in_bot * m) - t3_x
    x_in_BL = -(S1_TOP / 2.0) - (y_in_bot * m) + t3_x

    # Y coordinates
    node1_y = y_in_top - params.f1_ver
    node2_y = y_in_top
    node3_y = y_in_top
    node4_y = y_in_top
    node5_y = y_in_top - params.f2_ver
    node6_y = y_in_bot + params.f11_ver + params.f12_ver
    node7_y = y_in_bot + params.f12_ver
    node8_y = y_in_bot
    node9_y = y_in_bot
    node10_y = y_in_bot
    node11_y = y_in_bot + params.f10_ver
    node12_y = y_in_bot + params.f10_ver + params.f9_ver

    # X coordinates
    node1_x = (-S1_TOP / 2.0) - (node1_y * m) + t3_x
    node2_x = x_in_TL + params.f1_hor
    node3_x = 0.0
    node4_x = x_in_TR - params.f2_hor
    node5_x = (S1_TOP / 2.0) + (node5_y * m) - t3_x
    node6_x = (S1_TOP / 2.0) + (node6_y * m) - t3_x
    node7_x = x_in_BR - params.f11_hor
    node8_x = x_in_BR - params.f11_hor - params.f12_hor
    node9_x = 0.0
    node10_x = x_in_BL + params.f9_hor + params.f10_hor
    node11_x = x_in_BL + params.f9_hor
    node12_x = (-S1_TOP / 2.0) - (node12_y * m) + t3_x

    x_coords = np.array([
        node1_x, node2_x, node3_x, node4_x, node5_x, node6_x,
        node7_x, node8_x, node9_x, node10_x, node11_x, node12_x, node1_x
    ])

    y_coords = np.array([
        node1_y, node2_y, node3_y, node4_y, node5_y, node6_y,
        node7_y, node8_y, node9_y, node10_y, node11_y, node12_y, node1_y
    ])

    return np.column_stack((x_coords, y_coords))


def apply_gradient(
    outer: np.ndarray,
    inner: np.ndarray,
    gradient_left_pct: float = 0.0,
    gradient_right_pct: float = 0.0,
    roles=None,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Apply cross-slope gradient (superelevation) to the polygon coordinates.

    Gradient is in percent (%); positive raises that side's edge. Y is modified,
    X is untouched: ``dy = gradient_pct/100 * |x_node - x_pivot|`` about the top
    centreline (outer node 6, x=0).

    **Model (Excel-parity):** only the deck surface, the cantilevers and the
    web-TOP corners tilt; the lower web and the bottom slab stay level — the top
    of the section leans, the box body does not rotate rigidly. The node sets are
    named by ``roles`` (below) rather than hard-coded here, so the coupling to a
    particular node topology is explicit.
    A consequence of tilting the web-top only is a slope change on each web at
    node 14→15 (right) / node 26→25 (left); this is symmetric and intentional,
    not a self-intersection.

    ``roles``: optional :class:`~bcat.box.section_model.SectionRoles` giving the node
    sets to tilt. ``None`` uses the ``bcat.box.schema`` constants, i.e. the legacy
    28/12-node topology - unchanged behaviour. The PSC-1CELL model has a
    different, joint-dependent node count and passes its own sets. (Duck-typed on
    purpose: ``section_model`` imports this module, so it cannot import back.)
    """
    pivot_node = GRADIENT_PIVOT_OUTER if roles is None else roles.grad_pivot_outer
    left_outer = GRADIENT_LEFT_OUTER if roles is None else roles.grad_left_outer
    right_outer = GRADIENT_RIGHT_OUTER if roles is None else roles.grad_right_outer
    left_inner = GRADIENT_LEFT_INNER if roles is None else roles.grad_left_inner
    right_inner = GRADIENT_RIGHT_INNER if roles is None else roles.grad_right_inner

    out = outer.copy()
    inn = inner.copy()

    pivot_x = out[pivot_node - 1, 0]             # node 6 → index 5, at x≈0

    def _tilt(arr, node_numbers, slope):
        for n in node_numbers:                    # 1-based node → 0-based index
            i = n - 1
            arr[i, 1] += slope * abs(arr[i, 0] - pivot_x)

    # --- Left gradient ---
    if abs(gradient_left_pct) > 1e-9:
        slope_l = gradient_left_pct / 100.0
        _tilt(out, left_outer, slope_l)
        out[-1, 1] = out[0, 1]                     # closing node mirrors node 1
        if len(inn):
            _tilt(inn, left_inner, slope_l)
            inn[-1, 1] = inn[0, 1]                 # inner closing node mirrors inner node 1

    # --- Right gradient ---
    if abs(gradient_right_pct) > 1e-9:
        slope_r = gradient_right_pct / 100.0
        _tilt(out, right_outer, slope_r)
        if len(inn):
            _tilt(inn, right_inner, slope_r)

    return out, inn
