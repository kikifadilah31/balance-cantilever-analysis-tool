"""Parametric tendon generation — build the full tendon list from a compact spec.

The flat per-tendon table (Direct Input) is powerful but ~3x redundant for a
regular bridge: node ranges, names, L/R mirror, and per-pier/per-span repetition
all follow mechanical rules. This module encodes those rules as composable
**tendon families** (the engine behind the Generator input method):

  * a ``TendonFamily`` describes a group of tendons that share a generation rule
    (a cantilever fan about a pier node, a span drape, a straight parallel run);
  * ``expand_spec`` turns a list of families into the same ``list[Tendon]`` the
    Direct Input table produces — with node ranges, auto-names, load groups,
    L/R mirror, and the pinned-anchor assignment all derived.

``position`` stays TOP/BOTTOM (a MIDAS slab attribute); the *pattern*
(fan/drape/parallel) is a separate concept so the engine is not tied to any one
structure type. Structural presets (balanced cantilever, simple span, simple
beam) are thin builders that assemble families — see ``preset_*`` / ``default_spec``.

Anchor assignment prevents the "menukik" (nosedive) discontinuity by
construction: on a ``pinned`` end (zero ramp distance, e.g. a support) the
anchor is held flush with the ducting value; only the free end carries the real
blister/anchor coordinate (via ``y_end_finish``/``z_blister_finish``).
"""

from __future__ import annotations

from dataclasses import dataclass

from bcat.tendon.models import (Tendon, PathPoint, POSITION_TOP, POSITION_BOTTOM,
                     POSITION_EXTERNAL, CURVE_SPLINE)

# Pattern labels (descriptive / UI); the node-range math is driven by
# ``pinned`` + base range + per-slot ``reach``, not by this tag.
PATTERN_FAN = "fan"          # symmetric expansion about a centre node
PATTERN_DRAPE = "drape"      # anchored in a span, optionally pinned one end
PATTERN_PARALLEL = "parallel"  # straight run (all slots reach 0)

PINNED_NONE = "none"
PINNED_START = "start"
PINNED_END = "end"


@dataclass
class TendonProfile:
    """The Y/Z design of one tendon (position-independent of node arithmetic).

    ``y_blister``/``z_blister`` are the *real* anchor coordinate; on a pinned end
    the generator holds that end flush with the ducting value instead (so the
    stored profile stays clean, the pinned side is handled automatically).
    """
    y_ducting: float
    z_ducting: float
    y_blister: float
    z_blister: float
    radius: float = 100.0


@dataclass
class Slot:
    """One position along a family's fan/drape.

    ``reach`` = how far this slot expands from the family's base range (node
    units). ``ramp`` = radius-node inset on the non-pinned side(s) (1 = a 1-node
    ramp; 0 = straight). ``profiles`` holds 1..n tendons at this slot (e.g. a
    segment carrying two top tendons).
    """
    label: str
    reach: int
    profiles: list[TendonProfile]
    ramp: int = 1


@dataclass
class TendonFamily:
    """A group of tendons sharing one generation rule.

    Node range per slot (base_lo/base_hi = the innermost range, = centre node for
    a symmetric fan):
      * pinned=none  -> ns = base_lo - reach, ne = base_hi + reach
      * pinned=start -> ns = base_lo (fixed),  ne = base_hi + reach
      * pinned=end   -> ns = base_lo - reach,  ne = base_hi (fixed)
    Radius nodes: rs = ns + (0 if pinned==start else ramp);
                  re = ne - (0 if pinned==end   else ramp).
    """
    position: str                 # POSITION_TOP | POSITION_BOTTOM
    base_lo: int                  # innermost node range low (= centre for a fan)
    base_hi: int                  # innermost node range high (= centre for a fan)
    slots: list[Slot]
    group: str                    # middle name token, e.g. "P01" (pier) / "S01" (span)
    naming: str                   # "pier" (TOP fan) | "span" (BOTTOM) | "span_top"
    #                               (TOP span) — name/load-group style
    pinned: str = PINNED_NONE
    pattern: str = PATTERN_FAN
    mirror: bool = True           # generate an R side = L mirrored (negated Y)
    code: str = "B1"
    tdn_property: str = "6-22"


# --- node-range + anchor rules ---------------------------------------------

def _node_range(fam: TendonFamily, slot: Slot) -> tuple[int, int, int, int]:
    if fam.pinned == PINNED_START:
        ns, ne = fam.base_lo, fam.base_hi + slot.reach
    elif fam.pinned == PINNED_END:
        ns, ne = fam.base_lo - slot.reach, fam.base_hi
    else:
        ns, ne = fam.base_lo - slot.reach, fam.base_hi + slot.reach
    rs = ns + (0 if fam.pinned == PINNED_START else slot.ramp)
    re = ne - (0 if fam.pinned == PINNED_END else slot.ramp)
    return ns, ne, rs, re


