"""
bcat/box/section_properties.py
==============================
Compute geometric section properties of a box-girder cross-section using the
`sectionproperties` FEM library (https://sectionproperties.readthedocs.io/).

The Section Generator already produces the outer (28-node) and inner (12-node)
polygons; here we turn ``outer − inner`` into a meshed FEM section and read off
area, centroid, second moments of area, principal axes, section moduli and
radii of gyration.

Kept free of UI code so it can be unit-tested directly. Meshing is the
expensive step, so callers should invoke this behind an explicit action /
cache rather than on every rerun.
"""

from __future__ import annotations

import warnings
from typing import TYPE_CHECKING

import numpy as np
import shapely

if TYPE_CHECKING:                     # opsional: dipasang lewat ekstra "warping"
    from sectionproperties.analysis import Section

# NOTE: ``sectionproperties`` (and its native dep ``cytriangle``) is imported
# lazily inside the functions that need it. This keeps the lightweight,
# shapely-only helpers (polygon validity, analytical properties) importable
# even where the FEM library is unavailable (e.g. some cloud hosts).

_EPS = 1e-9


def _clean_ring(coords) -> list[tuple[float, float]]:
    """Return a clean coordinate ring: floats, no consecutive duplicates,
    and no trailing point that just repeats the first (shapely closes rings
    itself). Collapsed fillets produce coincident points, which would make the
    polygon non-simple and break meshing — this removes them.
    """
    pts: list[tuple[float, float]] = []
    for p in coords:
        xy = (float(p[0]), float(p[1]))
        if not pts or abs(xy[0] - pts[-1][0]) > _EPS or abs(xy[1] - pts[-1][1]) > _EPS:
            pts.append(xy)
    if (
        len(pts) > 1
        and abs(pts[0][0] - pts[-1][0]) < _EPS
        and abs(pts[0][1] - pts[-1][1]) < _EPS
    ):
        pts = pts[:-1]
    return pts


def build_polygon(outer, inner=None) -> shapely.Polygon:
    """Build a (possibly hollow) shapely Polygon from outer/inner node arrays."""
    shell = _clean_ring(outer)
    holes = []
    if inner is not None:
        hole = _clean_ring(inner)
        if len(hole) >= 3:
            holes.append(hole)
    poly = shapely.Polygon(shell, holes)
    if not poly.is_valid:
        # buffer(0) is the standard shapely trick to repair self-touching rings.
        poly = poly.buffer(0)
    return poly


def _ring_integrals(coords):
    """Area and area moments of a single closed ring about the origin.

    Returns (A, Ax, Ay, Ixx0, Iyy0) where Ax=∫x dA, Ay=∫y dA, Ixx0=∫y² dA,
    Iyy0=∫x² dA. Ring is normalised to CCW so A is positive.
    """
    x = np.array([c[0] for c in coords], dtype=float)
    y = np.array([c[1] for c in coords], dtype=float)
    x1 = np.roll(x, -1)
    y1 = np.roll(y, -1)
    cross = x * y1 - x1 * y
    A = cross.sum() / 2.0
    Ax = ((x + x1) * cross).sum() / 6.0
    Ay = ((y + y1) * cross).sum() / 6.0
    Ixx0 = ((y * y + y * y1 + y1 * y1) * cross).sum() / 12.0
    Iyy0 = ((x * x + x * x1 + x1 * x1) * cross).sum() / 12.0
    if A < 0:  # normalise to CCW
        A, Ax, Ay, Ixx0, Iyy0 = -A, -Ax, -Ay, -Ixx0, -Iyy0
    return A, Ax, Ay, Ixx0, Iyy0


def polygon_geometric_properties(outer, inner=None) -> dict:
    """Exact geometric properties of a (hollow) polygon — pure numpy, no FEM.

    Returns area, centroid (cx, cy), centroidal second moments (ixx_c, iyy_c)
    and outer/inner perimeters. Computed analytically so it needs no
    ``sectionproperties`` (works anywhere ``shapely``/``numpy`` do).
    """
    shell = _clean_ring(outer)
    A, Ax, Ay, Ixx0, Iyy0 = _ring_integrals(shell)
    perim_out = shapely.LinearRing(shell + [shell[0]]).length
    perim_in = 0.0

    if inner is not None:
        hole = _clean_ring(inner)
        if len(hole) >= 3:
            hA, hAx, hAy, hIxx, hIyy = _ring_integrals(hole)
            A -= hA
            Ax -= hAx
            Ay -= hAy
            Ixx0 -= hIxx
            Iyy0 -= hIyy
            perim_in = shapely.LinearRing(hole + [hole[0]]).length

    cx = Ax / A
    cy = Ay / A
    ixx_c = Ixx0 - A * cy * cy   # ∫(y-cy)² dA
    iyy_c = Iyy0 - A * cx * cx   # ∫(x-cx)² dA
    return {
        "area": A, "cx": cx, "cy": cy,
        "ixx_c": ixx_c, "iyy_c": iyy_c,
        "perim_out": perim_out, "perim_in": perim_in,
    }


