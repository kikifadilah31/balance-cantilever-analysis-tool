"""Kantilever terpanjang: keadaan saat beton basah segmen terakhir baru dituang di kedua lengan, sebelum ada closure."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from bcat.project.model import Project, segment_name
from bcat.segmentation.issues import joined
from bcat.segmentation.layout import TOL
from bcat.stages.plan import Schedule

Side = Literal["DS", "US"]


@dataclass(frozen=True)
class Longest:
    """Pier yang mencapai kantilever terpanjang di stage yang sama, dengan lengan yang dianggap berat."""
    stage: int                    # nomor urut stage beton basah segmen terakhirnya di jadwal
    piers: tuple[int, ...]        # indeks di project.piers
    toward: Literal["main", "side"]
    heavy: tuple[Side, ...]       # lengan berat setiap pier


def main_side(project: Project, i: int) -> Side:
    """Lengan ke bentang yang lebih panjang; bila sama panjang, yang ke tengah jembatan."""
    stations = [p.station for p in project.piers]
    behind, ahead = stations[i] - stations[i - 1], stations[i + 1] - stations[i]
    if abs(ahead - behind) > TOL:
        return "US" if ahead > behind else "DS"
    return "US" if stations[i] <= (stations[0] + stations[-1]) / 2 + TOL else "DS"


def longest_cantilevers(project: Project, schedule: Schedule) -> list[Longest]:
    """Satu untuk setiap stage, dan dua bila kedua lengan harus ditinjau. Kosong bila beban konstruksi belum diisi."""
    if project.loads is None or project.loads.construction is None:
        return []
    found: dict[int, list[int]] = {}
    for k, stage in enumerate(schedule.stages):
        for e in stage.events:
            if e.kind == "wet" and e.segment == len(project.piers[e.pier].segments):
                found.setdefault(k, []).append(e.pier)
    chosen = project.loads.construction.heavy
    out = []
    for k, piers in found.items():
        for toward in ("main", "side") if chosen == "both" else (chosen,):
            sides = [main_side(project, i) for i in sorted(piers)]
            if toward == "side":
                sides = ["DS" if s == "US" else "US" for s in sides]
            out.append(Longest(k, tuple(sorted(piers)), toward, tuple(sides)))
    return out


def title(project: Project, case: Longest) -> str:
    """``P2 dan P3, sampai beton basah SG13``, ditambah sisi beratnya bila bukan lengan ke bentang utama saja."""
    last = dict.fromkeys(segment_name(len(project.piers[i].segments)) for i in case.piers)
    out = f"{joined([project.piers[i].id for i in case.piers])}, sampai beton basah {joined(list(last))}"
    if project.loads and project.loads.construction and project.loads.construction.heavy != "main":
        out += f", berat di {'bentang utama' if case.toward == 'main' else 'sisi lain'}"
    return out
