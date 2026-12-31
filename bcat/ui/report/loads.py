"""Bab 6: langkah hitungan setiap beban dan faktor kombinasinya."""

from __future__ import annotations

import math
from collections.abc import Sequence

from bcat.loads.combine import Combined, Listed, load_label
from bcat.loads.explain import (SEISMIC_STANDARD, STANDARD, Step, construction_steps, dead_steps, seismic_steps, settlement_steps, thermal_steps,
                                traffic_steps, wind_steps)
from bcat.report.paper import Paper
from bcat.segmentation.issues import num
from bcat.sni import sni_data
from bcat.sni.loads.lane_d import HasilPola
from bcat.ui import load_drawings as drawings
from bcat.ui.report.tools import drawing, issues, joined
from bcat.ui.results import Results


def _steps(p: Paper, found: Sequence[Step], caption: str) -> None:
    """Satu baris per besaran: hitungannya dengan angka, hasilnya, dan acuannya."""
    p.table(["Besaran", "Perhitungan", "Hasil", "Acuan"],
            [(s.name, s.formula, s.result.replace(" ", "\u00a0") if len(s.result) < 20 else s.result, s.clause) for s in found], caption,      # satuannya tidak terpisah dari angkanya
            left=(0, 1, 2, 3), widths=("1fr", "1.75fr", "auto", "1.05fr"))


def _spans(numbers: Sequence[int]) -> str:
    return "bentang " + joined([str(n) for n in numbers])


def _traffic(p: Paper, r: Results) -> None:
    found = r.traffic
    longest: HasilPola = max(found.patterns, key=lambda x: x.l_terbeban_m)
    heaviest: HasilPola = max(found.patterns, key=lambda x: (x.w_btr_kn_per_m, x.indeks))
    p.section("Beban lalu lintas")
    p.text("Beban lalu lintas terdiri dari beban lajur D, yaitu beban terbagi rata BTR dan beban garis terpusat BGT, gaya rem TB" + (", dan gaya sentrifugal TR" if found.curved else "")
           + f". Bentang yang dibebani disusun dalam {len(found.patterns)} pola supaya setiap potongan mendapat pengaruh terbesarnya. Hitungan lengkapnya ditulis untuk pola dengan "
           "panjang terbeban terbesar" + (" dan pola dengan BTR terbesar." if heaviest.indeks != longest.indeks else "."))
    drawing(p, drawings.lane_view(r.sections.builder.base_section(), r.project.loads.dead, r.project.loads.traffic, found, longest), "Susunan lajur di penampang")
    p.part(f"Pola {longest.indeks}, panjang terbeban terbesar")
    drawing(p, drawings.pattern_view(r.project, r.sections, found, longest), f"Beban lajur pola {longest.indeks}, {_spans(longest.bentang_terbeban)}")
    _steps(p, traffic_steps(found, longest), f"Perhitungan beban lalu lintas pola {longest.indeks}")
    if heaviest.indeks != longest.indeks:
        p.part(f"Pola {heaviest.indeks}, BTR terbesar")
        _steps(p, traffic_steps(found, heaviest)[:3], f"Perhitungan BTR pola {heaviest.indeks}, {_spans(heaviest.bentang_terbeban)}")
    p.part("Semua pola")
    heads = ["Pola", "Bentang yang dibebani", "L (m)", "BTR (kN/m)", "BGT (kN)", "TB (kN)", *(["TR (kN)"] if found.curved else [])]
    p.table(heads, [(str(x.indeks), joined([str(n) for n in x.bentang_terbeban]), num(x.l_terbeban_m), num(x.w_btr_kn_per_m), num(x.p_bgt_kn),
                     num(x.tb_total_kn), *([num(x.tr_total_kn)] if found.curved else [])) for x in found.patterns], "Beban lalu lintas semua pola",
            left=(0, 1), widths=("auto", "1fr", *["auto"] * (len(heads) - 2)))


def _factors(p: Paper, r: Results, found: Combined, when: str) -> None:
    """Satu baris per kombinasi dasar, satu kolom per beban."""
    codes = [code for code, b in found.basic.items() if b.active]
    names = {code: sni_data.kombinasi_dasar()[code]["nama"].partition(" (")[0] for code in codes}
    label = {x: load_label(r.project.loads.combinations, x) for x in found.codes}
    width = math.ceil(len(found.codes) / math.ceil(len(found.codes) / 11))
    starts = range(0, len(found.codes), width)
    for n, start in enumerate(starts, 1):
        some = found.codes[start:start + width]
        p.table(["Kombinasi", *(label[x] for x in some)],
                [(f"{code}  {names[code]}", *(" / ".join(num(v, 3) for v in found.cell(code, x).values) or None for x in some)) for code in codes],
                f"Faktor kombinasi {when}" + (f", bagian {n} dari {len(starts)}" if len(starts) > 1 else ""), size=7.5)
    changed = [(code, x, cell) for code in codes for x in found.codes if (cell := found.cell(code, x)).reason]
    if changed:
        p.text("Beberapa faktor berbeda dari tabel SNI karena alasan yang ditulis di tabel berikut.")
        p.table(["Kombinasi", "Beban", "Dipakai", "Menurut SNI", "Alasan"],
                [(code, label[x], " / ".join(num(v, 3) for v in cell.values) or "-",
                  " / ".join(num(v, 3) for v in found.cell(code, x, plain=True).values) or "-", cell.reason) for code, x, cell in changed], f"Faktor {when} yang diganti",
                left=(0, 1, 4), widths=("auto", "auto", "auto", "auto", "1fr"), size=8)


