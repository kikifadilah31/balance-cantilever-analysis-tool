"""Beban konstruksi dan construction stage sebagai bagian model netral.

Traveller dan beton basah segmen berikutnya bekerja di ujung elemen yang sudah mengeras:
gaya ke bawah, ditambah momen karena titik beratnya di depan ujung itu (PRD F7).
"""

from __future__ import annotations

from bcat.fem.model import BridgeModel, ConstructionStage, ElementLoad, LoadCase
from bcat.fem.substructure import (BEARING, RESTRAIN, RIGID_PIER, RIGID_PT, RIGID_SS, STABILIZER, TEMP_FIX,
                                   shoring_group)
from bcat.loads.permanent import WORK_GROUP, dead_loads
from bcat.loads.sni_input import deck_elements
from bcat.project.model import MainPier, Project, segment_name
from bcat.segmentation.check import wet_weight
from bcat.segmentation.layout import Block, bearing_station
from bcat.segmentation.profile import DeckSections
from bcat.segmentation.sgcw import sgcw_blocks
from bcat.stages.plan import Event, Schedule

TRAVELLER, WET, OWN = "TRAVELLER", "WET_CONCRETE", "MS"
SELF_WEIGHT = "SW"
CLOSURE = "SGCL"


class _Loads:
    def __init__(self, model: BridgeModel, project: Project, sections: DeckSections):
        self.model, self.project, self.sections = model, project, sections
        self.prefix = f"B{project.info.bridge_number}"
        station = {n.id: n.station for n in model.nodes}
        self.deck = [(e.id, station[e.start], station[e.end]) for e in model.elements if e.notional_size is not None]

    def add(self, case: str, group: str, element: int, position: float, force: float, moment: float) -> None:
        if force <= 0:
            return
        self.model.element_loads.append(ElementLoad(case, group, element, position, force, moment))
        if group not in self.model.load_groups:
            self.model.load_groups.append(group)

    def at_tip(self, case: str, group: str, side: str, station: float, force: float, moment: float) -> None:
        """Beban di depan ujung lengan yang berada di ``station``. ``moment`` = gaya kali jaraknya."""
        outward, end = (1, 2) if side == "US" else (-1, 1)
        element = min(self.deck, key=lambda e: abs(e[end] - station))
        if abs(element[end] - station) > 1e-3:
            raise ValueError(f"tidak ada node dek di stasiun {station:g}")
        self.add(case, group, element[0], float(side == "US"), force, outward * moment)

    def arm(self, i: int, side: str, blocks: dict) -> None:
        pier, traveller = self.project.piers[i], self.project.traveller.weight_kn or 0.0
        name = f"{self.prefix}_{pier.code}"
        for n in range(len(pier.segments) + 1):
            points = [p for p in pier.point_loads if p.segment == n]
            if n:
                block = blocks[i, side, n]
                root, half = (block.start if side == "US" else block.end), block.length / 2
                self.at_tip(TRAVELLER, f"{name}_TR_{side}_{segment_name(n)}", side, root, traveller, traveller * half)
                wet = wet_weight(self.sections, block)
                self.at_tip(WET, f"{name}_WC_{side}_{segment_name(n)}", side, root,
                            wet + sum(p.weight for p in points), wet * half + sum(p.weight * p.offset for p in points))
            for p in points:                      # tetap ada setelah segmennya mengeras
                start = pier.core_length / 2 if n == 0 else pier.root_length + sum(pier.segments[:n - 1])
                self.inside(f"{name}_PL_{side}_{segment_name(n)}",
                            pier.station + (1 if side == "US" else -1) * (start + p.offset), p.weight)

    def inside(self, group: str, station: float, force: float) -> None:
        number, a, b = min(self.deck, key=lambda e: max(e[1] - station, station - e[2]))
        self.add(OWN, group, number, min(max((station - a) / (b - a), 0.0), 1.0), force, 0.0)

    def closure(self, block: Block) -> None:
        piers, rules = self.project.piers, self.project.stages
        arms = [(k, side, at) for k, side, at in ((block.span, "US", block.start), (block.span + 1, "DS", block.end))
                if isinstance(piers[k], MainPier)]
        share = rules.side_share if len(arms) == 1 else rules.middle_share
        traveller, wet = self.project.traveller.weight_kn or 0.0, wet_weight(self.sections, block) * share
        for k, side, station in arms:
            name = f"{self.prefix}_{piers[k].code}"
            half = block.length / 2
            self.at_tip(TRAVELLER, f"{name}_TR_{side}_{CLOSURE}", side, station, traveller, traveller * half)
            self.at_tip(WET, f"{name}_WC_{side}_{CLOSURE}", side, station, wet, wet * half)

    def permanent(self) -> None:
        """Aspal dan barrier, dipasang sesudah jembatan menerus."""
        dead = self.project.loads.dead if self.project.loads else None
        if dead is None or not dead.works:
            return
        case, lines = dead_loads(dead, self.sections.builder.deck_width, deck_elements(self.project, self.sections.layout), self.prefix)
        self.model.load_cases.append(case)
        self.model.line_loads += lines
        self.model.load_groups += [f"{self.prefix}_{WORK_GROUP[work]}" for work in dead.works]

    def run(self) -> None:
        self.model.load_cases += [LoadCase(TRAVELLER, "construction", "Traveller"),
                                  LoadCase(WET, "construction", "Beton basah")]
        blocks = {(b.pier, b.side, b.index): b for b in self.sections.layout.blocks if b.pier is not None}
        for i, pier in enumerate(self.project.piers):
            if isinstance(pier, MainPier):
                for side in ("DS", "US"):
                    self.arm(i, side, blocks)
        for block in self.sections.layout.blocks:
            if block.kind == "closure":
                self.closure(block)
        self.permanent()


