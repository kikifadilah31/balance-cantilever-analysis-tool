"""Letak semua tendon di dek, dihitung dari segmen angkurnya.

Data proyek hanya menyebut nama segmen. Di sini setiap pasang menjadi tendon kiri dan
kanan dengan nama, group beban, stasiun kedua ujung, dan lintasannya, jadi panjang segmen
boleh berubah tanpa mengubah data tendon.

``y`` negatif = kiri, menurut gambar penampang (lihat :class:`bcat.project.model.CrossfallPoint`).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, TypeVar

import numpy as np

from bcat.project.model import (DECK_END, SGCW, CantileverTendon, MainPier, Project, SpanTendon, Stressing, segment_index,
                                segment_name)
from bcat.segmentation.issues import Issue, error, joined, num, warning
from bcat.segmentation.layout import TOL, Layout
from bcat.segmentation.profile import DeckSections, crossfall
from bcat.segmentation.sgcw import sgcw_blocks

_Pair = TypeVar("_Pair", CantileverTendon, SpanTendon)
SIDES: tuple[tuple[Literal["L", "R"], int], ...] = (("L", -1), ("R", 1))


@dataclass(frozen=True)
class DeckTendon:
    name: str                     # B1_P02_T07_L_SG05, B1_S02_B03_R
    label: str                    # nama pasangannya untuk pesan: P2 T07 SG05, S02 B03
    group: str                    # group beban prategang
    kind: Literal["cantilever", "bottom", "top"]
    side: Literal["L", "R"]
    start: float                  # stasiun angkur
    straight: tuple[float, float]     # bagian lurus, di antara kedua belokan
    end: float
    y: float                      # ducting, bertanda
    depth: float                  # as ducting dari muka pelatnya
    anchors: tuple[tuple[float, float], tuple[float, float]]    # (y, depth) di start dan end
    radius: float
    stressing: Stressing = "both"

    @property
    def curved(self) -> bool:
        return any(a != (self.y, self.depth) for a in self.anchors)


@dataclass
class TendonPlan:
    tendons: list[DeckTendon] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(i.level == "error" for i in self.issues)

    @property
    def groups(self) -> list[str]:
        return list(dict.fromkeys(t.group for t in self.tendons))


# --- letak -------------------------------------------------------------------------

#: Panjang paling pendek untuk berbelok ke angkur yang jaraknya diisi bebas, m.
BEND = 2.0
#: Stasiun angkur, dan stasiun tempat bagian lurusnya mulai. Sama = tendon lurus sampai angkurnya.
End = tuple[float, float]


def _pair(row: CantileverTendon | SpanTendon, name: str, suffix: str, label: str, group: str, kind,
          first: End, last: End) -> list[DeckTendon]:
    """Kedua sisi satu pasang."""
    (start, a), (end, b) = first, last
    out = []
    for side, sign in SIDES:
        duct, anchor = (sign * row.y, row.z), (sign * row.anchor[0], row.anchor[1])
        out.append(DeckTendon(
            f"{name}_{side}{suffix}", label, group, kind, side, start, (a, b), end, *duct,
            (duct if start == a else anchor, duct if end == b else anchor), row.radius, row.stressing))
    return out


def _cantilever(project: Project, i: int, blocks: dict, out: TendonPlan) -> None:
    pier, b = project.piers[i], f"B{project.info.bridge_number}"
    for n, row in enumerate(pier.cantilever, 1):
        index, label = segment_index(row.segment), f"{pier.id} T{n:02d} {row.segment}"
        ds, us = blocks.get((i, "DS", index)), blocks.get((i, "US", index))
        if index == 0 and ds is None:             # pier table tanpa ujung: angkur di muka inti
            core = blocks[i, None, 0]
            first, last = (core.start, core.start), (core.end, core.end)
        elif ds is None:
            out.issues.append(error(label, f"{row.segment} tidak ada di {pier.id}."))
            continue
        else:
            first, last = (ds.start, ds.end), (us.end, us.start)
        out.tendons += _pair(row, f"{b}_{pier.code}_T{n:02d}", f"_{row.segment}", label,
                             f"{b}_{pier.code}_PT_{row.segment}", "cantilever", first, last)


def deck_end_anchor(layout: Layout, span: int, left: bool, target: str, offset: float) -> End | str:
    """Angkur di sisi pier transisi satu bentang samping, atau sebabnya tidak bisa. ``left``: ujung dek di stasiun kecil.

    Di segmen SGCW tendon berbelok di dalam segmen itu. Dari jarak ``offset``, belokannya selesai di batas ruas pertama yang
    paling sedikit :data:`BEND` dari angkurnya."""
    parts = sgcw_blocks(layout, span)
    ways = [(b.start, b.end) if left else (b.end, b.start) for b in parts]
    if target != DECK_END:
        k = int(target.removeprefix(SGCW)) if target.startswith(SGCW) else 0
        if not k:
            return f"harus di ujung dek atau di segmen SGCW; tidak ada {target} di sisi itu."
        if parts and not parts[0].index:
            return f"di {target}, padahal SGCW-nya tidak dibagi. Pilih ujung dek, lalu isi jaraknya."
        return ways[k - 1] if k <= len(ways) else f"di {target}, padahal SGCW-nya hanya {len(ways)} segmen."
    edge = layout.deck_start if left else layout.deck_end
    if not offset:
        return edge, edge
    at = round(edge + offset if left else edge - offset, 9)
    if parts and abs(at - edge) < abs(ways[-1][1] - edge) - TOL:
        ends = sorted((b.end if left else b.start for b in layout.blocks), key=lambda s: abs(s - edge))
        return at, next(s for s in ends if abs(s - edge) >= offset + BEND - TOL)
    return f"berjarak {num(offset)} m dari ujung dek, melewati SGCW {num(sum(b.length for b in parts))} m."


def _span(project: Project, i: int, layout: Layout, blocks: dict, out: TendonPlan) -> None:
    b, name = f"B{project.info.bridge_number}", f"S{i + 1:02d}"
    count = {"bottom": 0, "top": 0}
    for row in project.spans[i].tendons:
        count[row.slab] += 1
        code = f"{'B' if row.slab == 'bottom' else 'T'}{count[row.slab]:02d}"
        ends: list[End] = []
        for pier, side, target in ((i, "US", row.start), (i + 1, "DS", row.end)):
            data = project.piers[pier]
            if not isinstance(data, MainPier):
                found = deck_end_anchor(layout, i, side == "US", target, row.offset)
                if isinstance(found, str):
                    out.issues.append(error(f"{name} {code}", f"Ujung di {data.id} {found}"))
                else:
                    ends.append(found)
            elif target == DECK_END or target.startswith(SGCW):
                out.issues.append(error(f"{name} {code}", f"Pilih segmen angkur di {data.id}; "
                                                          f"{'ujung dek' if target == DECK_END else target} tidak ada di sisi itu."))
            elif (pier, side, segment_index(target)) not in blocks:
                out.issues.append(error(f"{name} {code}", f"{target} tidak ada di {data.id}."))
            else:
                block = blocks[pier, side, segment_index(target)]
                ends.append((block.start, block.end) if side == "US" else (block.end, block.start))
        if len(ends) == 2:
            out.tendons += _pair(row, f"{b}_{name}_{code}", "", f"{name} {code}", f"{b}_PT_{name}",
                                 row.slab, *ends)


def build_plan(project: Project, layout: Layout) -> TendonPlan:
    """Semua tendon: per pier, lalu per bentang. Tata letak harus sudah benar."""
    out = TendonPlan()
    if not layout.ready:
        return out
    blocks = {(k.pier, k.side, k.index): k for k in layout.blocks if k.pier is not None}
    for i, pier in enumerate(project.piers):
        if isinstance(pier, MainPier):
            _cantilever(project, i, blocks, out)
    for i in range(len(project.spans)):
        _span(project, i, layout, blocks, out)
    return out


def unanchored(pier: MainPier) -> list[Issue]:
    """Segmen yang tidak mengangkur tendon: di construction stage, traveller maju tanpa stressing sesudah segmen itu dicor.

    Pier table tidak ikut, karena berdiri di atas pier dan boleh tanpa tendon sendiri.
    """
    if pier.segments and not pier.cantilever:
        return [warning(pier.id, "Belum ada tendon kantilever, jadi tidak ada stage stressing.")]
    used = {row.segment for row in pier.cantilever}
    names = [n for n in map(segment_name, range(1, len(pier.segments) + 1)) if n not in used]
    if not names:
        return []
    if len(names) > 6:
        names[5:] = [f"{len(names) - 5} segmen lain"]
    return [warning(pier.id, f"{joined(names)} belum punya tendon, jadi tidak ada stage stressing sesudah dicor.")]


def keep_stressing(old: Sequence[_Pair], new: Sequence[_Pair]) -> list[_Pair]:
    """``new`` dengan ujung tarik menurut susunan ``old``. Tendon tambahannya meneruskan pola berselang-seling yang ada."""
    ends: list[Stressing] = [t.stressing for t in old]
    while ends and len(ends) < len(new):
        ends.append(ends[-2] if len(ends) > 1 else ends[-1])
    return [t.model_copy(update={"stressing": end}) for t, end in zip(new, ends or [t.stressing for t in new])]


def anchor_names(project: Project, pier: int) -> list[str]:
    """Pilihan segmen angkur di satu pier utama."""
    return [segment_name(i) for i in range(len(project.piers[pier].segments) + 1)]


# --- lintasan ------------------------------------------------------------------------

class DeckSurface:
    """Muka dek dan sisi bawah box, linier di antara ``stations`` seperti elemen modelnya."""

    def __init__(self, project: Project, sections: DeckSections, stations: list[float]):
        self.stations = np.asarray(stations, dtype=float)
        falls = np.array([crossfall(project, s) for s in stations])
        self._left, self._right = falls[:, 0] / 100, falls[:, 1] / 100
        self._depth = np.array([sections.at(s).dims.depth for s in stations])

    def level(self, kind: str, stations, y):
        """Elevasi muka pelat terhadap muka dek di as box."""
        s, y = np.asarray(stations, dtype=float), np.asarray(y, dtype=float)
        if kind == "bottom":
            return -np.interp(s, self.stations, self._depth)
        fall = np.where(y < 0, np.interp(s, self.stations, self._left), np.interp(s, self.stations, self._right))
        return np.abs(y) * fall


#: Jarak titik di belokan ke angkur, m. Busur yang pendek mendapat paling sedikit :data:`ARC_POINTS` titik, selama jaraknya
#: tidak di bawah :data:`FINEST`.
SPACING, ARC_POINTS, FINEST = 0.5, 4, 0.1


@dataclass(frozen=True)
class Bend:
    """Belokan dari bagian lurus ducting ke satu angkur: busur yang menyinggung ducting, lalu garis lurus ke angkurnya."""
    corner: float                 # stasiun tempat bagian lurus ducting berakhir
    toward: int                   # arah angkurnya: -1 ke stasiun kecil, 1 ke stasiun besar
    length: float                 # mendatar, dari ``corner`` ke angkur
    offset: float                 # simpangan angkur dari ducting, bertanda
    radius: float                 # dikecilkan bila busur yang diminta tidak muat sebelum angkur
    angle: float                  # sudut belok, rad

    @classmethod
    def between(cls, corner: float, end: float, offset: float, radius: float) -> Bend:
        length, rise = abs(end - corner), abs(offset)
        if length <= TOL or not rise:
            return cls(corner, 1, length, 0.0, radius, 0.0)
        fit = min(radius, (length ** 2 + rise ** 2) / (2 * rise))          # paling besar: busurnya tepat sampai angkur
        angle = math.asin(min(1.0, fit / math.hypot(length, fit - rise))) - math.atan2(fit - rise, length)
        return cls(corner, 1 if end > corner else -1, length, offset, fit, angle)

    def at(self, x: np.ndarray) -> np.ndarray:
        """Simpangan dari ducting di stasiun ``x``; nol di luar belokannya."""
        if not self.offset:
            return np.zeros(len(x))
        away = np.clip((x - self.corner) * self.toward, 0.0, self.length)
        arc = self.radius * math.sin(self.angle)
        rise = np.where(away <= arc, self.radius - np.sqrt(self.radius ** 2 - np.minimum(away, arc) ** 2),
                        abs(self.offset) - math.tan(self.angle) * (self.length - away))
        return math.copysign(1.0, self.offset) * rise


def bends(t: DeckTendon, k: int) -> tuple[Bend, Bend]:
    """Kedua belokan y (``k`` = 0) atau kedalaman (``k`` = 1)."""
    duct = (t.y, t.depth)[k]
    first, last = ((corner, end, anchor[k] - duct) for corner, end, anchor in zip(t.straight, (t.start, t.end), t.anchors))
    return Bend.between(*first, t.radius), Bend.between(*last, t.radius)


def duct_at(t: DeckTendon, k: int, x: np.ndarray) -> np.ndarray:
    """y (``k`` = 0) atau kedalaman (``k`` = 1) as ducting di stasiun ``x``, tepat di busurnya."""
    return (t.y, t.depth)[k] + sum(b.at(x) for b in bends(t, k))


def _stations(t: DeckTendon, grid: np.ndarray) -> np.ndarray:
    """Stasiun titik lintasan: setiap node, dan titik berjarak sama di kedua belokan.

    Program analisis menghubungkan titik-titik ini dengan spline. Spline itu hanya mengikuti busurnya bila titiknya tepat di
    busur dan jaraknya teratur; bila tidak, lintasannya bergelombang dan gesekannya terhitung berlebih."""
    nodes = grid[(grid >= t.start - TOL) & (grid <= t.end + TOL)]
    if not t.curved:
        return nodes
    new = [nodes]
    for corner, end, *pair in zip(t.straight, (t.start, t.end), bends(t, 0), bends(t, 1)):
        arcs = [b.radius * b.angle for b in pair if b.offset]
        if not arcs:
            continue
        step = min(SPACING, max(FINEST, min(arcs) / ARC_POINTS))
        near, far = sorted((corner, end))
        cuts = [near, *nodes[(nodes > near + TOL) & (nodes < far - TOL)], far]
        new += [np.linspace(a, b, max(1, round((b - a) / step)) + 1)[1:-1] for a, b in zip(cuts, cuts[1:])]
    return np.unique(np.round(np.concatenate(new), 9))


def tendon_path(t: DeckTendon, surface: DeckSurface) -> np.ndarray:
    """Titik ``(stasiun, y, z)``: di setiap node, dan di sepanjang belokan ke angkur."""
    x = _stations(t, surface.stations)
    y, depth = duct_at(t, 0, x), duct_at(t, 1, x)
    level = surface.level(t.kind, x, y)
    return np.column_stack([x, y, level + depth if t.kind == "bottom" else level - depth])


def path_length(path: np.ndarray) -> float:
    return float(np.linalg.norm(np.diff(path, axis=0), axis=1).sum())
