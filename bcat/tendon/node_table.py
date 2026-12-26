"""Derive the tendon node table from the generated box-girder coordinates.

This is the integration point: instead of typing STA / bottom-slab elevation /
cross-slope by hand, they come straight from the section coordinates produced by
the Section Generator — so tendons follow the parametric box shape.

  * STA           = each section's Station.
  * z_bottom_slab = Y of the OUTER bottom-centreline node -> tracks depth
                    variation along the bridge. Which node that is depends on the
                    section model (legacy node 20, or whatever the PSC-1CELL
                    joints produce), so it comes from a SectionRoles map.
  * gradient_pct  = deck cross-slope, measured from the outer polygon's extreme
                    top corners (so it reflects the gradient already applied to
                    the box). Can be forced to 0 or a constant instead.
"""

from __future__ import annotations


from bcat.tendon.models import TendonNode
from bcat.box.schema import POLYGON_OUTER, validate_coord_df
from bcat.box.section_model import LEGACY_ROLES


def _deck_gradient(outer) -> float:
    """Cross-slope (%) from the widest pair of outer nodes (deck tips)."""
    xs = outer["X"].to_numpy(dtype=float)
    ys = outer["Y"].to_numpy(dtype=float)
    if len(xs) < 2:
        return 0.0
    il, ir = int(xs.argmin()), int(xs.argmax())
    if xs[ir] == xs[il]:
        return 0.0
    return (ys[ir] - ys[il]) / (xs[ir] - xs[il]) * 100.0


def derive_nodes(coord_df, base_id: int = 1001, gradient="deck",
                 roles=LEGACY_ROLES) -> list[TendonNode]:
    """Build the tendon node list from a coordinate DataFrame.

    Args:
        coord_df: schema-valid coordinate DataFrame (NO, Station, Polygon, Node, X, Y).
        base_id: node id assigned to the first section; increments by 1.
        gradient: "deck" (derive from the box), "none" (0), or a float constant (%).
        roles: which node is the bottom centreline. Defaults to the legacy
            28/12-node map. A PSC-1CELL section numbers its nodes differently and
            may well HAVE a node 20 that means something else entirely, so the
            wrong map here would be silently wrong rather than an error - pass
            ``section_model.roles_for(coord_df, section_cfg)``.

    One node per section (grouped by NO, in order of appearance).
    """
    ref_node = roles.ref_outer
    errors = validate_coord_df(coord_df)
    if errors:
        raise ValueError("Invalid coordinate data: " + "; ".join(errors))

    const = None
    if isinstance(gradient, (int, float)):
        const = float(gradient)
    elif gradient == "none":
        const = 0.0

    nodes: list[TendonNode] = []
    for i, (_no, g) in enumerate(coord_df.groupby("NO", sort=False)):
        sta = float(g["Station"].iloc[0])
        outer = g[g["Polygon"] == POLYGON_OUTER]
        row20 = outer[outer["Node"].astype(int) == ref_node]
        if not len(row20):
            # Silently returning NaN here used to poison z for every BOTTOM
            # tendon (z = z_input + z_bottom_slab) with no visible cause.
            raise ValueError(
                f"Section NO={_no!r} (station {sta:g} m) has no {POLYGON_OUTER} node "
                f"{ref_node} (bottom centreline). That node sets the bottom-slab "
                "elevation every BOTTOM tendon is measured from. Regenerate the "
                "coordinates on the Section Generator page, or supply a CSV that "
                "includes it."
            )
        z_bot = float(row20["Y"].iloc[0])
        grad = const if const is not None else _deck_gradient(outer)
        nodes.append(TendonNode(node_id=base_id + i, sta=sta,
                                z_bottom_slab=z_bot, gradient_pct=grad))
    return nodes
