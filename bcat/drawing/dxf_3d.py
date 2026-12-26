"""
bcat/drawing/dxf_3d.py
======================
Export the full 3D bridge model to a DXF, so the geometry can be **measured** in
a CAD package instead of only eyeballed in the browser preview.

The 2D counterpart (``bcat/drawing/dxf_export.py``) lays flat section outlines side by
side for drafting. This one writes the real thing: every vertex at its true
global coordinate — the same numbers ``bcat.box.bridge_3d.build_bridge_vertices``
feeds the Plotly preview and ``bcat.fem.midas.midas_builder`` sends to MIDAS. Snap to a
vertex in CAD and you are reading the model's own coordinate.

Two kinds of entity, because they answer different questions:

* **3D polylines** (rings + longitudinal node lines + tendons) have snappable
  vertices, so they are what you measure against.
* **Segment solids** — one CLOSED shell per segment (skins, void and both end
  caps, built by :mod:`bcat.drawing.segment_solids`), each its own entity so a segment
  can be picked whole and converted to a solid in CAD. Adjacent segments share
  a cap position but are never merged. Written as a MESH (AutoCAD:
  ``CONVTOSOLID``), a native 3DSOLID (ACIS), or a polyface for older CAD.

⚠️ The preview's *vertical exaggeration* slider is a VIEW setting and is
deliberately not applied here: an exaggerated Z would make every measurement in
CAD wrong. The export is always 1:1:1.

Kept free of UI code so it can be unit-tested directly.
"""

from __future__ import annotations

import io
import re

import ezdxf
import numpy as np
from ezdxf.math import Vec3
from ezdxf.render import MeshBuilder

from bcat.drawing.segment_solids import (segment_shell, shell_volume, span_length,
                             spans_by_station, _open_ring)
from bcat.tendon.models import POSITION_TOP, POSITION_BOTTOM

# --- layers (ACI: 1 red, 2 yellow, 3 green, 4 cyan, 5 blue, 6 magenta, 8 grey)
LAYER_OUTER_RING = "BG3D_OUTER_RING"     # closed section outline, per station
LAYER_OUTER_LONG = "BG3D_OUTER_LONG"     # one line per node, along the bridge
LAYER_INNER_RING = "BG3D_INNER_RING"
LAYER_INNER_LONG = "BG3D_INNER_LONG"
LAYER_SEGMENT = "BG3D_SEGMENT"           # one closed shell per segment
LAYER_TENDON_TOP = "BG3D_TDN_TOP"
LAYER_TENDON_BOT = "BG3D_TDN_BOTTOM"
LAYER_TENDON_EXT = "BG3D_TDN_EXTERNAL"
LAYER_CENTRELINE = "BG3D_CENTRELINE"     # deck centreline along the alignment
LAYER_TEXT = "BG3D_TEXT"                 # station labels

_LAYER_COLORS = {
    LAYER_OUTER_RING: 5, LAYER_OUTER_LONG: 4, LAYER_SEGMENT: 8,
    LAYER_INNER_RING: 1, LAYER_INNER_LONG: 6,
    LAYER_TENDON_TOP: 1, LAYER_TENDON_BOT: 4, LAYER_TENDON_EXT: 3,
    LAYER_CENTRELINE: 2, LAYER_TEXT: 8,
}

_TENDON_LAYERS = {POSITION_TOP: LAYER_TENDON_TOP, POSITION_BOTTOM: LAYER_TENDON_BOT}

_APPID = "BG_TENDON"        # XDATA owner for the tendon name
_SEG_APPID = "BG_SEGMENT"   # XDATA owner for segment name / STA range / volume

FORMAT_MESH = "mesh"            # AcDbSubDMesh -- AutoCAD: CONVTOSOLID
FORMAT_SOLID = "solid"          # native 3DSOLID (ACIS written by ezdxf, DXF R2013)
FORMAT_POLYFACE = "polyface"    # oldest, most widely read
FORMAT_POLYMESH = "polymesh"    # M x N grid, open: clean surface for checking only
SEGMENT_FORMATS = (FORMAT_MESH, FORMAT_SOLID, FORMAT_POLYFACE, FORMAT_POLYMESH)

