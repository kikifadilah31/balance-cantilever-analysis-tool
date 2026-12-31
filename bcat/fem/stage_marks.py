"""Boundary dan beban di setiap stage: yang baru aktif, yang baru dilepas, dan yang tetap aktif, beserta letaknya.

Semuanya dibaca dari model, jadi notasi di gambar stage selalu sama dengan yang dikirim ke MIDAS.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

from bcat.fem.construction import TRAVELLER, WET
from bcat.fem.model import BridgeModel
from bcat.fem.substructure import (BEARING, RESTRAIN, RIGID_PIER, RIGID_PT, RIGID_SS, SHORING, STABILIZER, TEMP_FIX)
from bcat.loads.permanent import WORK_GROUP
from bcat.project.model import Project
from bcat.segmentation.issues import num

SELF, POINT, LINE, PRESTRESS = "SELF", "POINT", "LINE", "PRESTRESS"
LOADS = (SELF, TRAVELLER, WET, POINT, LINE, PRESTRESS)
BOUNDARIES = (RESTRAIN, RIGID_PIER, RIGID_PT, RIGID_SS, BEARING, TEMP_FIX, STABILIZER, SHORING)


@dataclass(frozen=True)
class StageMark:
    """Satu group boundary atau beban di satu stage."""
    kind: str                     # salah satu dari LOADS atau BOUNDARIES
    group: str
    at: tuple[float, ...]         # stasiun setiap titiknya di dek; kosong untuk berat sendiri
    text: str                     # arti dan besarnya
    pier: int | None = None
    change: Literal["on", "off", "keep"] = "keep"

    @property
    def is_load(self) -> bool:
        return self.kind in LOADS


def _groups(project: Project, model: BridgeModel) -> dict[tuple[str, str], StageMark]:
    """Kunci: ``("boundary" | "load", nama group)``."""
    station = {n.id: n.station for n in model.nodes}
    element = {e.id: e for e in model.elements}
    piers = {f"B{project.info.bridge_number}_{p.code}_": i for i, p in enumerate(project.piers)}
    out: dict[tuple[str, str], StageMark] = {}

    def add(kind: str, group: str, at: list[float], text: str) -> None:
        pier = next((i for name, i in piers.items() if group.startswith(name)), None)
        out["load" if kind in LOADS else "boundary", group] = StageMark(
            kind, group, tuple(sorted({round(s, 6) for s in at})), text, pier)

    def boundary(items: list, nodes: Callable, text: Callable[[str, list], str]) -> None:
        found: dict[str, list] = {}
        for item in items:
            found.setdefault(item.group, []).append(item)
        for group, members in found.items():
            kind = next(k for k in BOUNDARIES if re.search(rf"_{k}\d*$", group))
            add(kind, group, [station[n] for m in members for n in nodes(m)], text(kind, members))

    boundary(model.supports, lambda s: [s.node],
             lambda kind, _: "Penahan sementara ujung dek" if kind == STABILIZER else "Dasar pier, jepit")
    boundary(model.springs, lambda s: [s.node], lambda *_: "Dasar pier, pegas")
    boundary(model.props, lambda s: [s.node], lambda _, m: f"Perancah SGCW, {len(m)} pegas tekan")
    boundary(model.rigid_links, lambda r: r.slaves, lambda kind, _: {
        RIGID_PIER: "Rigid link di dalam pier", RIGID_PT: "Rigid link pier table ke pier",
        RIGID_SS: "Rigid link dek ke bearing"}[kind])
    boundary(model.bearings, lambda b: [b.top], lambda _, m: f"{len(m)} bearing")
    boundary(model.fixed_links, lambda f: [f.start], lambda *_: "Fiksasi sementara dek ke pier")

    for load in model.self_weight:
        add(SELF, load.group, [], "Berat sendiri semua elemen yang aktif")
    names = {TRAVELLER: "Traveller", WET: "Beton basah"}
    points: dict[str, list] = {}
    for load in model.element_loads:
        points.setdefault(load.group, []).append(load)
    for group, members in points.items():
        kind = members[0].case if members[0].case in names else POINT
        at = [station[e.start] + m.position * (station[e.end] - station[e.start])
              for m in members for e in [element[m.element]]]
        force, moment = (sum(getattr(m, k) for m in members) for k in ("force", "moment"))
        add(kind, group, at, f"{names.get(kind, 'Beban terpusat')} {num(force, 0)} kN"
            + (f", momen {num(abs(moment), 0)} kNm" if moment else ""))
    lines: dict[str, list] = {}
    for load in model.line_loads:
        if load.group:
            lines.setdefault(load.group, []).append(load)
    for group, members in lines.items():
        ends = [(element[m.element], m) for m in members]
        spans = [(station[e.start], station[e.end], abs(m.value)) for e, m in ends]
        total = sum((b - a) * value for a, b, value in spans)
        length = max(b for _, b, _ in spans) - min(a for a, _, _ in spans)
        what = "Aspal" if group.endswith(WORK_GROUP["asphalt"]) else "Barrier dan beban lain"
        add(LINE, group, [s for a, b, _ in spans for s in (a, b)], f"{what} {num(total / length)} kN/m, jumlah {num(total, 0)} kN")
    tendon = {t.name: t for t in model.tendons}
    pulled: dict[str, list] = {}
    for j in model.jacking:
        pulled.setdefault(j.group, []).append(tendon[j.tendon])
    for group, members in pulled.items():
        at = [station[element[t.elements[0]].start] + float(t.points[k][0]) for t in members for k in (0, -1)]
        add(PRESTRESS, group, at, f"Prategang {len(members)} tendon")
    return out


def stage_marks(project: Project, model: BridgeModel) -> list[tuple[StageMark, ...]]:
    """Untuk setiap stage: yang tetap aktif lebih dulu, lalu yang dilepas, lalu yang diaktifkan."""
    known = _groups(project, model)
    active: dict[tuple[str, str], None] = {}
    out = []
    for s in model.stages:
        on = [("boundary", n) for n in s.boundaries_on] + [("load", n) for n in s.loads_on]
        off = [("boundary", n) for n in s.boundaries_off] + [("load", n) for n in s.loads_off]
        for key in off:
            active.pop(key, None)
        out.append(tuple(replace(known[key], change=change) for change, keys in (
            ("keep", active), ("off", off), ("on", on)) for key in keys if key in known))
        active.update(dict.fromkeys(on))
    return out