def _anchors(pinned: str, p: TendonProfile):
    """(y_end, z_blister, y_end_finish, z_blister_finish) for one profile.

    Pinned end held flush with the ducting value; free end carries the real
    blister coordinate. Symmetric (pinned=none) uses the real anchor at both ends.
    """
    if pinned == PINNED_START:
        return p.y_ducting, p.z_ducting, p.y_blister, p.z_blister
    if pinned == PINNED_END:
        return p.y_blister, p.z_blister, p.y_ducting, p.z_ducting
    return p.y_blister, p.z_blister, None, None


def _mirror_profile(p: TendonProfile) -> TendonProfile:
    """Right side = left mirrored across the centreline: negate Y, keep Z."""
    return TendonProfile(-p.y_ducting, p.z_ducting, -p.y_blister, p.z_blister, p.radius)


def _name(fam: TendonFamily, seq: int, side: str, slot: Slot) -> str:
    if fam.naming == "pier":
        return f"{fam.code}_{fam.group}_T{seq:02d}_{side}_{slot.label}"
    if fam.naming == "span_top":
        return f"{fam.code}_{fam.group}_T{seq:02d}_{side}"
    return f"{fam.code}_{fam.group}_B{seq:02d}_{side}"


def _load_group(fam: TendonFamily, slot: Slot) -> str:
    if fam.naming == "pier":
        return f"{fam.code}_{fam.group}_PT_{slot.label}"
    return f"{fam.code}_PT_{fam.group}"


# --- expansion --------------------------------------------------------------

def _expand_side(fam: TendonFamily, side: str, mirror: bool) -> list[Tendon]:
    out: list[Tendon] = []
    seq = 0
    for slot in fam.slots:
        ns, ne, rs, re = _node_range(fam, slot)
        lg = _load_group(fam, slot)
        for prof in slot.profiles:
            seq += 1
            p = _mirror_profile(prof) if mirror else prof
            y_end, z_bl, y_ef, z_bf = _anchors(fam.pinned, p)
            out.append(Tendon(
                name=_name(fam, seq, side, slot), position=fam.position,
                tdn_property=fam.tdn_property,
                node_start=ns, node_end=ne, node_radius_start=rs, node_radius_end=re,
                y_straight=p.y_ducting, y_end=y_end, z_input=p.z_ducting,
                load_group=lg, z_blister=z_bl, radius=p.radius,
                y_end_finish=y_ef, z_blister_finish=z_bf,
            ))
    return out


def expand_family(fam: TendonFamily) -> list[Tendon]:
    """All tendons of one family (L then, if ``mirror``, R)."""
    out = _expand_side(fam, "L", mirror=False)
    if fam.mirror:
        out += _expand_side(fam, "R", mirror=True)
    return out


def expand_spec(families: list[TendonFamily]) -> list[Tendon]:
    """All tendons for a list of families.

    Emitted grouped by (position, side, family) so the default matches the
    historic row order: all TOP L, all TOP R, all BOTTOM L, all BOTTOM R.
    """
    out: list[Tendon] = []
    for position in (POSITION_TOP, POSITION_BOTTOM):
        fams = [f for f in families if f.position == position]
        for side in ("L", "R"):
            for fam in fams:
                if side == "R" and not fam.mirror:
                    continue
                out += _expand_side(fam, side, mirror=(side == "R"))
    return out


# --- presets ----------------------------------------------------------------

def _P(*args) -> TendonProfile:      # concise profile literal
    return TendonProfile(*args)


def preset_balanced_cantilever(
    code: str = "B1",
    pier_centers: tuple[int, ...] = (1026, 1065),
    pier_group_fmt: str = "P{:02d}",
    tdn_property: str = "6-22",
    top_segments: list[Slot] | None = None,
    spans: list[TendonFamily] | None = None,
) -> list[TendonFamily]:
    """Balanced-cantilever layout: one cantilever fan per pier + span drapes.

    Defaults reproduce the SEDYATMO Bridge 1 design. ``top_segments`` is the
    shared per-pier segment design (applied at each pier centre); ``spans`` are
    the bottom-tendon span families.
    """
    segs = top_segments if top_segments is not None else _sedyatmo_top_segments()
    families: list[TendonFamily] = []
    for i, centre in enumerate(pier_centers, start=1):
        families.append(TendonFamily(
            position=POSITION_TOP, base_lo=centre, base_hi=centre,
            slots=segs, group=pier_group_fmt.format(i), naming="pier",
            pinned=PINNED_NONE, pattern=PATTERN_FAN, code=code, tdn_property=tdn_property,
        ))
    families += spans if spans is not None else _sedyatmo_spans(code, tdn_property)
    return families


