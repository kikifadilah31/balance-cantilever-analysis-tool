"""Data models for the tendon generator."""

from __future__ import annotations

from dataclasses import dataclass

POSITION_TOP = "TOP"
POSITION_BOTTOM = "BOTTOM"
# Z is taken as-is (absolute, same datum as the section Y: 0 at deck top,
# negative downwards). Used by EXTERNAL tendons, which run as straight chords
# through the box void between the diaphragms and the deviators — they follow
# neither the deck cross-slope (TOP) nor the bottom-slab profile (BOTTOM).
POSITION_EXTERNAL = "EXTERNAL"

# MIDAS tendon profile curve types, which also select WHO rounds a deviator:
#   SPLINE — we round the corner here (a circular fillet of the point's radius)
#            and hand MIDAS the already-smooth polyline. The default: it is the
#            curve type MIDAS reliably accepts, and it keeps the radius under
#            our control instead of leaving the corner to the spline fit.
#   ROUND  — emit the sharp corner plus its radius in the MCT R field and let
#            MIDAS round it. Rejected on import by the MIDAS build tested here.
#
# The MIDAS manual (Load > Temp/Prestress > Tendon Profile) defines Round as
# "the circle which forms tangents to the straight lines connecting the points",
# i.e. EXACTLY the fillet _fillet_corner builds — so SPLINE + our own rounding
# gives the same shape, it is only computed on this side.
# It also lists DIFFERENT per-point columns per curve type: Spline is
# (x, y, z, fix, Ry, Rz) while Round is (x, y, z, R, Add, A, h, r). We always
# emit the 7-field Spline layout with R appended, which is the likely reason
# MIDAS rejects our ROUND output — the same field-count sensitivity that bites
# in *SECT-PSCVALUE. Fixing it would need a MIDAS to verify against.
CURVE_SPLINE = "SPLINE"
CURVE_ROUND = "ROUND"


@dataclass
class PathPoint:
    """One control point of an explicit tendon path (external tendons).

    ``radius`` is the deviation radius at this point — normally 0 at the anchors
    and the real saddle radius at each deviator. Under ``CURVE_SPLINE`` (the
    default) the geometry rounds the corner itself with a circular fillet of
    this radius; under ``CURVE_ROUND`` it is written to the MCT ``R`` field and
    MIDAS does the rounding instead.
    """
    node_id: int
    y: float
    z: float
    radius: float = 0.0


@dataclass
class TendonNode:
    """One MIDAS node along the bridge (derived from the box sections)."""
    node_id: int
    sta: float              # station along the bridge (m)
    z_bottom_slab: float    # bottom-slab elevation = Y of outer node 20 (m)
    gradient_pct: float = 0.0   # deck cross-slope at this node (%)


@dataclass
class Tendon:
    """A single tendon design (the manual part of the input).

    Geometry follows the Excel generator:
      * active on nodes ``node_start .. node_end``;
      * Y is constant ``y_straight`` when it is a straight tendon, otherwise a
        piecewise-linear curve from ``y_end`` (at the anchors) to ``y_straight``
        (over the radius nodes);
      * Z (TOP)    = ``z_input + y_straight * gradient/100`` (superelevation);
        Z (BOTTOM) = ``z_input + z_bottom_slab(node)`` (follows the box bottom).

    ``y_end``/``z_blister`` are used at BOTH ends by default (the Excel-parity,
    symmetric case). ``y_end_finish``/``z_blister_finish`` optionally override
    the FAR end (``node_end`` side) with a different anchor value — for tendons
    where one end lands on a support/tumpuan (``node_radius_X == node_X`` on
    that side, i.e. no ramp distance) and should therefore stay flush with the
    ducting value there instead of jumping to the other end's anchor.
    """
    name: str
    position: str                  # POSITION_TOP | POSITION_BOTTOM
    tdn_property: str              # e.g. "6-22"
    node_start: int
    node_end: int
    node_radius_start: int         # plateau (straight) start node
    node_radius_end: int           # plateau (straight) end node
    y_straight: float              # ducting Y (straight plateau)
    y_end: float                   # blister/anchor Y at the START (node_start side);
    #                                also the default for the END unless
    #                                y_end_finish overrides it.
    z_input: float                 # ducting Z offset (plateau)
    load_group: str
    z_blister: float = 0.0         # blister/anchor Z at the START (node_start side);
    #                                only used when a vertical curve is enabled,
    #                                otherwise Z stays at the ducting value. Also
    #                                the default for the END unless
    #                                z_blister_finish overrides it.
    radius: float = 0.0            # arc radius (m) that rounds the anchor<->plateau
    #                                transition; 0 = sharp kink (old behaviour).
    y_end_finish: float | None = None      # optional distinct anchor Y at the
    #                                        FAR end (node_end side); None = same
    #                                        as y_end (old symmetric behaviour).
    z_blister_finish: float | None = None  # optional distinct anchor Z at the
    #                                        FAR end; None = same as z_blister.
    path: list[PathPoint] | None = None     # explicit control-point path; when
    #                                        set it REPLACES the 4-point
    #                                        anchor/plateau profile above (an
    #                                        external tendon deviated over any
    #                                        number of saddles).
    curve_type: str = CURVE_SPLINE          # written to the MCT profile header.

    @property
    def is_external(self) -> bool:
        """True when the geometry comes from an explicit control-point path."""
        return bool(self.path)

    @property
    def is_curved(self) -> bool:
        """Curved when the radius (plateau) range differs from the tendon range
        and either end's anchor value actually differs from the plateau."""
        same_range = (
            {self.node_radius_start, self.node_radius_end}
            == {self.node_start, self.node_end}
        )
        if same_range:
            return False
        far = self.y_end_finish if self.y_end_finish is not None else self.y_end
        return (self.y_end != self.y_straight) or (far != self.y_straight)


def tendon_from_dict(d: dict) -> Tendon:
    """Rebuild a :class:`Tendon` from ``dataclasses.asdict`` output.

    ``Tendon(**d)`` on its own leaves ``path`` as a list of plain dicts, which
    the geometry cannot read (it expects :class:`PathPoint`). This is the
    round-trip used to hand the design to the 3D Preview page through session
    state, so the nested points must be rebuilt too.
    """
    d = dict(d)
    path = d.get("path")
    if path:
        d["path"] = [p if isinstance(p, PathPoint) else PathPoint(**p) for p in path]
    return Tendon(**d)


@dataclass
class PrestressParams:
    """Prestress / jacking parameters.

    Only the jacking stress is defined here; time-dependent and friction losses
    are computed automatically by MIDAS on import, so they are not modelled.
    """
    jf: float = 0.75           # jacking factor
    fpu: float = 1860.0        # ultimate strength (MPa)

    @property
    def fpe(self) -> float:
        """Jacking prestress FPE = JF x FPU (MPa), before MIDAS-computed losses."""
        return self.jf * self.fpu
