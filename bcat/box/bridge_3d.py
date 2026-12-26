"""
bcat/box/bridge_3d.py
=====================
Build full-bridge 3D geometry from the per-station coordinate DataFrame, for
the 3D Preview page. Pure numpy — no UI imports — so it is
unit-testable; the page turns the arrays returned here into Mesh3d /
Scatter3d traces.

Global axes (plotly scene): **x = longitudinal/East, y = transverse/North,
z = vertical**. Section-local coordinates map as: local x (width, 0 at the
centreline) → transverse, local y (0 at top, -depth at bottom) → z.

Placement:
- Straight bridge: ``X = station, Y = local_x, Z = local_y``.
- Curved bridge: stations are placed on the horizontal alignment
  (``alignment_logic.generate_layout_from_stations``) and each section is
  rotated to stay perpendicular to the alignment heading. The alignment's
  heading angle ``t`` follows alignment_logic's convention (t=π/2 heads along
  +x): heading = (sin t, cos t), transverse = (cos t, −sin t).
"""

from __future__ import annotations

import numpy as np

from bcat.box import alignment_logic
from bcat.box.schema import POLYGON_OUTER, POLYGON_INNER


def _extract_sections(coord_df):
    """Group the coordinate DataFrame into ordered per-section rings.

    Returns (stations, outer_rings, inner_rings) where the rings are lists of
    (n, 2) float arrays ordered by first appearance of NO ("as-is", matching
    midas_builder). The closing duplicate vertex is dropped.
    """
    stations: list[float] = []
    outer_rings: list[np.ndarray] = []
    inner_rings: list[np.ndarray] = []

    seen = []
    for no, g in coord_df.groupby("NO", sort=False):
        seen.append(no)
        stations.append(float(g["Station"].iloc[0]))
        rings = {}
        for polygon in (POLYGON_OUTER, POLYGON_INNER):
            ring = (
                g[g["Polygon"] == polygon]
                .sort_values("Node")[["X", "Y"]]
                .to_numpy(dtype=float)
            )
            if len(ring) > 1 and np.allclose(ring[0], ring[-1]):
                ring = ring[:-1]
            rings[polygon] = ring
        outer_rings.append(rings[POLYGON_OUTER])
        inner_rings.append(rings[POLYGON_INNER])

    n_out = {len(r) for r in outer_rings}
    n_in = {len(r) for r in inner_rings}
    if len(n_out) > 1 or len(n_in) > 1:
        raise ValueError(
            "Inconsistent node counts across stations "
            f"(outer: {sorted(n_out)}, inner: {sorted(n_in)}). "
            "All sections must share the same polygon node numbering."
        )
    return stations, outer_rings, inner_rings


def station_placement(stations, align_data_list=None):
    """Per-station global origin (px, py) and heading angle t.

    Straight bridge: (station, 0, pi/2) — station runs along +x. Curved: places
    each station on the horizontal alignment; out-of-range stations fall back to
    straight. Shared by the box shell and the tendon overlay so they line up.
    """
    if align_data_list:
        results = alignment_logic.generate_layout_from_stations(
            align_data_list, list(stations)
        )
        by_station = {r["station"]: r for r in results}
        placement = []
        for s in stations:
            r = by_station.get(s)
            if r is not None and r["valid"]:
                placement.append((r["x"], r["y"], r["angle"]))
            else:
                placement.append((s, 0.0, np.pi / 2))
        return placement
    return [(s, 0.0, np.pi / 2) for s in stations]


def build_bridge_vertices(coord_df, align_data_list=None, elevation_fn=None) -> dict:
    """Compute global 3D vertices for every section along the bridge.

    Args:
        coord_df: coordinate DataFrame (schema: NO, Station, Polygon, Node, X, Y).
        align_data_list: optional alignment rows (dicts with linetype,
            linelength, linerads, linerade) for a curved bridge.
        elevation_fn: optional callable ``stations -> ndarray`` giving the
            longitudinal deck elevation (the vertical alignment / grade line). It
            is ADDED to each section's local depth so the whole box rides the
            grade. ``None`` keeps the deck flat (elevation 0 = the old behaviour).

    Returns:
        dict with ``stations`` (list[float]), ``outer`` and ``inner``
        (ndarrays of shape (n_stations, n_nodes, 3)).
    """
    stations, outer_rings, inner_rings = _extract_sections(coord_df)
    n_st = len(stations)
    placement = station_placement(stations, align_data_list)
    z_off = (np.asarray(elevation_fn(stations), dtype=float)
             if elevation_fn is not None else np.zeros(n_st))

    def place(rings):
        n_nodes = len(rings[0])
        verts = np.empty((n_st, n_nodes, 3), dtype=float)
        for k, (ring, (px, py, t)) in enumerate(zip(rings, placement)):
            lx = ring[:, 0]
            ly = ring[:, 1]
            # transverse direction = (cos t, -sin t); heading = (sin t, cos t)
            verts[k, :, 0] = px + lx * np.cos(t)
            verts[k, :, 1] = py - lx * np.sin(t)
            verts[k, :, 2] = ly + z_off[k]        # lift the section onto the grade
        return verts

    return {
        "stations": stations,
        "outer": place(outer_rings),
        "inner": place(inner_rings),
    }


def triangulate_rings(verts: np.ndarray):
    """Triangle indices joining consecutive rings into a closed tube surface.

    ``verts`` has shape (n_stations, n_nodes, 3); the flattened vertex index
    is ``station * n_nodes + node``. Each ring edge between two consecutive
    stations becomes a quad = two triangles (wrap-around included). No end
    caps — the hollow cell stays visible at the bridge ends.

    Returns (i, j, k) int arrays for plotly Mesh3d.
    """
    n_st, n_nodes, _ = verts.shape
    tri_i, tri_j, tri_k = [], [], []
    for s in range(n_st - 1):
        base0 = s * n_nodes
        base1 = (s + 1) * n_nodes
        for e in range(n_nodes):
            e1 = (e + 1) % n_nodes
            a, b = base0 + e, base0 + e1
            c, d = base1 + e, base1 + e1
            tri_i += [a, b]
            tri_j += [b, d]
            tri_k += [c, c]
    return np.array(tri_i), np.array(tri_j), np.array(tri_k)


def wireframe_lines(verts: np.ndarray):
    """Polyline arrays (x, y, z) with ``None`` separators for one Scatter3d.

    Contains the closed ring outline at every station plus one longitudinal
    line per node index — the classic wireframe look in two cheap traces'
    worth of data (callers usually pass outer and inner separately).
    """
    xs: list = []
    ys: list = []
    zs: list = []

    def add(points):
        xs.extend(points[:, 0].tolist())
        ys.extend(points[:, 1].tolist())
        zs.extend(points[:, 2].tolist())
        xs.append(None)
        ys.append(None)
        zs.append(None)

    n_st, n_nodes, _ = verts.shape
    for s in range(n_st):                       # closed rings
        add(np.vstack([verts[s], verts[s, :1]]))
    for e in range(n_nodes):                    # longitudinal lines
        add(verts[:, e, :])
    return xs, ys, zs
