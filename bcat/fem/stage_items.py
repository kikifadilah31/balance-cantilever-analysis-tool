"""Elemen yang aktif di setiap stage, dibaca dari group yang diaktifkan model."""

from __future__ import annotations

from typing import Literal

from bcat.fem.model import BridgeModel

Change = Literal["on", "off", "keep"]


def active_elements(model: BridgeModel) -> list[dict[int, Change]]:
    """Untuk setiap stage: nomor elemen yang aktif, dan apakah baru diaktifkan di stage itu."""
    groups = {g.name: g.elements for g in model.groups}
    active: dict[int, Change] = {}
    out = []
    for stage in model.stages:
        active = dict.fromkeys(active, "keep") | {e: "on" for name in stage.elements for e in groups[name]}
        out.append(active)
    return out
