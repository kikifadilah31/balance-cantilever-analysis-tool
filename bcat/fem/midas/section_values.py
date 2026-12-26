"""Nilai penampang PSC Value seperti yang ditulis MIDAS Civil NX, dari satu bentuk box.

Dicocokkan dengan model Civil NX: luas, inersia, jarak serat, Qyb, Qzb, dan keempat titik
tegangan sama; konstanta puntir dan luas geser berselisih di bawah 1%.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import shapely

from bcat.box.section_model import SectionRoles
from bcat.box.section_properties import build_polygon, default_mesh_size, polygon_geometric_properties
from bcat.box.section_sizes import cut_width, measure, ring_nodes
from bcat.fem.midas.midas_builder import build_sect, calc_offset_z
from bcat.fem.model import Shape

# Jaring lebih kasar dari bawaan mesin lama: selisihnya di bawah 1%, waktunya seperlima.
MESH_FACTOR = 20

Ring = tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class SectionValues:
    offset: float                               # muka dek di as, dari tepi dek tertinggi ke bawah
    stiff1: tuple[float, ...]                   # AREA, ASy, ASz, Ixx, Iyy, Izz
    stiff2: tuple[float, ...]                   # Cyp, Cym, Czp, Czm, Qyb, Qzb, keliling luar/dalam, Cy, Cz
    stiff3: tuple[float, ...]                   # Y1..Y4, Z1..Z4
    size: tuple[float, ...]                     # HT, BT, T1, T2
    shear_check: tuple[float, float]            # Z1, Z3
    web: float
    outer: Ring                                 # titik nol di as sisi bawah
    inner: Ring


def _torsion_and_shear(poly) -> tuple[float, float, float]:
    from sectionproperties.analysis import Section
    from sectionproperties.pre import Geometry

    geometry = Geometry(geom=poly)
    geometry.create_mesh(mesh_sizes=[default_mesh_size(poly) * MESH_FACTOR])
    section = Section(geometry)
    section.calculate_geometric_properties()
    section.calculate_warping_properties()
    asy, asz = section.get_as()
    return float(section.get_j()), float(asy), float(asz)


@lru_cache(maxsize=2000)
def _values(outer: Ring, inner: Ring, roles: SectionRoles) -> SectionValues:
    rings, nodes = ring_nodes(outer, inner)
    sect = build_sect(rings, nodes, 0, roles=roles)
    g = polygon_geometric_properties(np.array(outer), np.array(inner).reshape(-1, 2))
    cx, cy = float(g["cx"]), float(g["cy"])
    poly = build_polygon(outer, inner)
    x0, y0, x1, y1 = poly.bounds
    top = poly.intersection(shapely.box(x0, cy, x1, y1))
    right = poly.intersection(shapely.box(cx, y0, x1, y1))
    qyb = top.area * (top.centroid.y - cy) / cut_width(poly, 1, cy)
    qzb = right.area * (right.centroid.x - cx) / cut_width(poly, 0, cx)
    torsion, asy, asz = _torsion_and_shear(poly)

    sizes = measure(outer, inner, roles)

    def ring(block) -> Ring:
        return tuple((v["X"], v["Y"]) for v in block[0]["VERTEX"])

    return SectionValues(
        offset=calc_offset_z(nodes, 0, roles),
        stiff1=(float(g["area"]), asy, asz, torsion, float(g["ixx_c"]), float(g["iyy_c"])),
        stiff2=(x1 - cx, cx - x0, y1 - cy, cy - y0, qyb, qzb,
                float(g["perim_out"]), float(g["perim_in"]), cx - x0, cy - y0),
        stiff3=(*(x - cx for x, _ in sizes.corners), *(y - cy for _, y in sizes.corners)),
        size=sizes.size, shear_check=sizes.shear_check[::-1], web=sizes.web,
        outer=ring(sect["OUTER_POLYGON"]), inner=ring(sect["INNER_POLYGON"]))


def _ring(points: np.ndarray) -> Ring:
    return tuple((round(float(x), 9), round(float(y), 9)) for x, y in points)


def section_values(shape: Shape, roles: SectionRoles) -> SectionValues:
    """Bentuk yang sama hanya dihitung sekali selama aplikasi berjalan."""
    return _values(_ring(shape.outer), _ring(shape.inner), roles)
