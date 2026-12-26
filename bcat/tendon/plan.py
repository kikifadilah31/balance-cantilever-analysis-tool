"""Letak semua tendon di dek, dihitung dari segmen angkurnya.

Data proyek hanya menyebut nama segmen. Di sini setiap pasang menjadi tendon kiri dan
kanan dengan nama, group beban, stasiun kedua ujung, dan lintasannya, jadi panjang segmen
boleh berubah tanpa mengubah data tendon.

``y`` negatif = kiri, menurut gambar penampang (lihat :class:`bcat.project.model.CrossfallPoint`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

import numpy as np

from bcat.project.model import (DECK_END, CantileverTendon, MainPier, Project, SpanTendon, segment_index,
                                segment_name)
from bcat.segmentation.issues import Issue, error, joined, warning
from bcat.segmentation.layout import TOL, Block, Layout
from bcat.segmentation.profile import DeckSections, crossfall
from bcat.tendon.geometry import _MIN_SEG_3D, _decimate_3d, _round_profile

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

def _pair(row: CantileverTendon | SpanTendon, name: str, suffix: str, label: str, group: str, kind,
          first: Block | float, last: Block | float) -> list[DeckTendon]:
    """Kedua sisi satu pasang. Ujungnya segmen angkur, atau stasiun bila tendon lurus sampai di sana."""
    start, a = (first.start, first.end) if isinstance(first, Block) else (first, first)
    b, end = (last.start, last.end) if isinstance(last, Block) else (last, last)
    out = []
    for side, sign in SIDES:
        duct, anchor = (sign * row.y, row.z), (sign * row.anchor[0], row.anchor[1])
        out.append(DeckTendon(
            f"{name}_{side}{suffix}", label, group, kind, side, start, (a, b), end, *duct,
            (anchor if isinstance(first, Block) else duct, anchor if isinstance(last, Block) else duct),
            row.radius))
    return out


def _cantilever(project: Project, i: int, blocks: dict, out: TendonPlan) -> None:
    pier, b = project.piers[i], f"B{project.info.bridge_number}"
    for n, row in enumerate(pier.cantilever, 1):
        index, label = segment_index(row.segment), f"{pier.id} T{n:02d} {row.segment}"
        ds, us = blocks.get((i, "DS", index)), blocks.get((i, "US", index))
        if index == 0 and ds is None:             # pier table tanpa ujung: angkur di muka inti
            core = blocks[i, None, 0]
            ds, us = core.start, core.end
        if ds is None:
            out.issues.append(error(label, f"{row.segment} tidak ada di {pier.id}."))
            continue
        out.tendons += _pair(row, f"{b}_{pier.code}_T{n:02d}", f"_{row.segment}", label,
                             f"{b}_{pier.code}_PT_{row.segment}", "cantilever", ds, us)


def _span(project: Project, i: int, layout: Layout, blocks: dict, out: TendonPlan) -> None:
    b, name = f"B{project.info.bridge_number}", f"S{i + 1:02d}"
    count = {"bottom": 0, "top": 0}
    for row in project.spans[i].tendons:
        count[row.slab] += 1
        code = f"{'B' if row.slab == 'bottom' else 'T'}{count[row.slab]:02d}"
        ends: list[Block | float] = []
        for pier, side, target, edge in ((i, "US", row.start, layout.deck_start),
                                         (i + 1, "DS", row.end, layout.deck_end)):
            data = project.piers[pier]
            if not isinstance(data, MainPier):
                if target == DECK_END:
                    ends.append(edge)
                else:
                    out.issues.append(error(f"{name} {code}", f"Ujung di {data.id} harus di ujung dek; "
                                                              f"tidak ada {target} di sisi itu."))
            elif target == DECK_END:
                out.issues.append(error(f"{name} {code}", f"Pilih segmen angkur di {data.id}; "
                                                          "ujung dek tidak ada di sisi itu."))
            elif (pier, side, segment_index(target)) not in blocks:
                out.issues.append(error(f"{name} {code}", f"{target} tidak ada di {data.id}."))
            else:
                ends.append(blocks[pier, side, segment_index(target)])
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


def rounded(t: DeckTendon, k: int) -> tuple[list[float], list[float]]:
    """Titik y (``k`` = 0) atau kedalaman (``k`` = 1) dengan busur di kedua belokan."""
    duct = (t.y, t.depth)[k]
    corners = [(t.start, t.anchors[0][k]), (t.straight[0], duct), (t.straight[1], duct), (t.end, t.anchors[1][k])]
    points = _round_profile(corners, t.radius)
    return [p[0] for p in points], [p[1] for p in points]


def tendon_path(t: DeckTendon, surface: DeckSurface) -> np.ndarray:
    """Titik ``(stasiun, y, z)``: di setiap node, dan di sepanjang belokan ke angkur."""
    grid = surface.stations
    x = grid[(grid >= t.start - TOL) & (grid <= t.end + TOL)]
    (ys, yv), (zs, zv) = rounded(t, 0), rounded(t, 1)
    if t.curved:
        x = np.unique(np.round(np.concatenate([x, ys, zs]), 9))
    y, depth = np.interp(x, ys, yv), np.interp(x, zs, zv)
    level = surface.level(t.kind, x, y)
    z = level + depth if t.kind == "bottom" else level - depth
    if t.curved:                                  # busur y dan z memberi titik yang berhimpit
        x, y, z = _decimate_3d(x, y, z, _MIN_SEG_3D)
    return np.column_stack([x, y, z])


def path_length(path: np.ndarray) -> float:
    return float(np.linalg.norm(np.diff(path, axis=0), axis=1).sum())