def _why(poly: shapely.Polygon) -> str:
    """Penjelasan shapely dalam bahasa Indonesia, dengan letaknya dalam meter."""
    from shapely.validation import explain_validity

    reason, _, place = explain_validity(poly).partition("[")
    text = {"Self-intersection": "garisnya memotong dirinya sendiri",
            "Ring Self-intersection": "garisnya menyentuh dirinya sendiri"}.get(reason, reason)
    if place:
        x, y = (f"{float(v):.2f}".replace(".", ",") for v in place.rstrip("]").split()[:2])
        text += f" di x = {x} m, y = {y} m"
    return text


def check_polygon_validity(outer, inner=None) -> list[str]:
    """Return a list of geometry problems with the raw outer/inner polygons.

    Unlike :func:`build_polygon`, this does NOT repair the geometry — it reports
    self-intersections so callers (MIDAS export, CAD export) can refuse to emit
    a section that downstream tools (e.g. MIDAS: "Section Dimensions incorrectly
    entered") would reject. Empty list == geometry is clean.
    """
    issues: list[str] = []
    shell = _clean_ring(outer)
    if len(shell) < 3:
        return ["Garis luar kurang dari tiga titik."]
    outer_poly = shapely.Polygon(shell)
    if not outer_poly.is_valid:
        issues.append(f"Garis luar tidak sah: {_why(outer_poly)}.")

    if inner is not None:
        hole = _clean_ring(inner)
        if len(hole) >= 3:
            inner_poly = shapely.Polygon(hole)
            if not inner_poly.is_valid:
                issues.append(f"Garis rongga tidak sah: {_why(inner_poly)}.")
            elif outer_poly.is_valid and not outer_poly.contains(inner_poly):
                issues.append("Rongga keluar dari garis luar penampang.")
    return issues


# Which thickness parameter shrinks each fillet in the parametric cascade
# (see box_girder_logic.apply_parametric_variation). Used to point a collapsed
# fillet back at the input the user should adjust.
_FILLET_DRIVER = {
    "t2": (("f10_ver", "f10_hor"), ("f12_ver", "f12_hor")),   # bottom inner (t2)
    "t3": (("f9_hor",), ("f11_hor",)),                        # bottom web (t3)
    "t1": (("f1_ver", "f1_hor"), ("f2_ver", "f2_hor")),       # top inner (t1)
}


def section_health(base, final, outer, inner=None) -> list[str]:
    """Actionable, parameter-aware problems with one built section.

    Complements :func:`check_polygon_validity` (which only says *what* is
    geometrically wrong) by naming *which input* to change:

    * **collapsed fillets** — a fillet that was non-zero in ``base`` but got
      driven to ~0 by the parametric variation (e.g. a large t2 delta eating
      f10/f12). The section may still be valid, but its haunch has vanished, so
      it's flagged with the controlling thickness.
    * **self-intersection / containment** — reused from ``check_polygon_validity``,
      with a plain-language hint at the usual cause.

    ``base``/``final`` are BoxGirderParams (before / after the variation);
    ``outer``/``inner`` are the built polygons (gradient already applied).
    Returns human-readable strings; empty == healthy.
    """
    msgs: list[str] = []

    # --- collapsed fillets (non-zero in base, ~0 after the variation) ---
    for param, groups in _FILLET_DRIVER.items():
        for grp in groups:                         # grp = one physical fillet's attrs
            had = any(getattr(base, a, 0.0) > _EPS for a in grp)
            gone = all(getattr(final, a, 0.0) <= _EPS for a in grp)
            if had and gone:
                name = grp[0].rsplit("_", 1)[0]     # "f10_ver" -> "f10"
                msgs.append(
                    f"Fillet {name} collapsed to 0 (driven by {param}). Reduce the "
                    f"{param} delta at this station, or increase the base {name}."
                )

    # --- geometry validity, with a cause hint ---
    geom = check_polygon_validity(outer, inner)
    if geom:
        msgs.extend(geom)
        msgs.append(
            "Common causes: bottom fillets crossing the centreline (reduce "
            "f10_hor/f12_hor or increase S1_BOT), webs overlapping (reduce t3 or "
            "increase S1_TOP), or t1 + t2 ≥ depth (the cell becomes too thin)."
        )
    return msgs


