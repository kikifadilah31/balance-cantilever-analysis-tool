"""Bab 2 sampai 5: data dan kriteria, segmentasi, tendon, dan construction stage."""

from __future__ import annotations

from collections import Counter

import numpy as np

from bcat.drawing.plates.stages import steps as stage_steps
from bcat.loads.explain import AASHTO, SEISMIC_STANDARD, STANDARD
from bcat.project.model import MainPier, segment_index
from bcat.report import charts
from bcat.report.paper import Paper, tex
from bcat.segmentation.check import SegmentRow
from bcat.segmentation.issues import num
from bcat.stages.state import describe
from bcat.tendon.capacity import Joint, duct_depths
from bcat.ui import drawings
from bcat.ui.components import show
from bcat.ui.report.tools import drawing, issues, ok, q, segment, unit
from bcat.ui.results import Results

KINDS = {"cantilever": "Kantilever, di pelat atas", "bottom": "Bentang, di pelat bawah", "top": "Bentang, di pelat atas"}
SHORT = {"cantilever": "Kantilever", "bottom": "Bentang, bawah", "top": "Bentang, atas"}


# --- bab 2 -----------------------------------------------------------------------------------------------

def criteria(p: Paper, r: Results) -> None:
    project, layout, m = r.project, r.layout, r.project.materials
    p.chapter("Data dan kriteria")
    p.text("Bab ini memuat standar, ukuran, material, dan batas yang dipakai di semua bab berikutnya.")
    p.section("Standar")
    p.text("Standar dan acuan yang dipakai:")
    p.bullets([f"{STANDARD}, Pembebanan untuk jembatan", f"{SEISMIC_STANDARD}, Perencanaan jembatan terhadap beban gempa",
               f"{AASHTO}, batas tegangan, tendon, dan tahanan penampang box", "CEB-FIP 2010, rangkak, susut, dan perkembangan kuat tekan beton"])
    p.section("Geometri")
    p.text(f"Panjang dek {show(layout.deck_length)} m dan lebarnya {show(r.deck_width)} m, terbagi dalam {len(project.spans)} bentang. Letak dan ukuran piernya sebagai berikut.")
    p.table(["Pier", "Stasiun (m)", "Hubungan dengan dek", "Tinggi kolom (m)", "Ukuran kolom (m)"],
            [(x.id, show(x.station), drawings.PIER_KINDS[x.kind] if isinstance(x, MainPier) else "Pier transisi, bearing",
              show(x.column.height) if x.column else None, f"{num(x.column.length)} × {num(x.column.width)}" if x.column else None)
             for x in project.piers], "Letak dan ukuran pier", left=(0, 2), widths=("auto", "auto", "1fr", "auto", "auto"))
    p.text("Tinggi box dan tebal pelat bawah berubah dari pier ke ujung lengan. Ukuran pada kedua ujungnya:")
    p.table(["Pier", "Tinggi box di pier (m)", "di ujung (m)", "Pelat bawah di pier (m)", "di ujung (m)", "Panjang lengan (m)"],
            [(x.id, show(x.profile.depth_pier), show(x.profile.depth_tip), show(x.profile.bottom_pier), show(x.profile.bottom_tip),
              show(layout.arms.get(i, x.arm_length))) for i, x in enumerate(project.piers) if isinstance(x, MainPier)], "Tinggi box dan tebal pelat bawah")
    if main := r.main_piers:
        for s, side, where in ((main[0].station + main[0].root_length, "after", f"di awal SG01 {main[0].id}"),
                               (main[0].station + main[0].arm_length, "before", f"di ujung lengan {main[0].id}")):
            if layout.deck_start < s < layout.deck_end:
                drawing(p, drawings.cross_section(r.sections.at(s, side)), f"Penampang box {where}", "85%")
    p.section("Material")
    p.table(["Beton", "f'c (MPa)", "E (MPa)", "Berat isi (kN/m³)"],
            [(what, num(x.fc), show(x.elastic_modulus, 0), num(x.gamma)) for what, x in
             (("Box girder", m.box), ("Pier utama", m.main_pier), ("Pier transisi", m.transition_pier)) if x is not None], "Material beton")
    s = m.strand
    p.values([(tex('f_"pu"'), show(s.fpu, 0), "MPa"), (tex('f_"py"'), show(s.fpy, 0), "MPa"), (tex("E_p"), show(s.modulus, 0), "MPa"),
              ("Luas satu strand", show(s.area, 1), "mm²"), ("Isi satu tendon", f"{m.tendon.strands} strand, ducting {num(1000 * m.tendon.duct)}", "mm"),
              ("Tegangan jacking", f"{num(s.jacking_ratio)} × {show(s.fpu, 0)} = {show(s.jacking_stress, 0)}", "MPa"),
              ("Koefisien gesekan dan wobble", f"{num(s.friction)} /rad dan {num(s.wobble, 5)}", "/m"),
              ("Selip angkur", num(1000 * s.anchor_slip), "mm"), ("Relaksasi pada 1.000 jam", num(s.relaxation), "%"),
              ("Kelembapan untuk rangkak dan susut", num(m.creep.humidity), "%")], "Material dan parameter prategang")
    p.section("Batas tegangan beton")
    c, fc, early = project.checks, m.box.fc, project.checks.early_strength * m.box.fc
    root, root_early = fc ** 0.5, early ** 0.5
    p.text(f"Sebelum berumur {num(c.mature_age)} hari kuat tekan beton dihitung {num(c.early_strength)} f'c = {num(early)} MPa. Batas setiap keadaan:")
    p.table(["Keadaan", "Tekan (MPa)", "Tarik lentur (MPa)", "Principal tarik (MPa)", "Pasal"], [
        ("Tendon baru ditarik, beton muda", f"{num(c.stressing_compression)} f'ci = {show(c.stressing_compression * early)}",
         f"{num(c.stressing_tension)} √f'ci = {show(c.stressing_tension * root_early)}", f"{num(c.stressing_principal)} √f'ci = {show(c.stressing_principal * root_early)}",
         "5.9.2.3.1"),
        ("Selama konstruksi, beton muda", f"{num(c.construction_compression)} f'ci = {show(c.construction_compression * early)}",
         f"{num(c.construction_tension)} √f'ci = {show(c.construction_tension * root_early)}",
         f"{num(c.construction_principal)} √f'ci = {show(c.construction_principal * root_early)}", "5.12.5.3.3"),
        ("Layan, beban tetap", f"{num(c.permanent_compression)} f'c = {show(c.permanent_compression * fc)}", None, None, "5.9.2.3.2a"),
        ("Layan I", f"{num(c.service_compression)} φw f'c = {show(c.service_compression * fc)}", None, None, "5.9.2.3.2a"),
        ("Layan III", None, f"{num(c.service_tension)} √f'c = {show(min(c.service_tension * root, c.service_tension_max))}",
         f"{num(c.service_principal)} √f'c = {show(c.service_principal * root)}", "5.9.2.3.2b, 5.9.2.3.3")], "Batas tegangan beton menurut AASHTO LRFD", left=(0, 4), widths=("1.2fr", "auto", "auto", "auto", "auto"), size=7.5, key="limits")
    p.section("Batas tegangan tendon")
    p.table(["Keadaan", "Batas", "MPa"], [(what, tex(f'{a:g} f_"{name}"'), show(a * value, 0)) for what, a, name, value in (
        ("Saat ditarik", c.strand_jacking, "py", s.fpy), ("Di angkur, sesudah dikunci", c.strand_anchor, "pu", s.fpu),
        ("Di sepanjang tendon, sesudah dikunci", c.strand_along, "pu", s.fpu), ("Layan, sesudah semua kehilangan", c.strand_service, "py", s.fpy))], "Batas tegangan tendon", left=(0, 1), widths=("1.6fr", "1fr", "auto"),
            note=f"{AASHTO} Tabel 5.9.2.2-1.")
    b = project.rebar
    p.section("Tulangan dan faktor tahanan")
    p.values([("Kuat leleh tulangan", num(b.fy), "MPa"), ("Selimut ke sengkang", num(b.cover), "mm"),
              ("Faktor tahanan lentur, terkontrol tarik", num(b.flexure_phi), ""), ("Faktor tahanan geser dan torsi", num(b.shear_phi), ""),
              ("Faktor tahanan di keadaan batas Ekstrem", num(b.extreme_phi), ""),
              ("Prosedur geser dan torsi", "5.12.5.3.8, segmental" if b.procedure == "segmental" else "5.7.3, umum", "")], "Tulangan dan faktor tahanan")


