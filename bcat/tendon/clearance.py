"""Tendon clearance / cover check — is each tendon inside the concrete section?

The Ducting Check only plots tendon Y-Z at one node to eyeball tendon-vs-tendon
clashes. This module adds the safety check it was missing: at every section
station a tendon crosses, verify its (transverse, vertical) point stays INSIDE
the concrete (the region between the Outer and Inner polygons = the box walls /
slabs) with a minimum cover, and flag anything that pokes out or sits too close
to a face.

Coordinate mapping (verified): a tendon point maps to the section frame directly
as ``(section_X, section_Y) = (tendon_y, tendon_z)`` — no flip. Section X = width
(x=0 centreline, left −/right +), section Y = depth (0 at top, −depth at bottom);
tendon ``y`` is the transverse offset (sign as entered) and tendon ``z`` shares
the section-Y datum via ``z_bottom_slab`` (= Y of outer node 20).

Cover is measured to the **duct centreline** (the duct outer diameter is not
modelled). To include the duct, set ``min_cover = real_cover + duct_radius``.
"""

from __future__ import annotations

import numpy as np
from shapely import Point

from bcat.tendon.geometry import tendon_coords
from bcat.tendon.models import POSITION_EXTERNAL
from bcat.box.section_properties import build_polygon
from bcat.box.schema import POLYGON_OUTER, POLYGON_INNER


def section_polygons(coord_df, base_id: int) -> dict:
    """Map ``node_id`` → the section's hollow concrete polygon (shapely).

    ``derive_nodes`` assigns ``node_id = base_id + i`` to the i-th section (NO
    group, first-appearance order), so this mirrors that order. Built once per
    section and reused across all tendons.
    """
    polys: dict = {}
    for i, (_no, g) in enumerate(coord_df.groupby("NO", sort=False)):
        outer = g[g["Polygon"] == POLYGON_OUTER].sort_values("Node")[["X", "Y"]].to_numpy(float)
        inner = g[g["Polygon"] == POLYGON_INNER].sort_values("Node")[["X", "Y"]].to_numpy(float)
        if len(outer) >= 3:
            polys[base_id + i] = build_polygon(outer, inner if len(inner) else None)
    return polys


def clearance_report(tendons, nodes_by_id, section_polys: dict, min_cover: float,
                     vertical_curve: bool = False) -> list[dict]:
    """Flag tendon points that leave the concrete or sit within ``min_cover`` of a face.

    For each tendon × each active node, read the tendon (y, z) at that node's
    station and test it against the node's concrete polygon:
      * ``kind="outside"`` — not inside the concrete (pokes out of the section or
        into the hollow box void);
      * ``kind="cover"``   — inside, but its distance to the nearest concrete face
        is below ``min_cover``.
    Each violation: ``{name, node_id, sta, y, z, cover, kind}`` (``cover`` is the
    distance to the section boundary, in metres). List order is tendon-then-node;
    callers sort as needed.

    **EXTERNAL tendons are skipped**: they run through the hollow box void by
    design, so testing them for "inside the concrete" would flag every point.
    """
    out: list[dict] = []
    for t in tendons:
        if t.position == POSITION_EXTERNAL:
            continue
        c = tendon_coords(t, nodes_by_id, vertical_curve=vertical_curve)
        ids = c["nodes"]
        if not ids:
            continue
        sta0 = nodes_by_id[ids[0]].sta
        for nid in ids:
            poly = section_polys.get(nid)
            if poly is None:
                continue
            x_sel = nodes_by_id[nid].sta - sta0
            y = float(np.interp(x_sel, c["x"], c["y"]))
            z = float(np.interp(x_sel, c["x"], c["z"]))
            p = Point(y, z)
            dist = p.distance(poly.boundary)
            if not poly.contains(p):
                out.append(dict(name=t.name, node_id=nid, sta=nodes_by_id[nid].sta,
                                y=y, z=z, cover=dist, kind="outside"))
            elif dist < min_cover:
                out.append(dict(name=t.name, node_id=nid, sta=nodes_by_id[nid].sta,
                                y=y, z=z, cover=dist, kind="cover"))
    return out
