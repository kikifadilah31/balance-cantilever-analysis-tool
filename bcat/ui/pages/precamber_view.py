"""Pilihan bersama halaman Precamber, dan cara menulis joint, komponen, dan elevasinya."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from nicegui import ui

from bcat.precamber.export.scope import PARTS
from bcat.precamber.geometry import Precamber
from bcat.project.model import MainPier
from bcat.stages.plan import CODE_NAMES
from bcat.ui import components as c
from bcat.ui.state import SESSION

#: Lingkup seluruh jembatan; selain itu indeks piernya.
SCOPES = -1
CONDITIONS = {"lokal": "Lokal (mm)", "global": "Global (elevasi, m)"}
#: Kode stage yang tampil sejak awal di tabel per stage.
SHOWN_CODES = ("ACT", "SRS", "TRV", "SDL", "CSH")


def view() -> dict[str, Any]:
    """Pilihannya tetap saat pindah tab; pier dan nomor stage hanya berlaku untuk proyek itu."""
    state = c.view_state("precamber", tab="precamber", milik=None, komponen="DZ", kondisi="lokal", tabel="target", kode=list(SHOWN_CODES),
                         pisah=None, lembar="precamber", halaman=0, tipe=1, gambar=None)
    if state["milik"] != SESSION.generation:
        state.update(milik=SESSION.generation, lingkup=SCOPES, stage=None, closure=0, pisah=None)
    piers = SESSION.project.piers
    if state["lingkup"] >= len(piers) or state["lingkup"] >= 0 and not isinstance(piers[state["lingkup"]], MainPier):
        state["lingkup"] = SCOPES
    return state


def condition(state: dict[str, Any]) -> str:
    """Kondisi global hanya untuk DZ."""
    return state["kondisi"] if state["komponen"] == "DZ" else "lokal"


def component_name(part: str) -> str:
    return f"{PARTS[part]} ({part})" if part[0] == "D" else PARTS[part]


def options() -> dict[str, str]:
    return {part: component_name(part) for part in PARTS}


def code_picker(x: Precamber, state: dict[str, Any], changed: Callable[[], None], label: str) -> None:
    """Kode stage yang tampil; pilihannya sama di semua tab."""
    def pick(e: Any) -> None:
        state["kode"] = list(e.value)
        changed()

    known = {code for found in x.codes for code in found}
    ui.select({code: f"{code}: {name.lower()}" for code, name in CODE_NAMES.items() if code in known},
              value=[code for code in state["kode"] if code in known], label=label, multiple=True, on_change=pick).props("use-chips").classes(
                  "w-full").mark("pilih-kode")


def elevation(value: float) -> str:
    return c.show(value, 3)


def node_range(x: Precamber, scope: int) -> list[int]:
    return list(range(len(x.joints))) if scope == SCOPES else x.arm(scope)


def joint_name(x: Precamber, i: int) -> str:
    """``P2 SG05``; tanpa pier di SGCW dan closure."""
    j = x.joints[i]
    return j.segment if j.pier is None else f"{SESSION.project.piers[j.pier].id} {j.segment}"


def joint_title(x: Precamber, i: int) -> str:
    j = x.joints[i]
    return f"{joint_name(x, i)}, node {j.node}, sta {c.show(j.station, 2)}"


def lines_at(x: Precamber, rows: Sequence[int], values: np.ndarray) -> list[tuple[Any, ...]]:
    """Titik grafik di setiap joint, dengan judul tipnya."""
    return [(float(x.deck.stations[i]), float(values[i]), joint_title(x, i)) for i in rows]


def pier_lines(x: Precamber, rows: Sequence[int]) -> list[tuple[str, float]]:
    """As pier yang ada di antara joint itu."""
    low, high = x.deck.stations[rows[0]], x.deck.stations[rows[-1]]
    return [(p.id, p.station) for p in SESSION.project.piers if low - 1e-6 <= p.station <= high + 1e-6]
