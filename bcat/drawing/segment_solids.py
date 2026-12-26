"""
bcat/drawing/segment_solids.py
==============================
Close the 3D bridge model into one watertight shell PER SEGMENT, so each segment
can be picked whole in CAD and converted straight into a solid.

A segment is a run of consecutive stations ``s0 .. s1`` of the model built by
:func:`bcat.box.bridge_3d.build_bridge_vertices`. Its shell is:

* the **outer skin** from ``s0`` to ``s1`` (deck, cantilevers, webs, soffit),
* the **void skin** — the inside of the cell, wound the other way so its normals
  point into the void, i.e. away from the concrete,
* a **cap** at each end: the cross-section with the void cut out.

Topologically a hollow box segment is a torus, so a correct shell has Euler
characteristic 0. The tests check that, plus that every directed edge occurs
exactly once (closed AND consistently oriented), that the volume is the
concrete volume, and that every face is planar.

Three things that are easy to get wrong, each found by prototyping:

1. **Caps must not be ear-clipped.** Collinear section nodes (the legacy deck,
   nodes 1-11, all sit at y = 0) make earcut emit zero-area triangles: their
   normal is zero, so their orientation is arbitrary and CAD's mesh-to-solid
   chokes on them. ``shapely.constrained_delaunay_triangles`` produces none,
   adds no points and uses every ring vertex.
2. **A cap's orientation is decided once**, from the sum of its triangles'
   normals — not triangle by triangle.
3. **Side quads are not always planar.** On a tapered or curved segment an
   inclined web edge twists between the two stations. ACIS requires planar
   faces, so a warped quad is split into two triangles; a planar one stays a
   quad, which keeps the CAD wireframe clean.

Pure numpy + shapely; no UI, no ezdxf. :mod:`bcat.drawing.dxf_3d` turns the
shells into DXF entities.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import Polygon

_PLANAR_TOL = 1e-9       # relative; tighter than any real warp, looser than float noise
_ZERO_LEN = 1e-9         # m; a span this short has no volume (coincident stations)


@dataclass(frozen=True)
class Span:
    """One segment: station indices ``s0 .. s1`` (inclusive, ``s1 > s0``)."""

    s0: int
    s1: int
    name: str


# ---------------------------------------------------------------------------
# Which stations make a segment
# ---------------------------------------------------------------------------
def spans_by_station(stations) -> list[Span]:
    """Every pair of consecutive stations is one segment.

    Zero-length pairs (two sections at the same chainage — an expansion joint)
    are skipped: they have no volume, and MIDAS skips the same elements.
    """
    sta = [float(s) for s in stations]
    out = []
    for k in range(len(sta) - 1):
        if abs(sta[k + 1] - sta[k]) <= _ZERO_LEN:
            continue
        out.append(Span(k, k + 1, f"SEG {len(out) + 1:03d}"))
    return out


def spans_by_groups(stations, element_intervals, assignments) -> list[Span]:
    """Segments from the MIDAS structure groups set on the MIDAS API page.

    Args:
        stations: the model's station list, in order.
        element_intervals: ``{element_id: (sta_start, sta_end)}`` for every real
            element (``group_builder.element_rows`` gives exactly this).
        assignments: ``{element_id: group_name}`` as the project stores it.

    Each RUN of consecutive elements sharing a group becomes one segment — the
    skin runs straight through the stations in between and only the two ends are
    capped. A group whose elements are scattered along the bridge gives several
    segments with the same name plus a run number. Any element without a group
    stays a segment of its own, so nothing is dropped from the export.
    """
    sta = [float(s) for s in stations]

    def index_of(value):
        for k, s in enumerate(sta):
            if abs(s - float(value)) <= 1e-6:
                return k
        return None

    # (s0, s1, group) per element, in station order. An element whose stations
    # are not in the model (e.g. the preview is downsampled) cannot be placed.
    pieces = []
    for eid, (a, b) in element_intervals.items():
        i, j = index_of(a), index_of(b)
        if i is None or j is None or j <= i:
            continue
        if abs(sta[j] - sta[i]) <= _ZERO_LEN:
            continue
        name = str(assignments.get(str(eid), assignments.get(eid, "")) or "").strip()
        pieces.append((i, j, name))
    pieces.sort()

    out: list[Span] = []
    runs: dict[str, int] = {}
    k = 0
    while k < len(pieces):
        i, j, name = pieces[k]
        if not name:
            out.append(Span(i, j, f"SEG {len(out) + 1:03d}"))
            k += 1
            continue
        end = j
        k += 1
        # Extend while the next element continues exactly where this one ends.
        while k < len(pieces) and pieces[k][2] == name and pieces[k][0] == end:
            end = pieces[k][1]
            k += 1
        runs[name] = runs.get(name, 0) + 1
        out.append(Span(i, end, name if runs[name] == 1 else f"{name} ({runs[name]})"))

    # A group that occurs in more than one run: name its FIRST run "(1)" too,
    # so the runs read as a numbered set rather than one unnumbered original.
    multi = {n for n, c in runs.items() if c > 1}
    return [Span(s.s0, s.s1, f"{s.name} (1)") if s.name in multi else s for s in out]


# ---------------------------------------------------------------------------
# The shell
# ---------------------------------------------------------------------------
def _newell(P) -> np.ndarray:
    """Area-weighted normal of a (possibly non-planar) polygon."""
    P = np.asarray(P, dtype=float)
    Q = np.roll(P, -1, axis=0)
    return np.array([
        np.sum((P[:, 1] - Q[:, 1]) * (P[:, 2] + Q[:, 2])),
        np.sum((P[:, 2] - Q[:, 2]) * (P[:, 0] + Q[:, 0])),
        np.sum((P[:, 0] - Q[:, 0]) * (P[:, 1] + Q[:, 1])),
    ])


def _planar_mask(Q) -> np.ndarray:
    """Which of the quads ``Q`` (shape (n, 4, 3)) are planar — all at once.

    Vectorised on purpose: called per quad, numpy's per-call overhead on 3-vectors
    cost more than the rest of the shell build put together.
    """
    n = np.cross(Q[:, 1] - Q[:, 0], Q[:, 3] - Q[:, 0])
    off = np.einsum("ij,ij->i", Q[:, 2] - Q[:, 0], n)
    return np.abs(off) <= _PLANAR_TOL * (1.0 + np.linalg.norm(n, axis=1))


def _plane_2d(pts) -> np.ndarray:
    """Isometric 2D coordinates of points lying in a VERTICAL plane.

    Every station ring lies in a vertical plane (transverse direction x
    vertical), so (horizontal distance along that plane, z) is a rigid mapping —
    the triangulation is exactly the one the section has in its own frame.
    """
    c = pts.mean(axis=0)
    xy = pts[:, :2] - c[:2]
    d = np.linalg.svd(xy, full_matrices=False)[2][0]
    return np.column_stack([xy @ d, pts[:, 2]])


def _cap_triangles(ring_o, ring_i) -> list[list[int]]:
    """Index triangles into ``[ring_o ; ring_i]`` covering the section.

    Constrained Delaunay, mapped back to the SAME vertex indices the skins use,
    so every cap edge is literally a skin edge and the shell closes exactly.
    """
    uv = _plane_2d(np.vstack([ring_o, ring_i]))
    n_o = len(ring_o)
    lut = {tuple(np.round(p, 9)): k for k, p in enumerate(uv)}
    holes = [uv[n_o:]] if len(ring_i) else []
    poly = Polygon(uv[:n_o], holes)
    tris = []
    for t in shapely.constrained_delaunay_triangles(poly).geoms:
        tris.append([lut[tuple(np.round(c, 9))] for c in t.exterior.coords[:-1]])
    return tris


def _open_ring(ring) -> np.ndarray:
    """Drop a closing duplicate if the caller passed a closed ring."""
    ring = np.asarray(ring, dtype=float)
    if len(ring) > 1 and np.allclose(ring[0], ring[-1]):
        ring = ring[:-1]
    return ring


def segment_shell(outer, inner, s0: int, s1: int):
    """Closed shell of the concrete between stations ``s0`` and ``s1``.

    ``outer``/``inner`` are the model arrays of shape (n_stations, n_nodes, 3).
    Returns ``(V, F)``: a vertex array and a list of faces as vertex-index lists
    (quads where planar, triangles otherwise). With no void (``inner`` empty) the
    shell is a plain solid bar.
    """
    if s1 <= s0:
        raise ValueError(f"segment needs s1 > s0, got {s0}..{s1}")
    outer = np.asarray(outer, dtype=float)
    inner = np.asarray(inner, dtype=float)
    has_void = inner.size > 0
    rings_o = [_open_ring(outer[k]) for k in range(s0, s1 + 1)]
    rings_i = [_open_ring(inner[k]) for k in range(s0, s1 + 1)] if has_void else []
    n_o = len(rings_o[0])
    n_i = len(rings_i[0]) if has_void else 0
    per = n_o + n_i

    # Vertex table: for each station, its outer ring then its inner ring.
    V = np.vstack([np.vstack([rings_o[k]] + ([rings_i[k]] if has_void else []))
                   for k in range(len(rings_o))])

    def o(k, e):                     # index of outer node e at local station k
        return k * per + e

    def i(k, e):
        return k * per + n_o + e

    quads: list[list[int]] = []
    for k in range(len(rings_o) - 1):
        for e in range(n_o):
            f = (e + 1) % n_o
            quads.append([o(k, e), o(k, f), o(k + 1, f), o(k + 1, e)])
        for e in range(n_i):         # void skin: opposite winding
            f = (e + 1) % n_i
            quads.append([i(k + 1, e), i(k + 1, f), i(k, f), i(k, e)])

    F: list[list[int]] = []
    for q, flat in zip(quads, _planar_mask(V[np.asarray(quads)])):
        if flat:
            F.append(q)
        else:                        # twisted web edge: two planar triangles
            F.extend([[q[0], q[1], q[2]], [q[0], q[2], q[3]]])

    # Caps. The skins traverse ring edge e->f at the START station, so the start
    # cap must run the ring backwards; the end cap runs it forwards.
    last = len(rings_o) - 1
    for k, backwards in ((0, True), (last, False)):
        idx = [o(k, e) for e in range(n_o)] + [i(k, e) for e in range(n_i)]
        tris = [[idx[t] for t in tri]
                for tri in _cap_triangles(rings_o[k], rings_i[k] if has_void else
                                          np.empty((0, 3)))]
        want = _newell(rings_o[k][::-1] if backwards else rings_o[k])
        have = sum(_newell(V[t]) for t in tris)
        if np.dot(have, want) < 0:
            tris = [t[::-1] for t in tris]
        F.extend(tris)

    # Global guard: whatever the rings' own winding, the concrete has positive
    # volume. If this came out inside-out, flip everything — orientation stays
    # consistent, only its sign changes.
    if shell_volume(V, F) < 0:
        F = [f[::-1] for f in F]
    return V, F


def shell_volume(V, F) -> float:
    """Signed volume of a closed shell (divergence theorem, fan triangulation)."""
    V = np.asarray(V, dtype=float)
    tri = np.array([(f[0], b, c) for f in F for b, c in zip(f[1:-1], f[2:])])
    if not len(tri):
        return 0.0
    a, b, c = V[tri[:, 0]], V[tri[:, 1]], V[tri[:, 2]]
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)


def span_length(stations, span: Span) -> float:
    """Chainage length of a segment."""
    return abs(float(stations[span.s1]) - float(stations[span.s0]))
