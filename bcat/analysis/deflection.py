"""Lendutan beban hidup setiap bentang terhadap batasnya: L dibagi 800, dengan L di antara titik belok.

Bebannya yang lebih besar dari satu truk dengan FBD atau BTR saja, tanpa BGT, dengan faktor 1,0 (SNI 1725:2016 Ps. 8.4.6.1).
Titik belok dibaca dari momen akibat beban yang sama (Pedoman 13/P/BM/2025 Ps. 5.4.2.3)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

import numpy as np

from bcat.analysis.forces import COMPONENTS, ModelForces
from bcat.analysis.response import MOVES, Response
from bcat.fem.model import BridgeModel
from bcat.loads.traffic import Traffic
from bcat.segmentation.layout import TOL
from bcat.sni.loads.lalu_lintas import berat_truk_kn, fbd_truk

CLAUSE = "SNI 1725 Ps. 8.4.6.1 dan Pedoman 13/P/BM/2025 Ps. 5.4.2.3"
_DOWN, _BENDING = MOVES.index("DZ"), COMPONENTS.index("My")


class SpanDeflection(NamedTuple):
    """Beban yang paling dekat dengan batasnya di satu bentang. Lendutan dalam m, positif ke bawah."""
    span: str
    load: str                     # load case-nya, misalnya ``BTR_2``
    truck: bool                   # satu truk, dihitung dari ``load``
    value: float
    station: float
    start: float                  # titik belok, atau bearing di ujung jembatan
    end: float
    limit: float
    lane: float                   # terbesar akibat BTR + BGT, hanya pembanding
    lane_load: str                # polanya, misalnya ``BTR_2 + BGT_2``

    @property
    def length(self) -> float:
        return self.end - self.start

    @property
    def use(self) -> float:
        return self.value / self.limit

    @property
    def ok(self) -> bool:
        return self.value <= self.limit + 1e-9


class LiveDeflections(NamedTuple):
    spans: tuple[SpanDeflection, ...]
    stations: tuple[float, ...]   # node dek
    checked: np.ndarray           # [node] terbesar dari satu truk dan BTR, m, positif ke bawah
    lane: np.ndarray              # [node] terbesar dari BTR + BGT


def sagging(stations: Sequence[float], moments: Sequence[float], at: float, first: float, last: float) -> tuple[float, float] | None:
    """Kedua titik belok di sekitar stasiun ``at``: tempat momennya berganti dari positif ke negatif, dalam ``first`` sampai ``last``.
    Kosong bila tidak ada momen positif di sana. ``stations`` menaik dan boleh kembar di sambungan elemen."""
    x, m = np.asarray(stations, dtype=float), np.asarray(moments, dtype=float)
    inside = np.flatnonzero((x >= first - 1e-6) & (x <= last + 1e-6))
    if not len(inside) or m[inside].max() <= 0:
        return None
    k = int(inside[np.abs(x[inside] - at).argmin()])
    if m[k] <= 0:                                 # lendutan terbesar tepat di luar bagian yang momennya positif
        k = int(inside[m[inside].argmax()])

    def edge(step: int, stop: float) -> float:
        i = k
        while 0 <= i + step < len(x) and (x[i + step] - stop) * step <= 1e-6:
            if m[i + step] <= 0:
                return float(x[i] + (x[i + step] - x[i]) * m[i] / (m[i] - m[i + step]))
            i += step
        return stop
    return edge(-1, first), edge(1, last)


def live_deflections(model: BridgeModel, forces: ModelForces, response: Response, traffic: Traffic, supports: Sequence[float],
                     ratio: float) -> LiveDeflections:
    """``supports``: stasiun tumpuan setiap pier, di ujung jembatan garis bearingnya. ``ratio``: 800 untuk batas L/800."""
    station, loads = {n.id: n.station for n in model.nodes}, response.loads
    at = np.array([station[n] for n in response.nodes])
    along, x = np.argsort(forces.stations.ravel(), kind="stable"), forces.stations.ravel()
    x = x[along]

    def down(name: str) -> np.ndarray:
        return -loads.static["movements"][loads.cases.index(name)][:, _DOWN]

    def moment(name: str) -> np.ndarray:
        return forces.static[forces.cases.index(name)][..., _BENDING].ravel()[along]

    lanes = [(f"BTR_{p.indeks}", down(f"BTR_{p.indeks}")) for p in traffic.patterns]
    both = [(f"{name} + BGT_{p.indeks}", v + down(f"BGT_{p.indeks}")) for p, (name, v) in zip(traffic.patterns, lanes)]
    truck, trucks = berat_truk_kn() * (1 + fbd_truk()), []
    out = []
    for k, (first, last) in enumerate(zip(supports, supports[1:]), 1):
        # Hanya pola yang membebani bentang itu; yang lain mengangkatnya. Satu truk: BGT di bentang itu saja, disesuaikan beratnya.
        loading = [i for i, p in enumerate(traffic.patterns) if k in p.bentang_terbeban]
        here = [(f"BGT_{p.indeks}", truck / p.p_bgt_kn * down(f"BGT_{p.indeks}")) for p in traffic.patterns if p.bentang_terbeban == [k]]
        trucks += here
        inside = np.flatnonzero((at >= first - 1e-6) & (at <= last + 1e-6))
        found = []
        for name, values, is_truck in [*((*lanes[i], False) for i in loading), *((*v, True) for v in here)]:
            low = int(inside[values[inside].argmax()])
            if values[low] > 0 and (ends := sagging(x, moment(name), at[low], first, last)) and ends[1] - ends[0] > TOL:
                found.append((name, is_truck, float(values[low]), float(at[low]), *ends, (ends[1] - ends[0]) / ratio))
        if found:
            lane_load, lane = max(((both[i][0], float(both[i][1][inside].max())) for i in loading), key=lambda v: v[1])
            out.append(SpanDeflection(f"S{k:02d}", *max(found, key=lambda f: f[2] / f[-1]), lane, lane_load))
    return LiveDeflections(tuple(out), tuple(at.tolist()), np.max([v for _, v in [*lanes, *trucks]], axis=0), np.max([v for _, v in both], axis=0))
