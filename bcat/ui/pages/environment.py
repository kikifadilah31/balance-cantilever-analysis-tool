"""Tab Angin, Suhu dan penurunan, serta Gempa di halaman Pembebanan."""

from __future__ import annotations

from nicegui import ui

from bcat.fem.model import LineLoad
from bcat.loads.explain import (SEISMIC_STANDARD, STANDARD, heated_rows, seismic_steps, settlement_steps, thermal_steps,
                                wind_steps)
from bcat.loads.thermal import GRADIENT, profile
from bcat.loads.wind import wind_loads
from bcat.segmentation.issues import num
from bcat.sni import sni_data
from bcat.ui import charts, shell
from bcat.ui import components as c
from bcat.ui import load_drawings as drawings
from bcat.ui.pages.layout import legend
from bcat.ui.pages.load_tables import WAITING, clear_group, loads_table, start_group, steps_table
from bcat.ui.state import SESSION

EXPOSURE = {"open": "Lahan terbuka", "suburban": "Sub-urban", "city": "Kota"}


def _waiting() -> None:
    ui.label(WAITING).classes("teks-sub")


# --- angin --------------------------------------------------------------------------------

def _wind_side() -> None:
    if (found := SESSION.results.wind) is None:
        return _waiting()
    c.drawing(drawings.wind_view(SESSION.project, SESSION.results.sections, found))
    c.section_title("Denah beban angin")
    c.drawing(drawings.wind_plan(SESSION.project, SESSION.results.sections, found))
    legend([("Angin pada struktur EWS", drawings.COLOR["EWS"]), ("Angin pada kendaraan EWL", drawings.COLOR["EWL"])])


def _wind_result() -> None:
    if (found := SESSION.results.wind) is None:
        return _waiting()
    low, high = found.range
    with ui.row().classes("gap-x-8 gap-y-2"):
        c.metric("EWS", f"{num(low)}–{num(high)} kN/m", "mengikuti tinggi box")
        c.metric("EWL", f"{num(found.vehicle)} kN/m", f"{num(found.vehicle_height)} m di atas muka dek")
    c.drawing(drawings.wind_section(SESSION.results.sections, SESSION.project.loads.dead, found))
    steps_table(wind_steps(found))
    c.section_title("Beban per elemen")
    _, lines = wind_loads(found)
    loads_table([p for p in lines if isinstance(p, LineLoad) and p.case.endswith("_P")], [e.element for e in found.elements])
    ui.label("EWS_N dan EWL_N sama besar dengan arah Y negatif. Linier: nilai di awal dan akhir elemen. "
             "Lengan z dihitung dari muka dek di as, positif ke atas.").classes("teks-bantu")


def wind_tab() -> None:
    if SESSION.project.loads.wind is None:
        with c.card("Angin", "air"):
            start_group("wind", "Beban angin")
        return
    with c.card("Bidang yang kena angin", "air", "Tingginya dibaca dari penampang di setiap elemen."):
        c.live(_wind_side)
        with c.fields(170):
            c.number("Kecepatan dasar V_B", "loads.wind.speed", unit="km/jam",
                     hint="90 sampai 126 km/jam (Ps. 9.6.1). Untuk angin yang lebih pelan ubah V10, bukan V_B")
            c.number("Kecepatan di 10 m, V10", "loads.wind.speed_10", unit="km/jam", optional=True, empty="sama dengan V_B",
                     hint="Bila ada data angin di lokasi")
            c.choice("Kondisi hulu", "loads.wind.exposure", EXPOSURE, hint="Permukaan tanah di arah datangnya angin, Tabel 28")
            c.number("Elevasi", "loads.wind.elevation", unit="m", hint="Struktur atas dari muka tanah atau muka air")
            c.number("Tinggi barrier", "loads.wind.barrier", unit="m", optional=True, empty="menurut beban mati",
                     hint="Bagian di atas muka dek yang ikut kena angin")
        clear_group("wind", "Beban angin")
    with c.card("Hasil EWS dan EWL", "functions", f"Angin pada struktur dan pada kendaraan, searah sumbu Y global, {STANDARD} Ps. 9.6"):
        c.live(_wind_result)