def _sedyatmo_top_segments() -> list[Slot]:
    return [
        Slot("SGPT", 4, [_P(-2.0, -0.7, -2.0, -0.7), _P(-2.0, -0.9, -2.0, -0.9)], ramp=0),
        Slot("SG01", 5, [_P(-1.65, -0.7, -2.0, -0.7)]),
        Slot("SG02", 6, [_P(-2.35, -0.7, -2.0, -0.9)]),
        Slot("SG03", 7, [_P(-1.65, -0.9, -2.0, -0.7)]),
        Slot("SG04", 8, [_P(-2.35, -0.9, -2.0, -0.9)]),
        Slot("SG05", 9, [_P(-2.5, -0.3, -2.7, -0.26)]),
        Slot("SG06", 10, [_P(-1.4, -0.3, -1.625, -0.26)]),
        Slot("SG07", 11, [_P(-2.7, -0.15, -2.7, -0.26), _P(-1.2, -0.15, -1.625, -0.26)]),
        Slot("SG08", 12, [_P(-3.0, -0.3, -2.7, -0.26)]),
        Slot("SG09", 13, [_P(-1.0, -0.15, -1.625, -0.26), _P(-3.0, -0.15, -2.7, -0.26)]),
        Slot("SG10", 14, [_P(-0.8, -0.15, -1.625, -0.26)]),
        Slot("SG11", 15, [_P(-3.2, -0.15, -2.7, -0.26)]),
        Slot("SG12", 16, [_P(-0.6, -0.15, -1.625, -0.26)]),
        Slot("SG13", 17, [_P(-3.4, -0.15, -2.7, -0.26)]),
        Slot("SG14", 18, [_P(-0.4, -0.15, -1.625, -0.26)]),
        Slot("SG15", 19, [_P(-3.6, -0.15, -2.7, -0.26)]),
    ]


def _sedyatmo_spans(code: str, tdn_property: str) -> list[TendonFamily]:
    def span(group, pinned, base_lo, base_hi, rows):
        slots = [Slot(f"B{i:02d}", reach, [_P(*p)]) for i, (reach, p) in enumerate(rows, start=1)]
        return TendonFamily(
            position=POSITION_BOTTOM, base_lo=base_lo, base_hi=base_hi, slots=slots,
            group=group, naming="span", pinned=pinned,
            pattern=PATTERN_FAN if pinned == PINNED_NONE else PATTERN_DRAPE,
            code=code, tdn_property=tdn_property,
        )
    # rows: (reach, (y_ducting, z_ducting, y_blister(real anchor), z_blister, radius))
    s01 = span("S01", PINNED_START, 1001, 1001, [
        (10, (-1.8, 0.15, -1.7, 0.8, 100.0)),
        (11, (-1.6, 0.15, -1.7, 0.8, 100.0)),
        (12, (-1.35, 0.15, -1.7, 0.8, 100.0)),
    ])
    s02 = span("S02", PINNED_NONE, 1043, 1048, [
        (0, (-1.8, 0.35, -1.7, 0.8, 100.0)),
        (1, (-1.6, 0.35, -1.7, 0.8, 100.0)),
        (2, (-1.8, 0.15, -1.7, 0.8, 100.0)),
        (3, (-1.6, 0.15, -1.7, 0.8, 100.0)),
        (4, (-1.35, 0.15, -1.7, 0.8, 100.0)),
        (5, (-1.15, 0.15, -1.7, 0.8, 100.0)),
        (6, (-0.95, 0.15, -1.7, 0.8, 100.0)),
        (7, (-0.75, 0.15, -1.7, 0.8, 100.0)),
    ])
    s03 = span("S03", PINNED_END, 1090, 1090, [
        (10, (-1.8, 0.15, -1.7, 0.8, 100.0)),
        (11, (-1.6, 0.15, -1.7, 0.8, 100.0)),
        (12, (-1.35, 0.15, -1.7, 0.8, 100.0)),
    ])
    return [s01, s02, s03]


def default_spec() -> list[TendonFamily]:
    """The SEDYATMO Bridge 1 layout — expands to the historic 104-row default."""
    return preset_balanced_cantilever()


