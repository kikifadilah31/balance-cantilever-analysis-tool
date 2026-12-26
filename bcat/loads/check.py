"""Pemeriksaan isian beban dan pilihan kombinasi. Semuanya peringatan: beban dan kombinasinya tetap bisa dihitung."""

from __future__ import annotations

from bcat.loads.combine import SEISMIC as SEISMIC_CODES
from bcat.loads.combine import Combined
from bcat.loads.traffic import Traffic
from bcat.loads.wind import Wind
from bcat.project.model import LoadSettings, Project
from bcat.segmentation.issues import Issue, num, warning
from bcat.segmentation.layout import TOL
from bcat.sni import sni_data
from bcat.sni.loads.angin import data_angin

DEAD, TRAFFIC, WIND, THERMAL, SEISMIC = "Beban mati tambahan", "Lalu lintas", "Angin", "Suhu dan penurunan", "Gempa"
CONSTRUCTION, COMBINATION = "Konstruksi", "Kombinasi"
#: Di atas jumlah ini model menjadi berat dibaca, sama dengan ambang bawaan generator kombinasi.
MANY = 1000


def dead_issues(loads: LoadSettings, deck_width: float) -> list[Issue]:
    dead, out = loads.dead, []
    if dead.asphalt_width > deck_width + TOL:
        out.append(warning(DEAD, f"Lebar aspal {num(dead.asphalt_width)} m melebihi lebar dek {num(deck_width)} m."))
    if dead.edge:
        inside = dead.edge.base_width - dead.edge.overhang            # bagian dek yang ditempati barrier
        clear = deck_width - 2 * inside           # aspal simetris, jadi satu barrier membatasi kedua sisinya
        if deck_width + TOL >= dead.asphalt_width > clear + TOL and dead.asphalt:
            out.append(warning(DEAD, f"Aspal selebar {num(dead.asphalt_width)} m masuk ke bawah barrier. Lebar di antara barrier "
                                     f"{num(clear)} m."))
    for k, b in enumerate(dead.barriers, 1):
        if abs(b.y) > deck_width / 2 + TOL:
            out.append(warning(DEAD, f"{b.name.strip() or f'Beban lain {k}'} berjarak {num(abs(b.y))} m dari as, di luar "
                                     f"tepi dek {num(deck_width / 2)} m."))
    if not dead.asphalt and not dead.edge and not dead.barriers:
        out.append(warning(DEAD, "Tidak ada aspal dan barrier, jadi MA nol."))
    return out


def traffic_issues(loads: LoadSettings, deck_width: float, found: Traffic) -> list[Issue]:
    t, out = loads.traffic, []
    for name, value in (("Lebar bersih", t.roadway_width), ("Lebar lajur D", t.loaded_width)):
        if value > deck_width + TOL:
            out.append(warning(TRAFFIC, f"{name} {num(value)} m melebihi lebar dek {num(deck_width)} m."))
    if found.lanes > found.lanes_from_width:
        out.append(warning(TRAFFIC, f"{found.lanes} lajur lebih banyak dari Tabel 11, yaitu {found.lanes_from_width} lajur untuk "
                                    f"lebar bersih {num(t.roadway_width)} m."))
    if found.braking_lanes > found.lanes:
        out.append(warning(TRAFFIC, f"Lajur untuk gaya rem ({found.braking_lanes}) lebih banyak dari jumlah lajur "
                                    f"({found.lanes})."))
    return out


#: Simpangan jembatan dari sumbu X global yang masih membuat arah Y hampir melintang, derajat.
SKEW = 10.0


def wind_issues(loads: LoadSettings, found: Wind | None = None) -> list[Issue]:
    if loads.wind is None:
        return []
    low, high = (float(data_angin()[name]) for name in ("vb_min_kmh", "vb_maks_kmh"))
    speed, out = loads.wind.speed, []
    if not low <= speed <= high:
        out.append(warning(WIND, f"Kecepatan angin dasar {num(speed)} km/jam di luar {num(low)}–{num(high)} km/jam (Ps. 9.6.1)."))
    if speed < high:                              # P_D = P_B (V_DZ / V_B)^2 dengan P_B tetap
        out.append(warning(WIND, f"V_B {num(speed)} km/jam tidak memperkecil EWS: di rumus SNI tekanan dasar P_B tetap dan V_B menjadi "
                                 f"pembagi. Untuk angin yang lebih pelan, pakai V_B {num(high)} km/jam dan isi V10."))
    if found and (skew := abs((found.angle + 90) % 180 - 90)) > SKEW:
        out.append(warning(WIND, f"Jembatan menyimpang {num(skew, 1)}° dari sumbu X global, jadi angin searah Y tidak lagi melintang "
                                 "jembatan. Sesuaikan Arah awal di Tata Letak."))
    return out


