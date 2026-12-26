"""
bcat/box/psc_1cell.py
=====================
Box-girder section defined the way **MIDAS Civil** asks for it:
*Section Data -> PSC -> PSC-1CELL*. Raw dimensions (``HO*``/``BO*`` outer,
``HI*``/``BI*`` inner) plus eight Joint On/Off flags, instead of this app's
historic ``L1/S1_TOP/S1_BOT/depth/t1..t5`` + fillet model.

Both models describe the same thing and share one coordinate frame (``x = 0`` at
the centreline, ``y = 0`` at the deck surface, ``y`` negative downwards), so they
are interchangeable behind :mod:`bcat.box.section_model`.

Geometry rules are transcribed from ``ref/SPEC_PSC_1CELL.md`` (old repo), verified
empirically against MIDAS's own PSC Viewer render (and against the ``Web Thick.
(Auto)`` numbers MIDAS computes, matching to 7 decimals). The four rules that are
the usual source of error:

1. Outer ``B`` dimensions are INCREMENTS (``Btop = BO1+BO2+BO3``); every inner
   ``BI*`` is an ABSOLUTE half-width measured from the centreline.
2. Sub-dimensions are CUMULATIVE from the start of their parent segment, not
   increments -- ``BO1-2`` is measured from the cantilever tip, not from
   ``BO1-1``.
3. ...EXCEPT on the LAST segment of a chain, where they are referenced from the
   far (bottom) end: ``JO3`` from the bottom outer corner, ``JI4``/``JI5``
   upward from the void floor.
4. ``JI4`` owns ``BI3-2``/``HI4-2`` and ``JI5`` owns ``BI3-1``/``HI4-1`` -- the
   suffixes run the other way round. JI4 is met first coming down the web
   (``HI4-2`` is the higher one, both are measured up from the floor).
   ``ref/SPEC_PSC_1CELL.md`` pairs them the wrong way; it was only ever checked
   with both joints on, where it makes no difference. Settled in MIDAS Civil NX
   with one joint on at a time (and MIDAS's own ``midas_civil`` library agrees).

Pure geometry: numpy only, no UI. Section properties, DXF and plotting are
deliberately NOT here -- the app already has them (``bcat/box/section_properties.py``,
``bcat/drawing/dxf_export.py``, and the Plotly charts on the Section Generator page).
"""

from __future__ import annotations

from dataclasses import dataclass, fields, replace
from typing import List, Tuple

import numpy as np

Point = Tuple[float, float]

# Dimension field names in MIDAS spelling, grouped as the dialog groups them.
OUTER_MAIN = ("HO1", "HO2", "HO3", "BO1", "BO2", "BO3")
OUTER_SUB = ("BO1-1", "HO2-1", "BO1-2", "HO2-2", "BO2-1", "HO3-1")
INNER_MAIN = ("HI1", "HI2", "HI3", "HI4", "HI5", "BI1", "BI3", "BI4")
INNER_SUB = ("BI1-1", "HI2-1", "BI1-2", "HI2-2", "BI2-1", "HI3-1",
             "BI3-1", "HI4-1", "BI3-2", "HI4-2")
DIMENSION_FIELDS = OUTER_MAIN + OUTER_SUB + INNER_MAIN + INNER_SUB

JOINT_FIELDS = ("JO1", "JO2", "JO3", "JI1", "JI2", "JI3", "JI4", "JI5")

# Which sub-dimensions each joint controls -- the dialog greys these out when the
# joint is off, and so does the page.
JOINT_SUBS = {
    "JO1": ("BO1-1", "HO2-1"), "JO2": ("BO1-2", "HO2-2"), "JO3": ("BO2-1", "HO3-1"),
    "JI1": ("BI1-1", "HI2-1"), "JI2": ("BI1-2", "HI2-2"), "JI3": ("BI2-1", "HI3-1"),
    "JI4": ("BI3-2", "HI4-2"), "JI5": ("BI3-1", "HI4-1"),      # crossed: rule 4
}


# How the outer web follows a change of depth -- same two options, same strings,
# as the legacy model's ``BoxGirderParams.web_behavior``.
WEB_CONSTANT_BOTTOM = "Constant Bottom Width"
WEB_CONSTANT_ANGLE = "Constant Web Angle"
WEB_BEHAVIORS = (WEB_CONSTANT_BOTTOM, WEB_CONSTANT_ANGLE)


def _attr(midas_name: str) -> str:
    """``"HO2-1"`` -> ``"HO2_1"`` (MIDAS spells fields with a hyphen)."""
    return midas_name.replace("-", "_")


