"""Model kantilever terpanjang, dipotong dari model lengkap.

Isinya hanya pier utama, pier table, dan segmen yang sudah keras, dengan stage yang sama sampai beton basah segmen terakhir.
Karena stage terakhirnya di situ, beban statik bekerja di kantilever yang masih bebas.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from bcat.fem.model import BridgeModel, ConstructionStage
from bcat.loads.build import add_construction_loads
from bcat.loads.combine import Combined
from bcat.loads.construction import Construction
from bcat.project.model import Project
from bcat.segmentation.profile import DeckSections
from bcat.stages.longest import Longest, title
from bcat.stages.plan import Schedule, stage_name



@dataclass(frozen=True)
class Cantilever:
    case: Longest
    name: str
    model: BridgeModel
    loads: Construction
    combined: Combined


_LISTS = ("elements", "boundaries_on", "boundaries_off", "loads_on", "loads_off")


def _stages(model: BridgeModel, project: Project, schedule: Schedule, case: Longest) -> list[ConstructionStage]:
    """Stage sampai kantilever terpanjang, hanya dengan pekerjaan di pier yang ikut. Stage tanpa pekerjaan itu lebur ke
    stage sebelumnya, supaya umur betonnya tidak berubah."""
    owners = tuple(f"B{project.info.bridge_number}_{project.piers[i].code}_" for i in case.piers)
    whole = [g.group for g in model.self_weight]
    out: list[ConstructionStage] = []
    for k, stage in enumerate(model.stages[:case.stage + 1]):
        events = tuple(e for e in stage.events if e.pier in case.piers)
        if not events:
            if out:
                out[-1] = replace(out[-1], duration=out[-1].duration + stage.duration)
            continue
        lists = {name: tuple(x for x in getattr(stage, name) if x.startswith(owners)) for name in _LISTS}
        if not out:
            lists["loads_on"] = (*whole, *lists["loads_on"])
        out.append(replace(stage, name=stage_name(project, k, len(schedule.stages), events), events=events, **lists))
    return out


def cut_model(model: BridgeModel, project: Project, schedule: Schedule, case: Longest) -> BridgeModel:
    """Tanpa beban layan. Nomor node, elemen, dan penampangnya sama dengan di model lengkap."""
    if not model.stages:
        raise ValueError("model belum punya construction stage")
    stages = _stages(model, project, schedule, case)
    parts, boundaries, loads = ({n for s in stages for n in getattr(s, name)} for name in ("elements", "boundaries_on", "loads_on"))
    groups = [g for g in model.groups if g.name in parts]
    ids = {e for g in groups for e in g.elements}
    elements = [e for e in model.elements if e.id in ids]
    nodes = {n for g in groups for n in g.nodes}
    sections, materials = {e.section for e in elements}, {e.material for e in elements}
    jacking = [j for j in model.jacking if j.group in loads]
    pulled = {j.tendon for j in jacking}
    tendons = [t for t in model.tendons if t.name in pulled]
    kinds = [p for p in model.tendon_properties if any(t.property == p.name for t in tendons)]
    materials |= {p.material for p in kinds}
    placed = [p for p in model.element_loads if p.group in loads]
    cases = {w.case for w in model.self_weight} | {p.case for p in placed} | {j.case for j in jacking}

    def held(items: list) -> list:
        return [x for x in items if x.group in boundaries]

    return BridgeModel(
        base=model.base, nodes=[n for n in model.nodes if n.id in nodes], elements=elements,
        sections=[s for s in model.sections if s.id in sections], prismatic=[s for s in model.prismatic if s.id in sections],
        materials=[m for m in model.materials if m.id in materials],
        time_dependent=[t for t in model.time_dependent if t.material in materials], groups=groups,
        boundary_groups=[b for b in model.boundary_groups if b in boundaries], supports=held(model.supports),
        springs=held(model.springs), props=held(model.props), rigid_links=held(model.rigid_links), bearings=held(model.bearings),
        fixed_links=held(model.fixed_links), node_axes={n: a for n, a in model.node_axes.items() if n in nodes},
        load_groups=[g for g in model.load_groups if g in loads], load_cases=[c for c in model.load_cases if c.name in cases],
        self_weight=list(model.self_weight), element_loads=placed, tendon_properties=kinds, tendons=tendons, jacking=jacking,
        stages=stages)


def build_cantilever(model: BridgeModel, project: Project, sections: DeckSections, schedule: Schedule, case: Longest) -> Cantilever:
    """Model lengkap ``model`` dipotong di ``case``, lalu ditambah beban konstruksi dan kombinasinya."""
    cut = cut_model(model, project, schedule, case)
    return Cantilever(case, title(project, case), cut, *add_construction_loads(cut, project, sections, case))