# --- bab 3 -----------------------------------------------------------------------------------------------

def _heaviest(r: Results) -> tuple[MainPier, SegmentRow] | None:
    found = [(p, row) for p in r.main_piers for row in r.arm(p.id).rows if row.index]
    return max(found, key=lambda x: x[1].wet_weight, default=None)


def _segment_example(p: Paper, r: Results, pier: MainPier, row: SegmentRow) -> None:
    rules, traveller = r.project.rules, r.project.traveller
    i = next(i for i, x in enumerate(r.project.piers) if x.id == pier.id)
    block = next(b for b in r.layout.blocks if b.pier == i and b.index == row.index and b.side == "US")
    a0, am, a1 = (r.sections.in_block(block, s, side).props.area for s, side in (
        (block.start, "after"), ((block.start + block.end) / 2, "after"), (block.end, "before")))
    p.section(f"Contoh hitungan segmen terberat, {pier.id} {row.name}")
    p.text(f"Segmen terberat adalah {row.name} di {pier.id} dengan panjang {show(row.length)} m. Volumenya dihitung dari luas penampang di awal, tengah, dan akhir segmen." if rules.volume == "simpson"
           else f"Segmen terberat adalah {row.name} di {pier.id} dengan panjang {show(row.length)} m. Volumenya dihitung dari luas penampang di kedua ujung segmen.")
    if rules.volume == "simpson":
        volume = "V = L (A_0 + 4 A_m + A_1)/6", f"V = {q(row.length)} ({q(a0, 3)} + 4 dot {q(am, 3)} + {q(a1, 3)})/6 = {q(row.volume)}"
    else:
        volume = "V = L (A_0 + A_1)/2", f"V = {q(row.length)} ({q(a0, 3)} + {q(a1, 3)})/2 = {q(row.volume)}"
    p.step("Volume beton, V", tex(volume[0]), tex(volume[1] + unit("m³")))
    more = row.wet_weight - rules.gamma_wet * row.volume
    extra = more > 0.01
    p.step("Berat basah, W", tex('W = gamma_"basah" V' + (' + P_"terpusat"' if extra else "")),
           tex(f"W = {q(rules.gamma_wet)} dot {q(row.volume)}{f' + {q(more, 1)}' if extra else ''} = {q(row.wet_weight, 1)}" + unit("kN")))
    if traveller.capacity_kn and row.capacity_ratio is not None:
        p.step("Terhadap kapasitas traveller", tex('W <= C_"tr"'),
               tex(f"{q(row.wet_weight, 1)} {'<=' if row.capacity_ratio <= 1 else '>'} {q(traveller.capacity_kn, 1)}{unit('kN')}, quad W\\/C_\"tr\" = "
                   f"{q(row.capacity_ratio, 3)}"), ok=row.capacity_ratio <= 1)


