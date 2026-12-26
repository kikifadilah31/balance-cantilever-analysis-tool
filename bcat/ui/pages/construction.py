"""Tab Konstruksi di halaman Pembebanan: beban di kantilever terpanjang, dan momen yang ditimbulkannya."""

from __future__ import annotations

from typing import Any

from nicegui import ui

from bcat.fem.cantilever import Cantilever
from bcat.fem.construction import TRAVELLER, WET
from bcat.loads.combine import deck_moments
from bcat.loads.construction import DIFF_WET, OWN
from bcat.loads.explain import AASHTO, construction_steps
from bcat.segmentation.issues import num
from bcat.sni import sni_data
from bcat.ui import components as c
from bcat.ui.construction_drawing import cantilever_view
from bcat.ui.pages.load_tables import WAITING, clear_group, loads_table, start_group, steps_table
from bcat.ui.state import SESSION

HEAVY = {"main": "Ke bentang utama", "side": "Ke sisi lain", "both": "Keduanya, dua model"}
#: Pengaruh yang ditampilkan, dengan keterangannya.
SHOWN = ((OWN, "Berat sendiri yang sudah keras"), (WET, "Beton basah segmen terakhir, kedua lengan"), (TRAVELLER, "Traveller, CEQ di kombinasi"),
         ("DIFF", "Beban diferensial"), (DIFF_WET, "Beban diferensial dari beton basah"), ("CLL", "Beban hidup pelaksanaan"),
         ("U", "Beton basah tidak ada di lengan ringan"), ("WUP", "Angin angkat di lengan ringan"),
         ("A", "Beton basah di lengan berat"), ("AI", "Hentakan"))
WORDS = "Beban konstruksi"


def _waiting() -> str:
    r = SESSION.results
    if not r.layout.ready:
        return WAITING
    if r.model is None:
        return "Menunggu model yang benar. Kesalahannya ada di halaman Kirim ke MIDAS."
    return "Menunggu kolom semua pier, karena bebannya bekerja di model dengan construction stage."


def _options(found: list[Cantilever]) -> dict[str, str]:
    """Kunci = nomor model dan pier."""
    piers, several = SESSION.project.piers, len({k.case.toward for k in found}) > 1
    side = {"main": ", berat ke bentang utama", "side": ", berat ke sisi lain"}
    return {f"{n}:{i}": piers[i].id + (side[k.case.toward] if several else "") for n, k in enumerate(found) for i in k.case.piers}