@dataclass
class PSCBox1Cell:
    """PSC-1CELL dimensions. Units are whatever you feed it -- normally metres."""

    # ---- outer ----
    HO1: float = 0.25
    HO2: float = 0.50
    HO3: float = 5.25
    BO1: float = 1.75
    BO2: float = 0.55
    BO3: float = 2.20
    # Monotonic on purpose so the shipped default validates clean. The spec's
    # case C uses HO2-1 = 0.30 (> HO2-2) to prove a zigzag contour survives; that
    # belongs in the test fixture, not in what a new user starts from.
    HO2_1: float = 0.20
    HO2_2: float = 0.25
    HO3_1: float = 1.00
    BO1_1: float = 0.45
    BO1_2: float = 1.30
    BO2_1: float = 0.20

    # ---- inner (void) ----
    HI1: float = 0.25
    HI2: float = 0.50
    HI3: float = 3.00
    HI4: float = 1.25
    HI5: float = 1.00
    BI1: float = 2.50
    BI3: float = 1.85
    BI4: float = 0.00          # always 0 on 1-CELL; the dialog disables it
    HI2_1: float = 0.20
    HI2_2: float = 0.20
    HI3_1: float = 1.00
    HI4_1: float = 0.10
    HI4_2: float = 0.55
    BI1_1: float = 1.80
    BI1_2: float = 2.40
    BI2_1: float = 2.00
    BI3_1: float = 1.50
    BI3_2: float = 1.00

    # ---- joint on/off ----
    JO1: bool = True
    JO2: bool = True
    JO3: bool = True
    JI1: bool = True
    JI2: bool = True
    JI3: bool = True
    JI4: bool = True
    JI5: bool = True

    solid: bool = False        # True -> no void, the inner chain is skipped

    # Not a MIDAS dimension: only used when the section is varied along the
    # bridge (bcat.box.section_model.apply_psc_variation).
    web_behavior: str = WEB_CONSTANT_BOTTOM

    # ------------------------------------------------------------- derived
    @property
    def H(self) -> float:
        """Total section depth."""
        return self.HO1 + self.HO2 + self.HO3

    @property
    def Btop(self) -> float:
        """HALF the deck width."""
        return self.BO1 + self.BO2 + self.BO3

    @property
    def Bbot(self) -> float:
        """HALF the bottom-slab width."""
        return self.BO3

    # ------------------------------------------------------------ validate
    def validate(self, tol: float = 1e-6) -> List[str]:
        """Human-readable problems; empty list means the geometry is consistent.

        Messages starting with ``PERINGATAN`` are warnings -- MIDAS still draws
        those sections, so the app must warn rather than refuse (spec 5.4).
        """
        msg: List[str] = []

        if min(self.HO1, self.HO2, self.HO3) < 0 or min(self.BO1, self.BO2, self.BO3) < 0:
            msg.append("Dimensi outer tidak boleh negatif.")
        if self.Btop <= 0 or self.H <= 0:
            msg.append("Tinggi / lebar total nol.")
        if self.solid:
            return msg

        sum_hi = self.HI1 + self.HI2 + self.HI3 + self.HI4 + self.HI5
        if abs(sum_hi - self.H) > tol:
            msg.append(f"HI1..HI5 = {sum_hi:.6g} tidak sama dengan tinggi total "
                       f"H = {self.H:.6g} (selisih {sum_hi - self.H:+.6g}).")

        def mono(name, vals, total, active):
            seq = [v for v, on in zip(vals, active) if on]
            if seq and max(seq) > total + tol:
                msg.append(f"{name}: melebihi segmen induk ({total:.6g}).")
            if seq != sorted(seq):
                msg.append(f"PERINGATAN {name} = {seq}: urutan tidak monoton, "
                           f"kontur akan zigzag (MIDAS tetap menggambarnya).")

        mono("BO1-1/BO1-2", [self.BO1_1, self.BO1_2], self.BO1, [self.JO1, self.JO2])
        mono("HO2-1/HO2-2", [self.HO2_1, self.HO2_2], self.HO2, [self.JO1, self.JO2])
        mono("BO2-1", [self.BO2_1], self.BO2, [self.JO3])
        mono("HO3-1", [self.HO3_1], self.HO3, [self.JO3])
        mono("HI2-1/HI2-2", [self.HI2_1, self.HI2_2], self.HI2, [self.JI1, self.JI2])
        mono("HI3-1", [self.HI3_1], self.HI3, [self.JI3])
        mono("HI4-1/HI4-2", [self.HI4_1, self.HI4_2], self.HI4, [self.JI5, self.JI4])

        # The void web may lean either way, so a haunch point can legitimately sit
        # a little outside BI1 / BI3 as long as it stays inside the web LINE --
        # that is where keep_points_apart leaves a used-up haunch.
        lean = (self.BI1 - self.BI3) / self.HI3 if self.HI3 > tol else 0.0
        reach_top = self.BI1 + max(0.0, lean) * self.HI2
        reach_bot = max(self.BI3, self.BI4) + max(0.0, -lean) * self.HI4
        for nm, v, on in (("BI1-1", self.BI1_1, self.JI1), ("BI1-2", self.BI1_2, self.JI2)):
            if on and not (0 <= v <= reach_top + tol):
                msg.append(f"{nm} harus antara 0 dan BI1.")
        if self.JI3 and not (min(self.BI1, self.BI3) - tol <= self.BI2_1
                             <= max(self.BI1, self.BI3) + tol):
            msg.append("BI2-1 harus berada antara BI3 dan BI1.")
        for nm, v, on in (("BI3-1", self.BI3_1, self.JI5), ("BI3-2", self.BI3_2, self.JI4)):
            if on and not (min(self.BI3, self.BI4) - tol <= v <= reach_bot + tol):
                msg.append(f"{nm} harus berada antara BI4 dan BI3.")
        if self.HI4 > tol and self.BI4 <= tol and not (self.JI4 or self.JI5):
            msg.append("HI4 > 0 tetapi BI4 = 0 dan JI4/JI5 mati -> dasar rongga "
                       "meruncing jadi segitiga. Aktifkan JI4/JI5 atau set HI4 = 0.")
        if self.BI1 >= self.BO2 + self.BO3:
            msg.append("BI1 >= (BO2+BO3): tebal badan atas <= 0.")
        if self.BI3 >= self.BO3:
            msg.append("BI3 >= BO3: rongga menembus sisi luar bawah.")
        if self.HI1 <= 0 or self.HI5 <= 0:
            msg.append("HI1 / HI5 (tebal pelat atas / bawah) harus > 0.")
        return msg

    # ------------------------------------------------------- point chains
    def outer_half(self) -> List[Point]:
        """Left half of the outer contour, top-centre -> bottom-centre."""
        B, H = self.Btop, self.H
        pts: List[Point] = [(0.0, 0.0), (-B, 0.0), (-B, -self.HO1)]

        # Cantilever underside (segment BO1/HO2): sub-dims CUMULATIVE from the tip.
        if self.JO1:
            pts.append((-B + self.BO1_1, -(self.HO1 + self.HO2_1)))
        if self.JO2:
            pts.append((-B + self.BO1_2, -(self.HO1 + self.HO2_2)))
        pts.append((-(self.BO2 + self.BO3), -(self.HO1 + self.HO2)))

        # Outer web (segment BO2/HO3): LAST segment, so JO3 is referenced from
        # the bottom outer corner (-BO3, -H) going up. See rule 3.
        if self.JO3:
            pts.append((-(self.BO3 + self.BO2_1), -(H - self.HO3_1)))
        pts.append((-self.BO3, -H))
        pts.append((0.0, -H))
        return _dedupe(pts)

    def inner_half(self) -> List[Point]:
        """Left half of the void contour, void-top -> void-floor."""
        if self.solid:
            return []
        y0 = -self.HI1
        pts: List[Point] = [(0.0, y0)]

        # Top haunch (HI2): widens from the centreline out to BI1.
        if self.JI1:
            pts.append((-self.BI1_1, y0 - self.HI2_1))
        if self.JI2:
            pts.append((-self.BI1_2, y0 - self.HI2_2))
        y = y0 - self.HI2
        pts.append((-self.BI1, y))

        # Inner web (HI3): BI1 -> BI3. There is no "BI2" field; the web slope
        # falls out of those two half-widths.
        if self.JI3:
            pts.append((-self.BI2_1, y - self.HI3_1))
        y1 = y - self.HI3
        pts.append((-self.BI3, y1))

        # Bottom haunch (HI4): sub-dims measured UP from the void floor, so the
        # "-2" point (JI4) comes first, then the "-1" point (JI5). See rule 4.
        y2 = y1 - self.HI4
        if self.JI4:
            pts.append((-self.BI3_2, y2 + self.HI4_2))
        if self.JI5:
            pts.append((-self.BI3_1, y2 + self.HI4_1))
        pts.append((-self.BI4, y2))
        pts.append((0.0, y2))            # y = -(H - HI5)
        return _dedupe(pts)

    # -------------------------------------------------- MIDAS-style input
    @classmethod
    def from_midas(cls, data: dict, **kw) -> "PSCBox1Cell":
        """Build from a dict keyed exactly as the dialog labels it (``"HO2-1"``).

        Raises ``KeyError`` on an unknown field, which is what catches a typo
        when parsing a pasted table.
        """
        clean = {_attr(str(k)).replace(" ", ""): v for k, v in data.items()}
        valid = {f.name for f in fields(cls)}
        unknown = set(clean) - valid
        if unknown:
            raise KeyError(f"Parameter tidak dikenal: {sorted(unknown)}")
        clean.update(kw)
        return cls(**clean)

    def to_midas(self) -> dict:
        """Inverse of :meth:`from_midas` -- dimensions only, dialog spelling."""
        return {name: float(getattr(self, _attr(name))) for name in DIMENSION_FIELDS}

    def joints(self) -> dict:
        """Joint flags as ``{"JO1": True, ...}``."""
        return {name: bool(getattr(self, name)) for name in JOINT_FIELDS}


