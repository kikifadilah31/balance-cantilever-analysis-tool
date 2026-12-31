"""Bagian gambar yang dipakai beberapa kelompok: dek dari samping dan dari atas, penampang, dan data sumbernya."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
from ezdxf.enums import TextEntityAlignment as Align

from bcat.drawing.geometry import BridgeGeometry, DeckBlock, Joint
from bcat.drawing.plates.board import SMALL, View, text_width
from bcat.drawing.sheets import BLOCK_LAYER
from bcat.project.model import DeadLoads, MainPier, Project
from bcat.rebar.segments import RebarDesign
from bcat.segmentation.check import ArmCheck
from bcat.segmentation.issues import num
from bcat.segmentation.profile import Section
from bcat.segmentation.sgcw import SgcwRow, sgcw_name
from bcat.stages.plan import Schedule
from bcat.stages.state import StageState


@dataclass(frozen=True)
class Source:
    """Yang digambar. Semuanya dari hitungan aplikasi; di sini tidak ada yang dihitung ulang."""
    geometry: BridgeGeometry
    arms: Mapping[str, ArmCheck]                  # per ID pier utama
    sgcw: Mapping[int, Sequence[SgcwRow]]         # per bentang
    schedule: Schedule
    states: Sequence[StageState] = ()
    rebar: RebarDesign | None = None              # kosong bila belum dihitung
    forces: Mapping[str, float] = field(default_factory=dict)

    @property
    def project(self) -> Project:
        return self.geometry.project


def block_label(part: DeckBlock) -> str:
    b = part.block
    return {"segment": f"SG{b.index:02d}", "closure": "CL", "sgcw": sgcw_name(b.index), "core": "SGPT", "end": "SGPT"}[b.kind]


def side_mark(side: str) -> str:
    return {"DS": "DS (stasiun turun)", "US": "US (stasiun naik)"}[side]


# --- dari samping ------------------------------------------------------------------------------------

def deck_elevation(v: View, blocks: Sequence[DeckBlock], voids: bool = True, layer: str = "") -> None:
    """Potongan di as box: mendatar stasiun, tegak elevasi."""
    for b in blocks:
        s, top, low = b.stations, b.at_axis(False), b.at_axis(True)
        v.poly([*zip(s, top), *reversed(list(zip(s, low)))], layer or BLOCK_LAYER[b.block.kind], close=True)
        if not voids:
            continue
        for part in b.parts:
            at = slice(part.first, part.last + 1)
            if part.solid:
                v.fill([*zip(s[at], top[at]), *reversed(list(zip(s[at], low[at])))], "BC_SOLID", "ANSI31")
                continue
            ceiling, floor = (b.void_at_axis(part, under) for under in (False, True))
            v.poly(zip(s[at], ceiling), "BC_RONGGA")
            v.poly(zip(s[at], floor), "BC_RONGGA")
            for k, inside in ((0, part.first > 0), (-1, part.last < len(s) - 1)):
                if inside:                        # rongganya berhenti di batas solid
                    v.line((s[at][k], floor[k]), (s[at][k], ceiling[k]), "BC_RONGGA")


def pier_elevation(v: View, g: BridgeGeometry, only: int | None = None, down_to: float | None = None) -> None:
    """Kolom, pierhead, dan bearing. ``down_to``: elevasi garis potongnya; kosong = sampai dasar."""
    for p in g.prisms:
        if only is not None and p.pier != only:
            continue
        (a, b), (low, up) = p.stations, p.z
        cut = down_to is not None and low < down_to
        low = max(low, down_to) if cut else low
        if up <= low:
            continue
        v.poly([(a, low), (a, up), (b, up), (b, low)], "BC_PIER", close=not cut)
        if p.wall:
            for x in (a + p.wall, b - p.wall):
                v.line((x, low), (x, up), "BC_RONGGA")
        if cut:
            break_line(v, a, b, low)
    for pier, station, bottom, top in g.bearings:
        if only is None or pier == only:
            v.line((station, bottom[2]), (station, top[2]), "BC_BEARING")


def break_line(v: View, a: float, b: float, y: float) -> None:
    """Garis potong bergerigi."""
    d, m = v.paper(1.2), (a + b) / 2
    v.poly([(a - d, y), (m - d, y), (m - d / 2, y + d), (m + d / 2, y - d), (m + d, y), (b + d, y)], "BC_KOP")


def level_mark(v: View, x: float, y: float, side: int = 1, text: str = "") -> None:
    """Tanda elevasi: segitiga di garisnya, angkanya di sebelahnya."""
    d = v.paper(1.3)
    v.poly([(x, y), (x - d, y + d * 1.3), (x + d, y + d * 1.3)], "BC_KOP", close=True)
    v.text(text or f"El. {level(y)}", (x + side * 1.6 * d, y + d * 0.9), SMALL, Align.MIDDLE_LEFT if side > 0 else Align.MIDDLE_RIGHT)


def level(y: float) -> str:
    return f"{'+' if y > -5e-4 else '-'}{abs(y):.3f}".replace(".", ",")


def fixed(value: float, digits: int = 0) -> str:
    """Angka tabel: desimalnya tetap, ribuan dipisah spasi."""
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def station(s: float) -> str:
    """``0+123,456``."""
    mark, s = ("-" if s < -5e-4 else ""), abs(s)
    whole, rest = divmod(round(s, 3), 1000)
    return f"{mark}{int(whole)}+{rest:07.3f}".replace(".", ",")


def pier_axes(v: View, g: BridgeGeometry, high: float, low: float, only: int | None = None) -> None:
    """As pier dengan balonnya di ``high``."""
    for i, p in enumerate(g.project.piers):
        if only in (None, i):
            v.line((p.station, high), (p.station, low), "BC_AS")
            v.balloon(p.id, (p.station, high + v.paper(4)))


# --- penampang ----------------------------------------------------------------------------------------

def outline(v: View, s: Section, at: tuple[float, float] = (0.0, 0.0)) -> None:
    for ring, layer in zip(s.rings, ("BC_SEGMEN", "BC_RONGGA")):
        points = ring[:-1] if np.allclose(ring[0], ring[-1]) else ring
        v.poly(points + np.asarray(at), layer, close=True)
    if s.solid:
        v.fill(s.outer[:-1] + np.asarray(at), "BC_SOLID", "ANSI31")


def soffit(s: Section) -> tuple[float, float]:
    """Kedua tepi sisi bawah box."""
    low = s.outer[:, 1].min()
    x = s.outer[s.outer[:, 1] < low + 2e-3, 0]
    return float(x.min()), float(x.max())


def section_box(s: Section) -> tuple[float, float, float, float]:
    x, y = s.outer[:, 0], s.outer[:, 1]
    return float(x.min()), float(y.min()), float(x.max()), float(y.max())


def section_dimensions(v: View, s: Section, at: tuple[float, float] = (0.0, 0.0), full: bool = False, clear: float = 0.0) -> None:
    """Lebar dan tinggi di luar gambarnya, tebal pelat di sampingnya. ``full``: juga kantilever dan lebar sisi bawah.
    ``clear``: jarak tambahan di sampingnya, m, bila ada barrier di luar tepi dek."""
    dx, dy = at
    x0, y0, x1, y1 = section_box(s)
    d, gap = s.dims, v.paper(6)
    left, right = (s.outer[np.argmin(s.outer[:, 0])] if k < 0 else s.outer[np.argmax(s.outer[:, 0])] for k in (-1, 1))
    v.dimension((dx + x0, dy + float(left[1])), (dx + x1, dy + float(right[1])), (dx, dy + y1 + gap * (2 if full else 1)))
    beside = dx + x1                              # garis bantunya tidak melintasi penampang
    v.dimension((beside, dy), (beside, dy - d.depth), (beside + clear + gap * (1.0 if s.solid else 1.9), dy), 90)
    a, b = soffit(s)
    if full:
        v.dimension((dx + a, dy + y0), (dx + b, dy + y0), (dx, dy + y0 - gap))
        v.chain([dx + x0, dx, dx + x1], dy + y1 + gap, dy + y1)
    if not s.solid:
        v.dimension((beside, dy), (beside, dy - d.top), (beside + clear + gap, dy), 90)
        v.dimension((beside, dy - d.depth + d.bottom), (beside, dy - d.depth), (beside + clear + gap, dy), 90)
        web(v, s, at)


def web(v: View, s: Section, at: tuple[float, float]) -> None:
    """Tebal web dengan garis penunjuk ke webnya."""
    x0, y0, x1, y1 = section_box(s)
    y = (y0 + y1) / 2
    outer = _crossing(s.outer, y)
    inner = _crossing(s.inner, y)
    if len(outer) < 2 or len(inner) < 2:
        return
    for a, b, side in ((outer[0], inner[0], -1), (outer[-1], inner[-1], 1)):
        text, x = f"web {num(1000 * s.dims.web, 0)}", a + side * v.paper(3)
        v.line((at[0] + (a + b) / 2, at[1] + y), (at[0] + x, at[1] + y), "BC_KOP")
        v.text(text, (at[0] + x + side * v.paper(0.8), at[1] + y), SMALL, Align.MIDDLE_LEFT if side > 0 else Align.MIDDLE_RIGHT)


def _crossing(ring: np.ndarray, y: float) -> list[float]:
    """Semua x tempat garis tertutup itu memotong ketinggian ``y``, dari kiri."""
    out = []
    for (xa, ya), (xb, yb) in zip(ring, np.roll(ring, -1, axis=0)):
        if (ya - y) * (yb - y) < 0:
            out.append(float(xa + (xb - xa) * (y - ya) / (yb - ya)))
    return sorted(out)


def furniture(v: View, s: Section, dead: DeadLoads | None, at: tuple[float, float] = (0.0, 0.0)) -> None:
    """Barrier tepi dan aspal di atas penampang, bila bebannya diisi."""
    if dead is None:
        return
    x0, _, x1, _ = section_box(s)

    def top(x: float) -> float:
        hits = [ya + (yb - ya) * (x - xa) / (xb - xa) for (xa, ya), (xb, yb) in zip(s.outer, np.roll(s.outer, -1, axis=0))
                if abs(xb - xa) > 1e-9 and min(xa, xb) - 1e-9 <= x <= max(xa, xb) + 1e-9]
        return max(hits, default=0.0)

    if dead.asphalt_thickness > 0:
        half = min(dead.asphalt_width / 2, x1, -x0)
        xs = sorted({-half, half, 0.0})
        under = [(at[0] + x, at[1] + top(x)) for x in xs]
        v.fill([*under, *((x, y + dead.asphalt_thickness) for x, y in reversed(under))], "BC_SOLID")
        v.poly([*under, *((x, y + dead.asphalt_thickness) for x, y in reversed(under))], "BC_SAMBUNGAN", close=True)
    if dead.edge:
        for sign in dead.edge.signs:              # y positif = kiri melihat ke stasiun naik = kanan di gambar penampang
            edge = x1 if sign > 0 else x0
            v.poly([(at[0] + edge - math.copysign(1.0, edge) * inward, at[1] + top(edge) + up) for inward, up in dead.edge.outline],
                   "BC_PIER", close=True)


@dataclass(frozen=True)
class Same:
    """Sambungan yang penampangnya sama."""
    section: Section
    joints: tuple[Joint, ...]

    @property
    def names(self) -> list[str]:
        return list(dict.fromkeys(j.name for j in self.joints))

    @property
    def stations(self) -> str:
        return "Sta. " + "; ".join(fixed(j.station, 3) for j in self.joints)


def same_sections(joints: Sequence[Joint]) -> list[Same]:
    """Penampang yang sama, termasuk kemiringan deknya, digabung. Urutannya menurut stasiun pertama."""
    found: dict[tuple, list[Joint]] = {}
    for j in joints:
        found.setdefault((j.section.solid, j.section.outer.round(4).tobytes(), j.section.inner.round(4).tobytes()), []).append(j)
    return [Same(group[0].section, tuple(group)) for group in found.values()]


def main_piers(p: Project) -> list[tuple[int, MainPier]]:
    return [(i, x) for i, x in enumerate(p.piers) if isinstance(x, MainPier)]


def label_height(text: str, room: float, most: float = 2.0) -> float:
    """Tinggi huruf supaya muat di ``room`` mm kertas."""
    return max(1.0, min(most, most * room / max(text_width(text, most), 1e-6)))