# --- suhu dan penurunan -------------------------------------------------------------------

def _uniform() -> None:
    if (thermal := SESSION.project.loads.thermal) is None:
        return
    c.drawing(drawings.temperature_view(thermal))


def _uniform_result() -> None:
    if (found := SESSION.results.thermal) is None:
        return _waiting()
    steps_table(thermal_steps(found))
    first, last = found.gradients[0][0], found.gradients[-1][0]
    ui.label(f"Bekerja di seluruh elemen dek, {first.id}–{last.id}. Pier tidak ikut berubah suhu.").classes("teks-bantu")


def _gradient() -> None:
    if (thermal := SESSION.project.loads.thermal) is None:
        return
    c.drawing(drawings.gradient_view(SESSION.results.sections.builder.base_section(), thermal))


def _heated() -> None:
    if (found := SESSION.results.thermal) is None:
        return _waiting()
    c.section_title(f"Lapis yang dipanaskan per elemen, load case {GRADIENT}")
    layers = found.gradients[0][1]
    heads = [f"{num(s.top * 1000)}–{num(s.bottom * 1000)} mm|{num(s.at_top)} → {num(s.at_bottom)} °C" for s in layers]
    c.plain_table(["Elemen", *heads], heated_rows(found), left=1)
    ui.label("Isi tabel: lebar beton dalam m, rata-rata di lapis itu. SNI hanya memberi gradien positif.").classes("teks-bantu")


def _settlement() -> None:
    if not SESSION.results.layout.ready:
        return _waiting()
    c.drawing(drawings.settlement_view(SESSION.project, SESSION.results.sections))


def _settlement_result() -> None:
    if steps := settlement_steps(SESSION.project):
        c.plain_table(["Load case", "Hitungan", "Hasil", "Dasar pier"], steps, left=2)
        if any(p.base and p.settlement for p in SESSION.project.piers):
            ui.label("Pada pier yang memakai pegas, reaksi pegas di MIDAS belum dikurangi gaya setara ini.").classes("teks-bantu")
    else:
        ui.label("Belum ada penurunan yang diisi, jadi ES tidak ditulis ke model dan tidak ikut kombinasi.").classes("teks-sub")


def thermal_tab() -> None:
    if SESSION.project.loads.thermal is None:
        with c.card("Suhu", "device_thermostat"):
            start_group("thermal", "Beban suhu")
    else:
        usual = sni_data.sni()["beban_temperatur"]["tabel_18"]
        with c.card("Suhu seragam (EUN)", "device_thermostat", f"{STANDARD} Ps. 9.3.1. Tabel 18 untuk box beton: "
                                                               f"{num(usual['min'])}–{num(usual['maks'])} °C."):
            c.live(_uniform)
            with c.fields(170):
                c.number("Suhu minimum", "loads.thermal.lowest", unit="°C", hint="Suhu jembatan rata-rata")
                c.number("Suhu maksimum", "loads.thermal.highest", unit="°C", hint="Suhu jembatan rata-rata")
                c.number("Suhu saat closure dicor", "loads.thermal.closure", unit="°C", hint="Saat struktur mulai menerus")
                c.number("Batas atas suhu closure", "loads.thermal.closure_high", unit="°C", optional=True, empty="tanpa rentang",
                         hint="Isi bila suhunya berupa rentang; EUN lalu dihitung dari batas yang paling merugikan")
            c.live(_uniform_result)
            clear_group("thermal", "Beban suhu")
        with c.card("Gradien suhu (TG)", "gradient", "Muka atas dek lebih panas dari bagian bawahnya. Tabel 20."):
            c.live(_gradient)
            second = profile(SESSION.project.loads.thermal)[1].depth
            with c.fields(170):
                c.number("T1", "loads.thermal.gradient_top", unit="°C", hint="Di muka atas dek. 12 °C, atau 17 °C di atas 500 m dpl")
                c.number("T2", "loads.thermal.gradient_second", unit="°C",
                         hint=f"Di kedalaman {num(second * 1000)} mm. 8 °C, atau 11 °C di atas 500 m dpl")
            c.live(_heated)
    with c.card("Penurunan pier (ES)", "south", f"Angkanya dari analisis geoteknik, {STANDARD} Ps. 9.2. Setiap pier menjadi satu load case."):
        c.live(_settlement)
        with c.fields(170):
            for i, pier in enumerate(SESSION.project.piers):
                c.number(f"Penurunan {pier.id}", f"piers.{i}.settlement", unit="mm", factor=1000, optional=True, empty="tidak ditinjau")
        c.live(_settlement_result)