def loads(p: Paper, r: Results) -> None:
    what = r.project.loads
    p.chapter("Beban dan kombinasi")
    p.text(f"Beban layan mengikuti {STANDARD} dan beban gempa mengikuti {SEISMIC_STANDARD}. Berat sendiri, prategang, rangkak, dan susut tidak dihitung di bab ini, karena "
           "semuanya sudah bekerja di construction stage. Setiap tabel memuat hitungan dengan angkanya, hasilnya, dan pasal yang dipakai.")
    issues(p, r.load_issues, "Semua beban yang diisi terhitung.")
    p.section("Beban mati tambahan")
    p.text("Beban mati tambahan MA terdiri dari lapisan aspal, barrier, dan perlengkapan lain yang menetap di atas dek.")
    drawing(p, drawings.dead_view(r.sections.builder.base_section(), what.dead), "Beban mati tambahan di penampang")
    _steps(p, dead_steps(what.dead, r.deck_width), "Perhitungan beban mati tambahan")
    if r.traffic:
        _traffic(p, r)
    if r.wind:
        p.section("Beban angin")
        p.text("Angin bekerja pada struktur sebagai EWS dan pada kendaraan sebagai EWL.")
        drawing(p, drawings.wind_view(r.project, r.sections, r.wind), "Tekanan angin sepanjang dek")
        _steps(p, wind_steps(r.wind), "Perhitungan beban angin")
    if r.thermal:
        p.section("Pengaruh suhu")
        p.text("Suhu ditinjau sebagai perubahan merata EUN dan sebagai gradien sepanjang tinggi penampang TG.")
        _steps(p, thermal_steps(r.thermal), "Perhitungan perubahan suhu merata")
        drawing(p, drawings.gradient_view(r.sections.builder.base_section(), what.thermal), "Gradien suhu di tinggi penampang", "80%")
    if steps := settlement_steps(r.project):
        p.section("Penurunan pier")
        p.text("Penurunan setiap pier dimasukkan sebagai beban SE.")
        _steps(p, steps, "Beban akibat penurunan pier")
    if r.seismic:
        p.section("Beban gempa")
        p.text("Beban gempa EQ dihitung dengan analisis respons spektrum. Spektrumnya disusun dari data percepatan dan kelas situs berikut.")
        _steps(p, seismic_steps(r.seismic), "Parameter respons spektrum")
    for k in r.cantilevers:
        p.section(f"Beban konstruksi, kantilever {k.name}")
        p.text("Beban ini bekerja pada kantilever terpanjang sebelum closure dicor, saat kedua lengannya paling tidak seimbang.")
        same: dict[tuple[Step, ...], list[str]] = {}                # pier yang bebannya sama ditulis sekali
        for pier in dict.fromkeys(a.pier for a in k.loads.arms):
            same.setdefault(tuple(construction_steps(k.loads, pier, r.seismic)), []).append(r.project.piers[pier].id)
        for steps, names in same.items():
            _steps(p, steps, f"Beban konstruksi kantilever {joined(names)}")
    if r.combined:
        p.section("Faktor kombinasi")
        p.text(f"Faktor berikut menghasilkan {r.combined.result.jumlah} kombinasi. Dua angka dalam satu sel berarti beban itu ditinjau dengan kedua faktornya.")
        _factors(p, r, r.combined, "masa layan")
    if r.building and r.building.result.jumlah:
        p.section("Faktor kombinasi masa konstruksi")
        p.text(f"Untuk kantilever terpanjang ada {r.building.result.jumlah} kombinasi masa konstruksi.")
        _factors(p, r, r.building, "masa konstruksi")


# --- lampiran --------------------------------------------------------------------------------------------

def _content(x: Listed) -> str:
    out = ""
    for t in x.terms:
        out += (" - " if t.factor < 0 else " + ") + ("" if abs(t.factor) == 1 else f"{num(abs(t.factor), 4)} ") + t.name
    return out.removeprefix(" + ") if out.startswith(" + ") else out.strip().replace("- ", "-", 1)


def combination_tables(p: Paper, r: Results) -> None:
    p.chapter("Kombinasi")
    for title, found in (("Masa layan", r.combined), ("Masa konstruksi, kantilever terpanjang", r.building)):
        if found and found.listed:
            p.section(title)
            p.table(["Nama", "Isi"], [(x.name, _content(x)) for x in found.listed], f"Daftar kombinasi {title[0].lower()}{title[1:]}", left=(0, 1), widths=("auto", "1fr"), size=7.5)
