"""Beban di kantilever terpanjang selama pelaksanaan: DIFF, U, CLL, WUP, A, AI, dan angin EWK.

AASHTO LRFD 2020 Pasal 5.12.5.3.2, dengan dua kantilever yang masih bebas dan beton basah segmen terakhir di traveller.
Segmen terakhir itu belum menjadi elemen, jadi bebannya bekerja di ujung segmen sebelumnya sebagai gaya dan momen.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cached_property

from bcat.fem.construction import TRAVELLER, WET
from bcat.fem.model import BridgeModel, LineLoad, LoadCase, PointForce
from bcat.loads import seismic, wind
from bcat.loads.sni_input import DeckElement
from bcat.loads.wind import SIDES, Wind
from bcat.project.model import ConstructionLoads, MainPier, Project, segment_name
from bcat.segmentation.layout import TOL
from bcat.segmentation.profile import DeckSections
from bcat.stages.longest import Longest, Side

OWN, DIFF_WET, MASS = "MS", "DIFF_WC", "MASS"


@dataclass(frozen=True)
class Arm:
    """Satu lengan. Jarak dihitung di sepanjang as dek."""
    pier: int                     # indeks di project.piers
    side: Side
    heavy: bool
    last: str                     # segmen yang sedang dicor
    axis: float                   # stasiun as pier
    root: float                   # stasiun muka inti pier table
    tip: float                    # ujung segmen terakhir yang sudah keras
    end: float                    # ujung segmen yang sedang dicor
    elements: tuple[DeckElement, ...]             # dari as pier sampai ``tip``
    own: tuple[float, ...]        # berat sendiri setiap elemen, kN/m
    points: tuple[tuple[int, float, float], ...]  # beban terpusat yang ikut dicor: elemen, letak 0-1, kN
    wet: float                    # beton basah segmen terakhir, kN
    wet_arm: float                # titik beratnya dari ``tip``, m
    traveller: float
    east: float                   # cosinus arah dek di ujungnya terhadap sumbu X global

    @property
    def outward(self) -> int:
        """1 = menjauhi pier ke stasiun naik."""
        return 1 if self.side == "US" else -1

    @property
    def length(self) -> float:
        """Dari muka inti pier table sampai ujung segmen yang sedang dicor."""
        return abs(self.end - self.root)

    @property
    def reach(self) -> float:
        """Dari as pier."""
        return abs(self.end - self.axis)

    @property
    def pour(self) -> float:
        """Panjang segmen yang sedang dicor."""
        return abs(self.end - self.tip)

    def outside(self, e: DeckElement) -> bool:
        """Elemen di luar inti pier table."""
        return min(abs(e.start - self.axis), abs(e.end - self.axis)) > abs(self.root - self.axis) - TOL


@dataclass(frozen=True)
class Effect:
    """Pengaruh satu load case ke satu pier. Momen positif membebani lengan berat."""
    force: float                  # di lengan berat dan ringan di luar inti, ke bawah, kN
    root: float                   # momen di muka inti pier table lengan berat, kNm
    unbalanced: float             # selisih momen kedua lengan di as pier, kNm


@dataclass(frozen=True)
class Construction:
    settings: ConstructionLoads
    case: Longest
    width: float                  # lebar dek, m
    arms: tuple[Arm, ...]         # dua per pier
    wind: Wind | None             # elemen dan segmen terakhir yang kena angin; kosong bila angin belum diisi
    cases: tuple[LoadCase, ...]
    lines: tuple[LineLoad, ...]
    forces: tuple[PointForce, ...]

    @property
    def elements(self) -> list[DeckElement]:
        """Urut stasiun."""
        return sorted((e for a in self.arms for e in a.elements), key=lambda e: e.start)

    def arm(self, pier: int, heavy: bool) -> Arm:
        return next(a for a in self.arms if a.pier == pier and a.heavy == heavy)

    @cached_property
    def codes(self) -> set[str]:
        """Beban yang ada, menurut kodenya di kombinasi."""
        return {c.name.partition("_")[0] for c in self.cases}

    def effect(self, name: str, pier: int) -> Effect:
        """Dihitung ulang dari beban di model. ``MS``, ``TRAVELLER``, dan ``WET_CONCRETE`` dari berat setiap lengan."""
        heavy, light = self.arm(pier, True), self.arm(pier, False)
        downs = {a.side: _downward(self, a, name) for a in (heavy, light)}

        def moment(a: Arm, about: float) -> float:
            return math.fsum(f * (s - about) * a.outward for s, f in downs[a.side])

        core = abs(heavy.root - heavy.axis)
        force = math.fsum(f for a in (heavy, light) for s, f in downs[a.side] if abs(s - a.axis) > core - TOL)
        beyond = [(s, f) for s, f in downs[heavy.side] if abs(s - heavy.axis) > core - TOL]
        return Effect(force, math.fsum(f * (s - heavy.root) * heavy.outward for s, f in beyond),
                      moment(heavy, heavy.axis) - moment(light, light.axis))


def _downward(found: Construction, a: Arm, name: str) -> list[tuple[float, float]]:
    """Stasiun dan besar setiap gaya ke bawah di satu lengan. Beban garis diwakili resultannya per elemen."""
    if name == OWN:
        rows = [((e.start + e.end) / 2, w * (e.end - e.start)) for e, w in zip(a.elements, a.own)]
        by_id = {e.id: e for e in a.elements}
        return rows + [(by_id[n].start + at * (by_id[n].end - by_id[n].start), force) for n, at, force in a.points]
    if name == WET:
        return [(a.tip + a.outward * a.wet_arm, a.wet)]
    if name == TRAVELLER:
        return [(a.tip + a.outward * a.pour / 2, a.traveller)]
    ids = {e.id: e for e in a.elements}
    out = []
    for p in found.lines:
        if p.case == name and p.direction == "vertical" and (e := ids.get(p.element)):
            out.append(((e.start + e.end) / 2, -p.value * (e.end - e.start)))
    for q in found.forces:
        if q.case == name and q.direction == "vertical" and (e := ids.get(q.element)):
            out.append((e.start + q.position * (e.end - e.start) + q.ahead, -q.value))
    return out


def _arms(project: Project, model: BridgeModel, case: Longest) -> tuple[Arm, ...]:
    """Dari model yang sudah dipotong: elemennya persis yang sudah keras, dan beban di stage terakhirnya masih bekerja."""
    nodes = {n.id: n for n in model.nodes}
    station, ends = {n.id: n.station for n in model.nodes}, {e.id: (nodes[e.start], nodes[e.end]) for e in model.elements}
    deck = sorted((DeckElement(e.id, station[e.start], station[e.end]) for e in model.elements if e.notional_size is not None),
                  key=lambda e: e.start)
    gamma = {m.id: m.gamma for m in model.materials}
    weight = {e.id: model.volume(e) * gamma[e.material] for e in model.elements}
    working = {g for s in model.stages for g in s.loads_on} - {g for s in model.stages for g in s.loads_off}
    out = []
    for i, heavy in zip(case.piers, case.heavy):
        pier = project.piers[i]
        assert isinstance(pier, MainPier)
        for side in ("DS", "US"):
            outward = 1 if side == "US" else -1
            last = segment_name(len(pier.segments))
            hard = pier.root_length + sum(pier.segments[:-1])
            tip = pier.station + outward * hard
            low, high = sorted((pier.station, tip))
            elements = tuple(e for e in deck if e.start > low - TOL and e.end < high + TOL)
            loads = [p for p in model.element_loads if p.group in working and f"_{pier.code}_" in p.group and f"_{side}_" in p.group]

            def total(name: str) -> tuple[float, float]:
                rows = [p for p in loads if p.case == name]
                force = math.fsum(p.force for p in rows)
                return force, outward * math.fsum(p.moment for p in rows) / force if force else 0.0

            wet, wet_arm = total(WET)
            a, b = ends[elements[-1 if outward > 0 else 0].id]
            out.append(Arm(
                i, side, side == heavy, last, pier.station, pier.station + outward * pier.core_length / 2, tip,
                tip + outward * pier.segments[-1], elements, tuple(weight[e.id] / (e.end - e.start) for e in elements),
                tuple((p.element, p.position, p.force) for p in loads if p.case == OWN), wet, wet_arm, total(TRAVELLER)[0],
                (b.x - a.x) / math.hypot(b.x - a.x, b.y - a.y)))
    return tuple(out)


class _Collector:
    def __init__(self) -> None:
        self.cases: list[LoadCase] = []
        self.lines: list[LineLoad] = []
        self.forces: list[PointForce] = []

    def case(self, name: str, kind: str, description: str) -> str:
        self.cases.append(LoadCase(name, kind, description))
        return name

    def spread(self, name: str, a: Arm, value: float) -> None:
        """Merata dari as pier sampai ujung segmen yang sedang dicor; positif ke bawah, kN/m."""
        if value:
            self.lines += [LineLoad(name, e.id, "vertical", -value) for e in a.elements]
            self.tip(name, a, value * a.pour, a.pour / 2)

    def tip(self, name: str, a: Arm, force: float, ahead: float, direction: str = "vertical", height: float = 0.0) -> None:
        """Gaya ke bawah, atau searah ``direction``, sejauh ``ahead`` di luar ujung yang sudah keras."""
        if force:
            element, position = (a.elements[-1], 1.0) if a.outward > 0 else (a.elements[0], 0.0)
            self.forces.append(PointForce(name, element.id, position, direction, -force if direction == "vertical" else force,
                                          "z", height, a.outward * ahead))


def _wind(out: _Collector, found: Wind, arms: Iterable[Arm]) -> None:
    pours = {(a.pier, a.side): a for a in arms}
    for letter, (sign, way) in SIDES.items():
        name = out.case(f"EWK_{letter}", "wind", f"Angin saat konstruksi {way}")
        for e in found.elements:
            if e.element.id > 0:
                a, b = e.loads
                out.lines.append(LineLoad(name, e.element.id, "global_y", sign * a, "z", e.arms[0], value_end=sign * b,
                                          arm_end=e.arms[1]))
        for a in pours.values():                  # segmen yang sedang dicor: resultan di titik beratnya
            e = next(e for e in found.elements if not e.element.id and abs(e.element.start - min(a.tip, a.end)) < TOL)
            (near, far), (z0, z1) = (e.loads, e.arms) if a.outward > 0 else (e.loads[::-1], e.arms[::-1])
            force, ahead = (near + far) / 2 * a.pour, a.pour * (near + 2 * far) / (3 * (near + far))
            out.tip(name, a, sign * force, ahead * a.east, "global_y", (z0 + z1) / 2)


def compute(project: Project, sections: DeckSections, model: BridgeModel, case: Longest) -> Construction:
    """``model``: model yang sudah dipotong di ``case``. Beban konstruksinya harus sudah diisi."""
    if project.loads is None or project.loads.construction is None:
        raise ValueError("beban konstruksi belum diisi")
    s, width, arms, out = project.loads.construction, sections.builder.deck_width, _arms(project, model, case), _Collector()
    heavy, light = [a for a in arms if a.heavy], [a for a in arms if not a.heavy]
    if s.differential:
        name = out.case("DIFF", "temporary", "Beban diferensial di lengan berat")
        wet = out.case(DIFF_WET, "temporary", "Beban diferensial dari beton basah segmen terakhir")
        for a in heavy:
            out.lines += [LineLoad(name, e.id, "vertical", -s.differential * w) for e, w in zip(a.elements, a.own) if a.outside(e)]
            out.forces += [PointForce(name, n, at, "vertical", -s.differential * force) for n, at, force in a.points]
            out.tip(wet, a, s.differential * a.wet, a.wet_arm)
    name = out.case("U", "temporary", "Beton basah segmen terakhir tidak ada di lengan ringan")
    for a in light:
        out.tip(name, a, -a.wet, a.wet_arm)
    if s.live or s.live_light:
        name = out.case("CLL", "temporary", "Beban hidup pelaksanaan")
        for a in arms:
            out.spread(name, a, (s.live if a.heavy else s.live_light) * width)
    if s.uplift:
        name = out.case("WUP", "wind", "Angin angkat di lengan ringan")
        for a in light:
            out.spread(name, a, -s.uplift * width)
    name = out.case("A", "temporary", "Beton basah segmen terakhir di lengan berat")
    for a in heavy:
        out.tip(name, a, a.wet, a.wet_arm)
    if s.impact:
        name = out.case("AI", "temporary", "Hentakan bila beton basah itu jatuh")
        for a in heavy:
            out.tip(name, a, s.impact * a.wet, a.wet_arm)
    blown = None
    if project.loads.wind:
        exposed = [e for a in arms for e in a.elements] + [DeckElement(0, *sorted((a.tip, a.end))) for a in arms]
        blown = wind.compute(project, sections, sorted(exposed, key=lambda e: e.start), s.wind_return)
        _wind(out, blown, arms)
    return Construction(s, case, width, arms, blown, tuple(out.cases), tuple(out.lines), tuple(out.forces))


def add_loads(model: BridgeModel, project: Project, sections: DeckSections, found: Construction) -> None:
    """Tambahkan bebannya ke model yang sudah dipotong, dan gempa dengan massa beton basah dan traveller di kedua ujung."""
    model.load_cases += found.cases
    model.line_loads += found.lines
    model.point_forces += found.forces
    if project.loads.seismic is None:
        return
    out = _Collector()
    name = out.case(MASS, "temporary", "Beton basah dan traveller sebagai massa gempa, tidak ikut kombinasi")
    for a in found.arms:
        out.tip(name, a, a.wet + a.traveller, 0.0)
    model.load_cases += out.cases
    model.point_forces += out.forces
    model.spectrum = seismic.construction_loads(seismic.compute(project, sections.layout), ((MASS, 1.0),) if out.forces else ())
