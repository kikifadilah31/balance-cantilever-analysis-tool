"""
bcat/fem/midas/midas_builder.py
===============================
Pure logic that turns a coordinate DataFrame into the
MIDAS Civil payload: Nodes, Elements and Tapered-PSC section JSON.

The live send is not here: the old ``register_model`` needed the ``midas-civil``
package, which this project does not use. M7 sends through ``client.Midas``.
"""

from __future__ import annotations


from bcat.box import alignment_logic
# The individual NODE_* constants moved behind SectionRoles: they only describe
# the legacy 28/12-node topology, and a PSC-1CELL section has a different,
# joint-dependent one. LEGACY_ROLES is built from those same schema constants,
# so the default path here is unchanged. (section_model does not import this
# module, so there is no cycle.)
from bcat.box.section_model import LEGACY_ROLES
from bcat.box.schema import node_key, POLYGON_OUTER, POLYGON_INNER
from bcat.box.section_sizes import calc_shear_chk_pos, calc_web_thick, section_design_size


def make_unique(points):
    """Ensure all polygon points are unique; nudge duplicates by a tiny offset.

    MIDAS rejects a section polygon carrying coincident vertices — they appear
    when a fillet collapses (e.g. ``f1_hor -> 0`` makes two nodes land on the
    same spot) — so a duplicate is displaced by ~1 mm until it is distinct.

    That silently alters the exported section, so the number of displaced
    vertices is returned alongside the points: callers surface it as a warning
    instead of hiding a 1 mm geometry change.

    Returns ``(unique_points, n_nudged)``.
    """
    seen = set()
    unique = []
    n_nudged = 0
    for x, y in points:
        moved = False
        while (x, y) in seen:
            offset = -0.001 if y < 0 else 0.001
            x += offset
            y += offset
            moved = True
        if moved:
            n_nudged += 1
        seen.add((x, y))
        unique.append((x, y))
    return unique, n_nudged


def transform_points(points, ref_x, ref_y):
    """Translate absolute coordinates to be relative to a reference point."""
    return [(x - ref_x, y - ref_y) for x, y in points]


def points_to_vertex(points):
    """Convert [(x, y), ...] into MIDAS VERTEX dicts [{"X":.., "Y":..}, ...]."""
    return [{"X": round(x, 6), "Y": round(y, 6)} for x, y in points]


def calc_offset_z(node_data, no, roles=LEGACY_ROLES):
    """Vertical offset (Z): the higher deck edge minus the top centreline.

    ``roles`` says which nodes those are. The default is the legacy 28/12-node
    map, so every existing caller behaves exactly as before; a PSC-1CELL section
    supplies its own (see :mod:`bcat.box.section_model`).
    """
    ref_x, ref_y = node_data[no].get(node_key(POLYGON_OUTER, roles.ref_outer), (0, 0))
    y_node1 = node_data[no].get(node_key(POLYGON_OUTER, roles.outer_top_left), (0, 0))[1] - ref_y
    y_node11 = node_data[no].get(node_key(POLYGON_OUTER, roles.outer_top_right), (0, 0))[1] - ref_y
    y_node6 = node_data[no].get(node_key(POLYGON_OUTER, roles.outer_top_center), (0, 0))[1] - ref_y
    return max(y_node1, y_node11) - y_node6


def build_sect(sections, node_data, no, nudges=None, roles=LEGACY_ROLES):
    """Build the JSON for a single section cut (Outer + Inner polygons).

    ``nudges``: optional dict. When supplied, any vertex ``make_unique`` had to
    displace is recorded as ``{(no, polygon): count}`` so the caller can warn
    about the silent ~1 mm geometry change. Keyed by section so repeated calls
    (build_sect runs per element, i.e. twice per section) don't double-count.
    """
    ref_x, ref_y = node_data[no].get(node_key(POLYGON_OUTER, roles.ref_outer), (0, 0))
    # [:-1] removes the closing duplicate point.
    outer_raw = transform_points(sections[no]['Outer'][:-1], ref_x, ref_y)
    inner_raw = transform_points(sections[no]['Inner'][:-1], ref_x, ref_y)
    outer_pts, n_outer = make_unique(outer_raw)
    inner_pts, n_inner = make_unique(inner_raw)
    if nudges is not None:
        if n_outer:
            nudges[(no, POLYGON_OUTER)] = n_outer
        if n_inner:
            nudges[(no, POLYGON_INNER)] = n_inner
    return {
        # HT, BT, T1, T2 -- the dimensions MIDAS uses for the shear strength.
        "vSIZE": section_design_size(sections, node_data, no, roles),
        "OUTER_POLYGON": [{"VERTEX": points_to_vertex(outer_pts[::-1])}],  # reversed (CW/CCW rule)
        "INNER_POLYGON": [{"VERTEX": points_to_vertex(inner_pts)}],
    }


def section_name(no_i, no_j) -> str:
    """Name of the tapered section between two stations (API and .mct)."""
    return f"PSC Tapered {no_i}-{no_j}"