# --- compact editable frames (UI glue for the Balanced Cantilever preset) ---
# The Generator UI edits these plain list-of-dict "frames" (pandas-free here);
# ``frames_to_families`` rebuilds families from them. One flat top-fan table
# (~19 rows incl. twins) + one flat bottom-span table (~14 rows) generate all
# 104 tendons — node math, names, L/R mirror, and pinned anchors are derived.

TOP_FRAME_COLUMNS = ["segment", "half_width", "ramp", "y_ducting", "z_ducting",
                     "y_blister", "z_blister", "radius"]
BOTTOM_FRAME_COLUMNS = ["span", "kind", "base_lo", "base_hi", "reach",
                        "y_ducting", "z_ducting", "y_blister", "z_blister", "radius"]
# Top span tendons (in the span, NOT a cantilever fan): the same span-group rule
# as the bottom table, only at POSITION_TOP (Z from the deck top, following the
# cross-slope). Rows sharing a ``span`` label form one group.
TOP_SPAN_FRAME_COLUMNS = list(BOTTOM_FRAME_COLUMNS)


def default_pier_centers() -> list[int]:
    return [1026, 1065]


def default_top_rows() -> list[dict]:
    rows = []
    for slot in _sedyatmo_top_segments():
        for p in slot.profiles:
            rows.append(dict(segment=slot.label, half_width=slot.reach, ramp=slot.ramp,
                             y_ducting=p.y_ducting, z_ducting=p.z_ducting,
                             y_blister=p.y_blister, z_blister=p.z_blister, radius=p.radius))
    return rows


def default_bottom_rows() -> list[dict]:
    rows = []
    for fam in _sedyatmo_spans("B1", "6-22"):
        for slot in fam.slots:
            p = slot.profiles[0]
            rows.append(dict(span=fam.group, kind=fam.pinned, base_lo=fam.base_lo,
                             base_hi=fam.base_hi, reach=slot.reach,
                             y_ducting=p.y_ducting, z_ducting=p.z_ducting,
                             y_blister=p.y_blister, z_blister=p.z_blister, radius=p.radius))
    return rows


def default_top_span_rows() -> list[dict]:
    """Top tendons next to the two end supports (8 tendons with L/R).

    ST01 is pinned at the start support 1001, ST02 at the end support 1090:
    reach 7 = straight at Y -1.70 (1001-1008 / 1083-1090); reach 8 = ducting
    Y -2.25 bending to an anchor at Y -1.60 on the free end (1001-1009 /
    1082-1090). Z -0.2 m below the deck top.
    """
    rows = []
    for span, kind, base in (("ST01", PINNED_START, 1001), ("ST02", PINNED_END, 1090)):
        for reach, y, y_bl in ((7, -1.7, -1.7), (8, -2.25, -1.6)):
            rows.append(dict(span=span, kind=kind, base_lo=base, base_hi=base,
                             reach=reach, y_ducting=y, z_ducting=-0.2,
                             y_blister=y_bl, z_blister=-0.2, radius=100.0))
    return rows


def _span_families(rows, position: str, naming: str, code: str,
                   tdn_property: str) -> list[TendonFamily]:
    """Span-group families from a bottom / top-span frame.

    Rows are grouped by ``span`` (first-seen order); each group's first row gives
    ``kind`` (the pinned side) and the base node range, every row is one slot.
    """
    spans: dict[str, dict] = {}
    order: list[str] = []
    for r in rows or []:
        sp = str(r["span"]).strip()
        if sp not in spans:
            spans[sp] = dict(kind=str(r["kind"]).strip(), base_lo=int(r["base_lo"]),
                             base_hi=int(r["base_hi"]), rows=[])
            order.append(sp)
        spans[sp]["rows"].append(r)
    letter = "T" if naming == "span_top" else "B"
    families: list[TendonFamily] = []
    for sp in order:
        d = spans[sp]
        slots = [Slot(f"{letter}{j:02d}", int(r["reach"]), [_prof(r)])
                 for j, r in enumerate(d["rows"], start=1)]
        pinned = d["kind"]
        families.append(TendonFamily(
            position=position, base_lo=d["base_lo"], base_hi=d["base_hi"],
            slots=slots, group=sp, naming=naming, pinned=pinned,
            pattern=PATTERN_FAN if pinned == PINNED_NONE else PATTERN_DRAPE,
            code=code, tdn_property=tdn_property))
    return families


def _prof(r) -> TendonProfile:
    return TendonProfile(float(r["y_ducting"]), float(r["z_ducting"]),
                         float(r["y_blister"]), float(r["z_blister"]), float(r["radius"]))