#: What a new PSC-1CELL design starts from: a single-cell box as built, 12 m deck,
#: 3 m deep, 0.40 m webs, flat slabs with a haunch at the web. The joints that are
#: off sit exactly on the outline, so switching one on does not change the shape.
#:
#: Separate from the field defaults above on purpose: those are only a test shape,
#: and they fill in whatever an incomplete project file leaves out -- changing them
#: would change such a project.
DEFAULT_SECTION = PSCBox1Cell(
    HO1=0.25, HO2=0.35, HO3=2.40, BO1=2.50, BO2=0.50, BO3=3.00,
    BO1_1=1.50, HO2_1=0.10, BO1_2=2.00, HO2_2=0.225, BO2_1=0.25, HO3_1=1.20,
    HI1=0.30, HI2=0.30, HI3=1.80, HI4=0.30, HI5=0.30, BI1=3.10, BI3=2.725, BI4=0.0,
    BI1_1=2.10, HI2_1=0.0, BI1_2=2.60, HI2_2=0.15, BI2_1=2.9125, HI3_1=0.90,
    BI3_1=2.125, HI4_1=0.0, BI3_2=2.425, HI4_2=0.15,
    JO1=True, JO2=False, JO3=False, JI1=True, JI2=False, JI3=False, JI4=False, JI5=True)


