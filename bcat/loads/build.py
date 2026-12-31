"""Menambahkan beban dan kombinasinya ke model netral: beban layan di model lengkap, beban konstruksi di model kantilever
terpanjang. Semuanya load case statik di luar construction stage; MA sudah dipasang :mod:`bcat.fem.construction` bila stage-nya ada."""

from __future__ import annotations

from bcat.fem.model import BridgeModel
from bcat.loads import combine, construction, seismic, thermal, wind
from bcat.loads.combine import Combined
from bcat.loads.construction import Construction
from bcat.loads.permanent import dead_loads
from bcat.loads.sni_input import deck_elements
from bcat.loads.traffic import compute, traffic_loads
from bcat.project.model import Project
from bcat.segmentation.profile import DeckSections
from bcat.stages.longest import Longest


def add_loads(model: BridgeModel, project: Project, sections: DeckSections) -> None:
    """Tanpa ``project.loads`` modelnya tidak berubah. Dipanggil sesudah tumpuan pier ada."""
    if (loads := project.loads) is None:
        return
    layout = sections.layout
    if loads.dead.works and not model.stages:
        case, lines = dead_loads(loads.dead, sections.builder.deck_width, deck_elements(project, layout))
        model.load_cases.append(case)
        model.line_loads += lines
    traffic = compute(project, layout)
    cases, lines, points = traffic_loads(project, traffic)
    model.load_cases += cases
    model.line_loads += lines
    model.point_forces += points
    if loads.wind:
        cases, lines = wind.wind_loads(wind.compute(project, sections))
        model.load_cases += cases
        model.line_loads += lines
    if loads.thermal:
        cases, model.temperatures, model.gradients = thermal.thermal_loads(thermal.compute(project, sections))
        model.load_cases += cases
    thermal.add_settlements(model, project)
    if loads.seismic:
        model.spectrum = seismic.seismic_loads(project, seismic.compute(project, layout))
    if model.stages:                              # MS, MA, PR, dan SH adalah hasil construction stage
        model.combinations = combine.compute(project, traffic).combinations()


def add_construction_loads(model: BridgeModel, project: Project, sections: DeckSections,
                           case: Longest) -> tuple[Construction, Combined]:
    """``model``: model yang sudah dipotong di kantilever terpanjang."""
    found = construction.compute(project, sections, model, case)
    construction.add_loads(model, project, sections, found)
    combined = combine.compute_construction(project, sections.layout, case.piers)
    model.combinations = combined.combinations()
    return found, combined
