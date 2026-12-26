"""
bcat/tendon/fields.py
=====================
Plain-language documentation for every tendon input field — the single place
each column is explained.

The Tendon Generator page has eight input tables across its three input methods,
and the same column appears in several of them (``y_ducting`` alone is in four).
Describing them inline would leave four copies of the same sentence to drift
apart, so every field is defined **once** here and the page builds both its
``st.column_config`` tooltips and its "Column reference" tables from this module.

Two columns mean different things depending on the table, so those carry a
per-table override (see :data:`TABLE_FIELDS`):

* ``kind`` — a *span type* in the Balanced Cantilever bottom table
  (pinned_start / centered / pinned_end) but a *tendon type* in the Simple Span
  assignment table (full_span / dev_to_dev).
* ``node_start`` / ``node_end`` — required in the Direct-Input table, optional in
  the Simple Span internal table (blank = the whole span).

Text is English to match the rest of the UI, and every help string names the raw
column key, because the CSV import/export schema uses those keys while the table
header shows the friendly label.

Pure data (no UI) so it is unit-testable — ``tests/test_tendon_fields.py``
asserts every column of every schema resolves here, which keeps the docs from
rotting when a column is added.
"""

from __future__ import annotations

from dataclasses import dataclass

# Table ids used by the page and the tests.
TABLE_DIRECT = "direct"
TABLE_BC_TOP = "bc_top"
TABLE_BC_BOTTOM = "bc_bottom"
TABLE_BC_TOP_SPAN = "bc_top_span"
TABLE_SS_INTERNAL = "ss_internal"
TABLE_SS_ANCHOR = "ss_anchor"
TABLE_SS_DEVIATOR = "ss_deviator"
TABLE_SS_DUCT = "ss_duct"
TABLE_SS_ASSIGN = "ss_assign"

# How the page should render the column (it maps these onto st.column_config).
KIND_NUMBER = "number"
KIND_TEXT = "text"
KIND_SELECT = "select"


@dataclass(frozen=True)
class FieldDoc:
    """One input field: what to show, and what it means."""
    label: str                      # column header, e.g. "Ducting Y (m)"
    help: str                       # the explanation shown on hover
    kind: str = KIND_NUMBER
    fmt: str | None = None          # number format, e.g. "%.4f"


def _n(label, help_, fmt="%.4f"):
    return FieldDoc(label, help_, KIND_NUMBER, fmt)


def _i(label, help_):
    return FieldDoc(label, help_, KIND_NUMBER, "%d")


def _t(label, help_):
    return FieldDoc(label, help_, KIND_TEXT)


def _s(label, help_):
    return FieldDoc(label, help_, KIND_SELECT)


# Shared vocabulary, so the same idea is always phrased the same way.
_Y = ("Transverse offset from the bridge centreline, in metres — negative to the "
      "left, positive to the right.")
_Z = ("Vertical position in metres, measured from the section datum (0 at the "
      "deck top, negative downwards).")