# =============================================================================
#  RING ADAPTER  --  match the app's historic ring convention
# =============================================================================
def psc_rings(sec: PSCBox1Cell, like: PSCBox1Cell | None = None
              ) -> tuple[np.ndarray, np.ndarray]:
    """Outer and inner rings in the SAME convention as the legacy model.

    Three things have to line up or downstream code misreads the section:

    * **Winding is CLOCKWISE.** The legacy rings are CW (signed area negative)
      and ``midas_builder.build_sect`` reverses the outer ring on that
      assumption. A CCW ring would be sent to MIDAS inside-out, silently.
    * **Node 1 is the LEFT deck edge** ``(-Btop, 0)``, running left-to-right
      across the deck -- same as legacy node 1, so ``NODE_OUTER_TOP_LEFT`` and
      friends keep their meaning and the 3D wireframe looks the same.
    * **The ring is CLOSED** (first point repeated at the end), like the 29- and
      13-row legacy rings.

    ``like``: number the inner nodes the way that section would. The inner ring
    starts at the leftmost point of the void ceiling, which depends on the haunch
    drops -- so a varied station has to follow its BASE section, or node 1 would
    jump to another corner where a haunch is used up and every consumer that
    pairs nodes between stations would connect the wrong ones.

    Coincident points are separated first (:func:`keep_points_apart`), so the
    node count is the same at every station.
    """
    sec = keep_points_apart(sec)
    outer = _close(_orient_like_legacy(_mirror(sec.outer_half())))
    half_in = sec.inner_half()
    if not half_in:
        return outer, np.empty((0, 2))
    arr = np.asarray(_mirror(half_in), dtype=float)
    if _signed_area(arr) > 0:                 # -> clockwise, void ceiling first
        arr = np.roll(arr[::-1], 1, axis=0)
    shift = inner_start(like if like is not None else sec)
    return outer, _close(np.roll(arr, shift, axis=0))


