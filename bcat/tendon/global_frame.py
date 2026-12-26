"""
bcat/tendon/global_frame.py
===========================
Place a tendon's **local** profile into the bridge's **global** frame.

The tendon geometry (``bcat.tendon.geometry.tendon_coords``) works in a local
frame: ``x`` is the distance from the tendon's first node, ``y`` the transverse
offset from the bridge centreline, ``z`` the height above the section datum.
This module maps that onto real-world coordinates by riding the horizontal
alignment and the grade line:

    x_global, y_global = (px + y·cos θ,  py − y·sin θ)      # at station x
    z_global           = z + elevation(station)

It is the single implementation of that mapping — used by the 3D preview
(``view3d``), the global-coordinate ``.mct`` export, and the coordinate CSV — so
the three can never disagree about where a tendon actually sits.

**Why the global form must bake in the alignment.** The local profile is written
to MIDAS with ``Reference Axis = ELEMENT``: it hangs off the element line, which
is already curved and graded, so the alignment must NOT be applied twice. The
global form uses ``Reference Axis = STRAIGHT`` instead — the profile no longer
follows the elements, so the curve and the grade have to be part of the
coordinates themselves.

Pure numpy (no UI) so it is unit-testable.
"""

from __future__ import annotations

import numpy as np

from bcat.box.bridge_3d import station_placement
from bcat.tendon.geometry import tendon_coords

# The two coordinate frames a tendon path can be written in.
FRAME_LOCAL = "local"
FRAME_GLOBAL = "global"
FRAMES = (FRAME_LOCAL, FRAME_GLOBAL)


def build_placement(nodes, align_data_list=None) -> dict:
    """Sorted arrays for interpolating the global placement at any station.

    Built once per drawing/export and reused for every tendon: a tendon's path
    carries extra arc points between nodes, so the placement has to be looked up
    by **station**, not by node index.

    ``nodes`` is the ``TendonNode`` list (section order). Returns
    ``{"sta", "px", "py", "ang"}``; the heading is unwrapped so interpolation
    does not jump across the ±π seam on a curved alignment.
    """
    placement = station_placement([n.sta for n in nodes], align_data_list)
    order = np.argsort([n.sta for n in nodes])
    return {
        "sta": np.array([nodes[i].sta for i in order], dtype=float),
        "px": np.array([placement[i][0] for i in order], dtype=float),
        "py": np.array([placement[i][1] for i in order], dtype=float),
        "ang": np.unwrap(np.array([placement[i][2] for i in order], dtype=float)),
    }


def to_global(coords: dict, sta0: float, placement: dict,
              elevation_fn=None) -> dict:
    """Map one local ``tendon_coords`` result into the global frame.

    ``sta0`` is the station of the tendon's first node (local ``x`` is measured
    from there). Returns the SAME shape as ``tendon_coords`` — ``nodes``, ``x``,
    ``y``, ``z``, ``r`` — so callers can treat local and global paths alike.
    """
    sta_pts = sta0 + np.asarray(coords["x"], dtype=float)
    px = np.interp(sta_pts, placement["sta"], placement["px"])
    py = np.interp(sta_pts, placement["sta"], placement["py"])
    ang = np.interp(sta_pts, placement["sta"], placement["ang"])

    ty = np.asarray(coords["y"], dtype=float)
    tz = np.asarray(coords["z"], dtype=float)
    if elevation_fn is not None:                 # ride the same grade as the deck
        tz = tz + np.asarray(elevation_fn(sta_pts), dtype=float)

    r = coords.get("r")
    return {
        "nodes": coords["nodes"],
        # transverse direction = (cos θ, −sin θ), matching the box shell
        "x": px + ty * np.cos(ang),
        "y": py - ty * np.sin(ang),
        "z": tz,
        "r": np.zeros(len(sta_pts)) if r is None else np.asarray(r, dtype=float),
    }


def tendon_coords_global(tendon, nodes_by_id, nodes, *, align_data_list=None,
                         vertical_curve: bool = False, elevation_fn=None,
                         placement: dict | None = None) -> dict:
    """``tendon_coords`` for one tendon, expressed in the global frame.

    Pass a prebuilt ``placement`` when looping over many tendons so the
    alignment is only solved once.
    """
    c = tendon_coords(tendon, nodes_by_id, vertical_curve=vertical_curve)
    if placement is None:
        placement = build_placement(nodes, align_data_list)
    sta0 = nodes_by_id[c["nodes"][0]].sta
    return to_global(c, sta0, placement, elevation_fn=elevation_fn)
