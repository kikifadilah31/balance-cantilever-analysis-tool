"""Profil per pier dan penampang di sembarang stasiun.

Penampang di proyek adalah bentuk dasarnya. Di setiap stasiun, tinggi, pelat atas,
pelat bawah, dan web diganti menurut profil pier; haunch menyesuaikan dengan aturan
variasi yang sama seperti generator lama (:func:`bcat.box.section_model.build_rings`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from functools import cached_property

import numpy as np

from bcat.box.box_girder_logic import ParametricVariation
from bcat.box.psc_1cell import PSCBox1Cell
from bcat.box.section_model import build_rings
from bcat.box.section_properties import check_polygon_validity, polygon_geometric_properties
from bcat.project.model import MainPier, Project
from bcat.segmentation.layout import TOL, Block, Layout, build_layout
from bcat.segmentation.solid import SolidZone, solid_zones


@dataclass(frozen=True)
class Dims:
    depth: float
    top: float                    # pelat atas
    bottom: float                 # pelat bawah
    web: float                    # tegak lurus web

    def mix(self, other: Dims, r: float) -> Dims:
        return Dims(*(a + (b - a) * r for a, b in zip(self.values(), other.values())))

    def values(self) -> tuple[float, float, float, float]:
        return self.depth, self.top, self.bottom, self.web


@dataclass(frozen=True)
class SectionProps:
    """Properti terhadap sumbu datar melalui titik berat; jarak serat diukur di as box."""
    area: float
    inertia: float
    ct: float                     # titik berat ke serat atas
    cb: float                     # titik berat ke serat bawah


@dataclass(frozen=True)
class Section:
    dims: Dims
    outer: np.ndarray             # tertutup; x = 0 di as, y = 0 di muka atas dek
    inner: np.ndarray             # tanpa titik bila solid
    props: SectionProps

    @property
    def solid(self) -> bool:
        return not len(self.inner)

    @property
    def rings(self) -> list[np.ndarray]:
        """Garis luar, lalu garis rongganya bila ada."""
        return [self.outer] if self.solid else [self.outer, self.inner]

    def problems(self) -> list[str]:
        if self.dims.top + self.dims.bottom >= self.dims.depth:
            return ["Pelat atas dan bawah lebih tebal dari tinggi penampang."]
        return check_polygon_validity(self.outer, self.inner)


def base_dims(base) -> Dims:
    """Empat dimensi bentuk dasar, untuk kedua model penampang."""
    if isinstance(base, PSCBox1Cell):
        slope = base.BO2 / base.HO3 if base.HO3 > 0 else 0.0
        outer = base.BO3 + slope * (base.HI4 + base.HI5)     # muka luar web setinggi BI3
        return Dims(base.H, base.HI1, base.HI5, (outer - base.BI3) * math.cos(math.atan(slope)))
    return Dims(base.depth, base.t1, base.t2, base.t3)


def parabola(pier: float, tip: float, order: float, distance: float, start: float, end: float) -> float:
    """Konstan sampai ``start`` dari as pier, lalu parabola yang mendatar di ujung lengan ``end``."""
    if distance <= start or end <= start:
        return pier
    ratio = max(0.0, (end - distance) / (end - start))
    return tip + (pier - tip) * ratio ** order


def arm_dims(pier: MainPier, distance: float, index: int, ratio: float,
             arm_length: float | None = None) -> Dims:
    """Dimensi pada jarak ``distance`` dari as pier.

    ``index`` dan ``ratio`` (0 di sisi pier, 1 di sisi ujung) menunjuk letaknya di dalam
    segmen, karena tebal boleh berbeda di kedua sisi sambungan.
    """
    p = pier.profile
    end = pier.arm_length if arm_length is None else arm_length
    start = pier.core_length / 2 if p.constant_length is None else p.constant_length
    return Dims(
        depth=parabola(p.depth_pier, p.depth_tip, p.depth_order, distance, start, end),
        top=p.top.at(distance, index, ratio),
        bottom=parabola(p.bottom_pier, p.bottom_tip, p.bottom_order, distance, start, end),
        web=p.web.at(distance, index, ratio),
    )


#: Nomor untuk lengan yang belum dibagi: tebal per segmen memakai nilai "segmen lain".
UNDIVIDED = 10 ** 6


def tip_dims(pier: MainPier, arm_length: float | None = None) -> Dims:
    arm = pier.arm_length if arm_length is None else arm_length
    return arm_dims(pier, arm, len(pier.segments) or UNDIVIDED, 1.0, arm)


def crossfall(project: Project, station: float) -> tuple[float, float]:
    """Kemiringan melintang (kiri, kanan) dalam %; linier di antara titik, konstan di luarnya."""
    pts = sorted(project.alignment.crossfall, key=lambda p: p.station)
    if not pts:
        return 0.0, 0.0
    s = [p.station for p in pts]
    return (float(np.interp(station, s, [p.left for p in pts])),
            float(np.interp(station, s, [p.right for p in pts])))


def web_face(ring: np.ndarray, depth: float) -> float:
    """y muka web kanan pada ``depth`` dari muka atas, dari sisi poligon yang paling tinggi.

    Garisnya diteruskan sampai ke dalam pelat, jadi haunch tidak ikut terbaca sebagai web."""
    a, b = ring[:-1], ring[1:]
    k = int(np.argmax(np.where((a[:, 0] > 0) & (b[:, 0] > 0), np.abs(b[:, 1] - a[:, 1]), -1.0)))
    (x0, z0), (x1, z1) = a[k], b[k]
    return float(x0 + (x1 - x0) * (-depth - z0) / (z1 - z0))


class SectionBuilder:
    """Membuat penampang dari dimensi dan kemiringan; hasil yang sama tidak dihitung dua kali."""

    def __init__(self, project: Project):
        self.project = project
        self.base = project.section.base()
        self._base = base_dims(self.base)
        self._cache: dict[tuple, Section] = {}

    def base_section(self) -> Section:
        """Bentuk dasar apa adanya, tanpa superelevasi."""
        return self._build(self._base, (0.0, 0.0))

    @property
    def deck_width(self) -> float:
        """Lebar pelat atas; sama di sepanjang dek."""
        across = self.base_section().outer[:, 0]
        return round(float(across.max() - across.min()), 9)

    def flat(self, dims: Dims, solid: bool = False) -> Section:
        """Penampang dengan dimensi ini, tanpa superelevasi."""
        return self._build(dims, (0.0, 0.0), solid)

    def build(self, dims: Dims, station: float, solid: bool = False) -> Section:
        return self._build(dims, crossfall(self.project, station), solid)

    def _build(self, dims: Dims, fall: tuple[float, float], solid: bool = False) -> Section:
        key = (solid, *(round(v, 9) for v in (*dims.values(), *fall)))
        if key not in self._cache:
            b = self._base
            var = ParametricVariation(d_depth=dims.depth - b.depth, d_t1=dims.top - b.top,
                                      d_t2=dims.bottom - b.bottom, d_t3=dims.web - b.web)
            outer, inner = build_rings(self.base, var, grad_left=fall[0], grad_right=fall[1])
            if solid:
                inner = np.empty((0, 2))
            g = polygon_geometric_properties(outer, inner)
            self._cache[key] = Section(dims, outer, inner, SectionProps(
                area=float(g["area"]), inertia=float(g["ixx_c"]),
                ct=-float(g["cy"]), cb=dims.depth + float(g["cy"])))
        return self._cache[key]


class DeckSections:
    """Penampang di stasiun mana pun sepanjang dek."""

    def __init__(self, project: Project, layout: Layout | None = None):
        self.project = project
        self.layout = layout or build_layout(project)
        self.builder = SectionBuilder(project)

    @cached_property
    def solids(self) -> list[SolidZone]:
        return solid_zones(self.project, self.layout)

    def is_solid(self, station: float, side: str = "after") -> bool:
        if side == "before":
            return any(z.start + TOL < station <= z.end + TOL for z in self.solids)
        return any(z.start - TOL <= station < z.end - TOL for z in self.solids)

    def cuts(self, start: float, end: float) -> list[float]:
        """``start`` dan ``end``, dengan batas solid di antaranya. Di sana luasnya melompat."""
        edges = {s for z in self.solids for s in (z.start, z.end) if start + TOL < s < end - TOL}
        return [start, *sorted(edges), end]

    def at(self, station: float, side: str = "after") -> Section:
        """Di sambungan dan di batas solid, ``side`` memilih sisi sebelum (``before``) atau sesudahnya (``after``)."""
        hits = [b for b in self.layout.blocks if b.start - TOL <= station <= b.end + TOL]
        if not hits:
            raise ValueError(f"stasiun {station:g} tidak berada di dek")
        return self.in_block(hits[0] if side == "before" else hits[-1], station, side)

    def in_block(self, block: Block, station: float, side: str = "after") -> Section:
        """``side`` hanya berarti di tengah ruas; di kedua ujungnya yang dibaca selalu sisi dalam ruas itu."""
        side = "after" if station <= block.start + TOL else "before" if station >= block.end - TOL else side
        return self.builder.build(self.dims_in_block(block, station), station, self.is_solid(station, side))

    def hollow(self, station: float, side: str = "after") -> Section:
        """Seperti :meth:`at`, dengan rongganya juga di bagian solid: untuk letak web."""
        found = self.at(station, side)
        return self.builder.build(found.dims, station) if found.solid else found

    def dims_in_block(self, block: Block, station: float) -> Dims:
        ratio = (station - block.start) / block.length
        if block.pier is not None:
            pier = self.project.piers[block.pier]
            outward = {"DS": 1 - ratio, "US": ratio, None: 0.0}[block.side]    # inti: sisi pier
            index = UNDIVIDED if block.kind == "arm" else block.index
            return arm_dims(pier, abs(station - pier.station), index, outward, self.layout.arms.get(block.pier))
        if block.kind == "sgcw":
            return self._sgcw(block.span, station)
        left, right = self.project.piers[block.span], self.project.piers[block.span + 1]
        first = self._tip(block.span) if isinstance(left, MainPier) else self._sgcw(block.span, block.start)
        last = self._tip(block.span + 1) if isinstance(right, MainPier) else self._sgcw(block.span, block.end)
        return first.mix(last, ratio)

    def _tip(self, pier: int) -> Dims:
        return tip_dims(self.project.piers[pier], self.layout.arms.get(pier))

    def _sgcw(self, span: int, station: float) -> Dims:
        first = isinstance(self.project.piers[span + 1], MainPier)                  # bentang samping pertama
        tip = self._tip(span + 1 if first else span)
        d = station - self.layout.deck_start if first else self.layout.deck_end - station
        s = self.project.spans[span]
        own = {name: rule.at(max(d, 0.0)) for name, rule in
               (("web", s.sgcw_web), ("top", s.sgcw_top), ("bottom", s.sgcw_bottom)) if rule}
        return replace(tip, **own)
