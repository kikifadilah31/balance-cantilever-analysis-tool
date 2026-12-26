"""
bcat/fem/midas/mct_export.py
============================
Generate a MIDAS Command Text (**.mct**) file from the processed model, so the
bridge can be built in MIDAS Civil via *File > Import > MCT* — no live MAPI
connection required.

The format is reproduced from a real MIDAS NX export (see ref/test_midas.mct in the old repo):
``*VERSION / *UNIT / *NODE / *ELEMENT / *SECT-PSCVALUE / *ENDDATA``. The PSC
Tapered section blocks carry section properties (area, inertias, torsion,
shear areas, perimeters, extreme fibres) computed with ``sectionproperties`` —
verified to match MIDAS to <1% — plus the Outer/Inner polygons.

All distances are in metres (the model uses the kN-m unit system).
"""

from __future__ import annotations

from bcat.box.section_sizes import calc_shear_chk_pos, calc_web_thick
from bcat.fem.midas.midas_builder import (
    build_sect, section_name,
)
from bcat.box.section_model import LEGACY_ROLES
from bcat.box.section_properties import build_polygon, default_mesh_size

MCT_VERSION = "9.7.5"


def _g(v) -> str:
    """Format a number the way MIDAS does: 6 significant figures, plain decimal.

    Avoids scientific notation (e.g. ``1e-15``), which the MCT parser rejects —
    such tiny values collapse to ``0``.
    """
    v = float(v)
    s = f"{v:.6g}"
    if "e" in s or "E" in s:
        s = f"{v:.10f}".rstrip("0").rstrip(".")
        if s in ("", "-0", "-"):
            s = "0"
    return s


def _vertices(polygon_block):
    """Flatten a build_sect polygon block into a [x1, y1, x2, y2, ...] list."""
    out = []
    for v in polygon_block[0]["VERTEX"]:
        out.extend((v["X"], v["Y"]))
    return out


def _section_stiffness(outer_abs, inner_abs, mesh_size, compute_warping):
    """Compute the MIDAS STIFF1/2/3 values for one section.

    Returns a dict of the fields needed by *SECT-PSCVALUE. Geometric properties
    (area, inertias, centroid, perimeters) are computed analytically — no FEM,
    so this works without ``sectionproperties``. Torsion (J) and shear areas
    come from an optional warping solve when ``compute_warping`` is True
    (otherwise 0 — MIDAS recomputes VALU sections from the polygon on import).
    """
    import shapely
    from bcat.box.section_properties import polygon_geometric_properties

    geo = polygon_geometric_properties(outer_abs, inner_abs)
    area = geo["area"]
    cx, cy = geo["cx"], geo["cy"]
    ixx_c, iyy_c = geo["ixx_c"], geo["iyy_c"]   # MIDAS Iyy = ixx_c, Izz = iyy_c
    perim_out, perim_in = geo["perim_out"], geo["perim_in"]

    poly = build_polygon(outer_abs, inner_abs)

    # Qyb / Qzb: first moment of the half-section about the centroidal axes
    # (the Q in the VQ/Ib shear formula). Split the section at the centroid.
    minx, miny, maxx, maxy = poly.bounds
    top = poly.intersection(shapely.box(minx, cy, maxx, maxy))
    right = poly.intersection(shapely.box(cx, miny, maxx, maxy))
    qyb = top.area * (top.centroid.y - cy) if top.area > 0 else 0.0
    qzb = right.area * (right.centroid.x - cx) if right.area > 0 else 0.0

    j = asy = asz = 0.0
    if compute_warping:
        # Only the warping/shear values need the FEM library.
        from sectionproperties.pre import Geometry
        from sectionproperties.analysis import Section
        if mesh_size is None:
            mesh_size = default_mesh_size(poly)
        geom = Geometry(geom=poly)
        geom.create_mesh(mesh_sizes=[float(mesh_size)])
        sec = Section(geom)
        sec.calculate_geometric_properties()
        sec.calculate_warping_properties()
        j = sec.get_j()
        asy, asz = sec.get_as()

    xs = [p[0] for p in outer_abs]
    ys = [p[1] for p in outer_abs]
    top_y, bot_y = max(ys), min(ys)
    top_half = max(abs(p[0] - cx) for p in outer_abs if abs(p[1] - top_y) < 1e-3)
    bot_half = max(abs(p[0] - cx) for p in outer_abs if abs(p[1] - bot_y) < 1e-3)

    cyp = max(xs) - cx
    cym = cx - min(xs)
    czp = top_y - cy
    czm = cy - bot_y

    return {
        # STIFF1: AREA, ASy, ASz, Ixx(=J), Iyy, Izz
        "stiff1": [area, asy, asz, j, ixx_c, iyy_c],
        # STIFF2: Cyp, Cym, Czp, Czm, Qyb, Qzb, PERI_OUT, PERI_IN, Cy, Cz
        "stiff2": [cyp, cym, czp, czm, abs(qyb), abs(qzb),
                   perim_out, perim_in, max(cyp, cym), max(czp, czm)],
        # STIFF3: Y1..Y4, Z1..Z4 (4 extreme stress points)
        "stiff3": [-top_half, top_half, bot_half, -bot_half,
                   czp, czp, -czm, -czm],
    }


