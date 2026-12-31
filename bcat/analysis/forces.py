"""Gaya dalam elemen dek dari satu analisis: per load case, dan per bagian construction stage di setiap stage."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime
from typing import Any, Protocol

import numpy as np

from bcat.analysis.response import Response
from bcat.fem.model import BridgeModel, Element, TaperedSection

#: Urutan gaya di dimensi terakhir, kN dan kNm, sumbu lokal elemen. N tarik positif; My positif = serat bawah tertarik.
COMPONENTS = ("N", "Vy", "Vz", "T", "My", "Mz")
ENDS = ("I", "J")
#: Bagian construction stage yang berisi gaya tendon sendiri, tanpa gaya sekundernya.
PRESTRESS = "Tendon Primary"


@dataclass(frozen=True)
class Control:
    """Tegangan di satu ujung elemen menurut tabel program analisis, untuk memeriksa hitungan aplikasi.

    Faktornya ikut disimpan, supaya pembandingnya tetap sama bila faktor kombinasi diganti sesudah analisis."""
    title: str                    # keadaan yang ditentukan potongan ini
    cause: str                    # stage atau kombinasi
    element: int
    end: str
    stage: int
    staged: tuple[float, ...]     # [bagian]
    static: tuple[float, ...]     # [load case]
    normal: tuple[float, ...] = ()                # MPa di keempat sudut box
    principal: tuple[float, ...] = ()             # MPa di titik web; kosong di bagian pejal


@dataclass(frozen=True)
class ModelForces:
    """Gaya satu model. Elemen yang belum aktif di suatu stage berisi nol."""
    design: str                   # sidik model yang dianalisis, lihat :func:`fingerprint`
    when: datetime
    program: str                  # nama dan versi program analisisnya
    seconds: float                # lama seluruh prosesnya
    elements: tuple[int, ...]     # elemen dek
    stations: np.ndarray          # [elemen, ujung], m
    cases: tuple[str, ...]        # termasuk gempa; di hasil lama belum ada
    static: np.ndarray            # [load case, elemen, ujung, gaya]
    parts: tuple[str, ...]        # bagian construction stage, misalnya "Dead Load"
    stages: tuple[str, ...]
    staged: np.ndarray            # [bagian, stage, elemen, ujung, gaya], keadaan di akhir stage
    warnings: tuple[str, ...] = ()          # dari program analisisnya
    controls: tuple[Control, ...] = ()
    response: Response | None = None        # hanya model lengkap
    #: Sidik kombinasi di model yang dianalisis, lihat :func:`combination_mark`. Kosong = berbeda dari desain saat dibaca;
    #: ``None`` = hasil lama yang belum mencatatnya.
    combinations: str | None = None

    def __post_init__(self) -> None:
        ends = (len(self.elements), len(ENDS))
        for name, wanted in (("stations", ends), ("static", (len(self.cases), *ends, len(COMPONENTS))),
                             ("staged", (len(self.parts), len(self.stages), *ends, len(COMPONENTS)))):
            if (found := getattr(self, name).shape) != wanted:
                raise ValueError(f"ukuran {name} {found}, seharusnya {wanted}")
        if self.response and len(self.response.reactions) != len(self.stages):
            raise ValueError("reaksi dan perpindahan harus ada di setiap stage")

    def summed(self) -> np.ndarray:
        """Semua bagian construction stage bersama-sama: [stage, elemen, ujung, gaya]."""
        return self.staged.sum(axis=0)


def deck_elements(model: BridgeModel) -> list[Element]:
    return [e for e in model.elements if isinstance(model.section(e), TaperedSection)]


class Loads(Protocol):
    """Hasil yang dipisah menurut bebannya, untuk dikalikan dengan faktor kombinasi."""
    @property
    def parts(self) -> tuple[str, ...]: ...

    @property
    def cases(self) -> tuple[str, ...]: ...


def static_cases(model: BridgeModel) -> list[str]:
    """Load case di luar construction stage."""
    return [c.name for c in model.load_cases if not c.staged]


def spectrum_cases(model: BridgeModel) -> list[str]:
    """Load case gempa dari respons spektra. Di hasil, urutannya sesudah :func:`static_cases`."""
    return [c.name for c in model.spectrum.cases] if model.spectrum else []


def deck_stations(model: BridgeModel, elements: Iterable[Element]) -> np.ndarray:
    station = {n.id: n.station for n in model.nodes}
    return np.array([(station[e.start], station[e.end]) for e in elements], dtype=float).reshape(-1, len(ENDS))


def fingerprint(model: BridgeModel, section_format: str) -> str:
    """Sidik isi model yang menentukan gayanya. Kombinasi tidak ikut, karena tidak mengubah gaya setiap beban."""
    def plain(value: Any) -> Any:
        if is_dataclass(value):                   # yang ditambahkan belakangan hanya ikut bila diisi, supaya hasil lama tetap dikenali
            return [getattr(value, f.name) for f in fields(value) if not f.metadata.get("later") or getattr(value, f.name) != f.default]
        if isinstance(value, np.ndarray):
            return value.tolist()
        if isinstance(value, np.generic):
            return value.item()
        raise TypeError(f"{type(value).__name__} tidak bisa disidik")

    parts = [section_format, *([f.name, getattr(model, f.name)] for f in fields(model) if f.name != "combinations")]
    digest = hashlib.sha256()
    for part in parts:
        digest.update(json.dumps(part, default=plain, separators=(",", ":")).encode())
    return digest.hexdigest()


def combination_mark(model: BridgeModel) -> str:
    """Sidik kombinasi model: nama, isi, dan faktornya, tanpa urutan dan keterangannya."""
    rows = sorted([c.name, sorted(c.lists), [[t.source, t.name, float(t.factor)] for t in c.terms]] for c in model.combinations)
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()
