"""Struktur atas sebagai model netral: node, elemen, penampang, material, dan group.

Setiap segmen dan closure satu elemen. Node juga ada di garis bearing, as pier, serta as
dan muka kaki pier, karena pier dan bearing disambungkan ke sana, dan di batas bagian solid.
"""

from __future__ import annotations

import math

from bcat.fem.model import (BridgeModel, Element, Group, LoadCase, Material, Node, SelfWeight, Shape,
                            TaperedSection, TimeDependent)
from bcat.project.model import DECK_END, Concrete, MainPier, Project
from bcat.segmentation.alignment import place
from bcat.segmentation.layout import TOL, Block, Layout, bearing_station, build_layout
from bcat.segmentation.profile import DeckSections
from bcat.segmentation.solid import NEAR, pier_axes, solid_zones
from bcat.tendon.plan import deck_end_anchor

FIRST_ID = 1001                   # node, elemen, dan penampang dek
STRAND, TRANSITION, BOX, MAIN = 1, 2, 3, 4        # nomor material


def _divide(points: list[float], longest: float) -> list[float]:
    """Tambahkan titik supaya tidak ada jarak yang lebih dari ``longest``."""
    out = points[:1]
    for a, b in zip(points, points[1:]):
        n = max(1, math.ceil((b - a) / longest - TOL))
        out += [a + (b - a) * k / n for k in range(1, n)] + [b]
    return out


def _wanted(project: Project, layout: Layout) -> tuple[list[float], list[float]]:
    """Stasiun yang harus menjadi node, dan muka kaki pier yang menjadi node bila cukup jauh."""
    fixed, faces = [s for z in solid_zones(project, layout) for s in (z.start, z.end)], []
    for i, (span, first, last) in enumerate(zip(project.spans, project.piers, project.piers[1:])):
        if isinstance(first, MainPier) != isinstance(last, MainPier):       # tendon yang mulai di dalam SGCW
            found = (deck_end_anchor(layout, i, not isinstance(first, MainPier), DECK_END, d)
                     for d in sorted({t.offset for t in span.tendons if t.offset}))
            fixed += [ends[0] for ends in found if not isinstance(ends, str)]
    for i, pier in enumerate(project.piers):
        fixed.append(bearing_station(project, i))
        if isinstance(pier, MainPier):
            axes = pier_axes(pier)
            fixed += axes
            if pier.column:
                faces += [x + s * pier.column.length / 2 for x in axes or [pier.station] for s in (-1, 1)]
    return fixed, faces


def block_stations(project: Project, layout: Layout, block: Block) -> list[float]:
    """Stasiun node di satu ruas, termasuk kedua ujungnya."""
    m = project.modelling
    fixed, faces = _wanted(project, layout)
    points = [block.start, block.end]

    def add(station: float, gap: float) -> None:
        if block.start < station < block.end and all(abs(station - p) > gap for p in points):
            points.append(station)

    for x in fixed:
        add(x, TOL)
    for x in faces:
        add(x, NEAR)
    if block.kind == "sgcw":
        left = block.start < layout.deck_start + layout.deck_length / 2
        add(layout.deck_start + m.end_length if left else layout.deck_end - m.end_length, NEAR)
        points.sort()
        out = points[:1]
        for a, b in zip(points, points[1:]):
            reach = b - layout.deck_start if left else layout.deck_end - a
            out += _divide([a, b], min(m.end_element, m.longest) if reach <= m.end_length + TOL
                           else m.longest)[1:]
        return out
    points.sort()
    return _divide(points, m.longest) if block.kind in ("core", "end") else points


def deck_stations(project: Project, layout: Layout) -> list[float]:
    """Stasiun semua node dek, dari ujung ke ujung."""
    out: list[float] = []
    for block in layout.blocks:
        out += block_stations(project, layout, block)[1 if out else 0:]
    return out


def build_materials(project: Project) -> list[Material]:
    m = project.materials

    def concrete(number: int, data: Concrete, use: str) -> Material:
        return Material(number, data.name.strip() or f"fc{data.fc:g}_{use}", "concrete",
                        data.elastic_modulus, data.poisson, data.alpha, data.gamma)

    return [Material(STRAND, m.strand.name.strip() or "strand", "strand", m.strand.modulus, 0.3, 1.2e-5, 78.5),
            concrete(TRANSITION, m.transition_pier, "transition_pier"),
            concrete(BOX, m.box, "box"), concrete(MAIN, m.main_pier, "main_pier")]


def build_superstructure(project: Project, layout: Layout | None = None,
                         sections: DeckSections | None = None) -> BridgeModel:
    """Tata letak harus sudah menutup; bila tidak, ``ValueError``."""
    layout = layout or build_layout(project)
    if not layout.ready:
        raise ValueError("tata letak belum benar")
    sections = sections or DeckSections(project, layout)
    creep = project.materials.creep
    model = BridgeModel(
        base=project.section.base(), materials=build_materials(project),
        time_dependent=[TimeDependent(BOX, creep.code, project.materials.box.fc, creep.humidity,
                                      creep.drying_age, creep.cement, creep.aggregate)],
        load_groups=["SW"], load_cases=[LoadCase("MS", "dead", "Berat sendiri")],
        self_weight=[SelfWeight("MS", "SW")])

    shapes: dict[int, Shape] = {}

    def shape(block: Block, station: float, side: str) -> Shape:
        s = sections.in_block(block, station, side)                  # penampang sama = objek sama
        return shapes.setdefault(id(s), Shape(s.outer, s.inner))

    stations: list[float] = []
    for block in layout.blocks:
        points = block_stations(project, layout, block)
        first = FIRST_ID + max(len(stations) - 1, 0)
        stations += points if not stations else points[1:]
        count = len(points) - 1
        for k in range(count):
            number = first + k
            name = block.name if count == 1 else f"{block.name}_{k + 1}"
            tapered = TaperedSection(number, name, shape(block, points[k], "after"),
                                     shape(block, points[k + 1], "before"))
            model.sections.append(tapered)
            model.elements.append(Element(
                number, number, number + 1, number, BOX,
                (tapered.start.notional_size + tapered.end.notional_size) / 2))
        model.groups.append(Group(block.name, tuple(range(first, first + count + 1)),
                                  tuple(range(first, first + count))))
    model.nodes = [Node(FIRST_ID + i, p.x, p.y, p.z, p.station)
                   for i, p in enumerate(place(project.alignment, stations, layout.deck_start))]
    return model