def validate_bridge(base, variations, gradient_left=0.0, gradient_right=0.0,
                    clamp=False) -> list[dict]:
    """Check every station's section across the whole bridge for self-intersection.

    Builds the actual section at each station (base + parametric variation +
    gradient, optionally centreline-clamped) and runs the shapely validity check
    — so it catches crossings ANYWHERE in the polygon, not just the fillets.

    Args:
        base: the section definition — BoxGirderParams (legacy) or PSCBox1Cell
            (MIDAS PSC-1CELL). Its type selects the model.
        variations: iterable of dict rows with keys X, Depth, t_1, t_2, t_3 and
            optional grad_left / grad_right (the parametric table records).
        gradient_left/right: global cross-slope added to each station.
        clamp: apply the centreline-crossing auto-correct before checking
            (legacy only — the PSC model has no fillets to clamp).

    Returns:
        list of {'station': float, 'issues': [str, ...]} for INVALID stations
        only (empty list == the whole bridge is valid).
    """
    from bcat.box.box_girder_logic import (
        ParametricVariation, apply_parametric_variation,
    )
    from bcat.box.section_model import build_rings, apply_psc_variation
    from bcat.box.psc_1cell import PSCBox1Cell

    is_psc = isinstance(base, PSCBox1Cell)
    bad: list[dict] = []
    for r in variations:
        v = ParametricVariation(
            d_depth=float(r.get("Depth", 0.0)), d_t1=float(r.get("t_1", 0.0)),
            d_t2=float(r.get("t_2", 0.0)), d_t3=float(r.get("t_3", 0.0)),
        )
        gl = gradient_left + float(r.get("grad_left", 0.0))
        gr = gradient_right + float(r.get("grad_right", 0.0))
        outer, inner = build_rings(base, v, clamp=clamp, grad_left=gl, grad_right=gr)
        # Only geometrically INVALID stations are reported (contract unchanged),
        # but the reason is the richer, model-aware message: section_health for
        # the legacy parameters, PSCBox1Cell.validate for the PSC dimensions.
        if check_polygon_validity(outer, inner):
            if is_psc:
                issues = apply_psc_variation(base, v).validate() or [
                    "Section self-intersects at this station."]
            else:
                p = apply_parametric_variation(base, v, clamp_centerline_crossing=clamp)
                issues = section_health(base, p, outer, inner)
            bad.append({"station": float(r.get("X", 0.0)), "issues": issues})
    return bad


def check_coord_df_polygons(coord_df) -> list[str]:
    """Validate every section's polygons in a coordinate DataFrame.

    Groups by NO and checks the Outer (and Inner) polygon of each section for
    self-intersection / containment. Returns a flat list of issue strings,
    prefixed by section NO. Empty list == all sections clean.
    """
    from bcat.box.schema import POLYGON_OUTER, POLYGON_INNER

    issues: list[str] = []
    for no, g in coord_df.groupby("NO"):
        outer = g[g["Polygon"] == POLYGON_OUTER].sort_values("Node")[["X", "Y"]].to_numpy()
        inner = g[g["Polygon"] == POLYGON_INNER].sort_values("Node")[["X", "Y"]].to_numpy()
        for msg in check_polygon_validity(outer, inner if len(inner) else None):
            issues.append(f"Section NO={no}: {msg}")
    return issues


def default_mesh_size(poly: shapely.Polygon) -> float:
    """A sensible default max element area (~2000 elements over the section)."""
    area = poly.area
    if area <= 0:
        return 1e-3
    return max(area / 2000.0, 1e-4)


def analyze(outer, inner=None, mesh_size: float | None = None) -> Section:
    """Mesh the section and run the geometric analysis, returning the Section.

    Geometric properties only — no Material is needed and no warping/torsion
    solve is performed, keeping it fast.
    """
    from sectionproperties.pre import Geometry
    from sectionproperties.analysis import Section

    poly = build_polygon(outer, inner)
    if mesh_size is None:
        mesh_size = default_mesh_size(poly)

    geom = Geometry(geom=poly)
    geom.create_mesh(mesh_sizes=[float(mesh_size)])
    section = Section(geom)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        section.calculate_geometric_properties()
    return section


def extract_properties(section: Section) -> dict:
    """Read geometric properties off an analysed Section into a labelled dict."""
    cx, cy = section.get_c()
    ixx_c, iyy_c, ixy_c = section.get_ic()
    i11_c, i22_c = section.get_ip()
    zxx_p, zxx_m, zyy_p, zyy_m = section.get_z()
    rx, ry = section.get_rc()

    f = float  # cast numpy scalars to plain floats (JSON/CSV friendly)
    return {
        "Area (m²)": f(section.get_area()),
        "Perimeter (m)": f(section.get_perimeter()),
        "Centroid x (m)": f(cx),
        "Centroid y (m)": f(cy),
        "Ixx_c (m⁴)": f(ixx_c),
        "Iyy_c (m⁴)": f(iyy_c),
        "Ixy_c (m⁴)": f(ixy_c),
        "I11_c (m⁴)": f(i11_c),
        "I22_c (m⁴)": f(i22_c),
        "Principal angle (°)": f(section.get_phi()),
        "Zxx+ (m³)": f(zxx_p),
        "Zxx- (m³)": f(zxx_m),
        "Zyy+ (m³)": f(zyy_p),
        "Zyy- (m³)": f(zyy_m),
        "rx (m)": f(rx),
        "ry (m)": f(ry),
    }


def properties_for_section(outer, inner=None, mesh_size: float | None = None) -> dict:
    """Convenience: analyse and return the labelled properties dict."""
    return extract_properties(analyze(outer, inner, mesh_size))
