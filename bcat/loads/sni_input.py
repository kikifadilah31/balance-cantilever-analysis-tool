"""Masukan mesin SNI dari data proyek: bentang, elemen dek, dan alinyemen tidak diketik ulang."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import NamedTuple

from bcat.fem.superstructure import FIRST_ID, deck_stations
from bcat.project.model import HorizontalElement, Project
from bcat.segmentation.alignment import place
from bcat.segmentation.layout import TOL, Layout
from bcat.sni.models import Alinemen, BebanTB, BebanTD, BebanTR, ElemenModel, Geometri, Proyek, SegmenAlinemen


class DeckElement(NamedTuple):
    """Elemen dek dengan nomor yang sama seperti di model."""
    id: int
    start: float                  # stasiun
    end: float


def deck_elements(project: Project, layout: Layout) -> list[DeckElement]:
    stations = deck_stations(project, layout)
    return [DeckElement(FIRST_ID + k, a, b) for k, (a, b) in enumerate(zip(stations, stations[1:]))]


def span_lengths(project: Project) -> list[float]:
    """Bentang dari as ke as pier; dasar L di rumus BTR dan FBD."""
    return [b.station - a.station for a, b in zip(project.piers, project.piers[1:])]


def _curve(kind: str, start: float, end: float, k1: float, k2: float) -> SegmenAlinemen:
    def radius(k: float) -> float | None:
        return 1 / abs(k) if k else None
    # Radius negatif = belok ke kiri, seperti di alinyemen.
    return SegmenAlinemen(tipe="busur" if kind == "Arc" else "spiral", sta_awal_m=start, sta_akhir_m=end,
                          r_awal_m=radius(k1), r_akhir_m=radius(k2), arah="kiri" if k1 + k2 < 0 else "kanan")


def curves(elements: Sequence[HorizontalElement], start: float) -> list[SegmenAlinemen]:
    """Bagian yang melengkung. Parabola kubik dianggap berkelengkungan linier seperti clothoid."""
    out, at = [], start
    for e in elements:
        a, at = at, at + e.length
        if e.kind == "Straight":
            continue
        k1 = 1 / e.radius_start if e.radius_start else 0.0
        k2 = k1 if e.kind == "Arc" else 1 / e.radius_end if e.radius_end else 0.0
        if k1 * k2 < 0:                           # berbalik arah: dibagi di titik lurusnya
            middle = a + (at - a) * k1 / (k1 - k2)
            out += [_curve(e.kind, a, middle, k1, 0.0), _curve(e.kind, middle, at, 0.0, k2)]
        elif k1 or k2:
            out.append(_curve(e.kind, a, at, k1, k2))
    return out


def sni_project(project: Project, layout: Layout, elements: Sequence[DeckElement]) -> Proyek:
    """Tata letak harus sudah benar dan ``project.loads`` sudah diisi."""
    if project.loads is None:
        raise ValueError("beban belum diisi")
    traffic, stations, spans = project.loads.traffic, [p.station for p in project.piers], span_lengths(project)

    def owner(e: DeckElement) -> int:             # nomor bentang; node selalu ada di as pier
        middle = (e.start + e.end) / 2
        return sum(s <= middle for s in stations[1:-1]) + 1

    alignment = project.alignment
    start = layout.deck_start if alignment.start_station is None else alignment.start_station
    # Elemen yang lebih pendek dari TOL tidak ada, jadi panjangnya selalu positif.
    table = [ElemenModel(id=e.id, panjang_m=e.end - e.start, bentang=owner(e)) for e in elements if e.end - e.start > TOL]
    sni = Proyek(
        geometri=Geometri(tipe="menerus" if len(spans) > 1 else "sederhana", bentang_m=spans,
                          lebar_bersih_m=traffic.roadway_width, lebar_terbeban_m=traffic.loaded_width,
                          jumlah_lajur_override=traffic.lanes),
        beban_td=BebanTD(elemen_model=table, sumber_panjang_bentang="geometri"),
        beban_tb=BebanTB(bentuk="terpusat" if traffic.braking == "point" else "merata",
                         eksentrisitas_m=traffic.force_height, jumlah_lajur_searah=traffic.braking_lanes),
        beban_tr=BebanTR(kecepatan_kmh=traffic.speed, eksentrisitas_m=traffic.force_height),
        alinemen=Alinemen(sta_awal_jembatan_m=layout.deck_start if elements else stations[0],
                          segmen=curves(alignment.horizontal, start)))
    return sni


def chord_angle(project: Project, layout: Layout) -> float:
    """Arah memanjang jembatan: garis lurus dari ujung ke ujung dek, derajat dari sumbu X model.

    Bukan dari as pier, karena as Side Pier boleh berada di luar alinyemen."""
    a, b = place(project.alignment, [layout.deck_start, layout.deck_end], layout.deck_start)
    return round(math.degrees(math.atan2(b.y - a.y, b.x - a.x)), 4) + 0.0
