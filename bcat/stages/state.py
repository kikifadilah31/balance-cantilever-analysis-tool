"""Keadaan jembatan di setiap stage: yang sudah aktif, letak traveller, dan tendon yang sudah ditarik."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from bcat.project.model import Project, segment_name
from bcat.segmentation.layout import Layout
from bcat.segmentation.sgcw import sgcw_blocks, sgcw_name
from bcat.stages.plan import Event, Schedule, Stage

WORK = {"pier": "Pier", "pier_table": "Pier table dicor", "stress": "Stressing pier table", "traveller": "Traveller maju",
        "wet": "Beton basah", "cast": "Segmen aktif", "traveller_closure": "Traveller di closure",
        "closure_wet": "Beton basah closure", "closure_cast": "Closure aktif",
        "closure_stress": "Stressing bentang", "shoring_off": "Perancah dibongkar", "fixity_off": "Fiksasi dilepas",
        "dismantle": "Traveller dibongkar", "barrier": "Barrier dipasang", "asphalt": "Aspal dihampar", "long_term": "Rangkak dan susut"}


def describe(project: Project, events: Iterable[Event]) -> str:
    """Pekerjaan sejenis digabung: ``Beton basah SG05 (P2, P3)``."""
    found: dict[str, list[str]] = {}
    for e in events:
        if e.kind == "sgcw":
            what = f"{sgcw_name(e.segment or 0)} di perancah"
        else:
            what = ("Stressing" if e.kind == "stress" and e.segment else WORK[e.kind]) + (f" {segment_name(e.segment)}" if e.segment else "")
        where = project.piers[e.pier].id if e.pier is not None else f"S{e.span + 1:02d}" if e.span is not None else ""
        found.setdefault(what, []).append(where)
    return "; ".join(f"{what} ({', '.join(where)})" if any(where) else what for what, where in found.items())


@dataclass(frozen=True)
class StageState:
    """Keadaan sesudah semua pekerjaan di awal stage berlaku, sama dengan yang aktif di model."""
    stage: Stage
    blocks: frozenset[str]        # nama ruas dek yang aktif
    wet: frozenset[str]           # ruas yang beton basahnya sedang dipikul
    travellers: dict[tuple[int, str], str]        # (pier, DS/US) -> ruas yang sedang dikerjakan traveller itu
    tendons: frozenset[str]       # group prategang yang sudah ditarik
    piers: frozenset[int]
    shoring: frozenset[int]       # bentang yang SGCW-nya masih di atas perancah
    fixed: frozenset[int]         # pier yang masih memakai fiksasi sementara
    new_blocks: frozenset[str]
    new_tendons: frozenset[str]


def stage_states(project: Project, layout: Layout, schedule: Schedule) -> list[StageState]:
    prefix = f"B{project.info.bridge_number}"
    named = {(b.pier, b.side, b.index): b.name for b in layout.blocks if b.pier is not None}
    in_span = {(b.kind, b.span): b.name for b in layout.blocks if b.kind == "closure"}
    blocks, wet, tendons, piers, shoring, fixed = (set() for _ in range(6))
    travellers: dict[tuple[int, str], str] = {}
    out: list[StageState] = []

    def pair(e: Event) -> set[str]:
        return {named[e.pier, side, e.segment] for side in ("DS", "US") if (e.pier, side, e.segment) in named}

    def apply(e: Event) -> None:
        match e.kind:
            case "pier":
                piers.add(e.pier)
            case "pier_table":
                blocks.update(pair(e) | {named[e.pier, None, 0]})
                if project.piers[e.pier].kind == "bearing":
                    fixed.add(e.pier)
            case "stress":
                tendons.add(f"{prefix}_{project.piers[e.pier].code}_PT_{segment_name(e.segment)}")
            case "traveller":
                travellers.update({(e.pier, side): named[e.pier, side, e.segment] for side in ("DS", "US")})
            case "wet":
                wet.update(pair(e))
            case "cast":
                blocks.update(pair(e))
                wet.difference_update(pair(e))
            case "traveller_closure":
                for side, span in (("DS", e.pier - 1), ("US", e.pier)):
                    travellers.pop((e.pier, side), None)
                    if ("closure", span) in in_span:
                        travellers[e.pier, side] = in_span["closure", span]
            case "sgcw":
                blocks.update(b.name for b in sgcw_blocks(layout, e.span) if e.segment in (None, b.index))
                shoring.add(e.span)
            case "closure_wet":
                wet.update({in_span[k] for k in [("closure", e.span)] if k in in_span})
            case "closure_cast":
                name = in_span.get(("closure", e.span))
                blocks.update({name} - {None})
                wet.discard(name)
            case "closure_stress":
                tendons.add(f"{prefix}_PT_S{e.span + 1:02d}")
            case "shoring_off":
                shoring.discard(e.span)
            case "fixity_off":
                fixed.discard(e.pier)
            case "dismantle":
                travellers.clear()

    for stage in schedule.stages:
        old_blocks, old_tendons = frozenset(blocks), frozenset(tendons)
        for e in stage.events:
            apply(e)
        out.append(StageState(stage, frozenset(blocks), frozenset(wet), dict(travellers), frozenset(tendons),
                              frozenset(piers), frozenset(shoring), frozenset(fixed),
                              frozenset(blocks) - old_blocks, frozenset(tendons) - old_tendons))
    return out