# --- stage ------------------------------------------------------------------------------

class _Stages:
    """Menerjemahkan setiap pekerjaan menjadi group yang diaktifkan dan dilepas."""

    def __init__(self, model: BridgeModel, project: Project, sections: DeckSections):
        self.model, self.project = model, project
        self.prefix = f"B{project.info.bridge_number}"
        self.sgcw = {i: found for i in range(len(project.spans)) if (found := sgcw_blocks(sections.layout, i))}
        self.known = {"elements": {g.name for g in model.groups}, "boundaries": set(model.boundary_groups),
                      "loads": set(model.load_groups)}

    def pier_name(self, i: int) -> str:
        return f"{self.prefix}_{self.project.piers[i].code}"

    def _transition(self, span: int) -> tuple[list[str], list[str]]:
        """Bearing Side Pier di ujung bentang samping: group node dan boundary group-nya."""
        name = self.pier_name(0 if span == 0 else span + 1)
        return [f"{name}_BRG_NODE"], [f"{name}_{RIGID_SS}", f"{name}_{BEARING}"]

    def _on_bearing(self, span: int) -> Block:
        """Segmen SGCW di atas garis bearing Side Pier; yang lebih dulu dicor bila sambungannya tepat di situ."""
        line = bearing_station(self.project, 0 if span == 0 else len(self.project.piers) - 1)
        return min(self.sgcw[span], key=lambda b: max(b.start - line, line - b.end, 0.0))

    def _shoring(self, span: int, blocks: list[Block]) -> list[str]:
        return list(dict.fromkeys(f"{self.prefix}_S{span + 1:02d}_{shoring_group(self.project, b)}" for b in blocks))

    def _sides(self, span: int) -> list[str]:
        """Akhiran group beban di lengan yang mengapit closure: ``B1_P02_{}_US``."""
        return [f"{self.pier_name(k)}_{{}}_{side}" for k, side in ((span, "US"), (span + 1, "DS"))
                if isinstance(self.project.piers[k], MainPier)]

    def changes(self, e: Event) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {k: [] for k in ("elements", "boundaries_on", "boundaries_off",
                                                     "loads_on", "loads_off")}
        name = self.pier_name(e.pier) if e.pier is not None else f"{self.prefix}_S{(e.span or 0) + 1:02d}"
        segment = segment_name(e.segment) if e.segment is not None else ""
        arms = [f"{name}_{{}}_{side}_{{}}" for side in ("DS", "US")]

        def loads(kind: str, at: str) -> list[str]:
            return [a.format(kind, at) for a in arms]

        match e.kind:
            case "pier":
                out["elements"] = [f"{name}_PIER"]
                out["boundaries_on"] = [f"{name}_{RESTRAIN}", f"{name}_{RIGID_PIER}"]
            case "pier_table":
                out["elements"] = [f"{name}_DS_SGPT", f"{name}_SGPT", f"{name}_US_SGPT", f"{name}_BRG_NODE"]
                out["boundaries_on"] = [f"{name}_{k}" for k in (RIGID_PT, TEMP_FIX)]
                out["loads_on"] = loads("PL", segment)
            case "stress":
                out["loads_on"] = [f"{name}_PT_{segment}"]
            case "traveller":
                out["loads_on"] = loads("TR", segment)
                out["loads_off"] = loads("TR", segment_name(e.segment - 1)) if e.segment > 1 else []
            case "wet":
                out["loads_on"] = loads("WC", segment)
            case "cast":
                out["elements"] = [f"{name}_{side}_{segment}" for side in ("DS", "US")]
                out["loads_on"], out["loads_off"] = loads("PL", segment), loads("WC", segment)
            case "traveller_closure":
                out["loads_on"] = loads("TR", CLOSURE)
                out["loads_off"] = loads("TR", segment_name(len(self.project.piers[e.pier].segments)))
            case "sgcw":
                cast = [b for b in self.sgcw[e.span] if e.segment in (None, b.index)]
                out["elements"] = [b.name for b in cast]
                out["boundaries_on"] = [f"{name}_{STABILIZER}"] if cast[0] is self.sgcw[e.span][0] else []
                out["boundaries_on"] += self._shoring(e.span, cast)
                if self._on_bearing(e.span) in cast:
                    nodes, boundaries = self._transition(e.span)
                    out["elements"] += nodes
                    out["boundaries_on"] += boundaries
            case "closure_wet":
                out["loads_on"] = [f"{a.format('WC')}_{CLOSURE}" for a in self._sides(e.span)]
            case "closure_cast":
                out["elements"], out["boundaries_off"] = [f"{name}_{CLOSURE}"], [f"{name}_{STABILIZER}"]
                out["loads_off"] = [f"{a.format('WC')}_{CLOSURE}" for a in self._sides(e.span)]
                if e.span in (0, len(self.project.spans) - 1) and e.span not in self.sgcw:
                    nodes, out["boundaries_on"] = self._transition(e.span)
                    out["elements"] += nodes
            case "closure_stress":
                out["loads_on"] = [f"{self.prefix}_PT_S{e.span + 1:02d}"]
            case "shoring_off":
                out["boundaries_off"] = self._shoring(e.span, self.sgcw[e.span])
            case "fixity_off":
                # Bearing baru bekerja di sini. Bila bekerja bersama fiksasi yang sama kakunya, Civil NX kehilangan momennya.
                out["boundaries_on"], out["boundaries_off"] = [f"{name}_{BEARING}"], [f"{name}_{TEMP_FIX}"]
            case "dismantle":
                out["loads_off"] = [f"{a.format('TR')}_{CLOSURE}" for k in range(len(self.project.spans))
                                    for a in self._sides(k)]
            case "barrier" | "asphalt":
                out["loads_on"] = [f"{self.prefix}_{WORK_GROUP[e.kind]}"]
        # Group yang tidak dibuat, misalnya beban terpusat atau SGPT, tidak disebut.
        return {k: [n for n in names if n in self.known[k.split("_")[0]]] for k, names in out.items()}

    def run(self, schedule: Schedule) -> None:
        for k, stage in enumerate(schedule.stages):
            merged: dict[str, dict[str, None]] = {}
            for e in stage.events:
                for key, names in self.changes(e).items():
                    merged.setdefault(key, {}).update(dict.fromkeys(names))
            if k == 0:
                merged["loads_on"] = {SELF_WEIGHT: None} | merged["loads_on"]
            self.model.stages.append(ConstructionStage(
                stage.name, stage.duration, stage.events, age=self.project.durations.concrete_age,
                **{key: tuple(names) for key, names in merged.items()}))


def add_construction(model: BridgeModel, project: Project, sections: DeckSections, schedule: Schedule) -> None:
    """Tambahkan beban konstruksi dan stage. Semua pier harus sudah ada di model."""
    _Loads(model, project, sections).run()
    _Stages(model, project, sections).run(schedule)
