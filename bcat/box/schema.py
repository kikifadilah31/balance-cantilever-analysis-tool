"""
bcat/box/schema.py
==================
Single source of truth for the *coordinate dataset*: one row per polygon vertex
per station. The section model produces it; the FEM adapter, the drawings and the
tendon generator consume it. Keeping the column names and the "magic" node
indices here means a change in geometry/numbering is made in ONE place.
"""

from __future__ import annotations

import pandas as pd

# ---------------------------------------------------------------------------
# COLUMN CONTRACT
# ---------------------------------------------------------------------------
# Full set of columns produced by the Section Generator.
COORD_COLUMNS: list[str] = ["NO", "Station", "Polygon", "Type", "Node", "X", "Y"]

# Minimum columns required by the consumer pages (CAD Plotter / MIDAS API).
# "Type" and "NO" are not strictly needed by the CAD Plotter, but MIDAS needs NO.
REQUIRED_COORD_COLUMNS: list[str] = ["NO", "Station", "Polygon", "Node", "X", "Y"]

# Valid values for the "Polygon" column.
POLYGON_OUTER = "Outer"
POLYGON_INNER = "Inner"
POLYGON_VALUES = (POLYGON_OUTER, POLYGON_INNER)

# ---------------------------------------------------------------------------
# NODE COUNTS  (number of distinct vertices, excluding the closing duplicate)
# ---------------------------------------------------------------------------
OUTER_NODE_COUNT = 28
INNER_NODE_COUNT = 12

# ---------------------------------------------------------------------------
# "MAGIC" NODE INDICES used by the MIDAS Tapered-PSC calculations.
# These are 1-based node numbers matching the "Node" column. They encode
# engineering meaning, so name them rather than hard-coding bare integers.
# ---------------------------------------------------------------------------
# Section reference point (origin for local transform): Outer node 20 (bottom
# centreline).
NODE_REF_OUTER = 20

# Vertical-offset (Z) calculation: max(top-left, top-right wing tip) vs centre.
NODE_OUTER_TOP_LEFT = 1     # inner top-left wing
NODE_OUTER_TOP_RIGHT = 11   # right wing tip region
NODE_OUTER_TOP_CENTER = 6   # top centreline

# Shear-check position.
NODE_INNER_BOT_LEFT = 12
NODE_INNER_BOT_CENTER = 6
NODE_OUTER_BOT_LEFT = 26
NODE_OUTER_BOT_RIGHT = 14

# Web-thickness calculation: distance across each web.
NODE_OUTER_WEB_LEFT = 26
NODE_INNER_WEB_LEFT = 1
NODE_OUTER_WEB_RIGHT = 14
NODE_INNER_WEB_RIGHT = 5

# ---------------------------------------------------------------------------
# CROSS-SLOPE (superelevation) node sets — which nodes each gradient tilts.
# ---------------------------------------------------------------------------
# Model: the deck surface, cantilevers and the web-TOP corners tilt about the
# top centreline (node 6, x=0); the lower web and the bottom slab stay level.
# So a left/right cross-slope rotates the top of the section only. This is a
# deliberate superelevation model (Excel-parity), not a rigid full-section
# rotation. Consequence: the right web has a slope change at node 14 (its top,
# tilted) → node 15 (not tilted); the left web at node 26 → node 25. Symmetric
# by design. These 1-based node numbers replace the old bare index lists in
# apply_gradient so the coupling to the 28/12-node topology is explicit.
GRADIENT_PIVOT_OUTER = 6                              # x=0 rotation centre
GRADIENT_LEFT_OUTER = (1, 2, 3, 4, 5, 26, 27, 28)     # deck-left + left cantilever/web-top
GRADIENT_RIGHT_OUTER = (7, 8, 9, 10, 11, 12, 13, 14)  # deck-right + right cantilever/web-top
GRADIENT_LEFT_INNER = (1, 2)                          # inner top-left
GRADIENT_RIGHT_INNER = (4, 5)                         # inner top-right


def node_key(polygon: str, node: int) -> str:
    """Return the ``node_data`` dict key, e.g. ``node_key("Outer", 20) -> "Outer-20"``."""
    return f"{polygon}-{node}"


# ---------------------------------------------------------------------------
# VALIDATION
# ---------------------------------------------------------------------------
def validate_coord_df(df: "pd.DataFrame | None") -> list[str]:
    """Validate a coordinate DataFrame against the contract.

    Returns a list of human-readable error strings. An empty list means the
    DataFrame is usable by the consumer pages.
    """
    errors: list[str] = []

    if df is None:
        return ["No coordinate data provided."]
    if df.empty:
        return ["Coordinate data is empty."]

    missing = [c for c in REQUIRED_COORD_COLUMNS if c not in df.columns]
    if missing:
        errors.append(f"Missing required columns: {missing}")
        # Without the core columns no further checks are meaningful.
        return errors

    # Polygon values must be a subset of {Outer, Inner}.
    bad_poly = sorted(set(df["Polygon"].dropna().unique()) - set(POLYGON_VALUES))
    if bad_poly:
        errors.append(
            f"Unexpected Polygon value(s): {bad_poly}. Expected one of {list(POLYGON_VALUES)}."
        )

    # Station / X / Y must be numeric-coercible.
    for col in ("Station", "X", "Y"):
        coerced = pd.to_numeric(df[col], errors="coerce")
        n_bad = int(coerced.isna().sum())
        if n_bad:
            errors.append(f"Column '{col}' has {n_bad} non-numeric value(s).")

    return errors
