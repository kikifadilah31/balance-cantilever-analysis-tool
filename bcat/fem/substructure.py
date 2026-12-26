"""Pier, bearing, dan perancah sebagai bagian model netral.

Sumbu lokal pier mengikuti arah alinyemen di stasiunnya. Setiap jenis tumpuan masuk boundary
group per pier atau per bentang, supaya bisa diaktifkan dan dilepas sendiri di construction stage.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from bcat.fem.model import (BearingLink, BridgeModel, CompressionSpring, Element, FixedLink, Group, Node,
                            PointSpring, PrismaticSection, RigidLink, Support)
from bcat.fem.superstructure import MAIN, TRANSITION
from bcat.project.model import Column, MainPier, Project, TransitionPier
from bcat.segmentation.alignment import place
from bcat.segmentation.layout import TOL, Block, bearing_station, inward
from bcat.segmentation.profile import DeckSections
from bcat.segmentation.sgcw import sgcw_blocks
from bcat.substructure.geometry import pierhead_points

FIXED = (True,) * 6
PINNED = (True, True, True, False, False, False)

# Akhiran boundary group; nama lengkapnya misalnya B1_P02_RESTRAIN dan B1_S01_SHORING.
RESTRAIN = "RESTRAIN"             # dasar pier
RIGID_PIER = "RIGID_PIER"         # di dalam pier
RIGID_PT = "RIGID_PT"             # pier table ke kolom atau ke bearing
RIGID_SS = "RIGID_SS"             # dek bentang samping ke bearing
BEARING = "BEARING"
TEMP_FIX = "TEMP_FIX"             # fiksasi sementara pier utama dengan bearing
STABILIZER = "STABILIZER"         # penahan ujung dek selama SGCW di atas perancah
SHORING = "SHORING"


@dataclass(frozen=True)
class _Axis:
    """Titik dek di as, muka atas, dengan arah alinyemennya."""
    station: float
    x: float
    y: float
    z: float
    angle: float                  # derajat dari sumbu X

    def at(self, along: float, across: float, z: float) -> tuple[float, float, float]:
        c, s = math.cos(math.radians(self.angle)), math.sin(math.radians(self.angle))
        return self.x + along * c - across * s, self.y + along * s + across * c, z


class _Builder:
    def __init__(self, project: Project, model: BridgeModel, sections: DeckSections):
        self.project, self.model, self.sections = project, model, sections
        self.deck = list(model.nodes)
        # Nomor memuat urutan pier: 11001 pierhead P1, 22101 kolom P2, 31001 bawah dan 31101 atas bearing P1.
        self.scale = 10_000 if len(project.piers) < 10 else 100_000

    # -- bahan dasar -------------------------------------------------------------------

    def axis(self, station: float) -> _Axis:
        p = place(self.project.alignment, [station], self.sections.layout.deck_start)[0]
        return _Axis(station, p.x, p.y, p.z, 90 - math.degrees(p.heading))

    def soffit(self, axis: _Axis) -> float:
        return axis.z + float(self.sections.at(axis.station).outer[:, 1].min())

    def deck_node(self, station: float) -> int:
        found = min(self.deck, key=lambda n: abs(n.station - station))
        if abs(found.station - station) > 1e-3:
            raise ValueError(f"tidak ada node dek di stasiun {station:g}")
        return found.id

    def node(self, number: int, axis: _Axis, along: float, across: float, z: float) -> int:
        self.model.nodes.append(Node(number, *axis.at(along, across, z), axis.station))
        return number

    def section(self, name: str, depth: float, width: float, wall: float | None = None, top: bool = False) -> int:
        for s in self.model.prismatic:
            if (s.depth, s.width, s.wall, s.top) == (depth, width, wall, top):
                return s.id
        title = f"{name} {depth:g}X{width:g}" + (f" T{wall:g}" if wall else "")
        self.model.prismatic.append(PrismaticSection(len(self.model.prismatic) + 1, title, depth, width, wall, top))
        return len(self.model.prismatic)

    def group(self, prefix: str, suffix: str) -> str:
        name = f"{prefix}_{suffix}"
        if name not in self.model.boundary_groups:
            self.model.boundary_groups.append(name)
        return name

    # -- pier --------------------------------------------------------------------------

    def column(self, number: int, axis: _Axis, column: Column, top: float, material: int,
               along: float = 0.0, across: float = 0.0) -> tuple[int, int]:
        """Satu kolom; nomornya ``number`` di dasar dan ``number + 1`` di puncak."""
        bottom = self.node(number, axis, along, across, top - column.height)
        head = self.node(number + 1, axis, along, across, top)
        self.model.elements.append(Element(
            number, bottom, head, self.section("PIER", column.length, column.width, column.wall), material,
            angle=axis.angle))
        return bottom, head

    def base(self, pier: MainPier | TransitionPier, node: int, angle: float, prefix: str) -> None:
        group = self.group(prefix, RESTRAIN)
        self.model.node_axes[node] = angle
        if pier.base is None:
            self.model.supports.append(Support(node, FIXED, group))
        else:
            self.model.springs.append(PointSpring(node, tuple(pier.base.model_dump().values()), group))

    def rigid(self, master: int, slaves: Iterable[int], group: str) -> None:
        self.model.rigid_links.append(RigidLink(master, tuple(slaves), group))

    def bearings(self, pier: MainPier | TransitionPier, first: int, axis: _Axis, prefix: str) -> list[int]:
        """Node bawah setiap bearing. Node atasnya disambung ke dek."""
        soffit, bottoms, tops = self.soffit(axis), [], []
        deck = self.group(prefix, RIGID_PT if isinstance(pier, MainPier) else RIGID_SS)
        group = self.group(prefix, BEARING)
        for i, b in enumerate(pier.bearings, 1):
            bottoms.append(self.node(first + i, axis, 0.0, b.y, soffit - pier.bearing_height))
            tops.append(self.node(first + 100 + i, axis, 0.0, b.y, soffit))
            self.model.bearings.append(BearingLink(bottoms[-1], tops[-1], axis.angle, b.fixed_longitudinal,
                                                   b.fixed_transverse, group))
            self.model.node_axes |= {bottoms[-1]: axis.angle, tops[-1]: axis.angle}
        self.rigid(self.deck_node(axis.station), tops, deck)
        self.model.groups.append(Group(f"{prefix}_BRG_NODE", tuple(tops), ()))
        return bottoms

    def main_pier(self, pier: MainPier, columns: int, bearing: int, prefix: str) -> None:
        axis = self.axis(pier.station)
        if pier.kind == "twin_wall":
            legs = [self.axis(pier.station + s * pier.leg_spacing / 2) for s in (-1, 1)]
            tops = [self.soffit(leg) for leg in legs]
            base = self.node(columns + 1, axis, 0.0, 0.0, min(tops) - pier.column.height)
            self.base(pier, base, axis.angle, prefix)
            feet = []
            for i, (leg, top) in enumerate(zip(legs, tops), 1):
                foot, head = self.column(columns + 100 * i + 1, leg, pier.column, top, MAIN)
                feet.append(foot)
                self.rigid(self.deck_node(leg.station), [head], self.group(prefix, RIGID_PT))
            self.rigid(base, feet, self.group(prefix, RIGID_PIER))
            return
        gap = pier.bearing_height if pier.kind == "bearing" else 0.0
        foot, head = self.column(columns + 1, axis, pier.column, self.soffit(axis) - gap, MAIN)
        self.base(pier, foot, axis.angle, prefix)
        if pier.kind == "single_column":
            self.rigid(self.deck_node(pier.station), [head], self.group(prefix, RIGID_PT))
            return
        self.rigid(head, self.bearings(pier, bearing, axis, prefix), self.group(prefix, RIGID_PIER))
        self.model.fixed_links.append(FixedLink(head, self.deck_node(pier.station), axis.angle,
                                                self.group(prefix, TEMP_FIX)))

    def transition_pier(self, index: int, heads: int, columns: int, bearing: int, prefix: str) -> None:
        """Sumbunya di garis bearing, karena as piernya di luar box dan boleh di luar alinyemen."""
        pier = self.project.piers[index]
        axis = self.axis(bearing_station(self.project, index))
        along = -inward(index) * pier.bearing_offset
        seat = self.soffit(axis) - pier.bearing_height
        cap = pier.pierhead
        foot, head = self.column(columns + 1, axis, pier.column, seat - (cap.depth if cap else 0.0), TRANSITION,
                                 along, pier.column_y)
        self.base(pier, foot, axis.angle, prefix)
        bottoms = self.bearings(pier, bearing, axis, prefix)
        group = self.group(prefix, RIGID_PIER)
        if cap is None:
            self.rigid(head, bottoms, group)
            return
        ys = pierhead_points(pier)
        numbers = [self.node(heads + i, axis, along, y, seat) for i, y in enumerate(ys, 1)]
        section = self.section("PH", cap.depth, cap.length, top=True)
        self.model.elements += [Element(a, a, b, section, TRANSITION) for a, b in zip(numbers, numbers[1:])]

        def nearest(y: float) -> int:
            return numbers[min(range(len(ys)), key=lambda i: abs(ys[i] - y))]

        slaves: dict[int, list[int]] = {}
        for y, node in [(pier.column_y, head), *((b.y, n) for b, n in zip(pier.bearings, bottoms))]:
            slaves.setdefault(nearest(y), []).append(node)
        for master, nodes in sorted(slaves.items()):
            self.rigid(master, nodes, group)

    def pier(self, i: int) -> None:
        pier = self.project.piers[i]
        if pier.column is None:
            return
        prefix = f"B{self.project.info.bridge_number}_{pier.code}"
        nodes, elements = len(self.model.nodes), len(self.model.elements)
        place_group = len(self.model.groups)
        number = (i + 1) * 1000
        if isinstance(pier, MainPier):
            self.main_pier(pier, 2 * self.scale + number, 3 * self.scale + number, prefix)
        else:
            self.transition_pier(i, self.scale + number, 2 * self.scale + number, 3 * self.scale + number, prefix)
        above = {n for g in self.model.groups[place_group:] for n in g.nodes}
        self.model.groups.insert(place_group, Group(
            f"{prefix}_PIER", tuple(sorted(n.id for n in self.model.nodes[nodes:] if n.id not in above)),
            tuple(e.id for e in self.model.elements[elements:])))

    # -- perancah ------------------------------------------------------------------------

    def shoring(self, span: int) -> None:
        """Pegas tekan di bawah SGCW, dan penahan di ujung dek selama SGCW belum tersambung."""
        layout = self.sections.layout
        blocks = sgcw_blocks(layout, span)
        if sum(b.length for b in blocks) <= TOL:
            return
        first = span == 0
        end = layout.deck_start if first else layout.deck_end
        line = bearing_station(self.project, 0 if first else len(self.project.piers) - 1)
        prefix = f"B{self.project.info.bridge_number}_S{span + 1:02d}"
        self.model.supports.append(Support(self.deck_node(end), PINNED, self.group(prefix, STABILIZER)))
        for n in self.deck:                       # node sambungan ikut segmen yang lebih dulu dicor
            block = next((b for b in blocks if b.start - TOL <= n.station <= b.end + TOL), None)
            if block and (n.station - line) * (1 if first else -1) > TOL:
                self.model.props.append(CompressionSpring(
                    n.id, self.project.modelling.shoring_stiffness, self.group(prefix, shoring_group(self.project, block))))


def shoring_group(project: Project, block: Block) -> str:
    """Satu group perancah per SGCW, atau per segmen bila segmennya punya stage sendiri-sendiri."""
    return SHORING if project.durations.sgcw_segment is None or not block.index else f"{SHORING}{block.index:02d}"


def add_substructure(model: BridgeModel, project: Project, sections: DeckSections) -> None:
    """Tambahkan semua pier yang kolomnya sudah diisi, lalu perancah SGCW."""
    builder = _Builder(project, model, sections)
    for i in range(len(project.piers)):
        builder.pier(i)
    for i in sorted({0, len(project.spans) - 1}):
        builder.shoring(i)