def frames_to_families(code: str, pier_centers, top_rows, bottom_rows,
                       tdn_property: str = "6-22",
                       top_span_rows=None) -> list[TendonFamily]:
    """Rebuild families from the compact editable frames (inverse of default_*_rows).

    Top rows are grouped into slots by ``segment`` (consecutive rows sharing a
    segment become one slot with 2+ profiles = twins). Bottom rows are grouped
    by ``span``; each span's ``kind`` gives the pinned side. ``top_span_rows``
    (optional, same columns as the bottom frame) adds TOP span groups.
    """

    top_slots: list[Slot] = []
    for r in top_rows:
        seg = str(r["segment"]).strip()
        if top_slots and top_slots[-1].label == seg:
            top_slots[-1].profiles.append(_prof(r))
        else:
            top_slots.append(Slot(seg, int(r["half_width"]), [_prof(r)], ramp=int(r["ramp"])))

    families: list[TendonFamily] = []
    for i, centre in enumerate(pier_centers, start=1):
        families.append(TendonFamily(
            position=POSITION_TOP, base_lo=int(centre), base_hi=int(centre),
            slots=top_slots, group=f"P{i:02d}", naming="pier",
            pinned=PINNED_NONE, pattern=PATTERN_FAN, code=code, tdn_property=tdn_property))

    families += _span_families(top_span_rows, POSITION_TOP, "span_top", code, tdn_property)
    families += _span_families(bottom_rows, POSITION_BOTTOM, "span", code, tdn_property)
    return families


# ---------------------------------------------------------------------------
# BOX GIRDER SIMPLE SPAN preset
# ---------------------------------------------------------------------------
# A single span between two diaphragms, carrying two kinds of tendon:
#
#   * INTERNAL — cast in the slab; straight along one ducting coordinate,
#     following the deck cross-slope (TOP) or the bottom slab (BOTTOM). A ramp
#     and a blister coordinate may optionally drape the ends.
#   * EXTERNAL — hung in the box void, deviated over saddles. Its geometry is an
#     explicit control-point path, so it needs no plateau/ramp arithmetic. Two
#     kinds: ``full_span`` runs diaphragm to diaphragm; ``dev_to_dev`` is
#     anchored directly between two deviators and never reaches the diaphragms.
#
# The external design is stated over four frames, each ROW = one duct, so a duct
# reads as one layout across the tables and the "one tendon per duct" invariant
# is visible:
#   * anchor start / anchor end — where a full-span duct is anchored (node, y, z)
#   * duct coordinates          — y/z/radius of every duct AT each deviator; the
#                                 deviator columns are generated from the
#                                 deviator list (see ss_duct_coord_columns)
#   * assignment                — which tendon uses which duct, its kind, the
#                                 deviator range it spans, property and load group
# A blank y/z cell means the duct does not pass that deviator.

SS_KIND_FULL = "full_span"     # anchored at the start and end diaphragms
SS_KIND_DEV = "dev_to_dev"     # anchored directly between two deviators
SS_KINDS = (SS_KIND_FULL, SS_KIND_DEV)

SS_INTERNAL_COLUMNS = ["duct", "position", "tdn_property", "y_ducting", "z_ducting",
                       "ramp", "y_blister", "z_blister", "radius",
                       "node_start", "node_end"]
SS_ANCHOR_COLUMNS = ["duct", "node", "y", "z"]
SS_DEVIATOR_COLUMNS = ["deviator", "node"]
SS_ASSIGN_COLUMNS = ["tendon", "duct", "kind", "dev_from", "dev_to",
                     "tdn_property", "load_group"]


def ss_duct_coord_columns(deviator_rows) -> list[str]:
    """Columns of the duct-coordinate frame: ``duct`` + y/z/r per deviator.

    e.g. ``["duct", "DV1_y", "DV1_z", "DV1_r", "DV2_y", ...]``. The frame's shape
    therefore follows the deviator list — callers editing it in a ``data_editor``
    must key the widget on these labels, or a stale edit-delta replays onto
    different columns.
    """
    cols = ["duct"]
    for r in deviator_rows or []:
        label = "" if _blank(r.get("deviator")) else str(r["deviator"]).strip()
        if label:
            cols += [f"{label}_y", f"{label}_z", f"{label}_r"]
    return cols


def _blank(v) -> bool:
    """True for None / NaN / empty string — data_editor cells are often blank."""
    if v is None:
        return True
    if isinstance(v, float) and v != v:
        return True
    return isinstance(v, str) and not v.strip()


def _f(v, default=0.0) -> float:
    return default if _blank(v) else float(v)


def _i(v, default=0) -> int:
    return default if _blank(v) else int(v)