def process_coordinate_data(coord_df, align_data_list=None,
                            base_node_id=1, base_element_id=1, elevation_fn=None,
                            roles=LEGACY_ROLES, section_format="value",
                            section_cfg=None):
    """Process the coordinate DataFrame into MIDAS-ready structures.

    Returns dict with keys: 'nodes', 'elements', 'section_json', 'duplicate_stations'.
    Input order is preserved ("as is") — rows are NOT sorted — so coincident
    nodes (e.g. expansion joints) are respected.

    ``base_node_id`` / ``base_element_id`` set the first node id and the first
    element id (default 1). Node ids run ``base_node_id, base_node_id+1, …``;
    element (and section) ids run ``base_element_id, base_element_id+1, …`` (one
    per element slot, including skipped zero-length ones, so ids stay aligned).

    ``elevation_fn``: optional callable ``stations -> ndarray`` (the vertical
    alignment / grade line). When given, each node gets ``z_align`` = the deck
    elevation at its station; the exporters write it as the node Z (else Z=0).

    ``roles``: which node plays which structural role, for the derived tapered-PSC
    numbers (Z offset, shear-check band, web thickness) and the local-transform
    origin. Defaults to the legacy 28/12-node map; pass
    ``section_model.roles_for(coord_df, section_cfg)`` to support a PSC-1CELL
    section, whose node count depends on its Joint On/Off flags.

    ``section_format``: ``"value"`` (default) sends each section as a PSC-VALUE
    polygon, superelevation included; ``"1cell"`` as native PSC-1CELL dimensions,
    superelevation dropped (:mod:`bcat.fem.midas.psc_native`). ``section_cfg`` is the
    project's ``section`` config, needed there to read a PSC-1CELL ring. Sections
    that cannot be converted are listed under ``native_problems`` and are MISSING
    from ``section_json``: callers must refuse to export while that list is not
    empty.
    """
    df = coord_df.dropna(subset=["Station"]).copy()
    df["Station"] = df["Station"].astype(float)
    rows = df.to_dict('records')

    nodes_to_create = []
    sections = {}
    node_data = {}
    section_order = []
    duplicate_stations = []

    current_node_id = base_node_id
    prev_no = None

    # --- NODE CREATION: a new node per change of NO (section number) ---
    for row in rows:
        no = str(row['NO']).strip()
        if no != prev_no:
            station = round(float(row['Station']), 4)
            nodes_to_create.append({'id': current_node_id, 'station': station, 'no': no})
            prev_no = no
            current_node_id += 1

    # --- HORIZONTAL ALIGNMENT (optional curved bridge) ---
    if align_data_list and len(align_data_list) > 0:
        unique_stations = [n['station'] for n in nodes_to_create]
        align_results = alignment_logic.generate_layout_from_stations(align_data_list, unique_stations)
        align_dict = {res['station']: res for res in align_results}
        for n in nodes_to_create:
            s = n['station']
            if s in align_dict and align_dict[s]['valid']:
                n['x_align'] = round(align_dict[s]['x'], 4)
                n['y_align'] = round(align_dict[s]['y'], 4)
            else:
                n['x_align'] = s
                n['y_align'] = 0.0

    # --- VERTICAL ALIGNMENT (optional grade line -> node Z) ---
    if elevation_fn is not None and nodes_to_create:
        _elev = elevation_fn([n['station'] for n in nodes_to_create])
        for n, e in zip(nodes_to_create, _elev):
            n['z_align'] = round(float(e), 4)

    # --- SECTION DATA COLLECTION ---
    for row in rows:
        no = str(row['NO']).strip()
        poly_type = row['Polygon']
        node_num = str(row['Node'])
        x_val = float(row['X'])
        y_val = float(row['Y'])
        if no not in sections:
            sections[no] = {'Inner': [], 'Outer': []}
            node_data[no] = {}
            section_order.append(no)
        sections[no][poly_type].append((x_val, y_val))
        node_data[no][f'{poly_type}-{node_num}'] = (x_val, y_val)

    # --- NATIVE PSC-1CELL DIMENSIONS (optional) ---
    native_sections, native_problems = None, []
    if section_format != "value":
        from bcat.fem.midas import psc_native           # lazy: only this format needs it
        if section_format != psc_native.FORMAT_1CELL:
            raise ValueError(f"unknown section format {section_format!r}")
        native_sections, native_problems = psc_native.convert_sections(
            sections, roles=roles, section_cfg=section_cfg)

    # --- ELEMENTS + TAPERED SECTION JSON ---
    elements_to_create = []
    section_json_assign = {}
    vertex_nudges: dict = {}      # (section NO, polygon) -> count of displaced vertices
    num_nodes = len(nodes_to_create)

    for i in range(num_nodes - 1):
        node_i = nodes_to_create[i]
        node_j = nodes_to_create[i + 1]
        elem_id = base_element_id + i

        dist = abs(node_j['station'] - node_i['station'])
        skipped = dist < 0.0001
        if skipped:
            duplicate_stations.append(node_i['station'])

        elements_to_create.append({
            'id': elem_id,
            'node1': node_i['id'],
            'node2': node_j['id'],
            'sect_id': elem_id,
            'skipped': skipped,
        })

        if not skipped and native_sections is not None:
            no_i, no_j = node_i['no'], node_j['no']
            if no_i in native_sections and no_j in native_sections:
                section_json_assign[str(elem_id)] = psc_native.sect_json(
                    section_name(no_i, no_j), native_sections[no_i], native_sections[no_j])
        elif not skipped:
            no_i = node_i['no']
            no_j = node_j['no']
            offset_zi = round(calc_offset_z(node_data, no_i, roles), 6)
            offset_zj = round(calc_offset_z(node_data, no_j, roles), 6)
            entry = {
                "SECTTYPE": "TAPERED",
                "SECT_NAME": section_name(no_i, no_j),
                "Calc_OPT": True,
                "SECT_BEFORE": {
                    "OFFSET_PT": "CT",
                    "OFFSET_CENTER": 1,
                    "USER_OFFSET_REF": 1,
                    "HORZ_OFFSET_OPT": 0,
                    "USERDEF_OFFSET_YI": 0,
                    "USERDEF_OFFSET_YJ": 0,
                    "VERT_OFFSET_OPT": 1,
                    "USERDEF_OFFSET_ZI": offset_zi,
                    "USERDEF_OFFSET_ZJ": offset_zj,
                    "USE_SHEAR_DEFORM": True,
                    "USE_WARPING_EFFECT": False,
                    "SHAPE": "VALU",
                    "SECT_I": build_sect(sections, node_data, no_i, vertex_nudges, roles),
                    "SECT_J": build_sect(sections, node_data, no_j, vertex_nudges, roles),
                    "Y_VAR": 1,
                    "Z_VAR": 1,
                    "SHEAR_CHK": True,
                    "SHEAR_CHK_POS": [
                        calc_shear_chk_pos(node_data, no_i, roles),
                        calc_shear_chk_pos(node_data, no_j, roles),
                    ],
                    "USE_AUTO_QY": [[True, True, True], [True, True, True]],
                    "WEB_THICK": calc_web_thick(node_data, no_i, roles),
                    "USE_WEB_THICK_SHEAR": [[True, True, True], [True, True, True]],
                },
            }
            section_json_assign[str(elem_id)] = entry

    return {
        'nodes': nodes_to_create,
        'elements': elements_to_create,
        'section_json': {"Assign": section_json_assign},
        'duplicate_stations': duplicate_stations,
        # The node-role map the derived section values were computed with.
        # Carried along so the offline .mct (bcat/fem/midas/mct_export.py) writes exactly
        # what the API sends -- it used to fall back to the legacy node numbers,
        # which are wrong for a PSC-1CELL section.
        'roles': roles,
        # Sections whose coincident vertices had to be displaced ~1 mm to satisfy
        # MIDAS — reported so the change isn't silent. See make_unique().
        'vertex_nudges': [
            {'no': no, 'polygon': poly, 'count': n}
            for (no, poly), n in sorted(vertex_nudges.items(), key=lambda kv: str(kv[0]))
        ],
        # Raw per-section geometry, also consumed by the MCT exporter.
        'sections': sections,
        'node_data': node_data,
        # How the sections are written; the .mct exporter follows it.
        'section_format': section_format,
        'native_sections': native_sections,      # {no: PSCBox1Cell} | None
        'native_problems': native_problems,      # [{'no', 'problem'}]
    }