# Entity colours cycled per segment so neighbours are told apart at a glance
# (ACI 30 orange / 150 blue). The layer stays one, so it can be frozen at once.
_SEGMENT_COLORS = (30, 150)


def _pts(arr, decimals: int) -> list[tuple[float, float, float]]:
    """(n, 3) array -> rounded vertex tuples."""
    return [tuple(round(float(v), decimals) for v in p) for p in np.asarray(arr)]


def _add_rings(msp, verts, layer, decimals):
    """One closed 3D polyline per station (the cross-section outline)."""
    n = 0
    for ring in verts:
        pts = _pts(ring, decimals)
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]              # closed by flag, not by a repeated vertex
        if len(pts) < 2:
            continue
        msp.add_polyline3d(pts, close=True, dxfattribs={"layer": layer})
        n += 1
    return n


def _add_longitudinal(msp, verts, layer, decimals):
    """One 3D polyline per node index, running the length of the bridge.

    These are the lines you measure a deck edge or a soffit against — the same
    curves the CAD Plotter draws flat in its longitudinal view, but in space.
    """
    n = 0
    for e in range(verts.shape[1]):
        pts = _pts(verts[:, e, :], decimals)
        if len(pts) < 2:
            continue
        msp.add_polyline3d(pts, dxfattribs={"layer": layer})
        n += 1
    return n


def _acis_body(mb):
    """ACIS body at TRUE coordinates — not ``acis.body_from_mesh``.

    ``body_from_mesh`` moves the mesh to its bounding-box centre and stores the
    offset in an ACIS *transform* record, which ezdxf writes as ``f"{v:g}"`` —
    six significant digits, in SAT **and** SAB. At a chainage of 2.5 km that
    silently shifted every vertex by ~2.6 mm; the tests pin it at 0.

    Building the lumps directly keeps the coordinates in the points themselves,
    and the SAB format (DXF R2013+, which this export then uses) stores those as
    full 64-bit doubles.
    """
    from ezdxf.acis import entities as acis_entities, mesh as acis_mesh

    body = acis_entities.Body()
    for part in mb.optimize_vertices(9).separate_meshes():
        body.append_lump(acis_mesh.lump_from_mesh(part))
    return body


def add_shell(msp, V, F, fmt, attribs):
    """Write one closed shell as a MESH, 3DSOLID or polyface; returns the entity."""
    mb = MeshBuilder()
    mb.vertices = [Vec3(p) for p in V]
    mb.faces = [tuple(f) for f in F]
    if fmt == FORMAT_MESH:
        return mb.render_mesh(msp, dxfattribs=attribs)
    if fmt == FORMAT_POLYFACE:
        return mb.render_polyface(msp, dxfattribs=attribs)
    from ezdxf.acis import api as acis            # only needed for this format

    ent = msp.add_3dsolid(dxfattribs=attribs)
    acis.export_dxf(ent, [_acis_body(mb)])
    return ent


def _skin_polymesh(msp, verts, s0, s1, attribs):
    """One skin of one segment as an M x N polygon mesh.

    M = stations in the segment, N = ring nodes; closed around the ring, open
    along the bridge. A polygon mesh is a pure quad grid -- a twisted face
    stays one (non-planar) quad, so no diagonal is ever drawn. That is exactly
    why it cannot be made a solid, and why it has no caps: a section with a
    hole cannot be a grid.
    """
    rings = [_open_ring(verts[k]) for k in range(s0, s1 + 1)]
    m, n = len(rings), len(rings[0])
    pm = msp.add_polymesh(size=(m, n), dxfattribs=attribs)
    for i, ring in enumerate(rings):
        for j, p in enumerate(ring):
            pm.set_mesh_vertex((i, j), tuple(float(c) for c in p))
    pm.close(m_close=False, n_close=True)
    return pm, (m - 1) * n


