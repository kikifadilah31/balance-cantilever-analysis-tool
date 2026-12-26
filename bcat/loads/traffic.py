"""Beban lalu lintas per pola papan catur: BTR, BGT, gaya rem (TB), dan gaya sentrifugal (TR).

Besarannya dari :mod:`bcat.sni.loads.lane_d` (SNI 1725:2016 Pasal 8.3, 8.6 sampai 8.8).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from typing import NamedTuple

from bcat.fem.model import LineLoad, LoadCase, PointForce
from bcat.loads.sni_input import DeckElement, deck_elements, sni_project
from bcat.project.model import Project
from bcat.segmentation.layout import Layout
from bcat.sni.combos import daftar_pola_proyek
from bcat.sni.loads import lane_d
from bcat.sni.loads.lane_d import HasilPola
from bcat.sni.models import Proyek


def spans_text(numbers: Sequence[int]) -> str:
    *rest, last = map(str, numbers)
    return f"bentang {', '.join(rest)} dan {last}" if rest else f"bentang {last}"


class Bend(NamedTuple):
    """Ruas dek yang menerima gaya sentrifugal merata."""
    start: float                  # stasiun
    end: float
    load: float                   # kN/m; positif ke kiri bila melihat ke stasiun naik
    radius: float


@dataclass(frozen=True)
class Traffic:
    """Hasil semua pola. ``sni`` adalah masukan yang dipakai mesin SNI."""
    sni: Proyek
    elements: tuple[DeckElement, ...]
    patterns: tuple[HasilPola, ...]

    @cached_property
    def lanes(self) -> int:
        return lane_d.jumlah_lajur_proyek(self.sni)

    @cached_property
    def lanes_from_width(self) -> int:
        """Jumlah lajur menurut Tabel 11."""
        g = self.sni.geometri
        return lane_d.jumlah_lajur(g.lebar_bersih_m, g.median)

    @cached_property
    def braking_lanes(self) -> int:
        return lane_d.jumlah_lajur_rem(self.sni)

    @cached_property
    def equivalent_length(self) -> float:
        """L_E untuk FBD."""
        return lane_d.panjang_ekuivalen(self.sni.geometri.bentang_m, self.sni.geometri.tipe)

    @cached_property
    def curved(self) -> bool:
        """Ada bagian dek yang melengkung."""
        return any(p.tr_bentang for p in self.patterns)

    @cached_property
    def _place(self) -> dict[int, DeckElement]:
        return {e.id: e for e in self.elements}

    def station(self, element: int, ratio: float) -> float:
        e = self._place[element]
        return e.start + ratio * (e.end - e.start)

    def points(self, p: HasilPola) -> list[float]:
        """Stasiun BGT, yang juga tempat gaya rem terpusat."""
        return [self.station(e, r) for _, e, r in p.titik_bgt]

    def bends(self, p: HasilPola) -> list[Bend]:
        """Ruas dek yang menerima gaya sentrifugal, digabung bila bersambung dan bebannya sama."""
        out: list[Bend] = []
        for g in p.tr_bentang:
            load = g.tanda * p.w_tr(g)
            for e, a, b in g.bagian:
                start, end = self.station(e, a), self.station(e, b)
                if out and abs(out[-1].end - start) < 1e-6 and abs(out[-1].load - load) < 1e-9:
                    out[-1] = out[-1]._replace(end=end)
                else:
                    out.append(Bend(start, end, load, g.r_m or 0.0))
        return sorted(out)

    def bend_load(self, p: HasilPola) -> float:
        """Beban merata gaya sentrifugal terbesar, kN/m; positif ke kiri bila melihat ke stasiun naik."""
        return max((g.tanda * p.w_tr(g) for g in p.tr_bentang), key=abs, default=0.0)


def _both_ways(sni: Proyek, patterns: Sequence[HasilPola]) -> list[HasilPola]:
    """Alinyemen yang berbelok ke dua arah: gaya sentrifugal dihitung sendiri untuk tiap arah belok.

    Mesin SNI menganggap belokan yang bersambung sebagai satu lengkung dengan satu arah gaya."""
    turns = [[s for s in sni.alinemen.segmen if s.arah == way] for way in ("kiri", "kanan")]
    if not all(turns):
        return list(patterns)
    forces = [lane_d.gaya_sentrifugal_per_bentang(sni.model_copy(update={
        "alinemen": sni.alinemen.model_copy(update={"segmen": segments})})) for segments in turns]
    return [replace(p, tr_bentang=tuple(f[b] for f in forces for b in p.bentang_terbeban if b in f and f[b].c > 0)) for p in patterns]


def compute(project: Project, layout: Layout) -> Traffic:
    elements = deck_elements(project, layout)
    sni = sni_project(project, layout, elements)
    return Traffic(sni, tuple(elements), tuple(_both_ways(sni, lane_d.hitung_proyek(sni, daftar_pola_proyek(sni)))))


def traffic_loads(project: Project, found: Traffic) -> tuple[list[LoadCase], list[LineLoad], list[PointForce]]:
    """Nama load case mengikuti generator kombinasi: nomor urut pola di belakang kodenya."""
    height = project.loads.traffic.force_height
    cases: list[LoadCase] = []
    lines: list[LineLoad] = []
    points: list[PointForce] = []

    def case(code: str, p: HasilPola, text: str) -> str:
        name = f"{code}_{p.indeks}"
        cases.append(LoadCase(name, "live", f"{text} - pola {p.pola} ({spans_text(p.bentang_terbeban)})"))
        return name

    for p in found.patterns:
        name = case("BTR", p, "Beban lajur D terbagi rata")
        lines += [LineLoad(name, e, "vertical", -p.w_btr_kn_per_m) for e in p.elemen_btr]
        name = case("BGT", p, "Beban lajur D garis terpusat")
        points += [PointForce(name, e, r, "vertical", -p.p_bgt_kn) for _, e, r in p.titik_bgt]
    for p in found.patterns:
        name = case("TB", p, "Gaya rem")
        if project.loads.traffic.braking == "point":
            points += [PointForce(name, e, r, "longitudinal", force, "z", height) for _, e, r, force in p.p_tb_per_bentang]
        else:
            lines += [LineLoad(name, e, "longitudinal", p.w_tb_per_garis, "z", height) for e in p.elemen_btr]
    if found.curved:
        for p in found.patterns:                  # pola yang bentangnya lurus tetap punya load case, tanpa beban
            name = case("TR", p, "Gaya sentrifugal")
            lines += [LineLoad(name, e, "transverse", g.tanda * p.w_tr(g), "z", height, a, b)
                      for g in p.tr_bentang for e, a, b in g.bagian]
    return cases, lines, points
