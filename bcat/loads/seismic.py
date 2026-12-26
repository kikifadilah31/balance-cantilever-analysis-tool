"""Respons spektra rencana dan load case gempa mendatar. SNI 2833:2016 Pasal 5."""

from __future__ import annotations

from dataclasses import dataclass

from bcat.fem.model import ResponseSpectrum, SpectrumCase, SpectrumFunction
from bcat.loads.permanent import SUPERIMPOSED
from bcat.loads.sni_input import chord_angle
from bcat.project.model import Project
from bcat.segmentation.layout import Layout
from bcat.sni.loads import spektrum
from bcat.sni.loads.spektrum import ParameterSpektrum
from bcat.sni.models import SpektrumSNI2833

FUNCTION = "SNI2833"
#: Ragam paling sedikit di model kantilever. Arah tegaknya baru melibatkan 90% massa di ragam ke-37 pada proyek contoh.
CONSTRUCTION_MODES = 60


@dataclass(frozen=True)
class Seismic:
    sni: SpektrumSNI2833
    parameters: ParameterSpektrum
    points: tuple[tuple[float, float], ...]       # periode (detik) dan percepatan (g)
    angle: float                                  # tali busur dari ujung ke ujung dek, derajat dari sumbu X


def compute(project: Project, layout: Layout) -> Seismic:
    """Tata letak harus sudah benar dan isian gempanya sudah ada."""
    if project.loads is None or project.loads.seismic is None:
        raise ValueError("gempa belum diisi")
    s = project.loads.seismic
    sni = SpektrumSNI2833(aktif=True, pga=s.pga, ss=s.ss, s1=s.s1, kelas_situs=s.site, nama_fungsi=FUNCTION, jumlah_ragam=s.modes)
    return Seismic(sni, spektrum.parameter_spektrum(sni), tuple(spektrum.kurva(sni)), chord_angle(project, layout))


def construction_functions(found: Seismic) -> tuple[SpectrumFunction, SpectrumFunction]:
    """Spektrum mendatar dan tegak saat konstruksi: setengah spektrum rencana, dan dua pertiga dari itu untuk arah tegak."""
    name = found.sni.nama_fungsi
    return tuple(SpectrumFunction(f"{name}_{suffix}", tuple(spektrum.kurva(found.sni, scale))) for suffix, scale in (
        ("K", 1 / spektrum.pembagi_konstruksi()), ("KV", spektrum.skala_vertikal_konstruksi())))


def construction_loads(found: Seismic, masses: tuple[tuple[str, float], ...]) -> ResponseSpectrum:
    """Gempa di kantilever: EQK mendatar di dua arah, dan EQK_Z tegak."""
    flat, upright = construction_functions(found)
    return ResponseSpectrum((flat, upright), found.sni.redaman, max(found.sni.jumlah_ragam, CONSTRUCTION_MODES),
                            (SpectrumCase("EQK_X_000", flat.name, found.angle), SpectrumCase("EQK_Y_000", flat.name, found.angle + 90),
                             SpectrumCase("EQK_Z", upright.name, vertical=True)), masses)


def seismic_loads(project: Project, found: Seismic) -> ResponseSpectrum:
    """``000`` di nama load case adalah sudut terhadap arah memanjang jembatan, seperti di generator kombinasi."""
    masses = ((SUPERIMPOSED, 1.0),) if any((project.loads.dead.asphalt, project.loads.dead.edge, project.loads.dead.barriers)) else ()
    name = found.sni.nama_fungsi
    return ResponseSpectrum((SpectrumFunction(name, found.points),), found.sni.redaman, found.sni.jumlah_ragam,
                            (SpectrumCase("EQ_X_000", name, found.angle), SpectrumCase("EQ_Y_000", name, found.angle + 90)), masses)