def _group_name(name, taken) -> str:
    """A DXF-safe, unique group name (no spaces or punctuation)."""
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", str(name)).strip("_") or "SEG"
    out, k = base, 2
    while out in taken:
        out, k = f"{base}_{k}", k + 1
    taken.add(out)
    return out


def _add_segments(msp, outer, inner, stations, spans, fmt, decimals):
    """One object per segment.

    Closed formats (MESH / 3D Solid / Polyface) write one watertight shell per
    segment. POLYMESH writes the outer and void skins as two open quad grids --
    the clean, diagonal-free view for checking geometry -- and ties them into a
    DXF group so one click still picks the whole segment.

    Vertices are rounded BEFORE the shell is built, so planarity is judged on
    exactly the coordinates that get written -- a quad that is only planar in
    full precision is split rather than written slightly warped.

    Returns ``(segments, faces)`` written.
    """
    if fmt not in SEGMENT_FORMATS:
        raise ValueError(f"unknown segment format {fmt!r}")
    outer = np.round(outer, decimals)
    inner = np.round(inner, decimals)

    group_names: set[str] = set()
    n_seg = n_faces = 0
    for k, span in enumerate(spans):
        # The closed shell is built for every format: its volume goes into the
        # XDATA, so the number is the same whichever format is written.
        V, F = segment_shell(outer, inner, span.s0, span.s1)
        attribs = {"layer": LAYER_SEGMENT,
                   "color": _SEGMENT_COLORS[k % len(_SEGMENT_COLORS)]}
        if fmt == FORMAT_POLYMESH:
            ents, faces = [], 0
            for verts in ((outer, inner) if inner.size else (outer,)):
                pm, nf = _skin_polymesh(msp, verts, span.s0, span.s1, attribs)
                ents.append(pm)
                faces += nf
            group = msp.doc.groups.new(_group_name(span.name, group_names),
                                       description=span.name)
            group.extend(ents)
        else:
            ents = [add_shell(msp, V, F, fmt, attribs)]
            faces = len(F)
        sta0, sta1 = float(stations[span.s0]), float(stations[span.s1])
        xdata = [
            (1000, span.name),
            (1000, f"STA {sta0:.3f} - {sta1:.3f}"),
            (1040, round(span_length(stations, span), decimals)),
            (1040, round(abs(shell_volume(V, F)), decimals)),
        ]
        for ent in ents:
            ent.set_xdata(_SEG_APPID, xdata)
        n_seg += 1
        n_faces += faces
    return n_seg, n_faces