def inner_start(sec: PSCBox1Cell) -> int:
    """How many nodes LEFT of the ceiling centre the inner ring starts.

    0 = at the centre; 1 = at the first haunch point when that sits on the
    ceiling line, and so on (the leftmost of the topmost points).
    """
    half = np.asarray(keep_points_apart(sec).inner_half(), dtype=float)
    if not len(half):
        return 0
    on_top = np.flatnonzero(np.isclose(half[:, 1], half[:, 1].max()))
    return int(on_top[np.argmin(half[on_top, 0])])


# =============================================================================
#  NAMED POINTS  --  the contour as points instead of dimensions
# =============================================================================
#: Outer chain below the deck, tip -> soffit; inner chain, ceiling -> floor.
#: Joint points carry their joint's name. V1 / V3 / V4 are the void corners at
#: BI1 / BI3 / BI4, W the web-top corner, C / F the void ceiling / floor centre.
OUTER_CHAIN = ("TIP", "JO1", "JO2", "W", "JO3", "BOT")
INNER_CHAIN = ("C", "JI1", "JI2", "V1", "JI3", "V3", "JI4", "JI5", "V4", "F")
_FAR_END = {"BOT", "V3", "JI4", "JI5", "V4", "F"}


def named_points(sec: PSCBox1Cell) -> dict[str, Point]:
    """RIGHT half of the contour (x >= 0) as ``{name: (x, y)}``.

    Only active joints appear; ``V4`` only when ``BI4 > 0`` (otherwise it is the
    floor centre itself).
    """
    H, B = sec.H, sec.Btop
    pts: dict[str, Point] = {
        "TIP": (B, -sec.HO1),
        "W": (sec.BO2 + sec.BO3, -(sec.HO1 + sec.HO2)),
        "BOT": (sec.BO3, -H),
    }
    if sec.JO1:
        pts["JO1"] = (B - sec.BO1_1, -(sec.HO1 + sec.HO2_1))
    if sec.JO2:
        pts["JO2"] = (B - sec.BO1_2, -(sec.HO1 + sec.HO2_2))
    if sec.JO3:
        pts["JO3"] = (sec.BO3 + sec.BO2_1, -(H - sec.HO3_1))
    if sec.solid:
        return pts
    top = -sec.HI1
    y1 = top - sec.HI2
    y3 = y1 - sec.HI3
    floor = y3 - sec.HI4
    pts.update(C=(0.0, top), V1=(sec.BI1, y1), V3=(sec.BI3, y3), F=(0.0, floor))
    if sec.JI1:
        pts["JI1"] = (sec.BI1_1, top - sec.HI2_1)
    if sec.JI2:
        pts["JI2"] = (sec.BI1_2, top - sec.HI2_2)
    if sec.JI3:
        pts["JI3"] = (sec.BI2_1, y1 - sec.HI3_1)
    if sec.JI4:
        pts["JI4"] = (sec.BI3_2, floor + sec.HI4_2)
    if sec.JI5:
        pts["JI5"] = (sec.BI3_1, floor + sec.HI4_1)
    if sec.BI4 > 1e-9:
        pts["V4"] = (sec.BI4, floor)
    return pts


def section_from_points(pts: dict[str, Point], base: PSCBox1Cell) -> PSCBox1Cell:
    """Inverse of :func:`named_points`: read the dimensions off the points.

    ``base`` supplies the joint flags and every value the points do not carry
    (sub-dimensions of joints that are off).
    """
    tip, w, bot = pts["TIP"], pts["W"], pts["BOT"]
    H = -bot[1]
    d = dict(HO1=-tip[1], HO2=tip[1] - w[1], HO3=w[1] - bot[1],
             BO1=tip[0] - w[0], BO2=w[0] - bot[0], BO3=bot[0])
    if base.JO1:
        d.update(BO1_1=tip[0] - pts["JO1"][0], HO2_1=tip[1] - pts["JO1"][1])
    if base.JO2:
        d.update(BO1_2=tip[0] - pts["JO2"][0], HO2_2=tip[1] - pts["JO2"][1])
    if base.JO3:
        d.update(BO2_1=pts["JO3"][0] - bot[0], HO3_1=pts["JO3"][1] - bot[1])
    if not base.solid:
        top, v1, v3, floor = pts["C"][1], pts["V1"], pts["V3"], pts["F"][1]
        d.update(HI1=-top, HI2=top - v1[1], HI3=v1[1] - v3[1], HI4=v3[1] - floor,
                 HI5=floor + H, BI1=v1[0], BI3=v3[0],
                 BI4=pts["V4"][0] if "V4" in pts else 0.0)
        if base.JI1:
            d.update(BI1_1=pts["JI1"][0], HI2_1=top - pts["JI1"][1])
        if base.JI2:
            d.update(BI1_2=pts["JI2"][0], HI2_2=top - pts["JI2"][1])
        if base.JI3:
            d.update(BI2_1=pts["JI3"][0], HI3_1=v1[1] - pts["JI3"][1])
        if base.JI4:
            d.update(BI3_2=pts["JI4"][0], HI4_2=pts["JI4"][1] - floor)
        if base.JI5:
            d.update(BI3_1=pts["JI5"][0], HI4_1=pts["JI5"][1] - floor)
    return replace(base, **{k: float(v) for k, v in d.items()})


