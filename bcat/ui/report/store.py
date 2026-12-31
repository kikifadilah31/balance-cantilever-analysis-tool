"""Laporan terakhir yang dibuat, di memori. Tetap bisa dilihat dan diunduh sesudah desainnya berubah, dengan tanda."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple

from bcat.report.paper import Printed
from bcat.ui import report
from bcat.ui.results import Results


class Kept(NamedTuple):
    printed: Printed
    generation: int               # proyek yang terbuka saat dibuat
    source: tuple[Any, ...]


_kept: Kept | None = None


def _source(r: Results) -> tuple[Any, ...]:
    return (r.project.model_copy(update={"midas": None}), r.rebar, *(s.forces for s in r.solved.values()))


def make(r: Results, generation: int, say: Callable[[str, float], None] | None = None) -> Printed:
    global _kept
    source = _source(r)
    _kept = Kept(report.build(r, say), generation, source)
    return _kept.printed


def latest(generation: int) -> Printed | None:
    """Hanya untuk proyek yang masih terbuka."""
    return _kept.printed if _kept and _kept.generation == generation else None


def outdated(r: Results) -> bool:
    """Desain, hasil, atau kopnya sudah berbeda dari yang tercetak."""
    if _kept is None:
        return False
    now, old = _source(r), _kept.source
    return now[0] != old[0] or len(now) != len(old) or any(a is not b for a, b in zip(now[1:], old[1:]))
