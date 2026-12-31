"""Beban mati tambahan (MA): aspal di as box dan barrier di letaknya masing-masing (SNI 1725:2016 Pasal 7.3)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

from bcat.fem.model import LineLoad, LoadCase
from bcat.loads.sni_input import DeckElement
from bcat.project.model import DeadLoads, DeadWork

SUPERIMPOSED = "MA"
#: Akhiran group beban setiap pekerjaan di construction stage.
WORK_GROUP: dict[DeadWork, str] = {"barrier": "SDL_BARRIER", "asphalt": "SDL_ASPAL"}


class Part(NamedTuple):
    name: str
    weight: float                 # kN/m
    y: float                      # dari as dek, positif ke kiri bila melihat ke stasiun naik
    work: DeadWork = "barrier"    # pekerjaan yang memasangnya


def dead_parts(dead: DeadLoads, deck_width: float) -> list[Part]:
    """Semua beban garis MA. Barrier tepi diletakkan di titik beratnya."""
    out = [Part("Aspal", dead.asphalt, 0.0, "asphalt")] if dead.asphalt else []
    if dead.edge:
        out += [Part(f"Barrier {'kiri' if sign > 0 else 'kanan'}", dead.edge.weight, sign * (deck_width / 2 - dead.edge.inward))
                for sign in dead.edge.signs]
    return out + [Part(b.name.strip() or f"Beban lain {k}", b.weight, b.y) for k, b in enumerate(dead.barriers, 1)]


def dead_loads(dead: DeadLoads, deck_width: float, elements: Sequence[DeckElement], prefix: str = "") -> tuple[LoadCase, list[LineLoad]]:
    """``prefix``: awalan group beban untuk model dengan construction stage. Kosong: load case statik biasa."""
    return LoadCase(SUPERIMPOSED, "erection" if prefix else "superimposed", "Beban mati tambahan: aspal dan barrier"), [
        LineLoad(SUPERIMPOSED, e.id, "vertical", -p.weight, "y", p.y, group=f"{prefix}_{WORK_GROUP[p.work]}" if prefix else "")
        for p in dead_parts(dead, deck_width) for e in elements]
