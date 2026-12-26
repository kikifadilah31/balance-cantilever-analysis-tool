"""Proyek contoh, sekaligus isi awal proyek baru: bentang 75 + 120 + 75 m, lebar box 11,2 m.

Penampang, tebal, dan superelevasi dari file generator proyek acuan. Pier, bearing,
alinyemen, material, tendon, dan durasi stage dibaca dari model MIDAS-nya (R07).
Letak setiap tendon dari file generator, diperiksa terhadap model itu. Berbeda dari R07:
box mulai 1 m dari as Side Pier, dan solid di kedua ujungnya serta di atas kaki pier.
Beban layan memakai masukan yang sama dengan model itu.
"""

from __future__ import annotations

from bcat.project.model import (DECK_END, Alignment, Bearing, CantileverPrestress, CantileverTendon, Column, CombinationSettings, ConstructionLoads,
                                CrossfallPoint, DeadLoads, EdgeBarrier, HorizontalElement, Info, LoadSettings,
                                MainPier, PierProfile, Pierhead, Project, SegmentThickness, SeismicLoads, Span,
                                SpanTendon, ThermalLoads, ThicknessByDistance, ThicknessBySegment, ThicknessPoint,
                                TrafficLoads, TransitionPier, Traveller, WindLoads)

SEGMENTS = (3.0, 3.0, 3.5, 3.5, 4.0, 4.0, 4.0, 4.0, 4.0, 4.0, 5.0, 5.0, 5.0)
#: Tendon kantilever kedua pier: segmen, y dan z ducting, lalu y dan z angkur.
CANTILEVER = (
    ("SGPT", 2.75, 0.25), ("SGPT", 2.75, 0.75), ("SG01", 3.35, 0.15), ("SG02", 2.15, 0.15),
    ("SG03", 3.6, 0.15, 3.35, 0.25), ("SG04", 1.9, 0.15, 2.15, 0.25), ("SG05", 3.8, 0.15, 3.35, 0.25),
    ("SG06", 1.7, 0.15, 2.15, 0.25), ("SG07", 4.0, 0.15, 3.35, 0.25), ("SG07", 1.5, 0.15, 2.15, 0.25),
    ("SG08", 4.2, 0.15, 3.35, 0.25), ("SG09", 1.3, 0.15, 2.15, 0.25), ("SG09", 4.4, 0.15, 3.35, 0.25),
    ("SG10", 1.1, 0.15, 2.15, 0.25), ("SG11", 3.6, 0.356, 3.35, 0.25), ("SG12", 1.9, 0.409, 2.15, 0.25),
    ("SG13", 3.8, 0.357, 3.35, 0.25))
#: Tendon bawah bentang tengah dari SG12 sampai SG03: y dan z ducting.
MIDDLE = ((2.5, 0.3), (2.3, 0.3), (2.1, 0.3), (1.9, 0.3), (2.5, 0.15), (2.3, 0.15), (2.1, 0.15),
          (1.9, 0.15), (1.7, 0.15), (1.5, 0.15))


def _by_distance(*points: tuple[float, float]) -> ThicknessByDistance:
    return ThicknessByDistance(points=[ThicknessPoint(distance=d, thickness=t) for d, t in points])


def _profile() -> PierProfile:
    part = SegmentThickness
    web = ThicknessBySegment(default=0.45, segments=[
        part(first=0, last=4, start=0.8), part(first=5, last=5, start=0.8, end=0.6),
        part(first=6, last=8, start=0.6), part(first=9, last=9, start=0.6, end=0.45)])
    return PierProfile(depth_pier=6.0, depth_tip=3.0, bottom_pier=0.9, bottom_tip=0.25,
                       web=web, top=_by_distance((3.0, 0.6), (14.0, 0.25)))


def _cantilever() -> list[CantileverTendon]:
    names = ("segment", "y", "z", "anchor_y", "anchor_z")
    return [CantileverTendon(**dict(zip(names, row))) for row in CANTILEVER]


def _middle() -> list[SpanTendon]:
    return [SpanTendon(start=f"SG{12 - i:02d}", end=f"SG{12 - i:02d}", y=y, z=z, anchor_y=2.398, anchor_z=0.75)
            for i, (y, z) in enumerate(MIDDLE)]