def segments(p: Paper, r: Results) -> None:
    traveller, spans = r.project.traveller, [i for i, s in enumerate(r.layout.spans) if s.side_span]
    p.chapter("Segmentasi")
    p.text("Dek dibagi menjadi segmen yang dicor satu per satu dengan form traveller. Panjang segmen dipilih supaya berat betonnya tidak melebihi kapasitas traveller"
           + (f", yaitu {show(traveller.capacity_kn, 1)} kN. Berat travellernya sendiri {show(traveller.weight_kn, 1)} kN." if traveller.capacity_kn else "."))
    issues(p, r.page_issues("/segmentasi"), "Panjang dan berat semua segmen memenuhi aturannya.")
    for pier in r.main_piers:
        rows = r.arm(pier.id).rows
        if not rows:
            continue
        p.section(f"Kantilever {pier.id}")
        if len(rows) > 1:
            limit = ("Kapasitas traveller", traveller.capacity_kn) if traveller.capacity_kn else None
            p.figure(charts.bars([x.name for x in rows if x.index], [("Berat basah", [x.wet_weight for x in rows if x.index], charts.BLUE)],
                                 "Berat basah (kN)", limit), "svg", f"Berat basah setiap segmen kantilever {pier.id}")
        p.table(["Segmen", "Panjang (m)", "Volume (m³)", "Berat basah (kN)", "Terhadap kapasitas", "M berat sendiri (kNm)", "M traveller (kNm)",
                 "M terbesar saat dicor (kNm)"],
                [(x.name, show(x.length), show(x.volume), show(x.wet_weight, 0), None if x.capacity_ratio is None else f"{show(100 * x.capacity_ratio, 1)}%",
                  show(x.own, 0), show(x.traveller, 0), show(x.casting, 0)) for x in rows],
                f"Berat dan momen kantilever {pier.id}", size=8,
                note="Momen di awal segmen, yaitu di sisi pier, untuk satu lengan. Berat sendiri dan traveller saat kantilever selesai. SGPT adalah pier table di luar intinya.")
    if found := _heaviest(r):
        _segment_example(p, r, *found)
    if any(r.sgcw(i) for i in spans):
        p.section("Side Girder Cast in Place")
        p.text("Bagian bentang samping yang tidak dijangkau kantilever dicor di atas perancah, segmen demi segmen.")
        p.table(["Segmen", "Awal (m)", "Akhir (m)", "Panjang (m)", "Volume (m³)", "Berat basah (kN)"],
                [(segment(x.block.name), show(x.block.start), show(x.block.end), show(x.block.end - x.block.start), show(x.volume), show(x.wet_weight, 0))
                 for i in spans for x in r.sgcw(i)], "Segmen SGCW")


