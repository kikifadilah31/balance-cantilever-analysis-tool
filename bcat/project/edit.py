"""Perubahan susunan proyek yang menyentuh beberapa data sekaligus.

Semua fungsi mengubah proyek yang diberikan. Pemanggil bekerja pada salinan dan
memvalidasi hasilnya.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import accumulate

from bcat.project.example import example_loads, example_project
from bcat.project.model import (Bearing, CantileverTendon, Column, CombinationSettings, MainPier, Pierhead, Project, SegmentThickness, Span, SpanTendon, Stressing, Thickness,
                                ThicknessByDistance, ThicknessBySegment, ThicknessPoint, TransitionPier)
from bcat.segmentation.layout import planned_arm
from bcat.segmentation.profile import SectionBuilder
from bcat.segmentation.sgcw import divide

#: Lebar dek proyek contoh, m; nilai awal bebannya disesuaikan dari sini.
EXAMPLE_WIDTH = 11.2


def _numbered(project: Project) -> bool:
    return [p.id for p in project.piers] == [f"P{i}" for i in range(1, len(project.piers) + 1)]


def _renumber(project: Project) -> None:
    for i, pier in enumerate(project.piers, 1):
        pier.id = f"P{i}"


def _free_id(project: Project) -> str:
    return f"P{max((int(p.code[-2:]) for p in project.piers), default=0) + 1}"


def build_from_spans(project: Project, spans: Sequence[float]) -> None:
    """Susun ulang pier dan bentang dari panjang bentang, misalnya ``75, 120, 75``, dari as ke as.

    Pier dan bentang diisi seperti proyek contoh, tanpa data kolom dan bearing yang khusus
    proyek itu. Daftar segmen kosong; SGCW di bentang samping menjadi sisa. Tebalnya menurut
    jarak, karena segmennya belum ada; jarak tebal web sebanding dengan panjang lengan.
    """
    if len(spans) < 2:
        raise ValueError("perlu paling sedikit dua bentang")
    if min(spans) <= 0:
        raise ValueError("panjang bentang harus lebih besar dari 0")
    sample = example_project().piers[1]
    stations = list(accumulate(spans, initial=0.0))
    piers: list = [TransitionPier(id="P1", station=stations[0])]
    for i, station in enumerate(stations[1:-1], 2):
        pier = sample.model_copy(deep=True)
        pier.id, pier.station, pier.column, pier.leg_spacing = f"P{i}", station, None, None
        pier.segments, pier.cantilever, pier.point_loads = [], [], []
        piers.append(pier)
    piers.append(TransitionPier(id=f"P{len(stations)}", station=stations[-1]))
    last = len(spans) - 1
    project.piers = piers
    project.spans = [Span(closure=3.0, balance="sgcw") if i in (0, last)
                     else Span(closure=3.0) for i in range(len(spans))]
    if last == 1:                                 # tanpa bentang utama, panjang lengannya harus diisi
        piers[1].arm = max(min(spans) - piers[0].box_gap - 3.0 - 12.5, piers[1].root_length + project.rules.length_min)
    web = thickness_by_distance(sample, sample.profile.web).points
    root = sample.root_length
    for i, pier in enumerate(piers):
        if isinstance(pier, MainPier):
            arm = planned_arm(project, i) or sample.arm_length
            scale = max(arm - root, 0.0) / (sample.arm_length - root)
            points: list[ThicknessPoint] = []
            for p in web:
                at = p.distance if p.distance <= root else round((root + (p.distance - root) * scale) * 2) / 2
                points.append(ThicknessPoint(distance=max(at, points[-1].distance + 0.01) if points else at,
                                             thickness=p.thickness))
            pier.profile.web = ThicknessByDistance(points=points)


def start_loads(project: Project) -> None:
    """Isi beban seperti proyek contoh, dengan lebar jalan dan aspal menyesuaikan lebar dek. Faktor kombinasinya menurut SNI."""
    sample = example_loads()
    sample.combinations = CombinationSettings()   # faktor pengganti di proyek contoh tidak ikut
    extra = round(SectionBuilder(project).deck_width - EXAMPLE_WIDTH, 6)
    traffic, dead = sample.traffic, sample.dead
    for target, name in ((traffic, "roadway_width"), (traffic, "loaded_width"), (dead, "asphalt_width")):
        setattr(target, name, round(max(getattr(target, name) + extra, 1.0), 3))
    if extra:                                     # tiga lajur hanya berlaku untuk lebar proyek contoh
        traffic.lanes = traffic.braking_lanes = None
    project.loads = sample


def start_load_group(project: Project, name: str) -> None:
    """Isi angin, suhu, gempa, atau beban konstruksi seperti proyek contoh. Beban lainnya tidak berubah."""
    if project.loads is None:
        raise ValueError("beban belum diisi")
    setattr(project.loads, name, getattr(example_loads(), name))


def add_main_pier(project: Project) -> None:
    """Tambah pier utama sebelum pier terakhir: salinan pier utama terakhir, dengan panjang
    bentang yang sama. Pier terakhir bergeser."""
    if len(project.piers) < 3 or not isinstance(project.piers[-2], MainPier):
        raise ValueError("susun dulu paling sedikit satu pier utama di antara dua Side Pier")
    ordered, new_id = _numbered(project), _free_id(project)
    last, end = project.piers[-2], project.piers[-1]
    before = project.piers[-3]
    length = last.station - before.station if isinstance(before, MainPier) \
        else 2 * (end.station - last.station)
    pier = last.model_copy(deep=True)
    pier.id, pier.station, pier.settlement = new_id, last.station + length, None
    end.station += length
    project.piers.insert(-1, pier)
    middle = project.spans[-2].model_copy(deep=True) if isinstance(before, MainPier) \
        else Span(closure=project.spans[-1].closure or 3.0)
    project.spans.insert(-1, middle)
    if ordered:
        _renumber(project)


def remove_pier(project: Project, index: int) -> None:
    """Hapus satu pier utama; kedua bentang di sebelahnya menjadi satu."""
    pier = project.piers[index]
    if not isinstance(pier, MainPier):
        raise ValueError("Side Pier tidak bisa dihapus")
    if sum(isinstance(p, MainPier) for p in project.piers) == 1:
        raise ValueError("pier utama terakhir tidak bisa dihapus")
    ordered = _numbered(project)
    left = project.spans[index - 1]
    # Bentang samping yang dipertahankan, supaya SGCW dan ujung deknya tidak hilang.
    drop = index if left.sgcw or left.balance == "sgcw" or index == 1 else index - 1
    del project.piers[index], project.spans[drop]
    if ordered:
        _renumber(project)


def set_span_length(project: Project, index: int, length: float) -> None:
    """Ubah panjang satu bentang; semua pier sesudahnya ikut bergeser."""
    if length <= 0:
        raise ValueError("panjang bentang harus lebih besar dari 0")
    shift = project.piers[index].station + length - project.piers[index + 1].station
    for pier in project.piers[index + 1:]:
        pier.station += shift


def set_segments(pier: MainPier, lengths: Sequence[float]) -> None:
    """Ganti panjang segmen. Tendonnya tetap menyebut nama segmen angkur yang sama."""
    pier.segments = list(lengths)


def divide_sgcw(project: Project, span: int, length: float, count: int) -> None:
    """Bagi SGCW sepanjang ``length`` menjadi ``count`` segmen cor yang sama panjang."""
    project.spans[span].sgcw_whole = False
    project.spans[span].sgcw_segments = divide(length, count, project.rules.length_step)


def copy_profile(project: Project, source: str) -> None:
    """Salin profil tinggi dan tebal satu pier ke semua pier utama lain."""
    profile = project.main_pier(source).profile
    for pier in project.piers:
        if isinstance(pier, MainPier) and pier.id != source:
            pier.profile = profile.model_copy(deep=True)


def copy_arm(project: Project, source: str) -> None:
    """Salin segmen dan beban terpusat satu pier ke semua pier utama lain."""
    origin = project.main_pier(source)
    for pier in project.piers:
        if isinstance(pier, MainPier) and pier.id != source:
            pier.segments = list(origin.segments)
            pier.point_loads = [load.model_copy() for load in origin.point_loads]


def copy_cantilever(project: Project, source: str, target: str | None = None) -> None:
    """Salin tendon kantilever satu pier ke pier ``target``, atau ke semua pier utama lain."""
    rows = project.main_pier(source).cantilever
    for pier in project.piers:
        if isinstance(pier, MainPier) and pier.id != source and target in (None, pier.id):
            pier.cantilever = [row.model_copy() for row in rows]


def mirror_span(project: Project, index: int) -> int | None:
    """Bentang di seberang ``index``, dihitung dari ujung lain; ``None`` untuk bentang tengah."""
    other = len(project.spans) - 1 - index
    return None if other == index else other


def mirror_span_tendons(project: Project, index: int) -> None:
    """Salin tendon satu bentang ke bentang di seberangnya, dengan ujung awal dan akhir ditukar."""
    other = mirror_span(project, index)
    if other is None:
        raise ValueError("bentang tengah tidak punya cerminan")
    turned: dict[str, Stressing] = {"both": "both", "start": "end", "end": "start"}
    project.spans[other].tendons = [t.model_copy(update=dict(start=t.end, end=t.start, stressing=turned[t.stressing]))
                                    for t in project.spans[index].tendons]


def set_stressing(rows: Sequence[CantileverTendon | SpanTendon], odd: Stressing, even: Stressing) -> None:
    """Ujung tarik semua tendon, menurut nomor ganjil dan genap. Tendon bawah dan atas bernomor sendiri-sendiri."""
    count: dict[str, int] = {}
    for t in rows:
        slab = t.slab if isinstance(t, SpanTendon) else ""
        count[slab] = count.get(slab, 0) + 1
        t.stressing = odd if count[slab] % 2 else even


def _held_along(project: Project, skip: int) -> bool:
    """Ada pier lain yang menahan dek ke arah memanjang."""
    return any(any(b.fixed_longitudinal for b in p.bearings) or (isinstance(p, MainPier) and p.kind != "bearing")
               for i, p in enumerate(project.piers) if i != skip)


def _fill_main(project: Project, index: int) -> None:
    pier = project.piers[index]
    if pier.kind == "twin_wall" and pier.leg_spacing is None:
        pier.leg_spacing = round(max(pier.core_length - pier.column.length, 1.5 * pier.column.length), 3)
    if pier.kind == "bearing":
        if not pier.bearings:
            held, y = _held_along(project, index), round(0.3 * pier.column.width, 2)
            pier.bearings = [Bearing(y=y, fixed_transverse=True, fixed_longitudinal=not held),
                             Bearing(y=-y, fixed_longitudinal=not held)]
        pier.bearing_height = pier.bearing_height or 0.55


def start_pier(project: Project, index: int) -> None:
    """Isi awal kolom dan tumpuan pier yang masih kosong, untuk disesuaikan."""
    pier = project.piers[index]
    if isinstance(pier, MainPier):
        pier.column = pier.column or Column(length=2.0 if pier.kind == "twin_wall" else 3.0, width=5.0, height=10.0)
        _fill_main(project, index)
        return
    pier.column = pier.column or Column(length=3.0, width=3.0, height=10.0)
    pier.pierhead = pier.pierhead or Pierhead(depth=2.5, length=6.0, y_min=-4.5, y_max=4.5)
    pier.bearings = pier.bearings or [Bearing(y=2.35, fixed_transverse=True), Bearing(y=-2.35)]
    pier.bearing_height = pier.bearing_height or 0.55


def set_pier_kind(project: Project, index: int, kind: str) -> None:
    """Ganti tipe pier utama. Data yang diperlukan tipe barunya diisi bila masih kosong."""
    pier = project.piers[index]
    pier.kind = kind
    if pier.column is not None:
        _fill_main(project, index)


def copy_pier(project: Project, index: int) -> None:
    """Salin tipe, kolom, dan tumpuan satu pier ke semua pier lain yang perannya sama."""
    source = project.piers[index]
    names = ["column", "base", "bearings", "bearing_height"]
    names += ["kind", "leg_spacing", "solid"] if isinstance(source, MainPier) else ["pierhead", "bearing_offset", "column_y", "solid"]
    for i, pier in enumerate(project.piers):
        if i != index and pier.role == source.role:
            copy = source.model_copy(deep=True)
            for name in names:
                setattr(pier, name, getattr(copy, name))


def thickness_by_segment(pier: MainPier, rule: Thickness) -> ThicknessBySegment:
    """Ubah tebal per jarak menjadi per segmen, linier di dalam setiap segmen."""
    if isinstance(rule, ThicknessBySegment):
        return rule
    distance, parts = pier.core_length / 2, []
    for i, length in enumerate([pier.end_length, *pier.segments]):
        a, b = round(rule.at(distance), 6), round(rule.at(distance + length), 6)
        distance += length
        if a == b and parts and parts[-1].end is None and parts[-1].start == a:
            parts[-1] = SegmentThickness(first=parts[-1].first, last=i, start=a)
        else:
            parts.append(SegmentThickness(first=i, last=i, start=a, end=None if a == b else b))
    default = rule.points[-1].thickness
    if parts and parts[-1].end is None and parts[-1].start == default:
        parts.pop()                               # sama dengan bawaannya
    return ThicknessBySegment(default=default, segments=parts)


def thickness_by_distance(pier: MainPier, rule: Thickness) -> ThicknessByDistance:
    """Ubah tebal per segmen menjadi per jarak. Lompatan di sambungan menjadi peralihan 1 cm."""
    if isinstance(rule, ThicknessByDistance):
        return rule
    distance, points = pier.core_length / 2, []
    for i, length in enumerate([pier.end_length, *pier.segments]):
        a, b = rule.at(0, i, 0.0), rule.at(0, i, 1.0)
        if not points or abs(points[-1][1] - a) > 1e-9:
            points.append((distance + (0.01 if points else 0.0), a))
        distance += length
        points.append((distance, b))
    if not pier.segments and rule.default != points[-1][1]:       # lengan yang belum dibagi memakai nilai lainnya
        points.append((distance + 0.01, rule.default))
    # Titik di tengah garis lurus tidak perlu disimpan.
    keep = [p for i, p in enumerate(points)
            if i in (0, len(points) - 1) or not points[i - 1][1] == p[1] == points[i + 1][1]]
    if len(keep) > 1 and len({t for _, t in keep}) == 1:
        keep = keep[:1]
    return ThicknessByDistance(points=[ThicknessPoint(distance=round(d, 6), thickness=t) for d, t in keep])


# --- titik tebal dan sambungan segmen ---------------------------------------------------

STEP = 0.01                       # m; panjang peralihan untuk lompatan tebal di satu sambungan


def _joints(pier: MainPier) -> list[float]:
    """Jarak semua sambungan satu lengan dari as pier, mulai muka inti."""
    return list(accumulate([pier.end_length, *pier.segments], initial=pier.core_length / 2))


def _movable(pier: MainPier, point: ThicknessPoint) -> bool:
    """Titik di dalam inti tidak punya sambungan, dan yang di luar lengan tidak berpengaruh."""
    joints = _joints(pier)
    return joints[0] < point.distance < joints[-1]


def off_joint(pier: MainPier, rule: Thickness) -> int:
    """Banyaknya titik perubahan tebal yang jatuh di tengah segmen."""
    if not pier.segments or not isinstance(rule, ThicknessByDistance):
        return 0
    joints = _joints(pier)
    return sum(_movable(pier, p) and min(abs(p.distance - j) for j in joints) > STEP + 1e-6 for p in rule.points)


def snap_thickness(pier: MainPier, rule: Thickness) -> Thickness:
    """Geser titik perubahan tebal ke sambungan terdekat. Beberapa titik yang jatuh di
    sambungan yang sama menjadi satu lompatan di sana."""
    if not pier.segments or not isinstance(rule, ThicknessByDistance):
        return rule
    joints = _joints(pier)
    places: dict[float, list[float]] = {}
    for p in rule.points:
        at = min(joints, key=lambda j: abs(j - p.distance)) if _movable(pier, p) else p.distance
        places.setdefault(round(at, 6), []).append(p.thickness)
    points = []
    for at, values in sorted(places.items()):
        points.append(ThicknessPoint(distance=at, thickness=values[0]))
        if values[-1] != values[0]:
            points.append(ThicknessPoint(distance=round(at + STEP, 6), thickness=values[-1]))
    return ThicknessByDistance(points=points)