def _side(first: bool) -> list[SpanTendon]:
    """Tendon bentang samping: empat pasang di pelat bawah, dua pasang di pelat atas."""
    def pair(segment: int, **more) -> SpanTendon:
        ends = (DECK_END, f"SG{segment:02d}")
        return SpanTendon(**dict(zip(("start", "end"), ends if first else ends[::-1])), **more)
    return [*(pair(11 - i, y=y, z=0.15, anchor_y=2.398, anchor_z=0.75) for i, y in enumerate((2.5, 2.3, 2.1, 1.9))),
            pair(12, slab="top", y=2.3, z=0.2), pair(11, slab="top", y=2.1, z=0.2, anchor_y=2.3, anchor_z=0.73)]


def _main(pier_id: str, station: float, column: Column, leg_spacing: float) -> MainPier:
    return MainPier(id=pier_id, station=station, column=column, leg_spacing=leg_spacing,
                    core_length=8.0, end_length=2.5, segments=list(SEGMENTS),
                    cantilever=_cantilever(), profile=_profile())


def _transition(pier_id: str, station: float, height: float, column_y: float,
                y_min: float, y_max: float, nodes: tuple[float, ...]) -> TransitionPier:
    return TransitionPier(
        id=pier_id, station=station, column=Column(length=3.0, width=3.0, height=height),
        box_gap=1.0, bearing_offset=2.0, solid=2.0, column_y=column_y, bearing_height=0.55,
        pierhead=Pierhead(depth=2.5, length=6.0, y_min=y_min, y_max=y_max, nodes=list(nodes)),
        bearings=[Bearing(y=2.35, fixed_transverse=True), Bearing(y=-2.35)])


def example_combinations() -> CombinationSettings:
    """Pilihan proyek acuan: Kuat dan Ekstrem untuk cek tulangan, jadi prategang primer tidak ikut."""
    c = CombinationSettings(importance="other")
    c.basic["FT"].active, c.basic["ASD_EQ"].active = False, True
    c.targets[-1].orthogonal = None
    for code in ("K1", "K2", "K3", "K4", "K5", "E1"):
        c.replace_factor(code, "PR", 0.0, "Kuat untuk cek tulangan, hanya prategang sekunder")
        c.replace_factor(code, "SH", 1.3, "Mengikuti konsep AASHTO")
    return c


def example_loads() -> LoadSettings:
    return LoadSettings(
        dead=DeadLoads(asphalt_width=10.62, edge=EdgeBarrier()),
        traffic=TrafficLoads(roadway_width=10.37, loaded_width=10.62, lanes=3, braking_lanes=3),
        wind=WindLoads(speed=126.0, exposure="city", elevation=21.0),
        thermal=ThermalLoads(highest=40.0, lowest=15.0, closure=27.5, gradient_top=12.0, gradient_second=8.0),
        seismic=SeismicLoads(pga=0.275, ss=0.65, s1=0.225, site="SE"),
        construction=ConstructionLoads(), combinations=example_combinations())


def example_project() -> Project:
    def side() -> dict:                           # tebalnya milik setiap bentang sendiri
        return dict(closure=3.0, sgcw=12.5, sgcw_segments=[2.0, 3.5, 3.5], balance="sgcw",
                    sgcw_web=_by_distance((10.0, 0.6), (12.5, 0.45)))

    return Project(
        info=Info(name="Proyek contoh"),
        piers=[_transition("P1", 0.0, 9.9, 0.0, -4.55, 4.55, (3.2, 2.55, -2.55, -3.2)),
               _main("P2", 75.0, Column(length=2.0, width=5.0, height=11.52), 6.0),
               _main("P3", 195.0, Column(length=2.4, width=6.3, height=15.55), 5.7),
               _transition("P4", 270.0, 11.4, 3.0, -3.35, 5.6, (3.65, 1.0, 0.0))],
        spans=[Span(**side(), tendons=_side(True)), Span(closure=3.0, tendons=_middle()),
               Span(**side(), tendons=_side(False))],
        alignment=Alignment(
            start_station=0.0, start_heading=-6.6008,
            horizontal=[HorizontalElement(kind="Arc", length=89.0, radius_start=-768.0),
                        HorizontalElement(kind="Straight", length=181.0)],
            crossfall=[CrossfallPoint(station=67.9784, left=3.8, right=-3.8),
                       CrossfallPoint(station=82.6626, left=2.0, right=-2.0)]),
        traveller=Traveller(capacity=140.0),
        prestress=CantileverPrestress(tension_limit=1.76), loads=example_loads())
