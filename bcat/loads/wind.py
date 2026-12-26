"""Beban angin searah sumbu Y global: pada struktur (EWS) menurut tinggi box di setiap stasiun, dan pada kendaraan (EWL).

Besarannya dari :mod:`bcat.sni.loads.angin` (SNI 1725:2016 Pasal 9.6).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import NamedTuple

from bcat.fem.model import LineLoad, LoadCase
from bcat.loads.sni_input import DeckElement, chord_angle, deck_elements, sni_project
from bcat.project.model import LoadSettings, Project
from bcat.segmentation.layout import TOL
from bcat.segmentation.profile import DeckSections, Section
from bcat.sni.loads import angin
from bcat.sni.models import BebanAngin, ElemenModel

EXPOSURE = {"open": "lahan_terbuka", "suburban": "sub_urban", "city": "kota"}
SIDES = {"P": (1, "searah Y positif"), "N": (-1, "searah Y negatif")}


class WindElement(NamedTuple):
    """Nilai di ujung awal dan akhir satu elemen dek."""
    element: DeckElement
    heights: tuple[float, float]  # bidang yang kena angin, termasuk barrier, m
    loads: tuple[float, float]    # kN/m
    arms: tuple[float, float]     # muka dek di as ke tengah bidang, positif ke atas, m


@dataclass(frozen=True)
class Wind:
    sni: BebanAngin
    barrier: float                # tinggi di atas muka dek yang kena angin, m
    vehicle_height: float         # letak angin pada kendaraan di atas muka dek, m
    angle: float                  # garis lurus ujung ke ujung dek, derajat dari sumbu X
    elements: tuple[WindElement, ...]
    building: bool = False        # angin saat konstruksi (EWK), dengan periode ulang yang lebih pendek

    @cached_property
    def factor(self) -> float:
        """Pengali tekanan karena periode ulangnya."""
        return angin.faktor_konstruksi(self.sni) if self.building else 1.0

    @cached_property
    def speed(self) -> float:
        """V_DZ, km/jam."""
        return angin.kecepatan_rencana(self.sni)

    @cached_property
    def base_pressure(self) -> float:
        """P_B, kPa."""
        return angin.pb_sudut(self.sni, 0)[0] * 1000

    @cached_property
    def pressure(self) -> float:
        """P_D, kPa, sudah dikali ``factor``."""
        return angin.tekanan_rencana(self.base_pressure, self.speed, self.sni.v_b_kmh) * self.factor

    @cached_property
    def minimum(self) -> float:
        """Beban terkecil yang boleh dipakai, kN/m."""
        return angin.minimum_kn_m(self.sni)

    @cached_property
    def vehicle(self) -> float:
        """EWL, kN/m."""
        return float(angin.data_angin()["tabel_31_kendaraan"][0][0])

    @property
    def range(self) -> tuple[float, float]:
        """EWS terkecil dan terbesar, kN/m."""
        values = [v for e in self.elements for v in e.loads]
        return min(values), max(values)


def barrier_height(loads: LoadSettings) -> float:
    """Isian tinggi barrier untuk angin; bila kosong, barrier atau beban lain yang paling tinggi."""
    if loads.wind and loads.wind.barrier is not None:
        return loads.wind.barrier
    edge = [loads.dead.edge.height] if loads.dead.edge else []
    return max([*edge, *(b.height for b in loads.dead.barriers)], default=0.0)


def _face(section: Section) -> tuple[float, float]:
    """Titik tertinggi dan terendah box, termasuk miringnya dek."""
    z = section.outer[:, 1]
    return float(z.max()), float(z.min())


def compute(project: Project, sections: DeckSections, elements: Sequence[DeckElement] | None = None,
            building: float | None = None) -> Wind:
    """Tata letak harus sudah benar dan isian anginnya sudah ada.

    ``building``: periode ulang angin saat konstruksi dalam tahun; saat itu barrier belum ada. ``elements``: hanya elemen ini."""
    loads = project.loads
    if loads is None or loads.wind is None:
        raise ValueError("angin belum diisi")
    w, barrier = loads.wind, 0.0 if building else barrier_height(loads)
    settings = BebanAngin(kondisi_hulu=EXPOSURE[w.exposure], v_b_kmh=w.speed, v_10_kmh=w.speed_10, z_m=w.elevation,
                          sumber_tinggi="penampang", tinggi_tambahan_m=barrier,
                          **({"periode_ulang_konstruksi_tahun": building} if building else {}))
    sni = sni_project(project, sections.layout, []).model_copy(update={"beban_angin": settings})
    result, rows = angin.hitung_angin(sni)[0], []
    for e in deck_elements(project, sections.layout) if elements is None else elements:
        if e.end - e.start <= TOL:
            continue
        faces = [_face(sections.at(s, side)) for s, side in ((e.start, "after"), (e.end, "before"))]
        box = [high - low for high, low in faces]
        value = angin.beban_ews_elemen(sni, ElemenModel(id=e.id, panjang_m=e.end - e.start, tinggi_i_m=box[0],
                                                        tinggi_j_m=box[1]), result, building is not None)
        rows.append(WindElement(e, (box[0] + barrier, box[1] + barrier), value[:2],
                                tuple((high + barrier + low) / 2 for high, low in faces)))
    return Wind(settings, barrier, loads.traffic.force_height, chord_angle(project, sections.layout), tuple(rows),
                building is not None)


def wind_loads(found: Wind) -> tuple[list[LoadCase], list[LineLoad]]:
    cases: list[LoadCase] = []
    lines: list[LineLoad] = []
    for name, kind, text in (("EWS", "wind", "Angin pada struktur"), ("EWL", "wind_live", "Angin pada kendaraan")):
        for letter, (sign, way) in SIDES.items():
            case = f"{name}_{letter}"
            cases.append(LoadCase(case, kind, f"{text} {way}"))
            for e in found.elements:
                if name == "EWS":
                    a, b = e.loads
                    lines.append(LineLoad(case, e.element.id, "global_y", sign * a, "z", e.arms[0], value_end=sign * b,
                                          arm_end=e.arms[1]))
                else:
                    lines.append(LineLoad(case, e.element.id, "global_y", sign * found.vehicle, "z", found.vehicle_height))
    return cases, lines
