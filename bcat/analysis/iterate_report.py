"""Isi tabel dan grafik hasil pencarian (:mod:`bcat.analysis.iterate`): per bentang, per ruas web, per segmen, dan sepanjang dek."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from typing import NamedTuple

import numpy as np

from bcat.analysis.check import Finding
from bcat.analysis.iterate import THICKEST, Proposal, Search, SpanState, Tried, WebNeed, _PRINCIPAL, _SERVICE
from bcat.segmentation.layout import TOL

Line = list[tuple[float, float]]
_SAME = 1e-9


# --- sepanjang dek -----------------------------------------------------------------------------

def _line(tried: Tried, values: dict[tuple[int, str], float]) -> Line:
    """Satu garis menurut urutan elemen; putus di tempat yang tidak punya nilai."""
    forces, out = tried.forces[""], Line()
    for e, row in zip(forces.elements, forces.stations):
        for end, station in zip("IJ", row):
            out.append((float(station), values.get((e, end), math.nan)))
    return out


def _largest(findings: Iterable[Finding], value: Callable[[Finding], float]) -> dict[tuple[int, str], float]:
    out: dict[tuple[int, str], float] = {}
    for f in findings:
        out[f.element, f.end] = max(out.get((f.element, f.end), -math.inf), value(f))
    return out


def _bottoms(tried: Tried) -> list[Finding]:
    return [f for f in tried.checked.select(kind="tension") if f.state in _SERVICE and f.fibres and not f.model]


def _principals(tried: Tried) -> list[Finding]:
    return [f for f in tried.checked.select(kind="principal") if f.state in _PRINCIPAL and f.limit]


def bottom_line(tried: Tried) -> Line:
    """Tegangan serat bawah terbesar di Layan III, MPa."""
    return _line(tried, _largest(_bottoms(tried), lambda f: f.fibres[1]))


def bottom_limit(tried: Tried) -> float | None:
    """Batas tariknya, MPa."""
    return min((f.limit for f in _bottoms(tried)), default=None)


def principal_line(tried: Tried) -> Line:
    """Principal di web dibagi batasnya, persen, di keadaan yang paling menentukan; batas setiap keadaan berbeda."""
    return _line(tried, _largest(_principals(tried), lambda f: f.value / f.limit * 100))


def web_line(tried: Tried) -> Line:
    """Tebal satu web, m."""
    return _line(tried, {at: n.web for at, n in tried.webs.items()})


def enough(need: WebNeed) -> float:
    """Tebal yang diperlukan, tanpa syarat yang tidak bisa dipenuhi dengan menebalkan web."""
    return max((v for v in need.needs.values() if v <= THICKEST), default=0.0)


def needed_line(tried: Tried) -> Line:
    return _line(tried, {at: enough(n) for at, n in tried.webs.items()})


# --- tabel ---------------------------------------------------------------------------------------

class SpanRow(NamedTuple):
    span: int
    now: int                      # tendon bawah per web
    before: SpanState
    count: int
    after: SpanState
    limit: float | None


class ZoneRow(NamedTuple):
    name: str
    now: float                    # m
    before: Finding | None        # principal yang paling menentukan
    web: float
    after: Finding | None
    shear: WebNeed | None         # geser ultimit yang paling menentukan
    governs: WebNeed | None       # yang memerlukan web paling tebal; kosong bila ditentukan web paling tipis
    state: str                    # keadaan principalnya, bila principal yang menentukan


class SegmentRow(NamedTuple):
    name: str                     # nama group segmennya
    now: float
    web: float
    need: WebNeed


def span_rows(search: Search, proposal: Proposal) -> list[SpanRow]:
    first, last = search.attempt(search.start), proposal.tried
    return [SpanRow(i, a, x, b, y, y.bottom.limit if y.bottom else x.bottom.limit if x.bottom else None)
            for i, (a, x, b, y) in enumerate(zip(first.choice.tendons, first.spans, last.choice.tendons, last.spans))]


def _use(f: Finding) -> float:
    return f.value / f.limit


def _worst(tried: Tried, places: set[tuple[int, str]]) -> Finding | None:
    return max((f for f in _principals(tried) if (f.element, f.end) in places), key=_use, default=None)


def arm_principal(search: Search, tried: Tried) -> Finding | None:
    """Principal yang paling menentukan di luar pier table."""
    return _worst(tried, {at for at, share in search.shares.items() if (share > _SAME).any()})


def zone_rows(search: Search, proposal: Proposal) -> list[ZoneRow]:
    first, last, out = search.attempt(search.start), proposal.tried, []
    for j, zone in enumerate(search.zones):
        places = {at for at, share in search.shares.items() if share[j] > _SAME}
        here = [last.webs[at] for at in places if at in last.webs]
        shear = max((n for n in here if n.shear), key=lambda n: n.shear.ratio, default=None)
        governs = max(here, key=enough, default=None)
        if governs is not None and enough(governs) <= search.rules.web_least:
            governs = None
        found = _worst(last, {(governs.element, governs.end)}) if governs is not None and governs.reason == "principal" else None
        out.append(ZoneRow(zone.name, first.choice.webs[j], _worst(first, places), last.choice.webs[j], _worst(last, places), shear, governs,
                           found.state if found else ""))
    return out


def block_name(search: Search, element: int) -> str:
    """Segmen tempat satu elemen berada."""
    i = search.start_forces.elements.index(element)
    middle = float(np.mean(search.start_forces.stations[i]))
    return next((b.name for b in search.layout.blocks if b.start - TOL < middle < b.end + TOL), "")


def segment_rows(search: Search, tried: Tried) -> list[SegmentRow]:
    """Kebutuhan setiap segmen, menurut stasiunnya."""
    first = search.attempt(search.start)
    rows: dict[str, list[WebNeed]] = {}
    for need in tried.webs.values():
        rows.setdefault(block_name(search, need.element), []).append(need)
    out = []
    for block in search.layout.blocks:
        if here := rows.get(block.name):
            worst = max(here, key=enough)
            out.append(SegmentRow(block.name, first.webs[worst.element, worst.end].web, worst.web, worst))
    return out


def table_step(search: Search, tried: Tried) -> tuple[float, float] | None:
    """Tebal web pier table dan segmen di sebelahnya, bila desain itu membuat sambungannya melompat lebih jauh dari semula."""
    first, worst = search.attempt(search.start), None
    pairs = [(a, b) for a, b in zip(list(search.shares), list(search.shares)[1:])
             if (search.shares[a] > _SAME).any() != (search.shares[b] > _SAME).any() and a in tried.webs and b in tried.webs]
    for a, b in pairs:
        table, segment = (a, b) if not (search.shares[a] > _SAME).any() else (b, a)
        before, after = (abs(t.webs[a].web - t.webs[b].web) for t in (first, tried))
        if after > before + 1e-6 and (worst is None or after > abs(worst[0] - worst[1])):
            worst = tried.webs[table].web, tried.webs[segment].web
    return worst
