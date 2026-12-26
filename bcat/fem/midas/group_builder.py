"""
bcat/fem/midas/group_builder.py
===============================
MIDAS **Structure Groups** derived from the processed model.

The MIDAS API page lists one row per element — element id, node i / node j and
the STA it spans — with an empty ``Group`` column the user fills in. Rows sharing
a name become one structure group, which can be sent live
(``PUT /db/GRUP`` via ``midas_civil``'s ``Group.Structure``) and written into the
``.mct``::

    *GROUP    ; Group
    ; NAME, NODE_LIST, ELEM_LIST, PLANE_TYPE
       Segment1, 1to11, 1to10, 0

``PLANE_TYPE`` is always 0. The **node list is derived automatically** from the
grouped elements (the union of their i/j nodes), so the user only fills one
column and the group still carries elements *and* nodes like a normal MIDAS
structure group.

Pure logic (no UI) so it is unit-testable and reusable headless.
"""

from __future__ import annotations

# Column order of the per-element table shown on the MIDAS API page. Only
# "Group" is editable there; the rest describe the element being grouped.
GROUP_COLUMNS = ["Element", "Node I", "Node J", "STA start", "STA end", "Length", "Group"]

GROUP_COL = "Group"


def element_rows(processed) -> list[dict]:
    """One row per **real** element of a ``process_coordinate_data`` result.

    Zero-length ("skipped") elements never reach the model, so they are excluded
    — grouping them would reference elements MIDAS doesn't have. ``Group`` starts
    empty; the user fills it in.
    """
    station_of = {n["id"]: float(n["station"]) for n in processed.get("nodes", [])}
    rows = []
    for el in processed.get("elements", []):
        if el.get("skipped"):
            continue
        n_i, n_j = int(el["node1"]), int(el["node2"])
        sta_i = station_of.get(n_i, 0.0)
        sta_j = station_of.get(n_j, 0.0)
        rows.append({
            "Element": int(el["id"]),
            "Node I": n_i,
            "Node J": n_j,
            "STA start": round(sta_i, 4),
            "STA end": round(sta_j, 4),
            "Length": round(abs(sta_j - sta_i), 4),
            GROUP_COL: "",
        })
    return rows


def assign_by_station(rows, sta_from, sta_to, name, *, tol: float = 1e-6) -> list[dict]:
    """Return ``rows`` with ``Group`` set to ``name`` for elements inside a STA range.

    Only elements lying **entirely** within ``[sta_from, sta_to]`` are assigned —
    one straddling a boundary belongs to neither segment. A blank ``name`` clears
    the group over that range. The input list is not mutated.
    """
    lo, hi = float(sta_from), float(sta_to)
    if lo > hi:
        lo, hi = hi, lo
    label = str(name or "").strip()
    out = []
    for r in rows:
        r = dict(r)
        a = min(float(r["STA start"]), float(r["STA end"]))
        b = max(float(r["STA start"]), float(r["STA end"]))
        if a >= lo - tol and b <= hi + tol:
            r[GROUP_COL] = label
        out.append(r)
    return out


def groups_from_rows(rows) -> list[dict]:
    """Collapse the table into ``[{name, elements, nodes}, ...]``.

    Groups appear in order of first use; blank / whitespace-only names mean
    "not grouped" and are skipped. ``nodes`` is the sorted union of the members'
    i/j nodes.
    """
    order: list[str] = []
    by_name: dict[str, dict] = {}
    for r in rows or []:
        name = str(r.get(GROUP_COL) or "").strip()
        if not name:
            continue
        g = by_name.get(name)
        if g is None:
            g = by_name[name] = {"elements": set(), "nodes": set()}
            order.append(name)
        g["elements"].add(int(r["Element"]))
        g["nodes"].add(int(r["Node I"]))
        g["nodes"].add(int(r["Node J"]))
    return [{"name": n,
             "elements": sorted(by_name[n]["elements"]),
             "nodes": sorted(by_name[n]["nodes"])}
            for n in order]


def compress_ids(ids) -> str:
    """MIDAS id list: consecutive runs collapse to ``1to5``, singles stay bare.

    Space-separated because the MCT ``*GROUP`` line is itself comma-delimited.
    Mirrors the ``{first}to{last}`` idiom already used by the tendon MCT builder.
    """
    vals = sorted({int(i) for i in ids or []})
    if not vals:
        return ""
    parts = []
    start = prev = vals[0]
    for v in vals[1:]:
        if v == prev + 1:
            prev = v
            continue
        parts.append(f"{start}to{prev}" if prev > start else str(start))
        start = prev = v
    parts.append(f"{start}to{prev}" if prev > start else str(start))
    return " ".join(parts)


def build_group_mct(groups) -> list[str]:
    """The ``*GROUP`` block lines for the ``.mct`` (PLANE_TYPE fixed at 0)."""
    lines = ["*GROUP    ; Group", "; NAME, NODE_LIST, ELEM_LIST, PLANE_TYPE"]
    for g in groups or []:
        lines.append(
            f"   {g['name']}, {compress_ids(g.get('nodes'))}, "
            f"{compress_ids(g.get('elements'))}, 0"
        )
    return lines


def apply_assignments(rows, assignments) -> list[dict]:
    """Seed the ``Group`` column from a saved ``{element_id: name}`` map.

    Element ids may arrive as str (JSON keys) or int. Ids that no longer exist —
    e.g. after the station list or Base Element ID changed — are simply ignored
    rather than raising.
    """
    lookup: dict[int, str] = {}
    for k, v in (assignments or {}).items():
        try:
            lookup[int(k)] = str(v or "").strip()
        except (TypeError, ValueError):
            continue
    out = []
    for r in rows:
        r = dict(r)
        r[GROUP_COL] = lookup.get(int(r["Element"]), str(r.get(GROUP_COL) or ""))
        out.append(r)
    return out


def assignments_from_rows(rows) -> dict[str, str]:
    """``{element_id: name}`` for the filled rows only — what the project stores."""
    out = {}
    for r in rows or []:
        name = str(r.get(GROUP_COL) or "").strip()
        if name:
            out[str(int(r["Element"]))] = name
    return out