# --- gempa --------------------------------------------------------------------------------

def _spectrum() -> None:
    if (found := SESSION.results.seismic) is None:
        return _waiting()
    c.chart(charts.spectrum_chart(found.points, found.parameters, shell.dark()), "Spektrum respons gempa", "h-80").mark("grafik-spektrum")


def _seismic_result() -> None:
    if (found := SESSION.results.seismic) is None:
        return _waiting()
    p, s = found.parameters, found.sni
    with ui.row().classes("gap-x-8 gap-y-2"):
        c.metric("S_DS", f"{num(p.s_ds, 4)} g", "puncak spektrum")
        c.metric("S_D1", f"{num(p.s_d1, 4)} g", "pada periode 1 detik")
        c.metric("Zona gempa", str(p.zona), "Tabel 5")
    steps_table(seismic_steps(found))
    c.section_title("Load case gempa")
    c.plain_table(["Load case", "Arah", "Sudut dari sumbu X|derajat"],
                  [["EQ_X_000", "Memanjang, garis lurus dari ujung ke ujung dek", num(found.angle, 3)],
                   ["EQ_Y_000", "Melintang, tegak lurus EQ_X_000", num(found.angle + 90, 3)]], left=2)
    ui.label(f"Analisis respons spektra dengan {s.jumlah_ragam} ragam, digabung dengan CQC, redaman {num(s.redaman * 100)}%. "
             "Massa: berat sendiri dan beban mati tambahan MA. Faktor R belum dipakai di sini; nanti masuk di kombinasi. "
             "Pastikan jumlah massa ragam yang ikut paling sedikit 90% di kedua arah.").classes("teks-bantu")


def seismic_tab() -> None:
    if SESSION.project.loads.seismic is None:
        with c.card("Gempa", "vibration"):
            start_group("seismic", "Beban gempa")
        return
    sites = {name: f"{name}, {text[0].lower() + text[1:]}" for name, text in _sites().items()}
    with c.card("Spektrum respons rencana", "vibration", f"{SEISMIC_STANDARD} Ps. 5. PGA, Ss, dan S1 dari peta gempa 7% dalam 75 tahun."):
        c.live(_spectrum)
        with c.fields(170):
            c.number("PGA", "loads.seismic.pga", unit="g", hint="Percepatan puncak batuan dasar")
            c.number("Ss", "loads.seismic.ss", unit="g", hint="Percepatan batuan dasar pada periode 0,2 detik")
            c.number("S1", "loads.seismic.s1", unit="g", hint="Percepatan batuan dasar pada periode 1 detik")
            c.choice("Kelas situs", "loads.seismic.site", sites, hint="Tabel 2, dari rata-rata tanah 30 m teratas")
            c.number("Jumlah ragam", "loads.seismic.modes", integer=True, hint="Tambah bila massa yang ikut kurang dari 90%")
        clear_group("seismic", "Beban gempa")
    with c.card("Hasil spektrum", "functions", f"Faktor situs dan parameter spektrum, {SEISMIC_STANDARD}"):
        c.live(_seismic_result)


def _sites() -> dict[str, str]:
    """Kelas situs yang punya faktor di tabel; SF memerlukan analisis khusus."""
    return {name: str(text) for name, text in sni_data.sni2833()["kelas_situs"].items() if name != "SF"}