def _schk_wt_line(node_data, no_i, no_j, roles=LEGACY_ROLES):
    """Build the ``bSHEARCHK, [SCHK-I], [WT-I], [SCHK-J], [WT-J]`` line.

    Assembled as an explicit field list so the empty trailing fields (QY/SHR
    values) are preserved — a single missing comma shifts every following field
    and MIDAS reports "The Real Number is invalid".
    """
    fields = ["YES"]  # bSHEARCHK
    for no in (no_i, no_j):
        schk = calc_shear_chk_pos(node_data, no, roles)  # [Z1, 0, Z3]
        wt = calc_web_thick(node_data, no, roles)        # [TOR, TOR]
        # [SCHK]: Z1, Z3, bAUTO_QY1, QY1, bAUTO_QY2, QY2, bAUTO_QY3, QY3
        fields += [_g(schk[0]), _g(schk[2]), "YES", "", "YES", "", "YES", ""]
        # [WT]: TOR, bAUTO_SHR1, SHR1, bAUTO_SHR2, SHR2, bAUTO_SHR3, SHR3
        fields += [_g(wt[0]), "YES", "", "YES", "", "YES", ""]
    return ", ".join(fields)


def _section_block(sec_id, name, no_i, no_j, sections, node_data, props_i, props_j,
                   roles=LEGACY_ROLES):
    """Render one *SECT-PSCVALUE TAPERED entry."""
    lines = []
    lines.append(
        f" SECT= {sec_id}, TAPERED, {name}, CT, 1, 1, 0, 0, 0, 1, 0, 0, "
        "YES, NO, VALU, 1, 1, NO, NO, "
    )
    # STIFF1/2/3 for I then J
    for pr in (props_i, props_j):
        lines.append("       " + ", ".join(_g(v) for v in pr["stiff1"]))
        lines.append("       " + ", ".join(_g(v) for v in pr["stiff2"]))
        lines.append("       " + ", ".join(_g(v) for v in pr["stiff3"]))
    sect_i = build_sect(sections, node_data, no_i, roles=roles)
    sect_j = build_sect(sections, node_data, no_j, roles=roles)
    # HT, BT, T1, T2 at I then J -- "Param. for Design", used by MIDAS for the
    # shear strength (was a constant 0.1 for all eight).
    lines.append("       " + ", ".join(_g(v) for v in sect_i["vSIZE"] + sect_j["vSIZE"]))
    # Shear-check / web-thickness
    lines.append("       " + _schk_wt_line(node_data, no_i, no_j, roles))
    # Polygons: I (bI=YES) then J (bI=NO)
    for flag, sect in (("YES", sect_i), ("NO", sect_j)):
        opoly = _vertices(sect["OUTER_POLYGON"])
        ipoly = _vertices(sect["INNER_POLYGON"])
        lines.append("       OPOLY=" + flag + ", " + ", ".join(_g(v) for v in opoly))
        lines.append("       IPOLY=" + flag + ", " + ", ".join(_g(v) for v in ipoly))
    return lines


