"""Tabel precamber per stage, dari lendutan hasil analisis.

Rumusnya dari ``pcc/core/compute.py`` di prechamber_calculator v0.6.0 (commit f774e81):

* Tabel 1, *current*: lendutan yang terjadi di stage itu saja.
* Tabel 2, *accumulated*: jumlah Tabel 1 sejak node dipasang, hanya dari stage yang ikut precamber.
* Precamber = -Tabel 2 di stage terakhir.
* Tabel 3, *target*: precamber + Tabel 2, yaitu letak yang diharapkan di akhir stage itu terhadap garis rencana.

Satuannya m dan rad, urutannya :data:`bcat.analysis.response.MOVES` di sumbu global.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from bcat.analysis.response import MOVES


@dataclass(frozen=True)
class Tables:
    """``[stage, node, 6]``; NaN selama nodenya belum dipasang."""
    nodes: tuple[int, ...]
    stages: tuple[str, ...]
    included: np.ndarray          # [stage] ikut dijumlahkan ke precamber
    current: np.ndarray
    accumulated: np.ndarray
    precamber: np.ndarray         # [node, 6]
    target: np.ndarray

    @property
    def active(self) -> np.ndarray:
        """``[stage, node]``: nodenya sudah dipasang."""
        return np.isfinite(self.current[..., 0])


def currents(movements: np.ndarray) -> np.ndarray:
    """Lendutan setiap stage saja, dari lendutan sejak node dipasang."""
    known = np.isfinite(movements)
    if (known[:-1] & ~known[1:]).any():
        raise ValueError("ada node dek yang lendutannya hilang sesudah dipasang")
    before = np.concatenate([np.zeros_like(movements[:1]), np.where(known, movements, 0.0)[:-1]])
    return movements - before


def tables(current: np.ndarray, nodes: Sequence[int], stages: Sequence[str], excluded: Sequence[str] = ()) -> Tables:
    """``current`` ``[stage, node, 6]``: Tabel 1, NaN sebelum nodenya dipasang."""
    if current.shape != (len(stages), len(nodes), len(MOVES)) or not len(stages):
        raise ValueError(f"ukuran lendutan {current.shape}, seharusnya {(len(stages), len(nodes), len(MOVES))}")
    included, active = np.array([name not in excluded for name in stages]), np.isfinite(current)
    if not active[-1].all():
        raise ValueError("ada node dek yang belum dipasang sampai stage terakhir")
    total = np.cumsum(np.where(active, current, 0.0) * included[:, None, None], axis=0)
    precamber = -total[-1] + 0.0                  # tanpa -0
    accumulated = np.where(active, total, np.nan)
    return Tables(tuple(nodes), tuple(stages), included, current, accumulated, precamber, precamber + accumulated)
