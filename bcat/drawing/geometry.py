"""Bentuk jembatan di ruang untuk gambar, DXF, dan tampilan 3D, dibaca dari model netral.

Karena sumbernya model yang sama dengan yang dikirim ke MIDAS, ukuran di gambar tidak bisa
berbeda dari modelnya. Koordinat dalam meter: X dan Y dari alinyemen, Z elevasi.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from itertools import groupby

import numpy as np

from bcat.drawing.segment_solids import segment_shell
from bcat.fem.model import BridgeModel, PrismaticSection
from bcat.project.model import Project
from bcat.segmentation.alignment import place, trace
from bcat.segmentation.layout import Block, bearing_station
from bcat.segmentation.profile import DeckSections, Section
from bcat.segmentation.sgcw import sgcw_name
from bcat.tendon.plan import DeckTendon, TendonPlan

Shell = tuple[np.ndarray, list[list[int]]]


@dataclass(frozen=True)
class Frame:
    """Titik di as dek dengan arahnya. ``across`` positif ke kiri bila melihat ke stasiun naik."""
    station: float
    x: float
    y: float
    z: float
    c: float                      # cos dan sin arah alinyemen dari sumbu X
    s: float

    def at(self, along, across, z) -> np.ndarray:
        along, across, z = np.broadcast_arrays(*(np.asarray(v, dtype=float) for v in (along, across, z)))
        return np.stack([self.x + along * self.c - across * self.s, self.y + along * self.s + across * self.c, z], -1)

    def local(self, x: float, y: float) -> tuple[float, float]:
        dx, dy = x - self.x, y - self.y
        return dx * self.c + dy * self.s, dy * self.c - dx * self.s


@dataclass(frozen=True)
class DeckPart:
    """Bagian ruas yang seluruhnya solid atau seluruhnya berongga."""
    first: int                    # indeks di DeckBlock.stations
    last: int
    inner: np.ndarray             # (stasiun, titik, 3), tidak tertutup; tanpa titik bila solid
    rings: tuple[np.ndarray, ...]                       # garis rongga di setiap stasiun, sumbu penampang

    @property
    def solid(self) -> bool:
        return not self.inner.size


@dataclass(frozen=True)
class DeckBlock:
    """Satu ruas dek seperti di model: penampang di setiap node, lurus di antaranya."""
    block: Block
    stations: tuple[float, ...]
    levels: tuple[float, ...]     # elevasi muka dek di as
    outer: np.ndarray             # (stasiun, titik, 3), tidak tertutup
    rings: tuple[np.ndarray, ...]                       # garis luar di setiap stasiun, sumbu penampang
    parts: tuple[DeckPart, ...]

    def bodies(self) -> list[tuple[DeckPart, Shell]]:
        """Satu benda tertutup untuk setiap bagian solid dan berongga."""
        return [(p, segment_shell(self.outer[p.first:p.last + 1], p.inner, 0, p.last - p.first)) for p in self.parts]

    def shell(self) -> Shell:
        """Semua bagiannya sebagai satu daftar muka, untuk tampilan 3D."""
        vertices, faces, count = [], [], 0
        for _, (v, f) in self.bodies():
            vertices.append(v)
            faces += [[k + count for k in face] for face in f]
            count += len(v)
        return np.vstack(vertices), faces

    def at_axis(self, low: bool) -> list[float]:
        """Elevasi sisi atas atau sisi bawah box di as."""
        return [z + _on_axis(ring, low) for z, ring in zip(self.levels, self.rings)]

    def void_at_axis(self, part: DeckPart, low: bool) -> list[float]:
        """Seperti :meth:`at_axis`, untuk rongga satu bagian."""
        return [z + _on_axis(ring, low) for z, ring in zip(self.levels[part.first:part.last + 1], part.rings)]


@dataclass(frozen=True)
class Prism:
    """Kolom atau pierhead: balok tegak lurus sumbu pier, pejal atau berongga."""
    pier: int
    part: str                     # kolom, pierhead
    frame: Frame
    along: tuple[float, float]    # dari stasiun ``frame``, searah jembatan
    across: tuple[float, float]
    z: tuple[float, float]
    wall: float | None = None

    @property
    def stations(self) -> tuple[float, float]:
        return self.frame.station + self.along[0], self.frame.station + self.along[1]

    def outline(self, inset: float = 0.0) -> list[tuple[float, float]]:
        (a0, a1), (c0, c1) = self.along, self.across
        return [(a0 + inset, c0 + inset), (a1 - inset, c0 + inset), (a1 - inset, c1 - inset), (a0 + inset, c1 - inset)]

    def shell(self) -> Shell:
        def ring(inset: float, z: float) -> np.ndarray:
            return np.array([self.frame.at(a, b, z) for a, b in self.outline(inset)])

        outer = np.array([ring(0.0, z) for z in self.z])
        n = 4
        if self.wall is None:
            faces = [[3, 2, 1, 0], [4, 5, 6, 7]]
            faces += [[e, (e + 1) % n, n + (e + 1) % n, n + e] for e in range(n)]
            return np.vstack(outer), faces
        inner = np.array([ring(self.wall, z) for z in self.z])
        vertices = np.vstack([outer[0], outer[1], inner[0], inner[1]])
        faces = []
        for e in range(n):
            f = (e + 1) % n
            faces += [[e, f, 4 + f, 4 + e], [8 + f, 8 + e, 12 + e, 12 + f],
                      [f, e, 8 + e, 8 + f], [4 + e, 4 + f, 12 + f, 12 + e]]
        return vertices, faces


@dataclass(frozen=True)
class Joint:
    """Penampang di satu sisi sambungan. Dua buah bila tebalnya berubah di sambungan itu."""
    name: str
    station: float
    section: Section


def _on_axis(ring: np.ndarray, low: bool) -> float:
    closed = np.vstack([ring, ring[:1]])
    hits = []
    for (x0, y0), (x1, y1) in zip(closed, closed[1:]):
        if min(x0, x1) - 1e-9 <= 0 <= max(x0, x1) + 1e-9:
            hits += [y0, y1] if abs(x1 - x0) < 1e-12 else [y0 + (y1 - y0) * (0 - x0) / (x1 - x0)]
    return float(min(hits) if low else max(hits))


def _open(ring: np.ndarray) -> np.ndarray:
    return ring[:-1] if len(ring) > 1 and np.allclose(ring[0], ring[-1]) else ring


def short_name(project: Project, block: Block) -> str:
    """``P2 DS SG05``, ``P2 PT DS``, ``S01 CL``, ``S01 SGCW02``."""
    if block.pier is None:
        return f"S{block.span + 1:02d} {'CL' if block.kind == 'closure' else sgcw_name(block.index)}"
    pier = project.piers[block.pier].id
    if block.kind == "segment":
        return f"{pier} {block.side} SG{block.index:02d}"
    return f"{pier} PT" + (f" {block.side}" if block.side else "")


class BridgeGeometry:
    def __init__(self, project: Project, sections: DeckSections, model: BridgeModel, plan: TendonPlan):
        self.project, self.sections, self.model, self.plan = project, sections, model, plan
        self.layout = sections.layout

    def frames(self, stations: Sequence[float], beyond: bool = False) -> list[Frame]:
        """``beyond``: garisnya diteruskan lurus di luar alinyemen, untuk as pier di luar dek."""
        find = trace if beyond else place
        return [Frame(p.station, p.x, p.y, p.z, math.sin(p.heading), math.cos(p.heading))
                for p in find(self.project.alignment, list(stations), self.layout.deck_start)]

    # -- dek ---------------------------------------------------------------------------

    @cached_property
    def blocks(self) -> list[DeckBlock]:
        node = {n.id: n for n in self.model.nodes}
        element = {e.id: e for e in self.model.elements}
        group = {g.name: g for g in self.model.groups}
        out = []
        for block in self.layout.blocks:
            elements = [element[i] for i in group[block.name].elements]
            sections = [self.model.section(e) for e in elements]
            stations = [node[i].station for i in (elements[0].start, *(e.end for e in elements))]
            frames = self.frames(stations)

            def placed(rings: Sequence[np.ndarray], first: int = 0) -> np.ndarray:
                return np.array([f.at(0.0, r[:, 0], f.z + r[:, 1]) for f, r in zip(frames[first:], rings)])

            rings = tuple(_open(s.outer) for s in (sections[0].start, *(s.end for s in sections)))
            parts, first = [], 0
            for solid, run in groupby(sections, key=lambda s: s.start.solid):
                run = list(run)
                voids = () if solid else tuple(_open(s.inner) for s in (run[0].start, *(s.end for s in run)))
                parts.append(DeckPart(first, first + len(run), placed(voids, first), voids))
                first += len(run)
            out.append(DeckBlock(block, tuple(stations), tuple(f.z for f in frames), placed(rings), rings, tuple(parts)))
        return out

    @cached_property
    def joints(self) -> list[Joint]:
        """Penampang di kedua ujung dek, di setiap sambungan, dan di setiap batas solid."""
        blocks, at = self.layout.blocks, self.sections.at
        out, left = [], ""
        for b in blocks:
            name = short_name(self.project, b)
            before, after = at(b.start, "before"), at(b.start, "after")
            if not left:
                out.append(Joint(f"Ujung dek | {name}", b.start, after))
            elif before.solid == after.solid and np.allclose(before.dims.values(), after.dims.values(), atol=1e-6):
                out.append(Joint(f"{left} | {name}", b.start, after))
            else:
                out += [Joint(f"{left} (sisi sebelum)", b.start, before), Joint(f"{name} (sisi sesudah)", b.start, after)]
            for s in self.sections.cuts(b.start, b.end)[1:-1]:
                out += [Joint(f"{name}, batas solid (sisi {word})", s, at(s, side))
                        for word, side in (("sebelum", "before"), ("sesudah", "after"))]
            left = name
        return [*out, Joint(f"{left} | Ujung dek", blocks[-1].end, at(blocks[-1].end, "before"))]

    # -- pier --------------------------------------------------------------------------

    @cached_property
    def prisms(self) -> list[Prism]:
        node = {n.id: n for n in self.model.nodes}
        element = {e.id: e for e in self.model.elements}
        prefix = f"B{self.project.info.bridge_number}"
        index = {f"{prefix}_{p.code}_PIER": i for i, p in enumerate(self.project.piers)}
        out = []
        for g in self.model.groups:
            if g.name not in index:
                continue
            heads: list[tuple[float, float]] = []
            for e in (element[i] for i in g.elements):
                a, b, s = node[e.start], node[e.end], self.model.section(e)
                assert isinstance(s, PrismaticSection)
                frame = self.frames([a.station])[0]
                (u, v0), (_, v1) = frame.local(a.x, a.y), frame.local(b.x, b.y)
                if not s.top:                     # kolom tegak
                    out.append(Prism(index[g.name], "kolom", frame, (u - s.depth / 2, u + s.depth / 2),
                                     (v0 - s.width / 2, v0 + s.width / 2), (a.z, b.z), s.wall))
                    continue
                heads += [(v0, v1)]
                cap = (frame, u, s, a.z)
            if heads:                             # elemen pierhead yang berurutan adalah satu balok
                frame, u, s, top = cap
                ends = [v for pair in heads for v in pair]
                out.append(Prism(index[g.name], "pierhead", frame, (u - s.width / 2, u + s.width / 2),
                                 (min(ends), max(ends)), (top - s.depth, top)))
        return out

    @cached_property
    def bearings(self) -> list[tuple[int, float, np.ndarray, np.ndarray]]:
        """``(pier, stasiun, titik bawah, titik atas)`` setiap bearing."""
        node = {n.id: n for n in self.model.nodes}
        station = {round(bearing_station(self.project, i), 6): i for i in range(len(self.project.piers))}
        return [(station[round(node[b.bottom].station, 6)], node[b.bottom].station,
                 *(np.array([node[k].x, node[k].y, node[k].z]) for k in (b.bottom, b.top)))
                for b in self.model.bearings]

    # -- tendon ------------------------------------------------------------------------

    @cached_property
    def tendons(self) -> list[tuple[DeckTendon, np.ndarray, np.ndarray]]:
        """``(tendon, lintasan (stasiun, y, z terhadap muka dek di as), titik di ruang)``."""
        found = {t.name: t.points for t in self.model.tendons}
        paths = {t.name: found[t.name] + [t.start, 0.0, 0.0] for t in self.plan.tendons}
        every = sorted({float(s) for p in paths.values() for s in p[:, 0]})
        frame = dict(zip(every, self.frames(every)))
        return [(t, paths[t.name], np.array([frame[float(s)].at(0.0, y, frame[float(s)].z + z)
                                             for s, y, z in paths[t.name]])) for t in self.plan.tendons]

    # -- as dan tepi dek ---------------------------------------------------------------

    @cached_property
    def stations(self) -> list[float]:
        return list(dict.fromkeys(s for b in self.blocks for s in b.stations))

    def edge(self, point) -> np.ndarray:
        """Garis sepanjang dek; ``point(penampang luar)`` memberi ``(y, z)`` di setiap stasiun."""
        out = []
        for b in self.blocks:
            for f, outer in list(zip(self.frames(b.stations), b.rings))[1 if out else 0:]:
                y, z = point(outer)
                out.append(f.at(0.0, y, f.z + z))
        return np.array(out)


def edge_r(outer: np.ndarray) -> tuple[float, float]:
    """Titik teratas tepi dek di y terbesar. L dan R seperti nama tendon: menurut gambar penampang,
    yang dilihat ke arah stasiun turun."""
    return tuple(outer[np.lexsort((outer[:, 1], outer[:, 0]))[-1]])


def edge_l(outer: np.ndarray) -> tuple[float, float]:
    return tuple(outer[np.lexsort((outer[:, 1], -outer[:, 0]))[-1]])


def deck_axis(outer: np.ndarray) -> tuple[float, float]:
    return 0.0, 0.0


def stl(shell: Shell, origin: Sequence[float] = (0.0, 0.0, 0.0)) -> bytes:
    """STL biner untuk tampilan 3D, digeser supaya ``origin`` menjadi titik nol."""
    vertices, faces = shell
    tri = np.array([(f[0], b, c) for f in faces for b, c in zip(f[1:-1], f[2:])])
    corners = (vertices - np.asarray(origin))[tri]
    normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    length = np.linalg.norm(normal, axis=1, keepdims=True)
    data = np.zeros(len(tri), dtype=[("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("extra", "<u2")])
    data["normal"], data["corners"] = normal / np.where(length > 0, length, 1.0), corners
    return b"bcat".ljust(80, b" ") + np.uint32(len(tri)).tobytes() + data.tobytes()
