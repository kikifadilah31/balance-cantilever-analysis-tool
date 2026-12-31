"""Berat segmen dan momen satu lengan kantilever di setiap tahap pelaksanaan.

Rumusnya PRD F4 (Bab 11 buku). Lengan dihitung sekali lalu berlaku untuk kedua sisi.
Momen negatif ditulis positif, dan ``s`` diukur dari muka inti pier table ke arah ujung
lengan. Satuan kN dan m. Momen kapasitas dari tendonnya di :mod:`bcat.tendon.capacity`.

Traveller dan beton basah berada di depan ujung ruas yang sudah keras. Di ujung itu bekerja
gayanya dan momen tambahan gaya × setengah panjang yang dicor, sama dengan beban di model
(:mod:`bcat.fem.construction`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from bcat.project.model import MainPier, PointLoad, Project, SegmentRules
from bcat.segmentation.issues import Issue, error, num, warning
from bcat.segmentation.layout import TOL as GAP
from bcat.segmentation.layout import Block, Layout, build_layout
from bcat.segmentation.profile import DeckSections, SectionBuilder, SectionProps, arm_dims

TOL = 1e-6
_CLOSURE = "Closure "


@dataclass(frozen=True)
class SegmentInput:
    """Satu ruas dari muka inti: SGPT (``index`` 0) atau SG01, SG02, ..."""
    name: str
    index: int
    length: float
    start: SectionProps           # sisi pier
    middle_area: float
    end: SectionProps             # sisi ujung lengan


@dataclass(frozen=True)
class ClosureInput:
    """Closure di depan ujung lengan; ``wet`` = berat basah yang dipikul lengan ini, kN."""
    name: str
    length: float
    wet: float


@dataclass(frozen=True)
class Pour:
    """Beban di ujung ruas yang sudah keras saat segmen atau closure berikutnya dicor."""
    name: str                     # yang dicor: SG05 atau Closure S01
    last: int                     # nomor urut ruas terakhir yang sudah keras
    tip: str                      # nama ruas itu
    arm: float                    # setengah panjang yang dicor, m
    traveller: float              # kN
    traveller_moment: float       # momen tambahan di ujung, kNm
    wet: float
    wet_moment: float


@dataclass(frozen=True)
class Stage:
    """Satu tahap; tendon yang sudah ditarik diangkur di ruas pertama sampai ``last``."""
    name: str
    last: int                     # nomor urut ruas terakhir yang sudah keras
    moments: tuple[float, ...]    # di awal ruas pertama sampai ``last``
    cycle: bool = True            # selama siklus segmen; False sesudah kantilever selesai
    work: str = ""                # jenis pekerjaannya di jadwal: stress, wet, traveller_closure, atau closure_wet
    part: str = ""                # segmen atau closure yang dikerjakan: SG05 atau S01


@dataclass(frozen=True)
class SegmentRow:
    """Satu ruas; semua momennya di awal ruas (sisi pier)."""
    name: str
    index: int
    length: float
    s0: float
    s1: float
    volume: float
    centroid: float               # titik berat dari awal segmen
    wet_weight: float             # termasuk beban terpusat di segmen ini
    capacity_ratio: float | None  # berat basah / C_tr; None untuk pier table
    props: SectionProps           # di awal segmen
    own: float                    # berat sendiri, kantilever selesai
    traveller: float              # traveller di ujung kantilever
    wet: float | None             # beton basah, pada pengecoran yang terbesar; None bila tidak ada
    casting: float | None         # terbesar saat pengecoran: berat sendiri + traveller + beton basah
    casting_name: str = ""        # yang sedang dicor saat itu

    @property
    def moment(self) -> float:
        """Kantilever selesai: berat sendiri dan traveller di ujung."""
        return self.own + self.traveller


@dataclass
class ArmCheck:
    rows: list[SegmentRow] = field(default_factory=list)
    pours: list[Pour] = field(default_factory=list)
    stages: list[Stage] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(i.level == "error" for i in self.issues)


def volume(a0: float, am: float, a1: float, length: float, method: str) -> float:
    if method == "trapezoid":
        return (a0 + a1) / 2 * length
    return (a0 + 4 * am + a1) / 6 * length


def block_volume(sections: DeckSections, block: Block, start: float, end: float) -> float:
    """Volume beton dari ``start`` ke ``end`` di dalam satu ruas, yang luasnya tidak melompat di antaranya, m3."""
    areas = [sections.in_block(block, s, side).props.area
             for s, side in ((start, "after"), ((start + end) / 2, "after"), (end, "before"))]
    return volume(*areas, end - start, sections.project.rules.volume)


def whole_volume(sections: DeckSections, block: Block) -> float:
    """Volume beton satu ruas dek termasuk bagian solidnya, m3."""
    return _volume_between(sections, block, block.start, block.end)


def wet_weight(sections: DeckSections, block: Block) -> float:
    """Berat basah satu ruas dek tanpa beban terpusat, kN."""
    return sections.project.rules.gamma_wet * whole_volume(sections, block)


def _volume_between(sections: DeckSections, block: Block, start: float, end: float) -> float:
    points = sections.cuts(start, end)
    return sum(block_volume(sections, block, a, b) for a, b in zip(points, points[1:]))


@dataclass(frozen=True)
class SpanPart:
    """Satu bagian bentang tengah, dari as pier kirinya sampai as pier kanannya."""
    name: str
    start: float
    end: float
    volume: float                 # m³
    wet_weight: float             # kN, termasuk beban terpusatnya


def span_parts(sections: DeckSections, span: int) -> list[SpanPart]:
    """Separuh pier table, kantilever, closure, kantilever, lalu separuh pier table. Kosong bila bentangnya bukan bentang tengah."""
    project, layout = sections.project, sections.layout
    piers = project.piers[span:span + 2]
    if len(piers) < 2 or not all(isinstance(p, MainPier) for p in piers):
        return []
    lo, hi = piers[0].station, piers[1].station
    found: dict[str, list[tuple[Block, float, float, float]]] = {}
    for b in sorted(layout.blocks, key=lambda b: b.start):
        a, z = max(b.start, lo), min(b.end, hi)
        if z - a <= TOL:
            continue
        loads = 0.0
        if b.pier is None:
            name = "Closure"
        else:
            table = b.kind in ("core", "end")
            name = f"{'Pier table' if table else 'Kantilever'} {project.piers[b.pier].id}"
            if b.kind != "core":
                loads = sum(x.weight for x in project.piers[b.pier].point_loads if x.segment == b.index)
        found.setdefault(name, []).append((b, a, z, loads))
    gamma, out = project.rules.gamma_wet, []
    for name, parts in found.items():
        volume = sum(_volume_between(sections, b, a, z) for b, a, z, _ in parts)
        out.append(SpanPart(name, parts[0][1], parts[-1][2], volume, volume * gamma + sum(x for *_, x in parts)))
    return out


def analyse(segments: Sequence[SegmentInput], rules: SegmentRules, *, capacity: float | None = None,
            traveller: float = 0.0, traveller_arm: float = 0.0, closures: Sequence[ClosureInput] = (),
            loads: Sequence[PointLoad] = ()) -> ArmCheck:
    """Hitungan murni untuk satu lengan; tidak mengenal proyek atau bentuk penampang.

    ``traveller_arm`` adalah e_tr, jarak pusat berat traveller di depan ujung lengan yang
    selesai. Tahapnya mengikuti siklus segmen: tendon ditarik dengan traveller masih di ruas
    sebelumnya, lalu segmen berikutnya dicor sebelum tendonnya ada.
    """
    count, s = len(segments), [0.0]
    for seg in segments:
        s.append(s[-1] + seg.length)
    vol, xc, wet, wet_moment = [], [], [], []
    weight, first = [0.0], [0.0]                     # jumlah berat ruas dan berat × s, dari muka inti
    for i, seg in enumerate(segments):
        a0, a1 = seg.start.area, seg.end.area
        vol.append(volume(a0, seg.middle_area, a1, seg.length, rules.volume))
        xc.append(seg.length / 3 * (a0 + 2 * a1) / (a0 + a1))
        extra = [p for p in loads if p.segment == seg.index]
        parts = [(rules.gamma_dry * vol[i], s[i] + xc[i]), *((p.weight, s[i] + p.offset) for p in extra)]
        weight.append(weight[-1] + sum(w for w, _ in parts))
        first.append(first[-1] + sum(w * x for w, x in parts))
        wet.append(rules.gamma_wet * vol[i] + sum(p.weight for p in extra))
        wet_moment.append(rules.gamma_wet * vol[i] * seg.length / 2 + sum(p.weight * p.offset for p in extra))

    def own(i: int, last: int) -> float:
        """Berat sendiri ruas ``i`` sampai ``last`` di awal ruas ``i``."""
        return first[last + 1] - first[i] - s[i] * (weight[last + 1] - weight[i])

    def pour(name: str, last: int, length: float, force: float, moment: float) -> Pour:
        return Pour(name, last, segments[last].name, length / 2, traveller, traveller * length / 2, force, moment)

    out = ArmCheck()
    out.pours = [pour(seg.name, n - 1, seg.length, wet[n], wet_moment[n]) for n, seg in enumerate(segments) if n]
    out.pours += [pour(_CLOSURE + c.name, count - 1, c.length, c.wet, c.wet * c.length / 2) for c in closures]

    casting: list[tuple[float, float, str]] = [(-1.0, -1.0, "")] * count        # (jumlah, beton basah, yang dicor)
    heaviest = [-1.0] * count

    def pouring(p: Pour) -> Stage:
        moments, tip = [], s[p.last + 1]
        for i in range(p.last + 1):
            fresh = p.wet * (tip - s[i]) + p.wet_moment
            total = own(i, p.last) + p.traveller * (tip - s[i]) + p.traveller_moment + fresh
            casting[i], heaviest[i] = max(casting[i], (total, fresh, p.name)), max(heaviest[i], fresh)
            moments.append(total)
        part, closure = p.name.removeprefix(_CLOSURE), p.name.startswith(_CLOSURE)
        return Stage(f"{p.name} dicor", p.last, tuple(moments), p.last + 1 < count, "closure_wet" if closure else "wet", part)

    def stressing(n: int) -> Stage:
        """Traveller masih di ujung ruas sebelumnya, setengah panjang segmen ini di belakang ujungnya."""
        at = s[n] + segments[n].length / 2
        return Stage(f"{segments[n].name} ditarik", n, tuple(
            own(i, n) + (traveller * (at - s[i]) if i < n else 0.0) for i in range(n + 1)), work="stress", part=segments[n].name)

    for n in range(count):
        out.stages.append(stressing(n))
        if n + 1 < count:
            out.stages.append(pouring(out.pours[n]))
    done = [traveller * (s[-1] + traveller_arm - x) for x in s[:-1]]
    if count:
        out.stages.append(Stage("kantilever selesai", count - 1,
                                tuple(own(i, count - 1) + done[i] for i in range(count)), False, "traveller_closure"))
    out.stages += [pouring(p) for p in out.pours[max(count - 1, 0):]]

    for i, seg in enumerate(segments):
        total, _, name = casting[i]
        out.rows.append(SegmentRow(
            name=seg.name, index=seg.index, length=seg.length, s0=s[i], s1=s[i + 1], volume=vol[i], centroid=xc[i],
            wet_weight=wet[i], capacity_ratio=wet[i] / capacity if capacity and seg.index > 0 else None,
            props=seg.start, own=own(i, count - 1), traveller=done[i], wet=heaviest[i] if name else None,
            casting=total if name else None, casting_name=name))
    return out


class ArmSections:
    """Penampang sepanjang satu lengan, dihitung dari profil pier."""

    def __init__(self, project: Project, pier: MainPier, side: str = "US",
                 arm_length: float | None = None):
        self.pier = pier
        self.sign = -1 if side == "DS" else 1
        self.arm_length = pier.arm_length if arm_length is None else arm_length
        self.builder = SectionBuilder(project)

    def props(self, distance: float, index: int, ratio: float) -> SectionProps:
        dims = arm_dims(self.pier, distance, index, ratio, self.arm_length)
        return self.builder.build(dims, self.pier.station + self.sign * distance).props

    def segment(self, index: int, distance: float, length: float) -> SegmentInput:
        """Segmen yang mulai pada ``distance`` dari as pier."""
        return SegmentInput(
            name=f"SG{index:02d}" if index else "SGPT", index=index, length=length,
            start=self.props(distance, index, 0.0),
            middle_area=self.props(distance + length / 2, index, 0.5).area,
            end=self.props(distance + length, index, 1.0))


def arm_segments(sections: ArmSections) -> list[SegmentInput]:
    pier = sections.pier
    out = [sections.segment(0, pier.core_length / 2, pier.end_length)]
    distance = pier.root_length
    for i, length in enumerate(pier.segments, 1):
        out.append(sections.segment(i, distance, length))
        distance += length
    return out


def load_issues(pier: MainPier) -> list[Issue]:
    """Beban terpusat harus jatuh di dalam segmennya."""
    out, lengths = [], [pier.end_length, *pier.segments]
    for load in pier.point_loads:
        label = load.name or "Beban terpusat"
        if load.segment >= len(lengths):
            out.append(error(pier.id, f"{label}: segmen nomor {load.segment} tidak ada."))
        elif load.offset > lengths[load.segment] + TOL:
            out.append(error(pier.id, f"{label}: letaknya di luar segmen nomor {load.segment}."))
    return out


def _length_issues(pier: MainPier, rules: SegmentRules) -> list[Issue]:
    out = []
    for i, length in enumerate(pier.segments, 1):
        name = f"{pier.id} SG{i:02d}"
        if not rules.length_min - TOL <= length <= rules.length_max + TOL:
            out.append(warning(name, f"Panjang {num(length)} m di luar batas "
                                     f"{num(rules.length_min)}–{num(rules.length_max)} m."))
        steps = length / rules.length_step
        if abs(steps - round(steps)) > TOL:
            out.append(warning(name, f"Panjang {num(length)} m bukan kelipatan {num(rules.length_step)} m."))
        if i > 1 and length < pier.segments[i - 2] - TOL:
            out.append(warning(name, "Lebih pendek dari segmen sebelumnya."))
    return out


def _closures(project: Project, pier: int, layout: Layout) -> list[ClosureInput]:
    """Closure di kedua sisi pier, dengan porsi berat yang dipikul lengannya."""
    sections, out = DeckSections(project, layout), []
    for block in layout.blocks:
        if block.kind != "closure" or block.span not in (pier - 1, pier) or block.length <= GAP:
            continue
        beside = project.piers[block.span:block.span + 2]
        share = project.stages.middle_share if all(isinstance(p, MainPier) for p in beside) \
            else project.stages.side_share
        out.append(ClosureInput(f"S{block.span + 1:02d}", block.length, wet_weight(sections, block) * share))
    return out


def check_arm(project: Project, pier_id: str, side: str = "US") -> ArmCheck:
    """Berat dan momen lengan satu pier dari data proyek, dengan segmen yang tersimpan."""
    pier = project.main_pier(pier_id)
    if not pier.segments:
        return ArmCheck(issues=[error(pier.id, "Daftar segmen masih kosong.")])
    issues = load_issues(pier)
    if issues:
        return ArmCheck(issues=issues)

    capacity, index, layout = project.traveller.capacity_kn, project.piers.index(pier), build_layout(project)
    if capacity is None:
        issues.append(error(pier.id, "Kapasitas traveller belum diisi."))
    closure = layout.closure_beside(index)
    if closure is None:
        issues.append(warning(pier.id, "Panjang closure belum diketahui; e_tr dianggap 0 dan pengecoran closure "
                                       "tidak dihitung."))

    segments = arm_segments(ArmSections(project, pier, side))
    issues += _length_issues(pier, project.rules)
    for a, b in zip(segments, segments[1:]):
        if abs(a.end.area - b.start.area) > 1e-3 * a.end.area:
            issues.append(warning(pier.id, f"Luas penampang melompat di sambungan {a.name} dan {b.name}."))
    out = analyse(segments, project.rules, capacity=capacity, traveller=project.traveller.weight_kn or 0.0,
                  traveller_arm=(closure or 0.0) / 2, closures=_closures(project, index, layout),
                  loads=pier.point_loads)
    for r in out.rows:
        if r.capacity_ratio is not None and r.capacity_ratio > 1 + 1e-9:
            issues.append(error(f"{pier.id} {r.name}", f"Berat basah {num(r.wet_weight, 1)} kN, "
                                                       f"{num(r.capacity_ratio * 100, 1)}% kapasitas traveller."))
    out.issues = issues
    return out