# --- bab 4 -----------------------------------------------------------------------------------------------

def _capacity_example(p: Paper, r: Results, pier: MainPier, j: Joint) -> None:
    arm, limits = r.arm(pier.id), r.project.limits
    row = next(x for x in arm.rows if x.index == j.index)
    last = next(s for s in arm.stages if s.name == j.stage).last
    names = [x.index for x in arm.rows]
    pulled = [t for t in pier.cantilever if segment_index(t.segment) in names[names.index(j.index):last + 1]]
    depth = float(np.mean(duct_depths(r.project, pier, pulled, [row.s0]))) if pulled else 0.0
    count, force, a, i, ct = 2 * len(pulled), r.project.tendon_force, row.props.area, row.props.inertia, row.props.ct
    total, e, ft = count * force, ct - depth, limits.tension_limit
    strand = r.project.materials
    p.section(f"Contoh hitungan momen kapasitas, {pier.id} {j.name}")
    p.text(f"Potongan dengan cadangan terkecil adalah awal {j.name} di {pier.id}, saat {j.stage}.")
    p.step("Gaya efektif satu tendon, F", tex('F = f_"pe" n_"strand" A_"strand"'),
           tex(f"F = {q(limits.fpe_ratio)} dot {q(strand.strand.fpu, 0)} dot {strand.tendon.strands} dot {q(strand.strand.area, 1)} times 10^(-3) = "
               f"{q(force, 1)}" + unit("kN")))
    p.step(f"Gaya semua tendon yang lewat, P ({count} tendon)", tex(f"P = {count} dot {q(force, 1)} = {q(total, 0)}" + unit("kN")))
    p.step("Eksentrisitas, e", tex("e = c_t - d_p"), tex(f"e = {q(ct, 3)} - {q(depth, 3)} = {q(e, 3)}" + unit("m")))
    p.step("Momen kapasitas, M_kap", tex('M_"kap" = P (e + I/(A c_t)) + f_t I/c_t'),
           tex(f'M_"kap" = {q(total, 0)} ({q(e, 3)} + {q(i, 3)}/({q(a, 3)} dot {q(ct, 3)})) + {q(ft)} times 10^3 dot {q(i, 3)}/{q(ct, 3)} = {q(j.capacity, 0)}'
               + unit("kNm")), clause="saat serat atas tepat di batas tariknya")
    p.step("Pemeriksaan", tex(f'M = {q(j.moment, 0)} {"<=" if j.reserve >= 1 else ">"} M_"kap" = {q(j.capacity, 0)}{unit("kNm")}, quad M_"kap"\\/M = {q(j.reserve)}'),
           ok=j.reserve >= 1 - 1e-9)


