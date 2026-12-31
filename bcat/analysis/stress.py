"""Tegangan elastis di satu potongan box dari gaya dalamnya, tanpa retak.

Menerima bentuk box apa saja, jadi lebar web atau tebal pelat lain bisa dicoba dengan gaya yang sama. Cara hitungnya
mengikuti MIDAS Civil NX (PRD, H1), supaya hasilnya bisa dibandingkan langsung. Yang ditambahkan: titik web di lebih banyak
ketinggian, dan lebar web yang dikurangi ducting (AASHTO LRFD 2020 Ps. 5.9.2.3.3 dan C5.7.2.1).

Satuan kN dan m, tegangan MPa dengan tarik positif. Letak titik: x ke kanan gambar penampang, y ke atas, nol di as muka dek.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import NamedTuple

import numpy as np
import shapely

from bcat.box.section_model import SectionRoles
from bcat.box.section_properties import build_polygon
from bcat.box.section_sizes import measure
from bcat.fem.model import HeatStrip, Shape

LEVELS = 9                        # ketinggian di sepanjang web, selain titik berat dan as ducting
THINNEST = 0.01                   # m; sisa tebal web terkecil bila ducting menghabiskan lebarnya
#: Urutan tegangan di sumbu kedua dari belakang: lentur dan aksial, geser akibat V, geser akibat torsi.
NORMAL, SHEAR, TORSION = range(3)
CORNERS = ("tepi atas kiri", "tepi atas kanan", "tepi bawah kanan", "tepi bawah kiri")
#: Stress point yang juga ada di Civil NX: 1-4 di sudut box, 5-10 di web.
SHARED = 10


class Duct(NamedTuple):
    """Ducting satu tendon di potongan ini."""
    x: float
    y: float
    diameter: float               # m
    steel: float                  # luas baja tendonnya, m2


class Properties(NamedTuple):
    """Sifat penampang; angka atau larik yang bentuknya sama dengan dimensi depan gayanya."""
    area: np.ndarray | float
    x: np.ndarray | float         # titik berat
    y: np.ndarray | float
    iy: np.ndarray | float        # terhadap sumbu mendatar
    iz: np.ndarray | float        # terhadap sumbu tegak


@dataclass(frozen=True, eq=False)
class _Web:
    """Satu web di satu ketinggian."""
    level: float
    side: int                     # -1 kiri, 1 kanan
    face: float                   # x muka luarnya
    width: float                  # mendatar
    thickness: float              # tegak lurus as web
    ducts: float                  # jumlah diameter ducting yang lewat


def net_thickness(web: _Web, ducts: float) -> float:
    """Tebal web sesudah dikurangi ``ducts`` kali diameter ducting yang lewat."""
    return max(web.thickness - ducts * web.ducts, THINNEST)


class SectionCut:
    """Titik cek tegangan di satu potongan: keempat sudut, lalu web kiri dan kanan di setiap ketinggian.

    ``levels``: ketinggian titik web bila tidak memakai pembagian bawaan. ``coarse``: hanya di batas atas web, titik berat, dan
    batas bawah web, seperti tabel tegangan program analisis."""

    def __init__(self, shape: Shape, roles: SectionRoles, ducts: Sequence[Duct] = (), levels: Sequence[float] | None = None,
                 coarse: bool = False):
        def ring(points: np.ndarray) -> tuple:
            return tuple((float(x), float(y)) for x, y in points)

        self.shape, self.ducts = shape, tuple(ducts)
        self._poly = build_polygon(shape.outer, shape.inner)
        self.sizes = measure(ring(shape.outer), ring(shape.inner), roles)
        g = shape.properties
        self.gross = Properties(*(float(g[k]) for k in ("area", "cx", "cy", "ixx_c", "iyy_c")))
        if coarse:
            low, high = self._reach
            levels = (high, self.gross.y, low)
        self.webs = [] if shape.solid else [w for y in (self._levels() if levels is None else levels) for w in self._cut(y)]
        self.x = np.array([x for x, _ in self.sizes.corners] + [w.face for w in self.webs])
        self.y = np.array([y for _, y in self.sizes.corners] + [w.level for w in self.webs])

    @property
    def outline(self) -> shapely.Polygon:
        """Penampang dengan rongganya."""
        return self._poly

    # --- titik cek ---------------------------------------------------------------------------

    @property
    def _reach(self) -> tuple[float, float]:
        """Ketinggian terbawah dan teratas yang dicek di web."""
        low, high = (float(self._poly.bounds[1]) + z for z in self.sizes.shear_check)
        return low, high

    def _levels(self) -> list[float]:
        low, high = self._reach
        inside = [d.y for d in self.ducts if low < d.y < high]
        return sorted({round(y, 6) for y in (*np.linspace(low, high, LEVELS), min(max(self.gross.y, low), high), *inside)})

    @cached_property
    def numbers(self) -> tuple[int, ...]:
        """Nomor stress point setiap titik cek; di web, ganjil di kiri dan genap di kanan.

        1-10 sama dengan Civil NX: sudut box, lalu batas atas web, titik berat, dan batas bawah web. Dari 11 titik tambahan aplikasi
        ini, dari atas ke bawah: pembagian tinggi web, yang nomornya sama di semua potongan, lalu as ducting."""
        if not self.webs:
            return tuple(range(1, len(CORNERS) + 1))
        low, high = self._reach
        fixed = [high, min(max(self.gross.y, low), high), low, *np.linspace(high, low, LEVELS)[1:-1]]
        rank: dict[float, int] = {}
        for level in sorted({w.level for w in self.webs}, reverse=True):
            rank[level] = next((k for k, y in enumerate(fixed) if abs(y - level) < 1e-6), len(fixed) + sum(k >= len(fixed) for k in rank.values()))
        return (*range(1, len(CORNERS) + 1), *(len(CORNERS) + 1 + 2 * rank[w.level] + (w.side > 0) for w in self.webs))

    def _faces(self, level: float) -> list[tuple[float, float]]:
        """Kedua sisi setiap web pada satu ketinggian: ``(kiri, kanan)`` untuk web kiri lalu web kanan."""
        x0, _, x1, _ = self._poly.bounds
        found = self._poly.intersection(shapely.LineString([(x0 - 1, level), (x1 + 1, level)]))
        parts = sorted((p.bounds[0], p.bounds[2]) for p in getattr(found, "geoms", [found]) if p.length > 1e-9)
        if len(parts) == 1:                       # di atas atau di bawah rongga
            middle = sum(parts[0]) / 2
            parts = [(parts[0][0], middle), (middle, parts[0][1])]
        return [parts[0], parts[-1]] if parts else []

    @cached_property
    def _lean(self) -> tuple[float, float]:
        """Kemiringan web kiri dan kanan, dx/dy muka luarnya. Haunch di sisi dalam tidak ikut terbaca."""
        low, high = self._reach
        (left0, _), (_, right0) = self._faces(low)
        (left1, _), (_, right1) = self._faces(high)
        return (left1 - left0) / (high - low), (right1 - right0) / (high - low)

    def _cut(self, level: float) -> list[_Web]:
        out = []
        for side, lean, (a, b) in zip((-1, 1), self._lean, self._faces(level)):
            through = sum(d.diameter for d in self.ducts if abs(d.y - level) < d.diameter / 2 and a < d.x < b)
            out.append(_Web(level, side, a if side < 0 else b, b - a, (b - a) / math.hypot(1, lean), through))
        return out

    @property
    def overhangs(self) -> list[tuple[float, float]]:
        """Panjang dan tebal rata-rata sayap kiri dan kanan, dari muka luar web paling atas."""
        x0, y0, x1, y1 = self._poly.bounds
        out = []
        for a, b in ((x0, self.webs[-2].face), (self.webs[-1].face, x1)):
            if b - a > 1e-6:
                out.append((b - a, self._poly.intersection(shapely.box(a, y0, b, y1)).area / (b - a)))
        return out

    def place(self, point: int) -> str:
        """Letak satu titik cek untuk pengguna."""
        if point < len(CORNERS):
            return CORNERS[point]
        w = self.webs[point - len(CORNERS)]
        depth = f"{-w.level:.2f}".replace(".", ",")
        return f"web {'kiri' if w.side < 0 else 'kanan'}, {depth} m dari muka dek"

    # --- sifat penampang ----------------------------------------------------------------------

    def transformed(self, ratio: np.ndarray | float, bonded: np.ndarray | None = None) -> Properties:
        """Penampang kotor dikurangi semua lubang ducting, ditambah ``ratio`` kali baja tendonnya.

        ``ratio`` = modulus baja / modulus beton, ``bonded`` ``[..., ducting]`` = tendonnya sudah ditarik; kosong = semua."""
        if not self.ducts:
            return Properties(*(np.broadcast_to(v, np.shape(ratio)) for v in self.gross))
        x, y, diameter, steel = np.array(self.ducts).T
        added = np.asarray(ratio)[..., None] * steel * (1.0 if bonded is None else bonded) - math.pi * diameter ** 2 / 4
        g = self.gross
        area = g.area + added.sum(axis=-1)
        cx, cy = (g.area * g.x + added @ x) / area, (g.area * g.y + added @ y) / area
        return Properties(area, cx, cy, g.iy + g.area * g.y ** 2 + added @ y ** 2 - area * cy ** 2,
                          g.iz + g.area * g.x ** 2 + added @ x ** 2 - area * cx ** 2)

    def first_moment(self, level: float) -> float:
        """Q penampang kotor di atas satu ketinggian terhadap titik beratnya, m3."""
        x0, _, x1, y1 = self._poly.bounds
        above = self._poly.intersection(shapely.box(x0 - 1, level, x1 + 1, y1 + 1))
        return above.area * (above.centroid.y - self.gross.y)

    @cached_property
    def _flow(self) -> tuple[np.ndarray, np.ndarray]:
        """Setiap titik: Q/b penampang kotor akibat geser, dan 1/(2 A0 t) akibat torsi menurut tandanya di setiap web."""
        shear, cell = [0.0] * len(CORNERS), 2 * self.sizes.size[0] * self.sizes.size[1] * self.sizes.web
        for level in dict.fromkeys(w.level for w in self.webs):
            shear += [self.first_moment(level) / sum(w.width for w in self.webs if w.level == level)] * 2
        return np.array(shear), np.array([0.0] * len(CORNERS) + [w.side / cell for w in self.webs])

    # --- tegangan -------------------------------------------------------------------------------

    def stress(self, forces: np.ndarray, section: Properties) -> np.ndarray:
        """``[..., 3, titik]`` dari gaya ``[..., 6]`` berurutan :data:`~bcat.analysis.forces.COMPONENTS`.

        Hasilnya linier terhadap gaya, jadi tegangan beberapa beban bisa dijumlahkan dengan faktornya."""
        n, _, v, t, my, mz = (f[..., None] for f in np.moveaxis(np.asarray(forces, dtype=float), -1, 0))
        area, cx, cy, iy, iz = (np.asarray(p)[..., None] for p in section)
        shear, torsion = self._flow
        return np.stack((n / area - my * (self.y - cy) / iy - mz * (self.x - cx) / iz,
                         v * shear / iy, t * torsion), axis=-2) / 1000

    def plane(self, forces: np.ndarray, section: Properties) -> np.ndarray:
        """Bidang tegangan lentur dan aksial ``[..., 3]``: nilainya di asal, lalu perubahannya per m ke kanan dan ke atas, MPa."""
        n, _, _, _, my, mz = np.moveaxis(np.asarray(forces, dtype=float), -1, 0)
        area, cx, cy, iy, iz = section
        return np.stack((n / area + my * cy / iy + mz * cx / iz, -mz / iz, -my / iy), axis=-1) / 1000

    def self_equilibrating(self, strips: Sequence[HeatStrip], modulus: float, alpha: float, section: Properties) -> np.ndarray:
        """``[3, titik]``: tegangan swaimbang akibat gradien suhu, yang tidak ada di gaya dalamnya."""
        out = np.zeros((3, len(self.y)))
        out[NORMAL] = self.heated(strips, modulus, alpha, section, self.y)
        return out

    def heated(self, strips: Sequence[HeatStrip], modulus: float, alpha: float, section: Properties, y: np.ndarray) -> np.ndarray:
        """Tegangan swaimbang itu di ketinggian ``y``. Kedalaman diukur dari titik dek tertinggi, sama dengan Civil NX."""
        top = float(self._poly.bounds[3])
        force = moment = 0.0
        heat = np.zeros_like(y)
        for s in strips:
            total = s.at_top + s.at_bottom
            if total:
                f = modulus * 1000 * alpha * total / 2 * s.width * (s.bottom - s.top)
                force += f
                moment += f * (top - s.top - (s.bottom - s.top) / 3 * (s.at_top + 2 * s.at_bottom) / total - section.y)
        if strips:
            depths, values = zip(*((d, v) for s in strips for d, v in ((s.top, s.at_top), (s.bottom, s.at_bottom))))
            heat = np.interp(top - y, depths, values, right=0.0)
        return (force / section.area + moment * (y - section.y) / section.iy) / 1000 - modulus * alpha * heat

    def principal(self, stress: np.ndarray, ducts: float | None = None) -> np.ndarray:
        """Tegangan principal terbesar ``[..., titik web]`` (lingkaran Mohr, AASHTO Pers. C5.9.2.3.3-1).

        ``ducts``: bagian diameter ducting yang mengurangi tebal web, 1 sebelum dan 0,5 sesudah digrouting; tebalnya
        lalu diukur tegak lurus as web. Kosong: seperti Civil NX, tanpa pengurangan."""
        web = stress[..., len(CORNERS):]
        shear, torsion = web[..., SHEAR, :], web[..., TORSION, :]
        if ducts is not None:
            left = np.array([net_thickness(w, ducts) for w in self.webs])
            shear = shear * np.array([w.width for w in self.webs]) / left
            torsion = torsion * self.sizes.web / left
        half = web[..., NORMAL, :] / 2
        return half + np.hypot(half, shear + torsion)

    def web_shortage(self, stress: np.ndarray, limit: np.ndarray, ducts: float) -> float:
        """Tambahan tebal web supaya principal tarik tidak melewati batasnya, m. Negatif = masih bisa ditipiskan.

        ``stress`` ``[sebab, 3, titik]``, ``limit`` ``[sebab]``. Gaya dalamnya dianggap tetap, jadi tegangan gesernya
        berbanding terbalik dengan tebal web. Tak hingga bila tarikan lenturnya saja sudah melewati batas."""
        web, bound = stress[..., len(CORNERS):], np.asarray(limit, dtype=float)[:, None]
        flow = np.abs(web[..., SHEAR, :] * np.array([w.width for w in self.webs]) + web[..., TORSION, :] * self.sizes.web)
        room = bound * (bound - web[..., NORMAL, :])              # kuadrat tegangan geser yang masih boleh
        left = np.where(room > 0, flow / np.sqrt(np.where(room > 0, room, 1.0)), np.inf)
        return float((left + np.array([ducts * w.ducts - w.thickness for w in self.webs])).max())
