"""Memutar ulang semua construction stage untuk mencari kesalahan aktivasi dan bagian yang belum tertahan."""

from __future__ import annotations

import math

import numpy as np

from bcat.fem.model import BridgeModel, ConstructionStage
from bcat.segmentation.issues import Issue, error, num

ARM = 50.0                        # m; penyekala jarak supaya geser dan putaran setara
SLACK = 1e-6                      # nilai singular relatif yang dianggap nol


def _switch(active: set[str], on: tuple[str, ...], off: tuple[str, ...], where: str, out: list[Issue]) -> None:
    for name in on:
        if name in active:
            out.append(error(where, f"{name} sudah aktif."))
        active.add(name)
    for name in off:
        if name not in active:
            out.append(error(where, f"{name} dilepas sebelum aktif."))
        active.discard(name)


def loose_parts(model: BridgeModel, groups: set[str], boundaries: set[str]) -> list[tuple[float, float]]:
    """Rentang stasiun setiap bagian yang masih bisa bergerak sebagai benda kaku."""
    node = {n.id: n for n in model.nodes}
    active = [g for g in model.groups if g.name in groups]
    parent = {n: n for g in active for n in g.nodes}
    elements = {e for g in active for e in g.elements}

    def root(n: int) -> int:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    pairs = [(e.start, e.end) for e in model.elements if e.id in elements]
    pairs += [(r.master, s) for r in model.rigid_links if r.group in boundaries for s in r.slaves]
    pairs += [(f.start, f.end) for f in model.fixed_links if f.group in boundaries]
    for a, b in pairs:
        if a in parent and b in parent:
            parent[root(a)] = root(b)
    bodies = {r: k for k, r in enumerate(sorted({root(n) for n in parent}))}
    if not bodies:
        return []
    centre = np.mean([(node[n].x, node[n].y, node[n].z) for n in parent], axis=0)
    rows: list[np.ndarray] = []

    def hold(at: int, movement: int, angle: float, *moving: tuple[int, float]) -> None:
        """Satu gerak di node ``at`` (0-2 geser, 3-5 putar) ditahan, untuk selisih beberapa benda."""
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        axis = np.array([(c, s, 0.0), (-s, c, 0.0), (0.0, 0.0, 1.0)][movement % 3])
        arm = (np.array((node[at].x, node[at].y, node[at].z)) - centre) / ARM
        row = np.zeros(6 * len(bodies))
        for n, sign in moving:
            k = 6 * bodies[root(n)]
            if movement < 3:
                row[k:k + 3] += sign * axis
                row[k + 3:k + 6] += sign * np.cross(arm, axis)
            else:
                row[k + 3:k + 6] += sign * axis
        rows.append(row)

    for support in model.supports:
        if support.group in boundaries and support.node in parent:
            for m in range(6):
                if support.fixed[m]:
                    hold(support.node, m, model.node_axes.get(support.node, 0.0), (support.node, 1.0))
    for spring in model.springs:
        if spring.group in boundaries and spring.node in parent:
            for m in range(6):
                hold(spring.node, m, model.node_axes.get(spring.node, 0.0), (spring.node, 1.0))
    for prop in model.props:
        if prop.group in boundaries and prop.node in parent:
            hold(prop.node, 2, 0.0, (prop.node, 1.0))
    for b in model.bearings:
        if b.group in boundaries and b.bottom in parent and b.top in parent:
            for m, held in enumerate((b.longitudinal, b.transverse, True)):
                if held:
                    hold(b.top, m, b.angle, (b.top, 1.0), (b.bottom, -1.0))

    matrix = np.array(rows) if rows else np.zeros((1, 6 * len(bodies)))
    _, values, vectors = np.linalg.svd(matrix)
    free = vectors[int(np.sum(values > SLACK * max(values.max(), 1.0))):]
    out = []
    for body, k in bodies.items():
        if free.size and np.abs(free[:, 6 * k:6 * k + 6]).max() > 1e-6:
            stations = [node[n].station for n in parent if root(n) == body]
            out.append((min(stations), max(stations)))
    return sorted(out)


def stage_issues(model: BridgeModel) -> list[Issue]:
    """Kesalahan aktivasi, beban di elemen yang belum ada, dan bagian yang tidak tertahan."""
    if not model.stages:
        return []
    out: list[Issue] = []
    groups: set[str] = set()
    boundaries: set[str] = set()
    loads: set[str] = set()
    members = {g.name: g.elements for g in model.groups}
    carriers: dict[str, set[int]] = {}
    for load in (*model.element_loads, *(p for p in model.line_loads if p.group)):
        carriers.setdefault(load.group, set()).add(load.element)
    path = {t.name: t.elements for t in model.tendons}
    for j in model.jacking:
        carriers.setdefault(j.group, set()).update(path[j.tendon])
    checked: dict[tuple[frozenset[str], frozenset[str]], bool] = {}
    for stage in model.stages:
        _switch(groups, stage.elements, (), stage.name, out)
        _switch(boundaries, stage.boundaries_on, stage.boundaries_off, stage.name, out)
        _switch(loads, stage.loads_on, stage.loads_off, stage.name, out)
        present = {e for name in groups for e in members[name]}
        for name in stage.loads_on:
            if not carriers.get(name, set()) <= present:
                out.append(error(stage.name, f"{name} bekerja di elemen yang belum aktif."))
        state = frozenset(groups), frozenset(boundaries)
        if state not in checked:
            loose = loose_parts(model, groups, boundaries)
            checked[state] = not loose
            if loose:
                parts = ", ".join(f"{num(a)}–{num(b)}" for a, b in loose)
                out.append(error(stage.name, f"Struktur di stasiun {parts} m belum tertahan ke semua arah."))
    return out + _leftovers(model, model.stages[-1], groups, loads)


def _leftovers(model: BridgeModel, last: ConstructionStage, groups: set[str], loads: set[str]) -> list[Issue]:
    out = [error(last.name, f"{g.name} tidak pernah diaktifkan.") for g in model.groups if g.name not in groups]
    temporary = {load.case for load in model.element_loads} & {c.name for c in model.load_cases if c.kind == "construction"}
    left = sorted({load.group for load in model.element_loads if load.case in temporary} & loads)
    return out + [error(last.name, f"{name} masih aktif di akhir pelaksanaan.") for name in left]