def tendons(p: Paper, r: Results) -> None:
    found = r.tendons.tendons
    p.chapter("Tendon")
    p.text("Tendon atas menahan momen negatif selama pelaksanaan kantilever. Tendon bentang di pelat bawah dan atas ditarik sesudah closure dicor.")
    p.section("Susunan tendon")
    counts = Counter(t.kind for t in found)
    p.table(["Kelompok", "Jumlah tendon", "Strand per tendon", "Luas seluruhnya (mm²)"],
            [(KINDS[k], str(n), str(r.project.materials.tendon.strands),
              show(n * r.project.materials.tendon.strands * r.project.materials.strand.area, 0)) for k, n in counts.items()], "Jumlah tendon menurut kelompoknya")
    if r.sections and found:
        drawing(p, drawings.tendon_schematic(r.project, r.sections, found, {t.label for t in found}), "Skematik tendon di satu web. Web lainnya sama")
    p.section("Momen kapasitas kantilever")
    p.text(f"Setiap potongan dicek di semua tahap kantilever dengan taksiran f_pe = {num(r.project.limits.fpe_ratio)} f_pu dan batas tarik serat atas "
           f"{num(r.project.limits.tension_limit, 2)} MPa.")
    weakest: tuple[MainPier, Joint] | None = None
    for pier in r.main_piers:
        capacity = r.capacity(pier.id)
        if not capacity.joints:
            continue
        w = capacity.weakest
        if weakest is None or w.reserve < weakest[1].reserve:
            weakest = pier, w
        p.part(f"{pier.id}")
        p.figure(charts.bars([j.name for j in capacity.joints], [("Momen", [j.moment / 1000 for j in capacity.joints], charts.BLUE),
                                                                 ("M_kap", [j.capacity / 1000 for j in capacity.joints], charts.GREEN)],
                             "Momen (MNm)"), "svg", f"Momen dan momen kapasitas di awal setiap segmen {pier.id}")
        p.table(["Potongan", "Tendon lewat", "Tahap yang menentukan", "M (kNm)", "M_kap (kNm)", "M_kap / M", "Status"],
                [(j.name, str(j.passing), j.stage, show(j.moment, 0), show(j.capacity, 0), show(j.reserve), ok(j.reserve >= 1 - 1e-9))
                 for j in capacity.joints], f"Momen kapasitas kantilever {pier.id}", left=(0, 2), widths=("auto", "auto", "1fr", "auto", "auto", "auto", "auto"))
    if weakest:
        _capacity_example(p, r, *weakest)
    p.section("Letak ducting")
    rules = r.project.ducts
    p.text(f"Selimut ducting paling sedikit {num(100 * rules.cover)} cm dan jarak bersih antara dua ducting paling sedikit {num(100 * rules.spacing)} cm.")
    issues(p, r.page_issues("/tendon"), "Letak semua ducting dan momen kapasitasnya memenuhi.")


# --- bab 5 -----------------------------------------------------------------------------------------------