def simple_span_to_tendons(code: str, node_start: int, node_end: int, *,
                           internal_rows=None, anchor_start_rows=None,
                           anchor_end_rows=None, deviator_rows=None,
                           duct_coord_rows=None, assign_rows=None,
                           tdn_property: str = "6-22",
                           curve_type: str = CURVE_SPLINE):
    """Build the tendon list for a Box Girder Simple Span.

    The frames follow the ``SS_*_COLUMNS`` schemas. Returns ``(tendons, issues)``
    — problems are reported rather than raised, so a half-finished design still
    previews the rows that are valid.

    Internal rows with ``ramp = 0`` (or a blank blister) stay straight; a
    non-zero ramp plus a blister coordinate drapes the ends exactly like the
    Balanced Cantilever families do.

    External tendons are built one per assignment row. ``kind`` decides the
    anchors: ``full_span`` takes them from the anchor frames (the duct must
    appear in both), while ``dev_to_dev`` is anchored at the first and last
    deviator of its range — ``_smooth_path`` never rounds a path's end points, so
    those deviators behave as anchors automatically.
    """
    tendons: list[Tendon] = []
    issues: list[str] = []
    code = str(code or "B1").strip() or "B1"

    # --- internal: one straight (optionally draped) tendon per row ----------
    for i, r in enumerate(internal_rows or [], start=1):
        duct = "" if _blank(r.get("duct")) else str(r["duct"]).strip()
        if not duct:
            continue
        try:
            ns = _i(r.get("node_start"), node_start)
            ne = _i(r.get("node_end"), node_end)
            if ns >= ne:
                issues.append(f"Internal {duct}: node_start {ns} must be below node_end {ne}.")
                continue
            ramp = max(0, _i(r.get("ramp"), 0))
            y_d, z_d = _f(r.get("y_ducting")), _f(r.get("z_ducting"))
            # A blank blister means "straight": hold the anchor at the ducting value.
            y_b = y_d if _blank(r.get("y_blister")) else float(r["y_blister"])
            z_b = z_d if _blank(r.get("z_blister")) else float(r["z_blister"])
            pos = str(r.get("position") or POSITION_BOTTOM).strip().upper()
            if pos not in (POSITION_TOP, POSITION_BOTTOM):
                issues.append(f"Internal {duct}: position must be {POSITION_TOP} or "
                              f"{POSITION_BOTTOM} (got {pos!r}).")
                continue
            tendons.append(Tendon(
                name=f"{code}_INT_{duct}", position=pos,
                tdn_property=str(r.get("tdn_property") or tdn_property).strip(),
                node_start=ns, node_end=ne,
                node_radius_start=ns + ramp, node_radius_end=ne - ramp,
                y_straight=y_d, y_end=y_b, z_input=z_d, z_blister=z_b,
                load_group=f"{code}_PT_INT", radius=_f(r.get("radius")),
                curve_type=CURVE_SPLINE,
            ))
        except (TypeError, ValueError) as e:
            issues.append(f"Internal row {i} ({duct}): {e}")

    # --- deviators: the saddles every duct is threaded over, in station order -
    deviators: list[dict] = []            # [{label, node}, ...] sorted by node
    seen_dev_nodes: dict[int, str] = {}
    for i, r in enumerate(deviator_rows or [], start=1):
        label = "" if _blank(r.get("deviator")) else str(r["deviator"]).strip()
        if not label:
            continue
        try:
            node = int(r["node"])
        except (TypeError, ValueError, KeyError):
            issues.append(f"Deviator {label}: node must be an integer node id.")
            continue
        if node in seen_dev_nodes:
            issues.append(f"Deviator {label}: node {node} is already used by "
                          f"{seen_dev_nodes[node]!r} — each deviator needs its own node.")
            continue
        seen_dev_nodes[node] = label
        deviators.append({"label": label, "node": node})
    deviators.sort(key=lambda d: d["node"])
    dev_order = {d["label"]: k for k, d in enumerate(deviators)}

    # --- anchors: one row per full-span duct ---------------------------------
    def _anchors(rows, default_node, what):
        out: dict[str, PathPoint] = {}
        for r in rows or []:
            duct = "" if _blank(r.get("duct")) else str(r["duct"]).strip()
            if not duct:
                continue
            try:
                out[duct] = PathPoint(node_id=_i(r.get("node"), default_node),
                                      y=float(r["y"]), z=float(r["z"]))
            except (TypeError, ValueError, KeyError):
                issues.append(f"{what} anchor {duct}: y and z must be numbers.")
        return out

    a_start = _anchors(anchor_start_rows, node_start, "Start")
    a_end = _anchors(anchor_end_rows, node_end, "End")
    for duct in sorted(set(a_start) - set(a_end)):
        issues.append(f"Duct {duct}: has a start anchor but no end anchor.")
    for duct in sorted(set(a_end) - set(a_start)):
        issues.append(f"Duct {duct}: has an end anchor but no start anchor.")

    # --- duct coordinates at each deviator (blank y/z = duct skips it) -------
    duct_pts: dict[str, dict[str, PathPoint]] = {}
    for i, r in enumerate(duct_coord_rows or [], start=1):
        duct = "" if _blank(r.get("duct")) else str(r["duct"]).strip()
        if not duct:
            continue
        at: dict[str, PathPoint] = {}
        for d in deviators:
            label = d["label"]
            y, z = r.get(f"{label}_y"), r.get(f"{label}_z")
            if _blank(y) and _blank(z):
                continue                       # duct does not pass this deviator
            try:
                at[label] = PathPoint(node_id=d["node"], y=float(y), z=float(z),
                                      radius=_f(r.get(f"{label}_r")))
            except (TypeError, ValueError):
                issues.append(f"Duct {duct} at {label}: y and z must both be numbers.")
        duct_pts[duct] = at

    # --- assignment: one tendon per duct, 1:1 --------------------------------
    used_ducts: dict[str, str] = {}
    seen_tendons: set[str] = set()
    for i, r in enumerate(assign_rows or [], start=1):
        name = "" if _blank(r.get("tendon")) else str(r["tendon"]).strip()
        duct = "" if _blank(r.get("duct")) else str(r["duct"]).strip()
        if not name and not duct:
            continue
        if not name or not duct:
            issues.append(f"Assignment row {i}: both a tendon name and a duct are required.")
            continue
        if name in seen_tendons:
            issues.append(f"Tendon {name}: assigned more than once.")
            continue
        seen_tendons.add(name)
        if duct in used_ducts:
            issues.append(f"Tendon {name}: duct {duct} is already used by "
                          f"{used_ducts[duct]} — one tendon per duct.")
            continue
        if duct not in duct_pts:
            issues.append(f"Tendon {name}: duct {duct} has no coordinate row.")
            continue
        used_ducts[duct] = name

        kind = str(r.get("kind") or SS_KIND_FULL).strip().lower()
        if kind not in SS_KINDS:
            issues.append(f"Tendon {name}: kind must be one of {', '.join(SS_KINDS)}.")
            continue

        # deviator range: blank = every deviator (full_span only)
        d_from = "" if _blank(r.get("dev_from")) else str(r["dev_from"]).strip()
        d_to = "" if _blank(r.get("dev_to")) else str(r["dev_to"]).strip()
        unknown = [d for d in (d_from, d_to) if d and d not in dev_order]
        if unknown:
            issues.append(f"Tendon {name}: unknown deviator {', '.join(unknown)}.")
            continue
        if kind == SS_KIND_DEV and not (d_from and d_to):
            issues.append(f"Tendon {name}: a {SS_KIND_DEV} tendon needs both "
                          "dev_from and dev_to.")
            continue
        lo = dev_order[d_from] if d_from else 0
        hi = dev_order[d_to] if d_to else len(deviators) - 1
        if lo > hi:
            issues.append(f"Tendon {name}: dev_from {d_from!r} comes after "
                          f"dev_to {d_to!r}.")
            continue

        at = duct_pts[duct]
        path = [at[d["label"]] for d in deviators[lo:hi + 1] if d["label"] in at]

        if kind == SS_KIND_FULL:
            if duct not in a_start or duct not in a_end:
                issues.append(f"Tendon {name}: duct {duct} is {SS_KIND_FULL} but has "
                              "no start/end anchor row.")
                continue
            path = [a_start[duct]] + path + [a_end[duct]]
        elif duct in a_start or duct in a_end:
            issues.append(f"Tendon {name}: duct {duct} is {SS_KIND_DEV} but also "
                          "appears in the anchor table — remove one.")
            continue

        if len(path) < 2:
            issues.append(f"Tendon {name}: needs at least two points "
                          f"(duct {duct} has {len(path)}).")
            continue

        ns, ne = path[0].node_id, path[-1].node_id
        tendons.append(Tendon(
            name=name, position=POSITION_EXTERNAL,
            tdn_property=str(r.get("tdn_property") or tdn_property).strip(),
            node_start=ns, node_end=ne, node_radius_start=ns, node_radius_end=ne,
            # The 4-point profile is unused for a path tendon; seed it from the
            # start anchor so the row still reads sensibly if it is ever flattened
            # into the Direct-Input table (which has no path column).
            y_straight=path[0].y, y_end=path[0].y,
            z_input=path[0].z, z_blister=path[0].z,
            load_group=str(r.get("load_group") or f"{code}_PT_{name}").strip(),
            path=path, curve_type=curve_type,
        ))

    for duct in duct_pts:
        if duct not in used_ducts:
            issues.append(f"Duct {duct}: no tendon assigned to it.")

    return tendons, issues