def construction_tab() -> None:
    if SESSION.project.loads.construction is None:
        with c.card("Kantilever terpanjang", "construction"):
            start_group("construction", WORDS)
        return
    state = c.view_state("konstruksi", pilih="")

    def picked() -> tuple[Cantilever, int] | None:
        found = SESSION.results.cantilevers
        if not (options := _options(found)):
            return None
        if state["pilih"] not in options:
            state["pilih"] = next(iter(options))
        n, i = map(int, state["pilih"].split(":"))
        return found[n], i

    def pick(e: Any) -> None:
        state["pilih"] = e.value
        redraw()
        results()

    def drawing() -> None:
        if (chosen := picked()) is None:
            ui.label(_waiting()).classes("teks-sub")
            return
        k, i = chosen
        ui.label(f"Model kantilever: {k.name}.").classes("teks-sub").mark("nama-kantilever")
        if len(options := _options(SESSION.results.cantilevers)) > 1:
            ui.toggle(options, value=state["pilih"], on_change=pick).props(
                'no-caps unelevated padding="4px 12px"').mark("pilih-kantilever")
        c.drawing(cantilever_view(SESSION.project, SESSION.results.sections, k.loads, i, SESSION.project.loads.seismic is not None))

    with c.card("Kantilever terpanjang", "construction", "Keadaan saat beton basah segmen terakhir baru dituang dan belum ada closure. "
                                                         "Bebannya ditulis ke model tersendiri, bukan ke model lengkap."):
        redraw = c.live(drawing)
        with c.fields(170):
            c.choice("Lengan berat", "loads.construction.heavy", HEAVY, hint="Lengan yang menerima DIFF, CLL penuh, A, dan AI")
            c.number("DIFF", "loads.construction.differential", unit="%", factor=100, hint="Terhadap berat sendiri lengan berat")
            c.number("CLL di lengan berat", "loads.construction.live", unit="kPa", hint="Beban hidup pelaksanaan di seluruh lebar dek")
            c.number("CLL di lengan ringan", "loads.construction.live_light", unit="kPa")
            c.number("WUP", "loads.construction.uplift", unit="kPa", hint="Angin angkat di lengan ringan")
            c.number("AI", "loads.construction.impact", unit="% A", factor=100, hint="Hentakan bila beton basah segmen terakhir jatuh")
            c.number("Periode ulang angin EWK", "loads.construction.wind_return", unit="tahun",
                     hint="Kecepatan dan kondisi hulunya dari tab Angin")
        ui.label("CEQ dari berat traveller di halaman Segmentasi. U, A, dan EWK dihitung dari segmen dan penampang, EQK dari tab Gempa.").classes("teks-bantu")
        clear_group("construction", WORDS)

    def table() -> None:
        if (chosen := picked()) is None:
            ui.label(_waiting()).classes("teks-sub")
            return
        k, i = chosen
        steps_table(construction_steps(k.loads, i, SESSION.results.seismic))
        if k.model.spectrum:
            ui.label(f"Gempa dihitung dengan {k.model.spectrum.modes} ragam, karena arah tegak perlu lebih banyak ragam supaya 90% "
                     "massanya ikut.").classes("teks-bantu")
        ui.label("Belum dihitung: IE dan CLE dari pergerakan traveller, dan WE, angin di traveller.").classes("teks-bantu")
        _moments(k, i)
        c.section_title("Beban per elemen")
        inside = [e for a in k.loads.arms if a.pier == i for e in a.elements]
        ids = {e.id for e in inside}
        loads_table([p for p in (*k.loads.lines, *k.loads.forces) if p.element in ids and p.case != "EWK_N"], inside)
        ui.label("EWK_N sama besar dengan arah Y negatif. Gaya di luar ujung segmen yang sudah keras ditulis sebagai gaya dan "
                 "momen di ujung itu.").classes("teks-bantu")

    with c.card("Hasil", "functions", f"{AASHTO} Ps. 5.12.5.3.2, serta angin dan gempa menurut PBM 13/2025"):
        results = c.live(table)


def _moments(k: Cantilever, i: int) -> None:
    pier, names = SESSION.project.piers[i], {x.name for x in k.model.load_cases}
    c.section_title(f"Momen di {pier.id}")
    heads = [f"Gaya di luar pier table {num(pier.core_length)} m|kN", "Momen di muka pier table, lengan berat|kNm",
             "Momen tak seimbang di as pier|kNm"]

    def values(e: Any) -> tuple[str, str, str]:
        return c.show(e.force, 1), c.show(e.root, 0), c.show(abs(e.unbalanced), 0)

    c.plain_table(["Load case", "Isi", *heads], [(name, words, *values(k.loads.effect(name, i))) for name, words in SHOWN if name in names], left=2)
    basic = sni_data.kombinasi_dasar()
    rows = [(code, basic[code]["nama"].partition(" (")[0], *values(e)) for code, e in deck_moments(k.loads, k.combined, i)]
    if rows:
        c.section_title(f"Kombinasi struktur atas di {pier.id}")
        c.plain_table(["Kode", "Kombinasi", *heads], rows, left=2)
        ui.label("Dihitung ulang dari beban dan faktor yang ditulis ke model. Prategang, rangkak dan susut, angin mendatar, serta gempa "
                 "tidak termasuk.").classes("teks-bantu")