FIELDS: dict[str, FieldDoc] = {
    # --- identity -----------------------------------------------------------
    "name": _t("Tendon name", "Name of this tendon in MIDAS, e.g. B1_P01_T01_L_SGPT. "
                              "Must be unique. CSV column: `name`."),
    "tendon": _t("Tendon name", "Name of the tendon that will use this duct, e.g. "
                                "B1_EXT_T1. Must be unique. CSV column: `tendon`."),
    "duct": _t("Duct", "Label of the duct (the physical tube the tendon sits in), "
                       "e.g. E1. The same label links this row to the other duct "
                       "tables. CSV column: `duct`."),
    "deviator": _t("Deviator", "Label of this saddle, e.g. DV1. Used by the duct "
                               "coordinate columns and by dev_from / dev_to. "
                               "CSV column: `deviator`."),
    "segment": _t("Segment", "Label of the cantilever segment this tendon belongs "
                             "to, e.g. SG01. Repeat the same label on two rows to "
                             "get twin tendons. CSV column: `segment`."),
    "span": _t("Span", "Label of the span these bottom tendons belong to, e.g. S01. "
                       "Rows sharing a label form one span group. CSV column: `span`."),
    "load_group": _t("Load group", "MIDAS load group this tendon is stressed in — "
                                   "lets you stage tendons separately in a "
                                   "construction-stage analysis. CSV column: "
                                   "`load_group`."),
    "tdn_property": _s("Tendon property", "Strand pack, e.g. 6-22 = 22 strands of "
                                          "0.6 inch. Sets the steel area MIDAS uses. "
                                          "CSV column: `tdn_property`."),
    "position": _s("Position", "Where the tendon sits: TOP follows the deck "
                               "cross-slope, BOTTOM follows the bottom slab (so it "
                               "tracks the girder depth), EXTERNAL hangs in the box "
                               "void at an absolute height. CSV column: `position`."),

    # --- node ranges --------------------------------------------------------
    "node": _i("Node", "Node id where this point sits. Nodes are the section "
                       "positions along the bridge, numbered in section 1. "
                       "CSV column: `node`."),
    "node_start": _i("Start node", "Node where the tendon begins (its first anchor). "
                                   "CSV column: `node_start`."),
    "node_end": _i("End node", "Node where the tendon ends (its far anchor). "
                               "CSV column: `node_end`."),
    "node_radius_start": _i("Straight-run start node",
                            "Node where the tendon reaches its straight run after "
                            "rising from the start anchor. Set it equal to the start "
                            "node for no rise at that end. CSV column: "
                            "`node_radius_start`."),
    "node_radius_end": _i("Straight-run end node",
                          "Node where the tendon leaves its straight run to dive to "
                          "the end anchor. Set it equal to the end node for no dive "
                          "at that end. CSV column: `node_radius_end`."),
    "base_lo": _i("Base start node", "Innermost node of this span group — the "
                                     "shortest tendon's start. Longer tendons in the "
                                     "group expand outwards from it by `reach`. "
                                     "CSV column: `base_lo`."),
    "base_hi": _i("Base end node", "Innermost node of this span group — the shortest "
                                   "tendon's end. Longer tendons expand outwards "
                                   "from it by `reach`. CSV column: `base_hi`."),
    "half_width": _i("Half width (nodes)",
                     "How many nodes this tendon reaches on EACH side of the pier "
                     "centre, so it spans 2x this many nodes. Larger = longer "
                     "tendon. CSV column: `half_width`."),
    "reach": _i("Reach (nodes)", "How many nodes this tendon extends beyond the base "
                                 "node range. 0 = the base range itself; each step "
                                 "adds one node at the free end(s). CSV column: "
                                 "`reach`."),
    "ramp": _i("Ramp (nodes)", "How many nodes the tendon takes to rise from its "
                               "anchor to the straight run. 0 = straight the whole "
                               "way (no drape). CSV column: `ramp`."),

    # --- coordinates --------------------------------------------------------
    "y": _n("Y — transverse (m)", f"{_Y} CSV column: `y`."),
    "z": _n("Z — vertical (m)", f"{_Z} CSV column: `z`."),
    "y_ducting": _n("Ducting Y (m)",
                    f"Transverse position along the tendon's straight run (the "
                    f"'plateau' between the anchors). {_Y} CSV column: `y_ducting`."),
    "z_ducting": _n("Ducting Z (m)",
                    f"Height of the tendon's straight run. {_Z} For a BOTTOM tendon "
                    f"this is measured above the bottom slab. CSV column: "
                    f"`z_ducting`."),
    "y_blister": _n("Anchor Y (m)",
                    f"Transverse position at the anchor / blister, where the tendon "
                    f"is stressed. {_Y} Leave equal to Ducting Y for a straight "
                    f"tendon. CSV column: `y_blister`."),
    "z_blister": _n("Anchor Z (m)",
                    f"Height at the anchor / blister. {_Z} Leave equal to Ducting Z "
                    f"for a straight tendon. CSV column: `z_blister`."),
    "y_blister_end": _n("Anchor Y — far end (m)",
                        "Overrides the anchor Y at the END node only; leave blank to "
                        "use the same value at both ends. Use it when one end lands "
                        "on a support with no room to drape. CSV column: "
                        "`y_blister_end`."),
    "z_blister_end": _n("Anchor Z — far end (m)",
                        "Overrides the anchor Z at the END node only; leave blank to "
                        "use the same value at both ends. CSV column: "
                        "`z_blister_end`."),
    "radius": _n("Radius (m)", "Radius of the curve that rounds the bend between the "
                               "anchor and the straight run, in metres. Larger = "
                               "gentler curve; 0 = a sharp kink. CSV column: "
                               "`radius`.", "%.3f"),

    # --- types / links ------------------------------------------------------
    "kind": _s("Kind", "Which end of the group is fixed. CSV column: `kind`."),
    "dev_from": _s("First deviator", "Deviator where this tendon's run begins. "
                                     "CSV column: `dev_from`."),
    "dev_to": _s("Last deviator", "Deviator where this tendon's run ends. "
                                  "CSV column: `dev_to`."),
}