def default_ss_internal_rows() -> list[dict]:
    """Two straight bottom-slab internal tendons (a symmetric starting pair)."""
    return [
        dict(duct="I1", position=POSITION_BOTTOM, tdn_property="6-22",
             y_ducting=-1.2, z_ducting=0.15, ramp=0, y_blister=None, z_blister=None,
             radius=0.0, node_start=None, node_end=None),
        dict(duct="I2", position=POSITION_BOTTOM, tdn_property="6-22",
             y_ducting=1.2, z_ducting=0.15, ramp=0, y_blister=None, z_blister=None,
             radius=0.0, node_start=None, node_end=None),
    ]


def default_ss_deviator_rows(node_start: int, node_end: int) -> list[dict]:
    """Two saddles at the span's thirds."""
    span = max(1, node_end - node_start)
    return [
        dict(deviator="DV1", node=int(node_start + max(1, round(span / 3)))),
        dict(deviator="DV2", node=int(node_start + max(2, round(2 * span / 3)))),
    ]


def default_ss_anchor_start_rows(node_start: int) -> list[dict]:
    """Start-diaphragm anchors of the two full-span ducts (one each side)."""
    return [dict(duct="E1", node=int(node_start), y=-1.5, z=-1.0),
            dict(duct="E2", node=int(node_start), y=1.5, z=-1.0)]


