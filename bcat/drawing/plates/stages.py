"""Kelompok Tahapan: gambar setiap langkah pelaksanaan, dan jadwal semua stage."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from ezdxf.enums import TextEntityAlignment as Align

from bcat.drawing.geometry import DeckBlock
from bcat.drawing.plates.board import AREA, SMALL, Column, Plate, Spec, View, fitting, split, table_rows, text_width
from bcat.drawing.plates.parts import Source
from bcat.drawing.sheets import TENDON_LAYER
from bcat.segmentation.issues import num
from bcat.stages.plan import CODE_NAMES
from bcat.stages.state import StageState, describe

#: Pekerjaan yang memulai satu langkah. Sisanya melanjutkan langkah sebelumnya: siklus segmen = traveller, cor, aktif, stressing.
STARTS = {"pier", "pier_table", "traveller", "traveller_closure", "sgcw", "closure_wet", "dismantle", "barrier", "asphalt", "long_term"}
#: Pekerjaan yang menjadi judul langkahnya.
_NAMES = {"pier", "pier_table", "cast", "sgcw", "closure_cast", "dismantle", "barrier", "asphalt", "long_term"}
_LEGEND = 7.0
_LINE = 2.5
_DRAWN = 27.0                     # tinggi gambar satu langkah, mm
_TABLE = (Column("Stage", 42, "left"), Column("Hari", 12, "right"), Column("Lama hari", 14, "right"), Column("Pekerjaan", 118, "left"))


@dataclass(frozen=True)
class Step:
    """Beberapa stage berurutan yang digambar sekali, keadaannya di stage terakhirnya."""
    states: tuple[StageState, ...]

    @property
    def last(self) -> StageState:
        return self.states[-1]

    def new(self, name: str) -> set[str]:
        return set().union(*(getattr(s, name) for s in self.states))


def steps(states: Sequence[StageState]) -> list[Step]:
    groups: list[list[StageState]] = []
    for s in states:
        if not groups or any(e.kind in STARTS for e in s.stage.events):
            groups.append([])
        groups[-1].append(s)
    return [Step(tuple(g)) for g in groups]


def specs(source: Source) -> list[Spec]:
    found = steps(source.states)
    numbered = list(enumerate(found, 1))
    pages: list[list[tuple[int, Step]]] = [[]]
    room = AREA[3] - AREA[1] - _LEGEND
    for one in numbered:
        if pages[-1] and sum(_tall(s) for _, s in pages[-1]) + _tall(one[1]) > room:
            pages.append([])
        pages[-1].append(one)
    out = [Spec(f"Tahapan pelaksanaan, langkah {some[0][0]}" + (f" sampai {some[-1][0]}" if len(some) > 1 else ""),
                lambda p, some=some: _steps(p, source, some)) for some in pages if some]
    rows = [(s.stage.name, num(s.stage.day), num(s.stage.duration), describe(source.project, s.stage.events)) for s in source.states]
    tables = split(rows, 2 * table_rows(_TABLE, AREA[3] - AREA[1] - 24))
    for k, some in enumerate(tables, 1):
        out.append(Spec("Jadwal construction stage" + (f" ({k} dari {len(tables)})" if len(tables) > 1 else ""),
                        lambda p, some=some: _schedule(p, some)))
    return out


def _tall(step: Step) -> float:
    return _DRAWN + 7.5 + _LINE * len(step.states) + 3.0


def _steps(p: Plate, source: Source, some: Sequence[tuple[int, Step]]) -> None:
    g, piers = source.geometry, source.project.piers
    first, last = min(g.layout.deck_start, piers[0].station), max(g.layout.deck_end, piers[-1].station)
    high = max(max(b.levels) for b in g.blocks)
    low = min(min(b.at_axis(True)) for b in g.blocks)
    scale = max(fitting(last - first, AREA[2] - AREA[0] - 12), fitting(high - low, _DRAWN - 14))
    unit = scale / 1000.0
    wide = last - first + 12 * unit
    middle = (first + last) / 2
    top = AREA[3]
    for number, step in some:
        days = f"hari {num(step.states[0].stage.day)} sampai {num(step.last.stage.day + step.last.stage.duration)}"
        named = [e for s in step.states for e in s.stage.events if e.kind in _NAMES] or [e for s in step.states for e in s.stage.events]
        title = f"Langkah {number}. {describe(source.project, named)}"
        p.text(title, (AREA[0], top - 2.2), 2.6, Align.MIDDLE_LEFT)
        p.text(days, (AREA[0] + text_width(title, 2.6) + 4, top - 2.2), SMALL, Align.MIDDLE_LEFT)
        for k, s in enumerate(step.states):
            y = top - 6.3 - _LINE * k
            p.text(s.stage.name, (AREA[0] + 2, y), SMALL, Align.MIDDLE_LEFT)
            p.text(f"hari {num(s.stage.day)}, {num(s.stage.duration)} hari", (AREA[0] + 48, y), SMALL, Align.MIDDLE_LEFT)
            p.text(describe(source.project, s.stage.events), (AREA[0] + 84, y), SMALL, Align.MIDDLE_LEFT)
        head = top - 5.5 - _LINE * len(step.states) - 2
        window = middle - wide / 2, high + 6 * unit - _DRAWN * unit, middle + wide / 2, high + 6 * unit
        v = p.view(window, scale, ((AREA[0] + AREA[2] - wide / unit) / 2, head - _DRAWN))
        _state(v, source, step, window[1] + unit)
        top -= _tall(step)
        p.line((AREA[0], top + 1), (AREA[2], top + 1), "BC_TABEL")
    _legend(p, scale)


def _state(v: View, source: Source, step: Step, ground: float) -> None:
    g, now = source.geometry, step.last
    fresh, done, unit = step.new("new_blocks"), now.blocks, v.paper(1)
    for prism in g.prisms:
        if prism.pier not in now.piers:
            continue
        (a, b), (low, up) = prism.stations, prism.z
        low = max(low, ground)
        new = any(e.kind == "pier" and e.pier == prism.pier for s in step.states for e in s.stage.events)
        v.fill([(a, low), (b, low), (b, up), (a, up)], "BC_ISI_BARU" if new else "BC_ISI_LAMA")
        v.poly([(a, low), (a, up), (b, up), (b, low)], "BC_PIER")
    for pier, station, bottom, top in g.bearings:
        if pier in now.piers:
            v.line((station, bottom[2]), (station, top[2]), "BC_BEARING")
    for b in g.blocks:
        name, ring = b.block.name, _ring(b)
        if name in done or name in now.wet:
            v.fill(ring, "BC_ISI_BASAH" if name in now.wet and name not in done else "BC_ISI_BARU" if name in fresh else "BC_ISI_LAMA")
            v.poly(ring, "BC_SEGMEN", close=True)
        else:
            v.poly(ring, "BC_SOLID", close=True, dashed=True)
        if b.block.kind == "sgcw" and b.block.span in now.shoring and name in done:
            for x in np.linspace(b.stations[0] + 0.4 * unit, b.stations[-1] - 0.4 * unit, max(2, round((b.stations[-1] - b.stations[0]) / (3 * unit)))):
                v.line((x, float(np.interp(x, b.stations, b.at_axis(True)))), (x, ground), "BC_ALAT")
        room = (b.stations[-1] - b.stations[0]) / unit
        label = {"segment": f"{b.block.index}", "closure": "CL"}.get(b.block.kind, "")
        if label and (name in fresh or name in now.wet) and room > 0.9 * text_width(label, 1.3):
            x = (b.stations[0] + b.stations[-1]) / 2
            v.text(label, (x, (max(b.levels) + min(b.at_axis(True))) / 2), 1.3)
    tendons = step.new("new_tendons")
    for t, path, points in g.tendons:
        if t.group in now.tendons and t.side == "L":
            v.poly(zip(path[:, 0], points[:, 2]), TENDON_LAYER[t.kind] if t.group in tendons else "BC_RONGGA")
    blocks = {b.block.name: b for b in g.blocks}
    for (pier, _), name in now.travellers.items():
        _traveller(v, blocks[name], source.project.piers[pier].station)
    for pier in now.fixed:
        x, core = source.project.piers[pier].station, next(b for b in g.blocks if b.block.kind == "core" and b.block.pier == pier)
        half = (core.stations[-1] - core.stations[0]) / 2
        for side in (-0.7, 0.7):
            at = x + side * half
            y = float(np.interp(at, core.stations, core.at_axis(True)))
            v.fill([(at - 0.4 * unit, y), (at + 0.4 * unit, y), (at + 0.4 * unit, y - 1.2 * unit), (at - 0.4 * unit, y - 1.2 * unit)], "BC_ALAT")
    kinds = {e.kind for s in source.states[:source.states.index(now) + 1] for e in s.stage.events}
    for kind, lift in (("barrier", 1.1), ("asphalt", 0.5)):
        if kind in kinds:
            new = any(e.kind == kind for s in step.states for e in s.stage.events)
            for b in g.blocks:
                v.poly([(s, z + lift * unit) for s, z in zip(b.stations, b.levels)], "BC_TANDA" if new else "BC_PIER")
    for x in source.project.piers:
        v.text(x.id, (x.station, v.window[3] - 1.4 * unit), SMALL)


def _ring(b: DeckBlock) -> list[tuple[float, float]]:
    s = b.stations
    return [*zip(s, b.at_axis(False)), *reversed(list(zip(s, b.at_axis(True))))]


def _traveller(v: View, b: DeckBlock, pier: float) -> None:
    """Traveller di atas segmen yang dikerjakannya: rangka di atas dek, dan form di bawah segmennya."""
    unit = v.paper(1)
    a, z = (b.stations[0], b.stations[-1]) if b.stations[0] >= pier else (b.stations[-1], b.stations[0])
    back, top = a - (z - a) * 0.8, max(b.levels) + 0.3 * unit
    low = min(b.at_axis(True)) - 0.4 * unit
    v.poly([(back, top), (z, top), (a, top + 2.6 * unit)], "BC_ALAT", close=True)
    v.line((a, top), (a, top + 2.6 * unit), "BC_ALAT")
    v.poly([(z, top), (z, low), (a, low)], "BC_ALAT")


def _legend(p: Plate, scale: int) -> None:
    x, y = AREA[0], AREA[1] + 2
    p.text(f"Skala 1:{scale}. Potongan di as box; tinggi pier dipotong.", (x, y), SMALL, Align.MIDDLE_LEFT)
    x += 84
    for layer, text in (("BC_ISI_BARU", "Dikerjakan di langkah ini"), ("BC_ISI_LAMA", "Sudah ada"), ("BC_ISI_BASAH", "Beton basah")):
        p.fill([(x, y - 1.2), (x + 5, y - 1.2), (x + 5, y + 1.2), (x, y + 1.2)], layer)
        p.text(text, (x + 6.5, y), SMALL, Align.MIDDLE_LEFT)
        x += text_width(text, SMALL) + 13
    for layer, text in (("BC_ALAT", "Traveller, perancah, fiksasi sementara"), ("BC_TENDON_KANTILEVER", "Tendon kantilever yang baru ditarik"),
                        ("BC_TENDON_BAWAH", "Tendon bentang yang baru ditarik")):
        p.line((x, y), (x + 5, y), layer)
        p.text(text, (x + 6.5, y), SMALL, Align.MIDDLE_LEFT)
        x += text_width(text, SMALL) + 13


def _schedule(p: Plate, rows: Sequence[tuple]) -> None:
    most = table_rows(_TABLE, AREA[3] - AREA[1] - 24)
    wide, x = sum(c.width for c in _TABLE), AREA[0]
    low = AREA[3]
    for k, some in enumerate([rows[:most], rows[most:]] if len(rows) > most else [rows]):
        low = min(low, p.table((x + k * (wide + 8), AREA[3] - 1), _TABLE, some, "Construction stage" if not k else "Lanjutan"))
    codes = [f"{code} = {name[:1].lower()}{name[1:]}" for code, name in CODE_NAMES.items()]
    p.notes(["Hari dihitung dari awal pelaksanaan pier pertama.", "Kode di nama stage: " + "; ".join(codes) + "."], (AREA[0], low - 2), 370.0)
