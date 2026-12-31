"""Nama setiap isian proyek seperti di layar, untuk pemberitahuan dan untuk alat dari luar aplikasi.

``"Kelas.isian": "nama|satuan|pengali"``. Pengali: nilai di layar = nilai tersimpan x pengali; tanpa pengali = 1.
"""

from __future__ import annotations

from typing import NamedTuple


class Label(NamedTuple):
    text: str
    unit: str = ""
    factor: float = 1.0


_LABELS = {
    # proyek
    "Project.info": "Identitas", "Project.section": "Penampang di ujung lengan", "Project.piers": "Pier", "Project.spans": "Bentang",
    "Project.alignment": "Alinyemen", "Project.traveller": "Traveller", "Project.rules": "Aturan segmen",
    "Project.prestress": "Tegangan tendon kantilever", "Project.checks": "Batas tegangan", "Project.iteration": "Iterasi",
    "Project.tendon_rules": "Generator tendon kantilever", "Project.bottom_rules": "Generator tendon bawah", "Project.materials": "Material",
    "Project.ducts": "Batas ducting", "Project.modelling": "Pembagian elemen", "Project.durations": "Durasi",
    "Project.stages": "Aturan stage", "Project.precamber": "Precamber", "Project.rebar": "Tulangan box",
    "Project.report": "Kop gambar dan laporan", "Project.loads": "Beban", "Project.midas": "Folder model",
    "Info.name": "Nama proyek", "Info.location": "Lokasi", "Info.notes": "Catatan", "Info.bridge_number": "Nomor jembatan",
    "MidasFiles.folder": "Alamat folder", "MidasFiles.name": "Nama model",
    # penampang
    "LegacySection.kind": "Jenis isian", "LegacySection.params": "Ukuran penampang", "PscSection.kind": "Jenis isian",
    "PscSection.dims": "Ukuran penampang", "PierProfile.depth_pier": "Tinggi di pier|m", "PierProfile.depth_tip": "Tinggi di ujung|m",
    "PierProfile.depth_order": "Orde tinggi", "PierProfile.bottom_pier": "Pelat bawah di pier|m",
    "PierProfile.bottom_tip": "Pelat bawah di ujung|m", "PierProfile.bottom_order": "Orde pelat bawah",
    "PierProfile.constant_length": "Bagian tetap dari as|m", "PierProfile.web": "Tebal web", "PierProfile.top": "Tebal pelat atas",
    "SegmentThickness.first": "Dari segmen", "SegmentThickness.last": "Sampai segmen", "SegmentThickness.start": "Tebal sisi pier|m",
    "SegmentThickness.end": "Tebal sisi ujung|m", "ThicknessBySegment.kind": "Cara mengisi", "ThicknessBySegment.default": "Segmen lain|m",
    "ThicknessBySegment.segments": "Tebal per segmen", "ThicknessPoint.distance": "Jarak|m", "ThicknessPoint.thickness": "Tebal|m",
    "ThicknessByDistance.kind": "Cara mengisi", "ThicknessByDistance.points": "Tebal per jarak",
    # pier
    **{f"{pier}.{name}": text for pier in ("MainPier", "TransitionPier") for name, text in {
        "id": "ID", "station": "Stasiun as|m", "start_day": "Hari mulai|hari", "column": "Kolom", "base": "Dasar pier",
        "bearings": "Bearing", "bearing_height": "Tinggi bearing|m", "settlement": "Penurunan|mm|1000", "role": "Peran",
        "solid": "Panjang solid|m"}.items()},
    "MainPier.kind": "Tipe pier", "MainPier.core_length": "Inti pier table|m", "MainPier.end_length": "SGPT, tiap sisi|m",
    "MainPier.leg_spacing": "Jarak as ke as kaki|m", "MainPier.arm": "Rencana panjang lengan|m", "MainPier.segments": "Panjang segmen|m",
    "MainPier.profile": "Profil lengan", "MainPier.cantilever": "Tendon kantilever", "MainPier.point_loads": "Beban terpusat",
    "TransitionPier.box_gap": "As pier ke ujung box|m", "TransitionPier.bearing_offset": "As pier ke bearing|m",
    "TransitionPier.column_y": "Geser melintang|m", "TransitionPier.pierhead": "Pierhead",
    "PointLoad.name": "Nama", "PointLoad.segment": "Segmen", "PointLoad.offset": "Jarak|m", "PointLoad.weight": "Berat|kN",
    "Column.length": "Panjang kolom searah jembatan|m", "Column.width": "Lebar kolom|m", "Column.height": "Tinggi kolom|m",
    "Column.wall": "Dinding kolom|m", "Pierhead.depth": "Tinggi pierhead|m", "Pierhead.length": "Panjang pierhead searah jembatan|m",
    "Pierhead.y_min": "Ujung y negatif|m", "Pierhead.y_max": "Ujung y positif|m", "Pierhead.nodes": "Node tambahan, y|m",
    "Bearing.y": "y|m", "Bearing.fixed_transverse": "Tahan melintang", "Bearing.fixed_longitudinal": "Tahan memanjang",
    "BaseSpring.longitudinal": "Pegas memanjang|kN/m", "BaseSpring.transverse": "Pegas melintang|kN/m",
    "BaseSpring.vertical": "Pegas tegak|kN/m", "BaseSpring.about_longitudinal": "Pegas guling ke samping|kNm/rad",
    "BaseSpring.about_transverse": "Pegas guling searah jembatan|kNm/rad", "BaseSpring.about_vertical": "Pegas puntir|kNm/rad",
    # bentang dan alinyemen
    "Span.closure": "Closure|m", "Span.sgcw": "SGCW|m", "Span.sgcw_segments": "Segmen cor SGCW|m", "Span.sgcw_whole": "SGCW dicor sekaligus",
    "Span.balance": "Dihitung sebagai sisa", "Span.sgcw_web": "Tebal web SGCW", "Span.sgcw_top": "Tebal pelat atas SGCW",
    "Span.sgcw_bottom": "Tebal pelat bawah SGCW", "Span.tendons": "Tendon bentang", "Span.bottom_count": "Jumlah tendon bawah per web",
    "Span.bottom_first": "Segmen angkur pertama", "Span.closure_order": "Urutan closure",
    "HorizontalElement.kind": "Jenis", "HorizontalElement.length": "Panjang|m", "HorizontalElement.radius_start": "Radius awal|m",
    "HorizontalElement.radius_end": "Radius akhir|m", "VerticalPoint.station": "Stasiun|m", "VerticalPoint.elevation": "Elevasi|m",
    "VerticalPoint.curve_length": "Panjang lengkung|m", "CrossfallPoint.station": "Stasiun|m", "CrossfallPoint.left": "Kemiringan kiri|%",
    "CrossfallPoint.right": "Kemiringan kanan|%", "Alignment.start_station": "Stasiun awal|m", "Alignment.start_heading": "Arah awal|°",
    "Alignment.horizontal": "Alinyemen horizontal", "Alignment.vertical": "Alinyemen vertikal", "Alignment.crossfall": "Superelevasi",
    # segmentasi
    "Traveller.capacity": "Kapasitas", "Traveller.unit": "Satuan", "Traveller.weight_ratio": "Berat / kapasitas|%|100",
    "Traveller.weight": "Berat traveller|kN", "SegmentRules.gamma_wet": "γ beton basah|kN/m³", "SegmentRules.gamma_dry": "γ beton keras|kN/m³",
    "SegmentRules.length_min": "Panjang minimum|m", "SegmentRules.length_max": "Panjang maksimum|m", "SegmentRules.length_step": "Kelipatan|m",
    "SegmentRules.volume": "Rumus volume",
    # tendon
    **{f"{pair}.{name}": text for pair in ("CantileverTendon", "SpanTendon") for name, text in {
        "y": "y ducting|m", "z": "z ducting|m", "anchor_y": "y angkur|m", "anchor_z": "z angkur|m", "radius": "Radius|m",
        "stressing": "Ujung tarik"}.items()},
    "CantileverTendon.segment": "Segmen angkur", "SpanTendon.slab": "Pelat", "SpanTendon.start": "Angkur awal",
    "SpanTendon.end": "Angkur akhir", "SpanTendon.offset": "Dari ujung dek|m", "DuctRules.cover": "Selimut ke tepi duct|m",
    "DuctRules.spacing": "Jarak bersih|m", "CantileverPrestress.fpe_ratio": "f_pe / f_pu|%|100", "CantileverPrestress.tension_limit": "Batas tarik|MPa",
    "CantileverPrestress.compression_limit": "Batas tekan|MPa", "CantileverRules.reserve": "M_kap / M minimum",
    "CantileverRules.root_pairs": "Di SGPT|per web", "CantileverRules.pairs_min": "Minimum per segmen|per web",
    "CantileverRules.pairs_max": "Maksimum per segmen|per web", "CantileverRules.odd_side": "Tendon ganjil ke",
    "CantileverRules.anchor_places": "Jumlah angkur per web", "CantileverRules.pitch": "Jarak antar-ducting|m",
    "CantileverRules.row_pitch": "Jarak antar-baris|m", "CantileverRules.outer_width": "Flens luar untuk ducting|m",
    "CantileverRules.inner_width": "Flens dalam untuk ducting|m", "CantileverRules.web_gap": "Muka web ke as ducting|m",
    "CantileverRules.depth": "Kedalaman baris pertama|m", "CantileverRules.outer_anchor_gap": "Angkur di luar web, dari muka web|m",
    "CantileverRules.outer_anchor_depth": "Angkur di luar web, kedalaman|m", "CantileverRules.inner_anchor_gap": "Angkur di dalam web, dari muka web|m",
    "CantileverRules.inner_anchor_depth": "Angkur di dalam web, kedalaman|m", "BottomRules.per_segment": "Maks. per segmen|per web",
    "BottomRules.pitch": "Jarak antar-ducting|m", "BottomRules.height": "Tinggi ducting|m", "BottomRules.web_gap": "Muka web ke as ducting|m",
    "BottomRules.first_gap": "Angkur 1, dari muka web|m", "BottomRules.first_height": "Angkur 1, tinggi|m",
    "BottomRules.second_gap": "Angkur 2, dari muka web|m", "BottomRules.second_height": "Angkur 2, tinggi|m",
    # batas dan iterasi
    "StressChecks.early_strength": "f'c muda / f'c", "StressChecks.mature_age": "f'c penuh sejak umur|hari",
    "StressChecks.stressing_compression": "Tekan saat tendon ditarik|× f'c", "StressChecks.stressing_tension": "Tarik saat tendon ditarik|× √f'c",
    "StressChecks.stressing_principal": "Principal saat tendon ditarik|× √f'c", "StressChecks.construction_compression": "Tekan selama konstruksi|× f'c",
    "StressChecks.construction_tension": "Tarik selama konstruksi|× √f'c", "StressChecks.construction_principal": "Principal selama konstruksi|× √f'c",
    "StressChecks.permanent_compression": "Tekan layan, beban tetap|× f'c", "StressChecks.service_compression": "Tekan Layan I|× f'c",
    "StressChecks.service_tension": "Tarik Layan III|× √f'c", "StressChecks.service_tension_max": "Tarik layan terbesar|MPa",
    "StressChecks.service_principal": "Principal Layan III|× √f'c", "StressChecks.strand_jacking": "Tendon saat ditarik|× f_py",
    "StressChecks.strand_anchor": "Tendon di angkur|× f_pu", "StressChecks.strand_along": "Tendon di sepanjangnya|× f_pu",
    "StressChecks.strand_service": "Tendon saat layan|× f_py", "StressChecks.open_duct": "Sebelum grouting|× ⌀",
    "StressChecks.grouted_duct": "Sesudah grouting|× ⌀", "StressChecks.live_deflection": "Batas L dibagi",
    "IterationRules.tendons": "Tendon bawah", "IterationRules.webs": "Tebal web", "IterationRules.web_step": "Kelipatan tebal web|cm|100",
    "IterationRules.web_least": "Web paling tipis|m", "IterationRules.spare": "Sisa sampai batas|MPa",
    # material
    "Concrete.name": "Nama", "Concrete.fc": "f'c|MPa", "Concrete.modulus": "Modulus|MPa", "Concrete.gamma": "Berat isi|kN/m³",
    "Concrete.alpha": "Koefisien muai|/°C", "Concrete.poisson": "Angka Poisson", "Strand.name": "Nama", "Strand.area": "Luas satu strand|mm²",
    "Strand.fpu": "f_pu|MPa", "Strand.fpy": "f_py|MPa", "Strand.modulus": "Modulus|MPa", "Strand.relaxation": "Relaksasi|%",
    "Strand.friction": "Gesekan μ|/rad", "Strand.wobble": "Wobble k|/m", "Strand.anchor_slip": "Slip angkur|mm|1000",
    "Strand.jacking_ratio": "Tegangan jacking|% f_pu|100", "TendonType.name": "Tipe", "TendonType.strands": "Jumlah strand",
    "TendonType.duct": "Diameter duct|mm|1000", "CreepShrinkage.code": "Peraturan", "CreepShrinkage.humidity": "Kelembapan|%",
    "CreepShrinkage.drying_age": "Awal susut|hari", "CreepShrinkage.cement": "Kelas semen", "CreepShrinkage.aggregate": "Agregat",
    "Materials.box": "Beton box", "Materials.main_pier": "Beton pier utama", "Materials.transition_pier": "Beton Side Pier",
    "Materials.creep": "Rangkak dan susut", "Materials.strand": "Strand", "Materials.tendon": "Tendon",
    # model dan stage
    "Modelling.longest": "Elemen terpanjang|m", "Modelling.end_length": "Daerah ujung dek|m", "Modelling.end_element": "Elemen di ujung dek|m",
    "Modelling.section_format": "Format", "Modelling.shoring_stiffness": "Kekakuan per node|kN/m",
    **{f"{days}.{name}": text for days in ("SegmentDays", "StageDurations") for name, text in {
        "traveller": "Traveller maju|hari", "wet_concrete": "Beton basah|hari", "cast": "Segmen aktif|hari", "stress": "Stressing segmen|hari"}.items()},
    "SegmentDays.segment": "Segmen", "StageDurations.pier": "Pier|hari", "StageDurations.pier_table_cast": "Pengecoran pier table|hari",
    "StageDurations.pier_table_stress": "Stressing pier table|hari", "StageDurations.traveller_first": "Traveller SG01|hari",
    "StageDurations.segments": "Durasi per segmen", "StageDurations.closure_traveller": "Traveller maju ke closure|hari",
    "StageDurations.sgcw": "SGCW sekaligus|hari", "StageDurations.sgcw_segment": "SGCW tiap segmen|hari",
    "StageDurations.closure_wet": "Beton basah closure|hari", "StageDurations.closure_wet_middle": "Beton basah closure tengah|hari",
    "StageDurations.closure_cast": "Closure aktif|hari", "StageDurations.closure_stress": "Stressing closure|hari",
    "StageDurations.shoring": "Bongkar perancah|hari", "StageDurations.fixity": "Lepas fiksasi|hari",
    "StageDurations.dismantle": "Bongkar traveller|hari", "StageDurations.barrier": "Barrier|hari", "StageDurations.asphalt": "Aspal|hari",
    "StageDurations.long_term": "Rangkak-susut|hari",
    "StageDurations.concrete_age": "Umur beton saat diaktifkan|hari", "StageRules.side_share": "Closure samping|%|100",
    "StageRules.middle_share": "Closure tengah|%|100", "StageRules.shoring_release": "Perancah SGCW",
    "StageRules.fixity_release": "Fiksasi sementara di pier dengan bearing",
    "PrecamberRules.equipment": "Equipment deflection|mm|1000", "PrecamberRules.excluded": "Stage yang tidak ikut precamber",
    "PrecamberRules.largest": "Batas precamber|mm|1000", "PrecamberRules.closure_gap": "Batas selisih closure|mm|1000",
    "PrecamberRules.sheet_scale": "Perbesaran precamber di profil|kali",
    "PrecamberRules.sheet_values": "Nilai di profil",
    # tulangan box
    "RebarRules.fy": "Mutu tulangan fy|MPa", "RebarRules.cover": "Selimut beton|mm", "RebarRules.steel_depth": "Titik berat tulangan lentur|mm",
    "RebarRules.flexure_phi": "φ lentur", "RebarRules.shear_phi": "φ geser dan torsi", "RebarRules.extreme_phi": "φ Ekstrem",
    "RebarRules.procedure": "Prosedur geser", "RebarRules.strength": "Kombinasi Kuat", "RebarRules.extreme": "Kombinasi Ekstrem",
    "RebarRules.targets": "Target gempa", "RebarRules.mode": "Yang dicari", "RebarRules.slab_diameter": "Diameter memanjang pelat|mm",
    "RebarRules.slab_spacing": "Spasi memanjang pelat|mm", "RebarRules.web_diameter": "Diameter memanjang web|mm",
    "RebarRules.web_spacing": "Spasi memanjang web|mm", "RebarRules.stirrup_diameter": "Diameter sengkang|mm",
    "RebarRules.stirrup_spacing": "Spasi sengkang|mm", "RebarRules.legs": "Kaki sengkang per web", "RebarRules.legs_max": "Kaki sengkang terbanyak",
    "RebarRules.torsion_diameter": "Diameter torsi melintang pelat|mm", "RebarRules.torsion_spacing": "Spasi torsi melintang pelat|mm",
    "RebarRules.same_arms": "Lengan kiri dan kanan sama", "RebarRules.bars": "Tulangan yang diisi sendiri",
    "Bars.diameter": "Diameter|mm", "Bars.spacing": "Spasi|mm", "Bars.count": "Jumlah per ikat atau kaki per web",
    # gambar dan laporan
    "ReportSettings.client": "Client", "ReportSettings.project_number": "Project No", "ReportSettings.job": "Job",
    "ReportSettings.version": "Version", "ReportSettings.engineer": "Engineer", "ReportSettings.checked_by": "Checked By",
    "ReportSettings.reviewer": "Reviewer", "ReportSettings.date": "Date", "ReportSettings.prefix": "Awalan nomor gambar",
    "ReportSettings.title": "Judul laporan", "ReportSettings.document_number": "Nomor dokumen", "ReportSettings.revisions": "Riwayat revisi",
    "ReportSettings.cover": "Gambar sampul", "Revision.name": "Revisi", "Revision.date": "Tanggal", "Revision.description": "Keterangan",
    "ReportSettings.logo": "Logo", "ReportSettings.skipped": "Bab yang tidak dicetak",
    # beban
    "LoadSettings.dead": "Beban mati tambahan", "LoadSettings.traffic": "Lalu lintas", "LoadSettings.wind": "Angin",
    "LoadSettings.thermal": "Suhu", "LoadSettings.seismic": "Gempa", "LoadSettings.construction": "Beban konstruksi",
    "LoadSettings.combinations": "Kombinasi",
    "EdgeBarrier.sides": "Letak barrier", "EdgeBarrier.height": "Tinggi barrier|m", "EdgeBarrier.top_width": "Lebar atas|m",
    "EdgeBarrier.base_width": "Lebar bawah|m", "EdgeBarrier.foot_height": "Tinggi kaki|m", "EdgeBarrier.slope_height": "Tinggi miring|m",
    "EdgeBarrier.overhang": "Lewat tepi dek|m", "EdgeBarrier.drop": "Turun di sisi dek|m", "EdgeBarrier.gamma": "Berat isi barrier|kN/m³",
    "Barrier.name": "Nama", "Barrier.y": "y|m", "Barrier.area": "Luas|m²", "Barrier.gamma": "Berat isi|kN/m³", "Barrier.height": "Tinggi|m",
    "DeadLoads.asphalt_thickness": "Tebal aspal|m", "DeadLoads.asphalt_width": "Lebar aspal|m", "DeadLoads.asphalt_gamma": "Berat isi aspal|kN/m³",
    "DeadLoads.edge": "Barrier tepi", "DeadLoads.barriers": "Beban lain", "TrafficLoads.roadway_width": "Lebar bersih|m",
    "TrafficLoads.loaded_width": "Lebar lajur D|m", "TrafficLoads.lanes": "Jumlah lajur", "TrafficLoads.braking_lanes": "Lajur untuk gaya rem",
    "TrafficLoads.braking": "Bentuk gaya rem", "TrafficLoads.speed": "Kecepatan rencana|km/jam", "TrafficLoads.force_height": "Tinggi gaya|m",
    "WindLoads.speed": "Kecepatan dasar V_B|km/jam", "WindLoads.speed_10": "Kecepatan di 10 m, V10|km/jam", "WindLoads.exposure": "Kondisi hulu",
    "WindLoads.elevation": "Elevasi|m", "WindLoads.barrier": "Tinggi barrier|m", "ThermalLoads.highest": "Suhu maksimum|°C",
    "ThermalLoads.lowest": "Suhu minimum|°C", "ThermalLoads.closure": "Suhu saat closure dicor|°C",
    "ThermalLoads.closure_high": "Batas atas suhu closure|°C", "ThermalLoads.gradient_top": "T1|°C", "ThermalLoads.gradient_second": "T2|°C",
    "SeismicLoads.pga": "PGA|g", "SeismicLoads.ss": "Ss|g", "SeismicLoads.s1": "S1|g", "SeismicLoads.site": "Kelas situs",
    "SeismicLoads.modes": "Jumlah ragam", "ConstructionLoads.live": "CLL di lengan berat|kPa",
    "ConstructionLoads.live_light": "CLL di lengan ringan|kPa", "ConstructionLoads.uplift": "WUP|kPa",
    "ConstructionLoads.differential": "DIFF|%|100", "ConstructionLoads.impact": "AI|% A|100", "ConstructionLoads.heavy": "Lengan berat",
    "ConstructionLoads.wind_return": "Periode ulang angin EWK|tahun",
    # kombinasi
    "BasicCombination.active": "Dibuat", "BasicCombination.general": "Di daftar umum", "BasicCombination.concrete": "Di daftar desain beton",
    "SeismicTarget.name": "Nama target gempa", "SeismicTarget.r": "R", "SeismicTarget.orthogonal": "Rasio ortogonal",
    "SeismicTarget.permanent": "Beban permanen yang ikut", "SeismicTarget.construction": "Pengali R masa konstruksi", "SeismicTarget.foundation": "Untuk fondasi",
    "SeismicTarget.active": "Dipakai", "FactorOverride.combination": "Kombinasi", "FactorOverride.load": "Beban", "FactorOverride.factor": "Faktor",
    "FactorOverride.reason": "Alasan", "CombinationSettings.basic": "Kombinasi dasar", "CombinationSettings.construction": "Kombinasi masa konstruksi",
    "CombinationSettings.aashto": "Edisi AASHTO", "CombinationSettings.overrides": "Faktor yang diganti",
    "CombinationSettings.both_limits": "Faktor beban permanen", "CombinationSettings.deformation": "Faktor temperatur EUN",
    "CombinationSettings.strength4": "Kuat IV", "CombinationSettings.shrinkage": "Susut dan rangkak (SH)",
    "CombinationSettings.prestress": "Prategang (PR)", "CombinationSettings.superimposed": "Keadaan MA",
    "CombinationSettings.importance": "Kepentingan jembatan", "CombinationSettings.ductility": "Daktilitas η_D",
    "CombinationSettings.redundancy": "Redundansi η_R", "CombinationSettings.operational": "Kepentingan operasional η_I",
    "CombinationSettings.orthogonal": "Rasio ortogonal umum", "CombinationSettings.signs": "Arah",
    "CombinationSettings.targets": "Target gempa", "CombinationSettings.wrapping": "Combo perantara",
}


def _label(text: str) -> Label:
    name, unit, factor = (*text.split("|"), "", "")[:3]
    return Label(name, unit, float(factor or 1))


LABELS: dict[str, Label] = {key: _label(text) for key, text in _LABELS.items()}
