"""Render tendon data into a MIDAS Command Text (.mct) string.

Reproduces the Excel MCT_ALL layout: ``*TDN-PROFILE`` (one block per tendon),
``*LOAD-GROUP``, then ``*STLDCASE`` / ``*USE-STLD`` / ``*TDN-PRESTRESS``.

Two coordinate frames are supported, differing only in the profile's **Reference
Axis** (two header lines) — the ``NAME=`` line, the element range and the point
format are identical:

* :data:`FRAME_LOCAL` — ``Reference Axis = ELEMENT``. Coordinates are relative to
  the element line, which in MIDAS is already curved and graded, so the
  alignment must NOT be baked in. This is the historic output and the default.
* :data:`FRAME_GLOBAL` — ``Reference Axis = STRAIGHT``. The profile no longer
  follows the elements, so the horizontal alignment and the grade have to be
  part of the coordinates (see :mod:`bcat.tendon.global_frame`).
"""

from __future__ import annotations

from bcat.tendon.models import Tendon, TendonNode, PrestressParams
from bcat.tendon.geometry import tendon_coords
from bcat.tendon.global_frame import (FRAME_GLOBAL, FRAME_LOCAL, build_placement,
                                       to_global)

# Header lines 3-4, which select the Reference Axis.
#   local : ride element `e`, inserted at its END-I, running I->J.
#   global: a straight X axis through the origin — the coordinates are absolute.
# The two global lines are reproduced VERBATIM from a real MIDAS export supplied
# by the user; the meaning of their individual fields is not documented in the
# manual we have, so they are treated as opaque constants.
# ⚠️ NOT yet verified against a MIDAS import — same caveat as the ROUND curve
# type, which MIDAS rejected. If an import fails, the fix is confined here.
_GLOBAL_AXIS_LINES = ("STRAIGHT, 0, 0, 0, X, 0, 0", "0, YES, Y, 0")


def _num(v) -> str:
    """Plain decimal, integers without ``.0``, no scientific notation."""
    v = float(v)
    if v == int(v):
        return str(int(v))
    s = f"{v:.9f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def build_tdn_profile(tendon: Tendon, nodes: dict[int, TendonNode],
                      vertical_curve: bool = False, elem_offset: int = 0,
                      frame: str = FRAME_LOCAL, coords: dict | None = None) -> list[str]:
    """The 4 header lines + one coordinate line per profile point.

    A tendon attaches to MIDAS **elements**, not nodes. Element ``e`` spans nodes
    ``e``→``e+1`` only when the element and node numbering share a base; when the
    box model was created with a different Base Element ID, the element id is the
    node id shifted by ``elem_offset = base_element_id - base_node_id``. The
    tendon's element range and END-I reference are therefore taken in element-id
    space. ``elem_offset = 0`` (default) reproduces the element-id == node-id case.
    The element range is the same in both frames — only the Reference Axis and
    the coordinates differ.

    ``coords`` lets the caller pass a precomputed path (the global one); when it
    is ``None`` the local path is computed here, exactly as before.
    """
    c = coords if coords is not None else tendon_coords(
        tendon, nodes, vertical_curve=vertical_curve)
    ids = c["nodes"]
    e_first = ids[0] + elem_offset
    e_last = ids[-1] - 1 + elem_offset          # element before the last node
    if frame == FRAME_GLOBAL:
        axis_lines = list(_GLOBAL_AXIS_LINES)
    else:
        # Reference Axis = ELEMENT (the profile rides the element line). Per the
        # MIDAS manual this derives the tendon length from the element length, so
        # elongation can be off for a GREATLY curved tendon — Straight/Curve are
        # recommended there. Fine for these profiles (shallow drapes and external
        # tendons that are near-straight between deviators).
        axis_lines = [f"ELEMENT,END-I,{e_first},I-J", "0,YES,0,0"]
    lines = [
        f"NAME={tendon.name},{tendon.tdn_property},{e_first}to{e_last},0,0,"
        f"{tendon.curve_type},3D",
        " ,AUTO1, , ,NO, ,0,0",
        *axis_lines,
    ]
    # Point line: x, y, z, fix, Ry, Rz, R — the last field is the deviation
    # radius, honoured by MIDAS only for the ROUND curve type (0 otherwise).
    # `fix` + Ry/Rz would pin the tangent direction at a point (Ry in the x-z
    # plane, Rz in x-y). Deliberately left NO/0/0: the deviator arcs are already
    # tangent to their legs, and this is the field layout MIDAS is known to
    # accept. Pin them only if a straight run is ever seen bowing in MIDAS.
    radii = c.get("r")
    if radii is None:
        radii = [0.0] * len(c["x"])
    for x, y, z, r in zip(c["x"], c["y"], c["z"], radii):
        lines.append(f"{_num(x)},{_num(y)},{_num(z)},NO,0,0,{_num(r)}")
    return lines


def build_load_group(tendons: list[Tendon]) -> list[str]:
    """``*LOAD-GROUP`` + unique load-group names (first-appearance order)."""
    seen: list[str] = []
    for t in tendons:
        if t.load_group and t.load_group not in seen:
            seen.append(t.load_group)
    return ["*LOAD-GROUP", *seen]


def build_prestress(tendons: list[Tendon], params: PrestressParams) -> list[str]:
    """``*STLDCASE`` / ``*USE-STLD`` / ``*TDN-PRESTRESS`` block."""
    fpe = _num(params.fpe * 1000.0)   # MPa -> kN/m^2 units used by the sheet
    lines = ["*STLDCASE", "PT,PS,", "*USE-STLD,PT", "*TDN-PRESTRESS"]
    for t in tendons:
        lines.append(f"{t.name},STRESS,BOTH,{fpe},{fpe},0,{t.load_group}")
    return lines


def assemble_mct(tendons: list[Tendon], nodes: list[TendonNode],
                 params: PrestressParams, vertical_curve: bool = False,
                 elem_offset: int = 0, frame: str = FRAME_LOCAL,
                 align_data_list=None, elevation_fn=None) -> str:
    """Full .mct text for all tendons.

    ``elem_offset`` (= base_element_id − base_node_id) shifts each tendon's
    element range from node-id space into the box model's element numbering (see
    :func:`build_tdn_profile`); 0 keeps element id == node id.

    ``frame`` selects the coordinate system. :data:`FRAME_GLOBAL` additionally
    uses ``align_data_list`` (horizontal alignment) and ``elevation_fn`` (grade
    line) — with neither, the global coordinates describe a straight, level
    bridge. The default :data:`FRAME_LOCAL` path is byte-for-byte what this
    function has always produced.
    """
    by_id = {n.node_id: n for n in nodes}
    # Solve the alignment once for all tendons.
    placement = (build_placement(nodes, align_data_list)
                 if frame == FRAME_GLOBAL else None)

    out = ["*TDN-PROFILE"]
    for t in tendons:
        coords = None
        if frame == FRAME_GLOBAL:
            local = tendon_coords(t, by_id, vertical_curve=vertical_curve)
            coords = to_global(local, by_id[local["nodes"][0]].sta, placement,
                               elevation_fn=elevation_fn)
        out += build_tdn_profile(t, by_id, vertical_curve=vertical_curve,
                                 elem_offset=elem_offset, frame=frame,
                                 coords=coords)
    out += build_load_group(tendons)
    out += build_prestress(tendons, params)
    return "\n".join(out) + "\n"
