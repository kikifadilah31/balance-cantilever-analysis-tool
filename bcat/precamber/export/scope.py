"""Bagian dek yang dicetak, satuannya, dan cara menulis angkanya; dipakai semua keluaran precamber."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from bcat.analysis.response import MOVES
from bcat.precamber.geometry import AXIS, Precamber
from bcat.project.model import segment_name
from bcat.segmentation.sgcw import sgcw_name

TABLES = {"current": "Current", "accumulated": "Accumulative", "target": "Target"}
PARTS = {"DZ": "Vertikal", "DX": "Global X", "DY": "Global Y", "RX": "Putaran RX", "RY": "Putaran RY"}
WHOLE = "Seluruh jembatan"


@dataclass(frozen=True)
class Band:
    """Satu segmen di gambar: dari joint pertamanya sampai joint terakhirnya."""
    name: str
    start: float
    end: float


@dataclass(frozen=True, eq=False)
class Scope:
    """Kantilever satu pier dengan stasiun dari as piernya, atau seluruh jembatan."""
    name: str
    pier: int | None              # indeks di project.piers
    rows: list[int]               # indeks node di Precamber
    x: np.ndarray                 # stasiun yang ditulis, m
    piers: list[tuple[float, str]]
    bands: list[Band]

    @property
    def axis(self) -> str:
        return "Stasiun (m)" if self.pier is None else "Stasiun lokal dari as pier (m)"


def scope(x: Precamber, pier: int | None = None) -> Scope:
    piers = x.deck.project.piers
    rows = list(range(len(x.joints))) if pier is None else x.arm(pier)
    origin = 0.0 if pier is None else piers[pier].station
    at = x.deck.stations[rows]
    bands: list[Band] = []
    for low, high in zip(at, at[1:]):
        name = _segment(x, (low + high) / 2)
        start = float(low - origin)
        if bands and bands[-1].name == name and name == segment_name(0):         # SGPT terbagi beberapa ruas
            start = bands.pop().start
        bands.append(Band(name, start, float(high - origin)))
    lines = [(p.station - origin, p.id) for p in piers if at[0] - 1e-6 <= p.station <= at[-1] + 1e-6]
    return Scope(WHOLE if pier is None else piers[pier].id, pier, rows, at - origin, lines, bands)


def scopes(x: Precamber) -> list[Scope]:
    """Setiap pier, lalu seluruh jembatan yang juga memuat SGCW dan closure."""
    return [*(scope(x, i) for i in sorted({j.pier for j in x.joints if j.pier is not None})), scope(x)]


def _segment(x: Precamber, station: float) -> str:
    b = next(b for b in x.deck.sections.layout.blocks if b.start - 1e-6 <= station <= b.end + 1e-6)
    return {"sgcw": sgcw_name(b.index), "closure": "SGCL"}.get(b.kind) or segment_name(b.index)


# --- nilai --------------------------------------------------------------------------------------

def scale(part: str) -> tuple[float, str, int]:
    """Pengali dari m atau rad, satuan tampilnya, dan jumlah desimalnya."""
    return (1000.0, "mm", 1) if part[0] == "D" else (1000.0, "mrad", 3)


def precamber_of(x: Precamber, part: str) -> np.ndarray:
    """Precamber setiap node, mm atau mrad."""
    return x.tables.precamber[:, MOVES.index(part)] * scale(part)[0]


def table_of(x: Precamber, kind: str, part: str) -> np.ndarray:
    """Tabel 1, 2, atau 3 ``[stage, node]``, mm atau mrad."""
    return getattr(x.tables, kind)[..., MOVES.index(part)] * scale(part)[0]


def forms_of(x: Precamber) -> np.ndarray:
    """Letak ujung form di as dek ``[stage, node]`` terhadap elevasi rencana, mm. NaN bila tidak ada form di situ."""
    return 1000 * np.where(x.tables.active, np.nan, x.forms[..., AXIS])


def has_levels(x: Precamber) -> bool:
    """Elevasi rencananya bukan nol semua, jadi ada gunanya dicetak."""
    return bool(np.abs(x.deck.plan).max() > 1e-9)


def shown_stages(x: Precamber, codes: Sequence[str] | None = None) -> list[int]:
    """Stage yang ikut precamber dengan salah satu kode itu; ``None`` untuk semua kode."""
    return [k for k, found in enumerate(x.codes) if x.tables.included[k] and (codes is None or set(found) & set(codes))]


# --- tulisan ------------------------------------------------------------------------------------

def text(value: float, digits: int) -> str:
    """Koma desimal, tanpa -0. Kosong bila tidak ada nilainya."""
    if not np.isfinite(value):
        return ""
    out = f"{value:.{digits}f}"
    return (out[1:] if out.startswith("-") and float(out) == 0 else out).replace(".", ",")


def slug(name: str) -> str:
    """Untuk nama berkas."""
    return re.sub(r"[^A-Za-z0-9-]+", "_", name).strip("_") or "X"