SEND_APPEND = "append"
SEND_REPLACE = "replace"
SEND_SECTIONS = "sections"


def send_steps(mode: str) -> frozenset[str]:
    """What a send to MIDAS writes, per send mode.

    * ``append``   -- nodes, elements, sections and groups, upserted by id.
    * ``replace``  -- the same, after deleting the whole model first.
    * ``sections`` -- ONLY the section data (``/db/sect``). Nodes, elements and
      structure groups already in MIDAS are left alone. Works because a section
      id IS its element id here, so the sections land on the elements built
      earlier with the same Base Element ID.
    """
    if mode == SEND_SECTIONS:
        return frozenset({"sections"})
    steps = {"nodes", "elements", "sections", "groups"}
    if mode == SEND_REPLACE:
        steps.add("delete")
    elif mode != SEND_APPEND:
        raise ValueError(f"unknown send mode {mode!r}")
    return frozenset(steps)


def section_id_range(processed) -> tuple[int, int] | None:
    """(first, last) section id in ``processed`` -- None when there are none."""
    ids = [int(k) for k in processed.get("section_json", {}).get("Assign", {})]
    return (min(ids), max(ids)) if ids else None


def response_has_error(response) -> bool:
    """MIDAS reports a rejected payload in the body, not via an exception."""
    return isinstance(response, dict) and "error" in str(response).lower()
