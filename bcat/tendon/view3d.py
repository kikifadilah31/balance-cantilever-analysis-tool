"""Place tendon profiles into the same global 3D frame as the bridge shell.

Thin wrapper over :mod:`bcat.tendon.global_frame`, which owns the placement
maths and is shared with the global-coordinate ``.mct`` export and the
coordinate CSV — so the 3D preview and those exports can never disagree.
"""

from __future__ import annotations

import numpy as np

from bcat.tendon.geometry import tendon_coords
from bcat.tendon.global_frame import build_placement, to_global


def tendon_polylines_3d(tendons, nodes, align_data_list=None,
                        vertical_curve: bool = False, elevation_fn=None) -> list[dict]:
    """Return one 3D polyline per tendon.

    Args:
        tendons: list[Tendon].
        nodes: list[TendonNode] (section order, as from derive_nodes).
        align_data_list: optional alignment (same one used for the bridge).
        vertical_curve: passed to the tendon geometry.
        elevation_fn: optional callable ``stations -> ndarray`` (the same grade
            line the bridge shell uses); its elevation is added to each tendon
            point's Z so tendons stay glued to the deck. ``None`` keeps them flat.

    Each result: {'name', 'position', 'points': ndarray (n, 3)} in the bridge's
    global frame (x=longitudinal, y=transverse, z=vertical).
    """
    nodes_by_id = {n.node_id: n for n in nodes}
    # Solved once and reused: a tendon's path carries extra arc points between
    # nodes, so the placement is looked up by station rather than per node id.
    placement = build_placement(nodes, align_data_list)

    lines = []
    for t in tendons:
        c = tendon_coords(t, nodes_by_id, vertical_curve=vertical_curve)
        g = to_global(c, nodes_by_id[c["nodes"][0]].sta, placement,
                      elevation_fn=elevation_fn)
        pts = np.column_stack([g["x"], g["y"], g["z"]])
        lines.append({"name": t.name, "position": t.position, "points": pts})
    return lines