def build_bridge_dxf_3d(
    model,
    *,
    tendon_lines=None,
    include_rings: bool = True,
    include_longitudinal: bool = True,
    include_segments: bool = True,
    segment_spans=None,
    segment_format: str = FORMAT_MESH,
    include_void: bool = True,
    include_centreline: bool = True,
    include_labels: bool = True,
    decimals: int = 4,
    text_height: float = 0.5,
) -> tuple[bytes, dict]:
    """Write the 3D bridge model to DXF bytes.

    Args:
        model: the dict from :func:`bcat.box.bridge_3d.build_bridge_vertices` —
            ``stations`` plus ``outer``/``inner`` arrays of shape
            (n_stations, n_nodes, 3) in the bridge's global frame.
        tendon_lines: optional list from
            :func:`bcat.tendon.view3d.tendon_polylines_3d`
            (``{"name", "position", "points"}``), drawn as 3D polylines on a
            layer per position.
        include_*: which entity groups to write. ``include_void`` applies to
            the polylines only -- a segment solid always keeps its void, or the
            concrete volume would be wrong.
        segment_spans: list of :class:`~bcat.drawing.segment_solids.Span`; defaults to
            one segment per pair of consecutive stations.
        segment_format: ``"mesh"``, ``"solid"``, ``"polyface"`` (closed, can
            be converted to solids) or ``"polymesh"`` (open quad grids without
            diagonals, grouped per segment -- for checking geometry only).
        decimals: coordinate rounding.
        text_height: station label size, in model units (metres).

    Returns:
        ``(dxf_bytes, counts)`` where ``counts`` reports how many entities of
        each kind were written, so the caller can show what the user is getting.
    """
    # R2010 carries MESH and POLYLINE fine. 3D solids need R2013: only there is
    # their ACIS data written as SAB (binary doubles) rather than SAT, whose
    # text numbers are cut to six significant digits.
    solids = include_segments and segment_format == FORMAT_SOLID
    doc = ezdxf.new("R2013" if solids else "R2010")
    for name, color in _LAYER_COLORS.items():
        doc.layers.add(name, color=color)
    # Registered so each tendon polyline can carry its name as XDATA -- CAD's
    # LIST / properties panel shows it, which is how you tell two tendons
    # apart once they are just polylines on a layer.
    doc.appids.add(_APPID)
    doc.appids.add(_SEG_APPID)
    msp = doc.modelspace()

    outer = np.asarray(model["outer"], dtype=float)
    inner = np.asarray(model["inner"], dtype=float)
    stations = list(model["stations"])
    counts = {"rings": 0, "longitudinal": 0, "segments": 0, "faces": 0,
              "tendons": 0, "labels": 0}
    # Bounding box of the girder as written (rounded like every vertex), so the
    # caller can show what CAD will measure.
    _box = np.round(outer.reshape(-1, 3), decimals)
    counts["extents"] = tuple(
        (float(_box[:, a].min()), float(_box[:, a].max())) for a in range(3))

    parts = [(outer, LAYER_OUTER_RING, LAYER_OUTER_LONG)]
    if include_void and inner.size:
        parts.append((inner, LAYER_INNER_RING, LAYER_INNER_LONG))

    for verts, ring_layer, long_layer in parts:
        if include_rings:
            counts["rings"] += _add_rings(msp, verts, ring_layer, decimals)
        if include_longitudinal:
            counts["longitudinal"] += _add_longitudinal(msp, verts, long_layer, decimals)

    if include_segments and len(stations) > 1:
        spans = segment_spans if segment_spans is not None else spans_by_station(stations)
        counts["segments"], counts["faces"] = _add_segments(
            msp, outer, inner, stations, spans, segment_format, decimals)

    # Deck centreline: the per-station mean of the ring's x/y -- which IS the
    # alignment, the section being symmetric about it -- carried at the ring's
    # highest z. A reference line to measure offsets from, and it shows the
    # curve at a glance. (Under a ONE-WAY cross-slope the highest point is a
    # deck edge rather than the crown, so treat the z as deck level, not as the
    # crown elevation.)
    if include_centreline and len(stations) > 1:
        top = outer[:, :, 2].max(axis=1)
        mid = outer.mean(axis=1)
        pts = _pts(np.column_stack([mid[:, 0], mid[:, 1], top]), decimals)
        msp.add_polyline3d(pts, dxfattribs={"layer": LAYER_CENTRELINE})

    # Station labels, parked just outside the deck edge so they do not sit on
    # the geometry you are snapping to.
    if include_labels:
        for k, sta in enumerate(stations):
            ring = outer[k]
            j = int(np.argmax(ring[:, 1]))          # widest point on +y side
            x, y, z = ring[j]
            txt = msp.add_text(
                f"STA {sta:.3f}",
                height=text_height,
                dxfattribs={"layer": LAYER_TEXT},
            )
            txt.set_placement((round(float(x), decimals),
                               round(float(y) + text_height * 2, decimals),
                               round(float(z), decimals)))
            counts["labels"] += 1

    for ln in (tendon_lines or []):
        pts = _pts(ln["points"], decimals)
        if len(pts) < 2:
            continue
        layer = _TENDON_LAYERS.get(ln.get("position"), LAYER_TENDON_EXT)
        pl = msp.add_polyline3d(pts, dxfattribs={"layer": layer})
        if ln.get("name"):
            pl.set_xdata(_APPID, [(1000, str(ln["name"]))])
        counts["tendons"] += 1

    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8"), counts