def _main_steps(r: Results) -> list[tuple[str, int]]:
    """Judul dan nomor stage gambar tahap utamanya."""
    groups = stage_steps(r.stage_states)
    kinds = [{e.kind for s in g.states for e in s.stage.events} for g in groups]
    casts = [k for k, found in enumerate(kinds) if "cast" in found]
    at = {k: title for title, hits in (
        ("Pier table selesai", [k for k, found in enumerate(kinds) if "pier_table" in found][-1:]),
        ("Pertengahan kantilever", casts[len(casts) // 2:][:1]), ("Segmen kantilever terakhir", casts[-1:]),
        ("Closure", [k for k, found in enumerate(kinds) if found & {"closure_wet", "closure_cast"}]), ("Struktur selesai", [len(groups) - 1]))
        for k in hits}
    number = {id(s): i for i, s in enumerate(r.stage_states)}
    return [(title, number[id(groups[k].states[-1])]) for k, title in sorted(at.items())]


def stages(p: Paper, r: Results) -> None:
    schedule, rules = r.schedule, r.project.stages
    p.chapter("Construction stage")
    p.text(f"Pelaksanaan dibagi menjadi {len(schedule.stages)} construction stage selama {num(schedule.construction_end)} hari. Setiap segmen melalui urutan yang sama: beton basah "
           "dicor, segmen aktif, tendonnya ditarik, lalu traveller maju.")
    p.text(f"Saat closure dicor, {num(100 * rules.middle_share)}% berat closure tengah dibebankan ke setiap lengan, dan {num(100 * rules.side_share)}% berat closure samping ke lengannya.")
    issues(p, r.schedule_issues, "Urutan pelaksanaannya lengkap.")
    p.section("Jadwal")
    if picture := drawings.timeline(r.project, schedule):
        drawing(p, picture, "Jadwal pelaksanaan setiap pier dan closure")
    p.section("Tahap utama")
    p.text("Gambar berikut memperlihatkan keadaan jembatan di akhir setiap tahap utama. Garis putus adalah ruas yang belum dicor. Tendon kantilever berwarna biru, tendon bentang atas "
           "hijau, dan tendon bentang bawah oranye.")
    for title, k in _main_steps(r):
        state = r.stage_states[k]
        drawing(p, drawings.stage_view(r.project, r.sections, state, r.tendons.tendons, r.paths, r.surface),
                f"{title}: {state.stage.name}, hari ke-{num(state.stage.day)}")


# --- lampiran --------------------------------------------------------------------------------------------

def segment_tables(p: Paper, r: Results) -> None:
    p.chapter("Segmen")
    for pier in r.main_piers:
        if not (rows := r.arm(pier.id).rows):
            continue
        p.section(f"Kantilever {pier.id}")
        p.table(["Segmen", "Dari as pier (m)", "Panjang (m)", "A (m²)", "I (m⁴)", "c_t (m)", "c_b (m)", "Volume (m³)", "Titik berat (m)", "Berat basah (kN)"],
                [(x.name, show(pier.core_length / 2 + x.s0), show(x.length), show(x.props.area, 3), show(x.props.inertia, 3), show(x.props.ct, 3),
                  show(x.props.cb, 3), show(x.volume, 3), show(x.centroid, 3), show(x.wet_weight, 1)) for x in rows],
                f"Sifat penampang dan berat segmen kantilever {pier.id}", size=7.5, note="Sifat penampang di awal segmen. Titik berat dari awal segmen.")
    p.section("Semua ruas dek")
    p.table(["Ruas", "Awal (m)", "Akhir (m)", "Panjang (m)"], [(segment(b.name), show(b.start, 3), show(b.end, 3), show(b.end - b.start, 3))
                                                             for b in r.layout.blocks], "Letak semua ruas dek")


def tendon_tables(p: Paper, r: Results) -> None:
    p.chapter("Tendon")
    p.section("Daftar tendon")
    ends = {"both": "Kedua ujung", "start": "Ujung awal", "end": "Ujung akhir"}
    rows = [t for t in r.tendons.tendons if t.side == "L"]
    p.table(["Tendon", "Jenis", "Angkur awal (m)", "Angkur akhir (m)", "y ducting (m)", "Kedalaman (m)", "Radius (m)", "Ditarik dari"],
            [(t.label, SHORT[t.kind], show(t.start), show(t.end), show(abs(t.y), 3), show(t.depth, 3), show(t.radius, 0), ends[t.stressing])
             for t in rows], "Letak dan penarikan tendon", left=(0, 1, 7), widths=("auto", "auto", *["1fr"] * 5, "auto"), size=8,
            note="Setiap baris sepasang tendon, kiri dan kanan. y dari as box. Kedalaman dari muka atas dek, atau dari sisi bawah box untuk tendon bawah.")
    for pier in r.main_piers:
        if joints := r.capacity(pier.id).joints:
            p.section(f"Tegangan serat kantilever {pier.id} dengan taksiran f_pe")
            p.table(["Potongan", "Diangkur", "Lewat", "d_p (m)", "Atas, paling tarik (MPa)", "Atas, paling tekan (MPa)", "Bawah, paling tarik (MPa)",
                     "Batas tarik (MPa)", "Bawah, paling tekan (MPa)"],
                    [(j.name, str(j.anchored), str(j.passing), show(j.depth, 3), show(j.top_tension.value), show(j.top_compression.value),
                      show(j.bottom_tension.value), show(j.bottom_tension.limit), show(j.bottom_compression.value)) for j in joints],
                    f"Tegangan serat kantilever {pier.id}", size=8)


def stage_table(p: Paper, r: Results) -> None:
    p.chapter("Construction stage")
    p.table(["Stage", "Mulai (hari)", "Durasi (hari)", "Pekerjaan"],
            [(s.name, num(s.day), num(s.duration), describe(r.project, s.events)) for s in r.schedule.stages], "Urutan construction stage", left=(0, 3), widths=("auto", "auto", "auto", "1fr"))
