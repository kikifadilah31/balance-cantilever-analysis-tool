"""Tebal web box segmental dari geser dan torsi ultimit, AASHTO LRFD 2020 Ps. 5.12.5.3.8c, dan dari ductingnya.

Dua batas ukuran beton, keduanya dipakai di Bab 10 buku: geser dan torsi bersama (pers. 5.12.5.3.8c-6), dan kuat geser
nominal terbesar (pers. 5.12.5.3.8c-2). Kebutuhan sengkang belum dihitung di sini. Satuan kN, m, dan MPa.
"""

from __future__ import annotations

import math
from typing import NamedTuple

import numpy as np

from bcat.analysis.forces import COMPONENTS
from bcat.analysis.stress import SectionCut

#: Koefisien akar f'c untuk geser dan torsi bersama, dan untuk V_n terbesar: 0,474 dan 0,379 dalam ksi.
COMBINED, NOMINAL = 1.245, 0.995
#: Faktor reduksi geser beton prategang paling besar, Pedoman 13/P/BM/2025 Ps. 5.1.9.6c, seperti di Bab 9 dan 10 buku.
PHI = 0.75
#: Diameter ducting terbesar terhadap tebal beton di tempat itu (Ps. 5.4.6.2).
DUCT_SHARE = 0.54
_VZ, _T, _MY = (COMPONENTS.index(c) for c in ("Vz", "T", "My"))


class UltimateShear(NamedTuple):
    """Yang memerlukan web paling tebal di satu potongan, dari semua kombinasi dan kedua batasnya."""
    row: int                      # nomor kombinasinya di gaya yang diberikan
    stress: float                 # V_u / (b_v d), ditambah T_u / (2 A_o b_e) bila torsinya ikut, MPa
    limit: float                  # MPa
    with_torsion: bool            # batas geser dan torsi bersama yang menentukan
    needed: float                 # m; tak hingga bila torsinya saja sudah melewati batas

    @property
    def ratio(self) -> float:
        return self.stress / self.limit


def shear_limits(fc: float) -> tuple[float, float]:
    """Batas geser dan torsi bersama, lalu batas V_u / (b_v d) dari phi V_n terbesar, MPa."""
    return COMBINED * math.sqrt(fc), PHI * NOMINAL * math.sqrt(fc)


def ultimate_shear(shear: np.ndarray, torsion: np.ndarray, depth: np.ndarray, web: float, slab: float, enclosed: float,
                   fc: float) -> UltimateShear:
    """``shear`` dan ``torsion`` ``[kombinasi]`` kN dan kNm, ``depth`` = d setiap kombinasi. ``web`` = tebal satu web,
    ``slab`` = tebal pelat atas atau bawah yang lebih kecil, ``enclosed`` = A_o."""
    both, alone = shear_limits(fc)
    v, t = np.abs(shear) / (2 * depth) / 1000, np.abs(torsion) / (2 * enclosed) / 1000             # kali tebal web
    left = both - t / slab
    thick = np.divide(v, left, out=np.full_like(v, np.inf), where=left > 1e-9)         # pelatnya yang paling tipis
    needed = np.where(thick >= slab, thick, (v + t) / both)                            # webnya yang paling tipis
    k, j = int(np.argmax(needed)), int(np.argmax(v))
    if v[j] / alone > needed[k]:
        return UltimateShear(j, float(v[j] / web), alone, False, float(v[j] / alone))
    return UltimateShear(k, float(v[k] / web + t[k] / min(web, slab)), both, True, float(needed[k]))


def effective_depth(cut: SectionCut, moment: np.ndarray) -> np.ndarray:
    """d setiap kombinasi: dari serat tekan ke titik berat tendon di sisi tariknya, paling kecil 0,8 tinggi box."""
    top, bottom = float(cut.shape.outer[:, 1].max()), float(cut.shape.outer[:, 1].min())
    out = np.full(np.shape(moment), 0.8 * (top - bottom))
    for sagging in (True, False):
        side = [d for d in cut.ducts if (d.y < cut.gross.y) == sagging]
        if side:
            centre = sum(d.y * d.steel for d in side) / sum(d.steel for d in side)
            rows = (moment > 0) == sagging
            out[rows] = np.maximum(out[rows], (top - centre) if sagging else (centre - bottom))
    return out


def ultimate_in(cut: SectionCut, forces: np.ndarray, web: float, fc: float) -> UltimateShear | None:
    """Dari gaya terfaktor ``[kombinasi, 6]`` di satu potongan; kosong bila potongannya solid."""
    if not cut.webs or not len(forces):
        return None
    height, width, *slabs = cut.sizes.size
    return ultimate_shear(forces[:, _VZ], forces[:, _T], effective_depth(cut, forces[:, _MY]), web, min(slabs[:2]), height * width, fc)


def web_for_ducts(cut: SectionCut) -> float:
    """Tebal web terkecil untuk ducting yang lewat di dalamnya. Nol bila tidak ada."""
    return max((d.diameter for w in cut.webs if w.ducts for d in cut.ducts if abs(d.y - w.level) < d.diameter / 2), default=0.0) / DUCT_SHARE