def default_ss_anchor_end_rows(node_end: int) -> list[dict]:
    """End-diaphragm anchors, mirroring :func:`default_ss_anchor_start_rows`."""
    return [dict(duct="E1", node=int(node_end), y=-1.5, z=-1.0),
            dict(duct="E2", node=int(node_end), y=1.5, z=-1.0)]


def default_ss_duct_coord_rows() -> list[dict]:
    """Coordinates at DV1/DV2 for the two full-span ducts plus one short duct.

    E1/E2 drop from the diaphragm anchors down to the saddles (the classic
    external drape); E3 exists only between the deviators, so it demonstrates the
    ``dev_to_dev`` kind.
    """
    return [
        dict(duct="E1", DV1_y=-1.5, DV1_z=-2.4, DV1_r=25.0,
             DV2_y=-1.5, DV2_z=-2.4, DV2_r=25.0),
        dict(duct="E2", DV1_y=1.5, DV1_z=-2.4, DV1_r=25.0,
             DV2_y=1.5, DV2_z=-2.4, DV2_r=25.0),
        dict(duct="E3", DV1_y=0.0, DV1_z=-2.4, DV1_r=0.0,
             DV2_y=0.0, DV2_z=-2.4, DV2_r=0.0),
    ]


def default_ss_assign_rows(code: str = "B1") -> list[dict]:
    """One tendon per duct — two full-span, one anchored deviator-to-deviator."""
    return [
        dict(tendon=f"{code}_EXT_T1", duct="E1", kind=SS_KIND_FULL,
             dev_from=None, dev_to=None, tdn_property="6-22",
             load_group=f"{code}_PT_T1"),
        dict(tendon=f"{code}_EXT_T2", duct="E2", kind=SS_KIND_FULL,
             dev_from=None, dev_to=None, tdn_property="6-22",
             load_group=f"{code}_PT_T2"),
        dict(tendon=f"{code}_EXT_T3", duct="E3", kind=SS_KIND_DEV,
             dev_from="DV1", dev_to="DV2", tdn_property="6-22",
             load_group=f"{code}_PT_T3"),
    ]


def preset_box_girder_simple_span(code: str = "B1", node_start: int = 1,
                                  node_end: int = 21, *, tdn_property: str = "6-22",
                                  curve_type: str = CURVE_SPLINE):
    """The default Box Girder Simple Span design (internal + external)."""
    return simple_span_to_tendons(
        code, node_start, node_end,
        internal_rows=default_ss_internal_rows(),
        anchor_start_rows=default_ss_anchor_start_rows(node_start),
        anchor_end_rows=default_ss_anchor_end_rows(node_end),
        deviator_rows=default_ss_deviator_rows(node_start, node_end),
        duct_coord_rows=default_ss_duct_coord_rows(),
        assign_rows=default_ss_assign_rows(code),
        tdn_property=tdn_property, curve_type=curve_type,
    )