def thermal_issues(project: Project) -> list[Issue]:
    out, data = [], sni_data.sni()["beban_temperatur"]
    if t := project.loads.thermal if project.loads else None:
        usual, mild = data["tabel_18"], data["tabel_20"]["di_bawah_500_m"]
        if t.highest < usual["maks"] or t.lowest > usual["min"]:
            out.append(warning(THERMAL, f"Rentang suhu {num(t.lowest)}–{num(t.highest)} °C lebih sempit dari Tabel 18, yaitu "
                                        f"{num(usual['min'])}–{num(usual['maks'])} °C."))
        if t.gradient_top < mild["t1"] or t.gradient_second < mild["t2"]:
            out.append(warning(THERMAL, f"Gradien T1 {num(t.gradient_top)} °C dan T2 {num(t.gradient_second)} °C lebih kecil dari Tabel 20, "
                                        f"yaitu {num(mild['t1'])} dan {num(mild['t2'])} °C."))
    if project.loads:
        out += [warning(THERMAL, f"Penurunan {p.id} belum dipakai karena kolomnya belum diisi.")
                for p in project.piers if p.settlement and p.column is None]
    return out


#: Nilai terkecil di AASHTO LRFD 2020 Ps. 5.12.5.3.2: 0,010, 0,005, dan 0,005 ksf, dan 2% berat sendiri.
_LEAST = (("live", "CLL di lengan berat", 0.48, "kPa"), ("live_light", "CLL di lengan ringan", 0.24, "kPa"),
          ("uplift", "WUP", 0.24, "kPa"), ("differential", "DIFF", 0.02, "%"))


def construction_issues(project: Project, staged: bool) -> list[Issue]:
    """``staged``: semua pier punya kolom, jadi construction stage ada di model."""
    if project.loads is None or (s := project.loads.construction) is None:
        return []
    out, loads = [], project.loads

    def add(text: str) -> None:
        out.append(warning(CONSTRUCTION, text))

    if not staged:
        add("Model kantilever terpanjang belum dibuat, karena ada pier tanpa kolom.")
    for name, title, least, unit in _LEAST:
        if (value := getattr(s, name)) < least - 1e-9:
            now, limit = (f"{num(v * 100)}%" if unit == "%" else f"{num(v)} {unit}" for v in (value, least))
            add(f"{title} {now} lebih kecil dari AASHTO Ps. 5.12.5.3.2, yaitu {limit}.")
    if s.live_light > s.live + 1e-9:
        add(f"CLL di lengan ringan {num(s.live_light)} kPa lebih besar dari lengan berat {num(s.live)} kPa.")
    if s.impact < 1:
        add(f"AI {num(s.impact * 100)}% dari A, kurang dari 100% di AASHTO Ps. 5.12.5.3.2.")
    if loads.wind is None:
        add("Angin belum diisi di tab Angin, jadi EWK tidak ikut di kombinasi c sampai f.")
    if loads.seismic is None:
        add("Gempa belum diisi di tab Gempa, jadi EQK dan Ekstrem I konstruksi tidak dibuat.")
    if not project.traveller.weight_kn:
        add("Kapasitas traveller belum diisi di halaman Segmentasi, jadi CEQ tidak ikut.")
    return out


def combination_issues(loads: LoadSettings, found: Combined, staged: bool) -> list[Issue]:
    """``staged``: semua pier punya kolom, jadi construction stage ada di model."""
    s, out = loads.combinations, []

    def add(text: str) -> None:
        out.append(warning(COMBINATION, text))

    if not staged:
        add("Belum ditulis ke model, karena ada pier tanpa kolom. MS, PL, PR, dan SH diambil dari hasil construction stage.")
    if not found.sni.aktif("PL"):
        add("Kapasitas traveller belum diisi di halaman Segmentasi, jadi PL tidak ikut.")
    for name, words, codes in (("wind", "Angin", "EWS dan EWL tidak ikut"), ("thermal", "Suhu", "EUN dan TG tidak ikut"),
                               ("seismic", "Gempa", "Ekstrem I dan ASD dengan gempa tidak dibuat")):
        if getattr(loads, name) is None:
            add(f"{words} belum diisi di halaman Pembebanan, jadi {codes}.")
    empty = [code for code, b in s.basic.items() if b.active and not found.count(code) and code not in SEISMIC_CODES]
    if loads.seismic:
        if s.basic["ASD_EQ"].active and not any(t.active and t.foundation for t in s.targets):
            add("ASD dengan gempa tidak dibuat, karena tidak ada target gempa aktif yang ditandai untuk fondasi.")
        if s.basic["E1"].active and not any(t.active for t in s.targets):
            add("Tidak ada target gempa yang aktif, jadi Ekstrem I memakai R = 1.")
    if empty:
        add(f"{', '.join(empty)} tidak menghasilkan kombinasi, karena semua faktornya nol.")
    if (eta := s.ductility * s.redundancy * s.operational) < 0.95:
        add(f"Hasil kali faktor pengubah respons {num(eta, 3)} kurang dari 0,95 (Ps. 5.5 sampai 5.7).")
    if found.result.jumlah > MANY:
        add(f"{found.result.jumlah} kombinasi. Kurangi kombinasi dasar, target gempa, atau varian faktor yang tidak diperlukan.")
    return out
