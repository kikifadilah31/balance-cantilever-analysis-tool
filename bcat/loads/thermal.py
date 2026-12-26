"""Temperatur seragam (EUN), gradien temperatur (TG), dan penurunan pier (ES). SNI 1725:2016 Pasal 9.2 dan 9.3."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np

from bcat.fem.model import (BridgeModel, ElementTemperature, HeatStrip, LoadCase, NodeForce, Settlement, TemperatureGradient)
from bcat.fem.substructure import RESTRAIN
from bcat.loads.sni_input import DeckElement, deck_elements
from bcat.project.model import MainPier, Project, ThermalLoads, TransitionPier
from bcat.segmentation.profile import DeckSections, Section
from bcat.sni import sni_data

GRADIENT = "TG_P"                 # SNI 1725 hanya memberi gradien positif
#: Gradien sampai ke nol dibagi dua lapis, karena di situ pelat atas berakhir dan lebar betonnya berubah.
_LOWER = 2


class GradientPoint(NamedTuple):
    depth: float                  # dari muka atas dek, m
    temperature: float


def profile(thermal: ThermalLoads) -> list[GradientPoint]:
    """T1 di muka atas, T2 di bawahnya, lalu nol (SNI 1725:2016 Gambar 29)."""
    data = sni_data.sni()["beban_temperatur"]
    second = float(data["kedalaman_t2_m"])
    return [GradientPoint(0.0, thermal.gradient_top), GradientPoint(second, thermal.gradient_second),
            GradientPoint(round(second + float(data["a_t_m"]), 9), 0.0)]


def concrete_width(section: Section, depth: float) -> float:
    """Lebar beton pada satu kedalaman, tanpa rongganya."""
    total = 0.0
    for ring, sign in zip(section.rings, (1, -1)):
        a, b = ring[:-1], ring[1:]
        cut = (a[:, 1] < -depth) != (b[:, 1] < -depth)
        a, b = a[cut], b[cut]
        x = np.sort(a[:, 0] + (b[:, 0] - a[:, 0]) * (-depth - a[:, 1]) / (b[:, 1] - a[:, 1]))
        total += sign * float((x[1::2] - x[::2]).sum())
    return total


def heated_width(section: Section, top: GradientPoint, bottom: GradientPoint) -> float:
    """Lebar rata-rata satu lapis yang memberi gaya temperatur sama dengan bentuk sebenarnya.

    Di antara dua titik sudut lebarnya linier, jadi dua titik Gauss sudah memberi integral yang tepat."""
    corners = {round(-float(z), 9) for ring in section.rings for z in ring[:, 1]}
    cuts = [top.depth, *sorted(d for d in corners if top.depth < d < bottom.depth), bottom.depth]
    force = heat = 0.0
    for a, b in zip(cuts, cuts[1:]):
        for d in ((a + b) / 2 - (b - a) / 12 ** 0.5, (a + b) / 2 + (b - a) / 12 ** 0.5):
            t = float(np.interp(d, [top.depth, bottom.depth], [top.temperature, bottom.temperature]))
            force += t * concrete_width(section, d) * (b - a) / 2
            heat += t * (b - a) / 2
    return force / heat


def strips(thermal: ThermalLoads, *sections: Section) -> tuple[HeatStrip, ...]:
    """Lapis yang dipanaskan; lebarnya rata-rata dari semua penampang yang diberikan (tanpa superelevasi)."""
    first, second, last = profile(thermal)
    levels = [first, *(GradientPoint(round(second.depth + (last.depth - second.depth) * k / _LOWER, 9),
                                     second.temperature * (1 - k / _LOWER)) for k in range(_LOWER + 1))]
    return tuple(HeatStrip(a.depth, b.depth, a.temperature, b.temperature,
                           round(sum(heated_width(s, a, b) for s in sections) / len(sections), 4))
                 for a, b in zip(levels, levels[1:]))


@dataclass(frozen=True)
class Thermal:
    settings: ThermalLoads
    gradients: tuple[tuple[DeckElement, tuple[HeatStrip, ...]], ...]


def compute(project: Project, sections: DeckSections) -> Thermal:
    """Tata letak harus sudah benar dan isian suhunya sudah ada."""
    if project.loads is None or project.loads.thermal is None:
        raise ValueError("suhu belum diisi")
    thermal, known = project.loads.thermal, {}

    def heated(e: DeckElement) -> tuple[HeatStrip, ...]:
        # Kedalaman diukur tegak dari muka dek setempat, jadi superelevasi tidak mengubah lebarnya.
        ends = [sections.at(s, side) for s, side in ((e.start, "after"), (e.end, "before"))]
        flat = [sections.builder.flat(s.dims, s.solid) for s in ends]
        key = tuple(map(id, flat))
        if key not in known:
            known[key] = strips(thermal, *flat)
        return known[key]

    return Thermal(thermal, tuple((e, heated(e)) for e in deck_elements(project, sections.layout)))


def thermal_loads(found: Thermal) -> tuple[list[LoadCase], list[ElementTemperature], list[TemperatureGradient]]:
    """Temperatur hanya bekerja di dek; pier tidak ikut, sama seperti model acuan."""
    changes = (("EUN_P", found.settings.rise, "naik"), ("EUN_N", -found.settings.drop, "turun"))
    cases = [LoadCase(name, "temperature", f"Temperatur seragam {way}") for name, _, way in changes]
    cases.append(LoadCase(GRADIENT, "gradient", "Temperatur gradien positif"))
    return (cases, [ElementTemperature(name, e.id, change) for name, change, _ in changes for e, _ in found.gradients],
            [TemperatureGradient(GRADIENT, e.id, layers) for e, layers in found.gradients])


# --- penurunan ------------------------------------------------------------------------------

def settled(project: Project) -> list[tuple[str, MainPier | TransitionPier]]:
    """Load case dan pier yang turun, satu load case per pier. Pier tanpa kolom belum punya dasar di model."""
    piers: Sequence = [p for p in project.piers if p.settlement and p.column]
    return [(f"ES_{k}", p) for k, p in enumerate(piers, 1)]


def spring_force(pier: MainPier | TransitionPier) -> float:
    """Gaya ke bawah yang setara dengan turunnya tanah di bawah pegas dasar pier, kN."""
    return pier.base.vertical * (pier.settlement or 0.0) if pier.base else 0.0


def add_settlements(model: BridgeModel, project: Project) -> None:
    """Tumpuan jepit diturunkan langsung. Penurunan tumpuan tidak berlaku untuk pegas, jadi di sana dipakai gaya setaranya."""
    for case, pier in settled(project):
        group = f"B{project.info.bridge_number}_{pier.code}_{RESTRAIN}"
        model.load_cases.append(LoadCase(case, "settlement", f"Penurunan {pier.id} sebesar {pier.settlement * 1000:g} mm"))
        node = next(s.node for s in (*model.supports, *model.springs) if s.group == group)
        if pier.base:
            model.node_forces.append(NodeForce(case, node, -spring_force(pier)))
        else:
            model.settlements.append(Settlement(case, node, pier.settlement))
