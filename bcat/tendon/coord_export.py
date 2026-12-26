"""
bcat/tendon/coord_export.py
===========================
Flatten every tendon's computed profile into rows for a CSV — the numbers that
go into the ``.mct``, in a form you can open in Excel and check.

Both coordinate frames use the SAME column layout so the two files line up
row-for-row: the n-th row of the local file and the n-th row of the global file
describe the same physical point. ``sta`` is the absolute chainage in both, so
it is the key you can join or eyeball them on.

Pure logic (no UI, no pandas) — the page turns these dicts into a CSV.
"""

from __future__ import annotations

from bcat.tendon.geometry import tendon_coords
from bcat.tendon.global_frame import (FRAME_GLOBAL, FRAME_LOCAL, build_placement,
                                       to_global)

COORD_COLUMNS = ["tendon", "position", "frame", "point", "node_start", "node_end",
                 "sta", "x", "y", "z", "radius"]


def coordinate_rows(tendons, nodes, *, frame: str = FRAME_LOCAL,
                    vertical_curve: bool = False, align_data_list=None,
                    elevation_fn=None, decimals: int = 6) -> list[dict]:
    """One row per profile point, for every tendon.

    ``frame`` is :data:`~bcat.tendon.global_frame.FRAME_LOCAL` (x measured from
    the tendon's first node; y/z are the local offsets) or ``FRAME_GLOBAL``
    (x/y/z in the bridge's global frame, with the alignment and grade applied).

    A tendon whose nodes are missing from the table is skipped rather than
    raising — the same contract the rest of the tendon module follows.
    """
    by_id = {n.node_id: n for n in nodes}
    placement = (build_placement(nodes, align_data_list)
                 if frame == FRAME_GLOBAL else None)

    rows: list[dict] = []
    for t in tendons:
        try:
            local = tendon_coords(t, by_id, vertical_curve=vertical_curve)
        except (ValueError, KeyError):
            continue                       # reported elsewhere; don't break the file
        sta0 = by_id[local["nodes"][0]].sta
        out = (to_global(local, sta0, placement, elevation_fn=elevation_fn)
               if frame == FRAME_GLOBAL else local)

        radii = out.get("r")
        if radii is None:
            radii = [0.0] * len(out["x"])
        for i, (x, y, z, r) in enumerate(zip(out["x"], out["y"], out["z"], radii), start=1):
            rows.append({
                "tendon": t.name,
                "position": t.position,
                "frame": frame,
                "point": i,
                "node_start": local["nodes"][0],
                "node_end": local["nodes"][-1],
                # absolute chainage in BOTH frames, so the two files line up
                "sta": round(sta0 + float(local["x"][i - 1]), decimals),
                "x": round(float(x), decimals),
                "y": round(float(y), decimals),
                "z": round(float(z), decimals),
                "radius": round(float(r), decimals),
            })
    return rows