def build_mct(processed, *, mesh_size=None, compute_warping=True,
              use_alignment=False, groups=None, date="") -> str:
    """Build the full MCT text from a ``process_coordinate_data`` result.

    ``groups``: optional structure groups from
    :func:`bcat.fem.midas.group_builder.groups_from_rows`; when non-empty a ``*GROUP``
    block is written before ``*ENDDATA``. ``None`` leaves the output unchanged.

    When ``processed`` was built with ``section_format="1cell"`` the sections are
    written as native PSC-1CELL dimensions under ``*SECTION``; MIDAS computes
    their properties, so ``mesh_size`` / ``compute_warping`` do not apply. Raises
    ``ValueError`` if a section could not be converted.
    """
    native = processed.get("native_sections")
    if processed.get("native_problems"):
        raise ValueError("not every section can be written as PSC-1CELL: " + "; ".join(
            f"section {p['no']}: {p['problem']}" for p in processed["native_problems"]))
    nodes = processed["nodes"]
    elements = processed["elements"]
    sections = processed["sections"]
    node_data = processed["node_data"]

    out = []
    out.append(";" + "-" * 75)
    out.append(";  MIDAS CIVIL NX Text(MCT) File.")
    if date:
        out.append(f";  Date : {date}")
    out.append(";" + "-" * 75)
    out.append("")
    out.append("*VERSION")
    out.append(f"   {MCT_VERSION}")
    out.append("")
    out.append("*UNIT")
    out.append("; FORCE, LENGTH, HEAT, TEMPER")
    out.append("   KN, M, BTU, F")
    out.append("")

    # --- Nodes ---
    out.append("*NODE")
    out.append("; iNO, X, Y, Z")
    for n in nodes:
        if use_alignment and "x_align" in n:
            x, y = n["x_align"], n["y_align"]
        else:
            x, y = n["station"], 0
        z = n.get("z_align", 0)          # deck elevation from the vertical alignment
        out.append(f"   {n['id']}, {_g(x)}, {_g(y)}, {_g(z)}")
    out.append("")

    # --- Elements ---
    out.append("*ELEMENT")
    out.append("; iEL, TYPE, iMAT, iPRO, iN1, iN2, ANGLE, iSUB")
    for el in elements:
        if el["skipped"]:
            continue
        out.append(
            f"   {el['id']}, BEAM, 1, {el['sect_id']}, "
            f"{el['node1']}, {el['node2']}, 0, 0"
        )
    out.append("")

    # --- Sections (per non-skipped element / tapered pair) ---
    out.append("*SECTION    ; Section" if native is not None else "*SECT-PSCVALUE")
    id_to_no = {n["id"]: n["no"] for n in nodes}
    prop_cache: dict[str, dict] = {}

    def props_for(no):
        if no not in prop_cache:
            prop_cache[no] = _section_stiffness(
                sections[no]["Outer"], sections[no]["Inner"],
                mesh_size, compute_warping,
            )
        return prop_cache[no]

    for el in elements:
        if el["skipped"]:
            continue
        no_i = id_to_no[el["node1"]]
        no_j = id_to_no[el["node2"]]
        name = section_name(no_i, no_j)
        if native is not None:
            from bcat.fem.midas.psc_native import sect_mct_lines
            out.extend(sect_mct_lines(el["sect_id"], name, native[no_i], native[no_j]))
            continue
        out.extend(_section_block(
            el["sect_id"], name, no_i, no_j, sections, node_data,
            props_for(no_i), props_for(no_j),
            roles=processed.get("roles", LEGACY_ROLES),
        ))

    # --- Structure groups (optional) ---
    if groups:
        from bcat.fem.midas.group_builder import build_group_mct
        out.append("")
        out.extend(build_group_mct(groups))

    out.append("")
    out.append("*ENDDATA")
    out.append("")
    return "\n".join(out)