# Per-table overrides: same column name, different meaning.
TABLE_FIELDS: dict[str, dict[str, FieldDoc]] = {
    TABLE_BC_BOTTOM: {
        "kind": _s("Span type",
                   "How this span group is anchored: `pinned_start` keeps the start "
                   "node fixed and grows towards the end, `pinned_end` does the "
                   "reverse, `none` grows outwards from both ends. CSV column: "
                   "`kind`."),
    },
    TABLE_BC_TOP_SPAN: {
        "kind": _s("Span type",
                   "How this top-span group is anchored: `pinned_start` keeps the "
                   "start node fixed (e.g. the abutment) and grows towards the end, "
                   "`pinned_end` does the reverse, `none` grows outwards from both "
                   "ends. CSV column: `kind`."),
        "span": _t("Span", "Label of the top-span group, e.g. ST01 — it becomes part "
                           "of the tendon name (B1_ST01_T01_L). Rows sharing a label "
                           "form one group. CSV column: `span`."),
        "z_ducting": _n("Ducting Z (m)",
                        f"Height of the tendon's straight run. {_Z} For a TOP span "
                        f"tendon it is measured from the deck top (negative = down) "
                        f"and follows the deck cross-slope. CSV column: `z_ducting`."),
    },
    TABLE_SS_ASSIGN: {
        "kind": _s("Tendon type",
                   "`full_span` is anchored at the start and end diaphragms (it "
                   "needs a row in both anchor tables); `dev_to_dev` is anchored "
                   "directly between two deviators and must NOT appear there. "
                   "CSV column: `kind`."),
        "dev_from": _s("First deviator",
                       "Deviator where this tendon starts. Required for "
                       "`dev_to_dev`; for `full_span` leave blank to pass every "
                       "deviator. CSV column: `dev_from`."),
        "dev_to": _s("Last deviator",
                     "Deviator where this tendon ends. Required for `dev_to_dev`; "
                     "for `full_span` leave blank to pass every deviator. "
                     "CSV column: `dev_to`."),
        "duct": _s("Duct", "Which duct this tendon runs in — one tendon per duct. "
                           "CSV column: `duct`."),
    },
    TABLE_SS_INTERNAL: {
        "node_start": _i("Start node",
                         "Node where this tendon begins. Leave blank to start at the "
                         "span's start node. CSV column: `node_start`."),
        "node_end": _i("End node",
                       "Node where this tendon ends. Leave blank to end at the "
                       "span's end node. CSV column: `node_end`."),
        "duct": _t("Tendon", "Short label for this internal tendon, e.g. I1 — it "
                             "becomes part of the generated tendon name. "
                             "CSV column: `duct`."),
    },
    TABLE_SS_ANCHOR: {
        "node": _i("Node", "Node the anchor sits on — normally the diaphragm at the "
                           "end of the span. Leave blank to use the span's start/end "
                           "node. CSV column: `node`."),
        "y": _n("Anchor Y (m)", f"Transverse position of the anchor. {_Y} "
                                "CSV column: `y`."),
        "z": _n("Anchor Z (m)", f"Height of the anchor. {_Z} CSV column: `z`."),
    },
    TABLE_SS_DEVIATOR: {
        "node": _i("Node", "Node the saddle sits on. Each deviator needs its own "
                           "node. CSV column: `node`."),
    },
}


_FALLBACK = FieldDoc("", "", KIND_TEXT)


def field(table: str, column: str) -> FieldDoc:
    """The documentation for ``column`` as used in ``table``.

    Falls back to the shared definition, then to an empty doc — an undocumented
    column must never break the page (the coverage test is what flags it).
    """
    override = TABLE_FIELDS.get(table, {}).get(column)
    if override is not None:
        return override
    base = FIELDS.get(column)
    if base is not None:
        return base
    dynamic = duct_coord_field(column)
    return dynamic if dynamic is not None else _FALLBACK


def duct_coord_field(column: str) -> FieldDoc | None:
    """Doc for a Simple Span duct-coordinate column (``DV1_y`` / ``_z`` / ``_r``).

    Those columns are generated from the deviator list, so they cannot be listed
    statically — the deviator label is read back off the column name.
    """
    for suffix, doc in (
        ("_y", lambda d: _n(f"{d} — Y (m)",
                            f"Transverse position of this duct at deviator {d}. {_Y} "
                            f"Leave blank if the duct does not pass {d}.")),
        ("_z", lambda d: _n(f"{d} — Z (m)",
                            f"Height of this duct at deviator {d}. {_Z} "
                            f"Leave blank if the duct does not pass {d}.")),
        ("_r", lambda d: _n(f"{d} — radius (m)",
                            f"Deviation radius that rounds the tendon over saddle "
                            f"{d}, in metres. Larger = gentler bend; 0 = a sharp "
                            f"corner. Leave 0 where the duct is anchored.", "%.3f")),
    ):
        if column.endswith(suffix) and len(column) > len(suffix):
            return doc(column[: -len(suffix)])
    return None


def describe(table: str, columns) -> list[tuple[str, str, str]]:
    """``[(column key, label, help), ...]`` for a table's "Column reference"."""
    return [(c, field(table, c).label or c, field(table, c).help) for c in columns]
