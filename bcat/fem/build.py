"""Model jembatan lengkap sebagai model netral: struktur atas, tendon, pier dan tumpuan, construction stage, lalu beban layan."""

from __future__ import annotations

from bcat.fem.construction import add_construction
from bcat.fem.model import BridgeModel, Jacking, LoadCase, Tendon, TendonProperty
from bcat.fem.substructure import add_substructure
from bcat.fem.superstructure import STRAND, build_superstructure, deck_stations
from bcat.loads.build import add_loads
from bcat.project.model import Project
from bcat.segmentation.layout import TOL, Layout, build_layout
from bcat.segmentation.profile import DeckSections
from bcat.stages.plan import Schedule, build_schedule
from bcat.substructure.check import pier_issues
from bcat.tendon.plan import DeckSurface, TendonPlan, build_plan, tendon_path

PRESTRESS = "PR"


def add_tendons(model: BridgeModel, project: Project, plan: TendonPlan, surface: DeckSurface) -> None:
    """Tambahkan tendon dan prategangnya. Nomor elemen dibaca dari node di stasiun angkurnya."""
    if not plan.tendons:
        return
    strand, kind = project.materials.strand, project.materials.tendon
    name = kind.name.strip()
    model.tendon_properties.append(TendonProperty(
        name, STRAND, strand.area * kind.strands * 1e-6, kind.duct, strand.fpu, strand.fpy, strand.relaxation,
        strand.friction, strand.wobble, strand.anchor_slip))
    model.load_cases.append(LoadCase(PRESTRESS, "prestress", "Prategang (primer)"))
    model.load_groups += plan.groups
    station = {n.id: n.station for n in model.nodes}
    for t in plan.tendons:
        elements = tuple(e.id for e in model.elements
                         if station[e.start] >= t.start - TOL and station[e.end] <= t.end + TOL)
        points = tendon_path(t, surface)
        points[:, 0] -= t.start
        model.tendons.append(Tendon(t.name, name, elements, points))
        model.jacking.append(Jacking(PRESTRESS, t.group, t.name, strand.jacking_stress, t.stressing))


def build_model(project: Project, layout: Layout | None = None, sections: DeckSections | None = None,
                plan: TendonPlan | None = None, schedule: Schedule | None = None) -> BridgeModel:
    """Tata letak, data tendon, dan data pier harus sudah benar; bila tidak, ``ValueError``.

    Construction stage hanya dibuat bila semua pier punya kolom, karena tanpa itu dek tidak bertumpu.
    """
    layout = layout or build_layout(project)
    sections = sections or DeckSections(project, layout)
    plan = plan or build_plan(project, layout)
    model = build_superstructure(project, layout, sections)
    if not plan.ok:
        raise ValueError("data tendon belum benar")
    if any(i.level == "error" for i in pier_issues(project, sections)):
        raise ValueError("data pier dan tumpuan belum benar")
    add_tendons(model, project, plan, DeckSurface(project, sections, deck_stations(project, layout)))
    add_substructure(model, project, sections)    # sesudah tendon, yang mencari elemennya menurut stasiun
    if all(p.column for p in project.piers):
        add_construction(model, project, sections, schedule or build_schedule(project, layout, plan))
    add_loads(model, project, sections)
    return model