#: How far a coincident point is slid along its own edge.
POINT_GAP = 0.01


def keep_points_apart(sec: PSCBox1Cell, gap: float = POINT_GAP,
                      tol: float = 1e-6) -> PSCBox1Cell:
    """Separate coincident contour points WITHOUT changing the contour.

    Where a thickness has used up a haunch, its points land on the same spot.
    MIDAS then refuses the section ("Section Dimensions has(have) been
    incorrectly entered"), and this app would lose nodes at that station. The
    extra points are slid ``gap`` along the straight edge they already lie on, so
    area, inertias and drawing are identical -- checked in MIDAS Civil NX.

    Points of the ceiling corner slide DOWN the web, points of the floor corner
    slide UP the web. A section with no coincident points is returned untouched.
    """
    pts = named_points(sec)
    moved = False
    for chain in (OUTER_CHAIN, INNER_CHAIN):
        names = [n for n in chain if n in pts]
        i = 0
        while i < len(names):
            j = i
            while j + 1 < len(names) and _same(pts[names[j + 1]], pts[names[i]], tol):
                j += 1
            n = j - i
            if n:
                far = names[j] in _FAR_END
                other = names[i - 1] if far and i > 0 else (
                    names[j + 1] if not far and j + 1 < len(names) else None)
                if other is not None:
                    x0, y0 = pts[names[j if far else i]]
                    dx, dy = pts[other][0] - x0, pts[other][1] - y0
                    # Longest component, so a near-vertical web gives a round
                    # HI2 / HI4 of exactly ``gap``.
                    length = float(max(abs(dx), abs(dy)))
                    step = min(gap, length / (2.0 * (n + 1))) / length
                    run = names[i:j][::-1] if far else names[i + 1:j + 1]
                    for k, name in enumerate(run, start=1):
                        pts[name] = (x0 + k * step * dx, y0 + k * step * dy)
                    moved = True
            i = j + 1
    return section_from_points(pts, sec) if moved else sec


def _mirror(half: List[Point]) -> List[Point]:
    """Left half (top-centre -> bottom-centre) into a ring, open form."""
    right = [(-x, y) for x, y in reversed(half)]
    poly = _dedupe(half + right)
    if len(poly) > 1 and _same(poly[0], poly[-1]):
        poly.pop()
    return poly


def _orient_like_legacy(poly: List[Point]) -> np.ndarray:
    """Rotate to start at the left deck edge and wind clockwise."""
    arr = np.asarray(poly, dtype=float)
    if _signed_area(arr) > 0:                 # _mirror yields CCW; legacy is CW
        arr = arr[::-1]
    # Start node = leftmost point of the topmost edge (the left deck tip).
    y_top = arr[:, 1].max()
    on_top = np.flatnonzero(np.isclose(arr[:, 1], y_top))
    start = on_top[np.argmin(arr[on_top, 0])]
    return np.roll(arr, -start, axis=0)


def _close(arr: np.ndarray) -> np.ndarray:
    """Repeat the first point at the end, matching the legacy 29/13-row rings."""
    if len(arr) == 0:
        return arr
    return np.vstack([arr, arr[:1]])


def _dedupe(pts: List[Point], tol: float = 1e-9) -> List[Point]:
    """Drop consecutive coincident points (e.g. BI4 = 0 collapses Q9 into Q10)."""
    out: List[Point] = []
    for p in pts:
        if not out or not _same(p, out[-1], tol):
            out.append(p)
    return out


def _same(a: Point, b: Point, tol: float = 1e-9) -> bool:
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def _signed_area(arr: np.ndarray) -> float:
    x, y = arr[:, 0], arr[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))
