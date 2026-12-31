"""Halaman Segmentasi: panjang segmen, cek traveller, momen kantilever, dan usulan otomatis."""

from __future__ import annotations

from collections.abc import Callable
from itertools import groupby
from typing import Any

from nicegui import ui

from bcat.project import edit
from bcat.project.model import PointLoad, Project
from bcat.segmentation.check import SegmentRow
from bcat.segmentation.issues import num
from bcat.segmentation.propose import Option, Proposal, Trial
from bcat.segmentation.sgcw import sgcw_name, suggested_count
from bcat.ui import charts, drawings, shell
from bcat.ui import components as c
from bcat.ui.pages.layout import legend
from bcat.ui.pages.section import copy_button, pier_toggle
from bcat.ui.state import SESSION


def _compact(lengths: tuple[float, ...]) -> str:
    """``5 × 3 + 3,5 + 3 × 4 m``."""
    groups = [(len(list(group)), num(size)) for size, group in groupby(lengths)]
    return " + ".join(f"{count} × {size}" if count > 1 else size for count, size in groups) + " m"


def _checked(pier: int):
    return SESSION.results.arm(SESSION.project.piers[pier].id)


# --- tabel segmen ----------------------------------------------------------------------

COLUMNS = ["Segmen", "Panjang|m", "Stasiun DS|m", "Stasiun US|m", "Volume|m³", "Titik berat|m",
           "W basah|kN", "Kapasitas|%", "Berat sendiri|kNm", "Traveller|kNm", "Beton basah|kNm",
           "Berat sendiri + traveller|kNm", "Terbesar saat pengecoran|kNm", "<Yang dicor"]

#: Isi kolom hasil dari satu baris, sesudah panjang dan stasiun.
VALUES: tuple[tuple[int, Callable[[SegmentRow], str]], ...] = (
    (4, lambda r: c.show(r.volume, 3)), (5, lambda r: c.show(r.centroid, 3)),
    (6, lambda r: c.show(r.wet_weight, 1)),
    (7, lambda r: "-" if r.capacity_ratio is None else c.show(r.capacity_ratio * 100, 1)),
    (8, lambda r: c.show(r.own, 0)), (9, lambda r: c.show(r.traveller, 0)), (10, lambda r: c.show(r.wet, 0)),
    (11, lambda r: c.show(r.moment, 0)), (12, lambda r: c.show(r.casting, 0)), (13, lambda r: r.casting_name or "-"))


def _segment_table(pier: int) -> None:
    data = SESSION.project.piers[pier]
    count = len(data.segments)
    labels: list[dict[int, ui.label]] = []
    with c.table(COLUMNS):
        for i in range(count + 1):
            row: dict[int, ui.label] = {}
            labels.append(row)
            with ui.element("tr"):
                for column in range(len(COLUMNS)):
                    with c.cell("kiri" if column in (0, 13) else ""):
                        if column == 0:
                            ui.label("SGPT" if i == 0 else f"SG{i:02d}")
                        elif column == 1 and i:
                            c.number(path=f"piers.{pier}.segments.{i - 1}",
                                     hint=f"Panjang SG{i:02d}").classes("w-24")
                        else:
                            row[column] = ui.label().classes("font-semibold" if column == 11 else "")

    def update() -> None:
        now, check = SESSION.project.piers[pier], _checked(pier)
        distance = now.core_length / 2
        lengths = [now.end_length, *now.segments]
        for i, row in enumerate(labels):
            if i == 0:
                row[1].set_text(c.format_number(now.end_length))
            row[2].set_text(c.show(now.station - distance, 3))
            row[3].set_text(c.show(now.station + distance, 3))
            distance += lengths[i]
            result = check.rows[i] if i < len(check.rows) else None
            for column, value in VALUES:
                row[column].set_text(value(result) if result else "-")
            over = result is not None and (result.capacity_ratio or 0) > 1 + 1e-9
            row[7].classes(add="salah" if over else "", remove="" if over else "salah")

    update()
    SESSION.listen(ui.element("div").classes("hidden"), update)


def _total(pier: int) -> None:
    data = SESSION.project.piers[pier]
    total, free = sum(data.segments), SESSION.results.available(data.id)
    text, wrong = f"Jumlah {num(total)} m", False
    if free is not None:
        gap = free - total
        text += f" dari {num(free)} m yang tersedia"
        wrong = abs(gap) > 1e-6
        if wrong:
            text += f", {'kurang' if gap > 0 else 'lebih'} {num(abs(gap))} m"
    ui.label(text).classes("text-sm font-medium" + (" text-negative" if wrong else ""))
    if wrong:
        ui.label(_effect(pier)).classes("teks-sub")


def _effect(pier: int) -> str:
    """Akibat jumlah segmen yang berbeda dari Tata Letak di kedua bentang sebelahnya."""
    spans, parts = SESSION.project.spans, []
    for i in (pier - 1, pier):
        found = SESSION.results.layout.spans[i]
        if found.side_span and spans[i].balance == "sgcw" and found.sgcw is not None:
            parts.append(f"SGCW {found.name} menjadi {num(found.sgcw)} m")
        elif found.gap and abs(found.gap) > 1e-6:
            parts.append(f"bentang {found.name} {'kurang' if found.gap > 0 else 'lebih'} {num(abs(found.gap))} m")
    return f"Lengan mengikuti segmennya: {', '.join(parts)}." if parts else "Lengan mengikuti segmennya."


def _add(pier: int) -> None:
    def change(p: Project) -> None:
        data = p.piers[pier]
        edit.set_segments(data, [*data.segments, data.segments[-1] if data.segments else p.rules.length_min])
    c.attempt(change)


def _drop(pier: int) -> None:
    c.attempt(lambda p: edit.set_segments(p.piers[pier], p.piers[pier].segments[:-1]))


# --- SGCW --------------------------------------------------------------------------------

def _sgcw_length(span: int) -> float:
    found = SESSION.results.layout.spans
    return (found[span].sgcw or 0.0) if span < len(found) else 0.0


def _divide(span: int, count: int) -> None:
    c.attempt(lambda p: edit.divide_sgcw(p, span, _sgcw_length(span), count))


def _sgcw_card(span: int) -> None:
    name, other = f"S{span + 1:02d}", len(SESSION.project.spans) - 1 - span
    own, whole = SESSION.project.spans[span].sgcw_cast, SESSION.project.spans[span].sgcw_whole
    with c.card(f"SGCW {name}", "view_sidebar",
                "Dicor per segmen di atas perancah, jadi tidak dicek terhadap kapasitas traveller. "
                "Nomornya dari ujung dek.") as head:
        if (own or whole) and other != span:
            def copy(p: Project) -> None:
                p.spans[other].sgcw_segments, p.spans[other].sgcw_whole = list(p.spans[span].sgcw_segments), p.spans[span].sgcw_whole
            with head:
                c.button(f"Salin ke S{other + 1:02d}", "content_copy", lambda: c.attempt(
                    copy, f"Disalin ke S{other + 1:02d}")).props("dense").mark(f"salin-sgcw-{span}")
        c.live(lambda: _sgcw_picture(span, name))
        with ui.row().classes("items-center gap-2"):
            ui.label("Jumlah segmen").classes("text-sm")
            c.small_button("remove", f"Kurangi segmen SGCW {name}", lambda: _divide(span, len(own))).mark(
                f"kurang-sgcw-{span}").set_enabled(bool(own))
            ui.label(str(len(own) + 1)).classes("text-sm font-semibold angka").mark(f"jumlah-sgcw-{span}")
            c.small_button("add", f"Tambah segmen SGCW {name}", lambda: _divide(span, len(own) + 2)).mark(
                f"tambah-sgcw-{span}").set_enabled(not whole)
            c.live(lambda: _suggest(span, name))
            c.switch("Dicor sekaligus", f"spans.{span}.sgcw_whole", hint="Nyatakan bila SGCW ini memang dicor satu kali tanpa dibagi. "
                     "Peringatannya tidak ditampilkan lagi. Pembagian yang sudah diisi tetap tersimpan").props("dense").classes("ml-2 text-sm")
        ui.label("SGCW ini dinyatakan dicor satu kali, sepanjang garis bearing sampai closure." if whole else
                 "Mengubah jumlahnya membagi rata lagi dengan kelipatan panjang di Aturan segmen. Panjang tiap segmen "
                 "juga bisa diisi sendiri; yang terakhir, di sisi closure, adalah sisanya.").classes("teks-bantu")
        _sgcw_table(span)


def _sgcw_picture(span: int, name: str) -> None:
    r = SESSION.results
    c.issue_list([i for i in (*r.layout.issues, *r.sgcw_issues) if i.where == name])
    if picture := drawings.elevation(SESSION.project, r.sections, span=span):
        c.drawing(picture, f"Segmentasi {name}")
    else:
        ui.label("Bentang ini tidak memakai SGCW, atau panjangnya belum bisa dihitung di Tata Letak.").classes("teks-sub")


def _suggest(span: int, name: str) -> None:
    """Pembagian yang disarankan, hanya selama pembagiannya diperingatkan."""
    if any(i.where == name for i in SESSION.results.sgcw_issues):
        wanted = suggested_count(_sgcw_length(span))
        c.button(f"Bagi menjadi {wanted} segmen" if wanted > 1 else "Jadikan satu segmen", "auto_fix_high",
                 lambda: _divide(span, wanted)).props("dense").mark(f"bagi-sgcw-{span}")


def _sgcw_table(span: int) -> None:
    count = len(SESSION.project.spans[span].sgcw_cast) + 1
    labels: list[dict[int, ui.label]] = []
    with c.table(["Segmen", "Panjang|m", "Stasiun awal|m", "Stasiun akhir|m", "Volume|m³", "W basah|kN"]):
        for k in range(1, count + 2):             # baris terakhir: jumlah
            row: dict[int, ui.label] = {}
            labels.append(row)
            with ui.element("tr").classes("font-semibold" if k > count else ""):
                for column in range(6):
                    with c.cell("" if column else "kiri"):
                        if column == 0:
                            ui.label("Jumlah" if k > count else sgcw_name(k if count > 1 else 0))
                        elif column == 1 and k < count:
                            c.number(path=f"spans.{span}.sgcw_segments.{k - 1}",
                                     hint=f"Panjang {sgcw_name(k)}").classes("w-24")
                        else:
                            row[column] = ui.label()

    def update() -> None:
        found, total = {r.block.index: r for r in SESSION.results.sgcw(span)}, _sgcw_length(span)
        rest = total - sum(SESSION.project.spans[span].sgcw_cast)
        for k, row in enumerate(labels, 1):
            if k > count:
                rows = found.values()
                row[1].set_text(num(total))
                values = [sum(r.volume for r in rows), sum(r.wet_weight for r in rows)] if found else [None, None]
            else:
                r = found.get(k if count > 1 else 0)
                if k == count:
                    row[1].set_text(f"{num(rest)} (sisa)" if count > 1 else num(rest))
                    row[1].classes(add="salah" if rest <= 1e-6 and count > 1 else "",
                                   remove="" if rest <= 1e-6 and count > 1 else "salah")
                row[2].set_text(c.show(r.block.start, 3) if r else "-")
                row[3].set_text(c.show(r.block.end, 3) if r else "-")
                values = [r.volume, r.wet_weight] if r else [None, None]
            for column, value, digits in zip((4, 5), values, (3, 1)):
                row[column].set_text("-" if value is None else c.show(value, digits))

    update()
    SESSION.listen(ui.element("div").classes("hidden"), update)


# --- bentang tengah -----------------------------------------------------------------------

def _middle_card(span: int) -> None:
    """Bentang di antara dua kantilever, hanya untuk dilihat."""
    name = f"S{span + 1:02d}"

    def body() -> None:
        r = SESSION.results
        one, two = (p.id for p in SESSION.project.piers[span:span + 2])
        c.issue_list([i for i in r.layout.issues if i.where == name])
        picture, parts = drawings.elevation(SESSION.project, r.sections, between=span), r.span_parts(span)
        if not picture or not parts:
            ui.label("Bentang ini belum bisa digambar. Lengkapi Tata Letak dan segmen kedua piernya.").classes("teks-sub")
            return
        c.drawing(picture, f"Segmentasi {name}")
        rows = [(p.name, *(c.show(v, d) for v, d in ((p.end - p.start, 3), (p.start, 3), (p.end, 3), (p.volume, 3), (p.wet_weight, 1))))
                for p in parts]
        total = ("Jumlah", c.show(parts[-1].end - parts[0].start, 3), "", "", c.show(sum(p.volume for p in parts), 3),
                 c.show(sum(p.wet_weight for p in parts), 1))
        c.plain_table(["Bagian", "Panjang|m", "Stasiun awal|m", "Stasiun akhir|m", "Volume|m³", "W basah|kN"], [*rows, total],
                      chosen=len(rows))
        ui.label(f"Pier table dihitung dari as pier. Panjang segmennya diisi di pier {one} dan {two}, dan panjang closure di Tata "
                 "Letak.").classes("teks-bantu")

    with c.card(f"Bentang tengah {name}", "view_week", "Kedua ujungnya kantilever, jadi tidak ada SGCW."):
        c.live(body)


def _part(title: str, caption: str) -> ui.column:
    """Judul bagian halaman, di atas beberapa kartu."""
    with ui.column().classes("w-full gap-0 mt-2") as box:
        ui.label(title).classes("text-lg font-semibold")
        ui.label(caption).classes("teks-bantu")
    return box


def _spans() -> None:
    """Semua bentang, apa pun pier yang dipilih."""
    _part("Semua bentang", "Tidak mengikuti pier yang dipilih di atas.").mark("semua-bentang")
    last = len(SESSION.project.spans) - 1
    for span in range(last + 1):
        (_sgcw_card if span in (0, last) else _middle_card)(span)


# --- hasil dan usulan --------------------------------------------------------------------

def _overview(pier: int) -> None:
    if not SESSION.project.piers[pier].segments:
        if SESSION.results.layout.blocks:
            c.drawing(drawings.elevation(SESSION.project, SESSION.results.sections, pier=pier), f"Kantilever {SESSION.project.piers[pier].id}")
        ui.label("Kantilever ini belum dibagi menjadi segmen.").classes("teks-sub")
        return
    check = _checked(pier)
    c.issue_list(check.issues, "Semua segmen di bawah kapasitas traveller.")
    if check.rows and SESSION.results.layout.blocks:
        ratios = {r.index: r.capacity_ratio for r in check.rows if r.capacity_ratio is not None}
        c.drawing(drawings.elevation(SESSION.project, SESSION.results.sections, pier=pier, ratios=ratios),
                  f"Segmentasi {SESSION.project.piers[pier].id}")
        with ui.row().classes("items-center gap-3"):
            ui.label("Berat basah terhadap kapasitas traveller:").classes("teks-bantu")
            legend(list(drawings.RATIO_LEGEND))


def _proposals(pier: int) -> None:
    data = SESSION.project.piers[pier]
    found = SESSION.results.proposal(data.id)
    if found.failure:
        with ui.row().classes("items-start gap-2 no-wrap"):
            ui.icon("cancel", color="negative", size="xs").classes("mt-0.5")
            ui.label(found.failure).classes("text-sm")
        return
    free = SESSION.results.available(data.id)
    ui.label(f"Panjang segmen dicari supaya berat basahnya seragam di sepanjang kantilever {num(free or 0)} m, "
             "dari penampang dan aturan segmen yang diisi.").classes("teks-bantu")
    first, chosen = found.options[0], found.chosen
    for i, option in enumerate(found.options):
        if i == 0 or (option.simplest and len(option.lengths) == chosen.count):
            with ui.row().classes("w-full items-center gap-3 no-wrap py-1").style(
                    "border-top: 1px solid var(--garis)" if i else ""):
                with ui.column().classes("flex-1 gap-0 min-w-0"):
                    ui.label(_compact(option.lengths)).classes("text-sm font-medium angka")
                    ui.label(f"{len(option.lengths)} segmen, {c.show(min(option.weights), 0)}–"
                             f"{c.show(max(option.weights), 0)} kN (selisih {num(option.spread * 100, 1)}%), terberat "
                             f"SG{option.heaviest:02d} {num(option.max_ratio * 100, 1)}% kapasitas").classes("teks-bantu")
                    notes = (("Berat paling seragam", i == 0), ("Ukuran panjang paling sedikit", option.simplest))
                    ui.label(", ".join(t for t, on in notes if on)).classes("teks-bantu font-semibold")
                _use(pier, i, option)
    limits = SESSION.project.rules
    if min(chosen.ideal) < limits.length_min - 0.05 or max(chosen.ideal) > limits.length_max + 0.05:
        with ui.row().classes("items-start gap-2 no-wrap py-1"):
            ui.icon("info", color="primary", size="xs").classes("mt-0.5")
            ui.label(f"Berat yang benar-benar sama dengan {chosen.count} segmen ({c.show(chosen.target, 0)} kN) perlu "
                     f"panjang {_ideal(chosen)} m. Batas di Aturan segmen {num(limits.length_min)}–"
                     f"{num(limits.length_max)} m, jadi beratnya hanya mendekati seragam. Longgarkan "
                     "batasnya bila traveller dan bekistingnya memungkinkan.").classes("text-sm")
    _trials(pier, found)
    _steps(first, chosen)


def _use(pier: int, i: int, option: Option, small: bool = False) -> None:
    if option.lengths == tuple(round(v, 9) for v in SESSION.project.piers[pier].segments):
        ui.label("Dipakai").classes("teks-sub")
        return

    def use() -> None:
        c.attempt(lambda p: edit.set_segments(p.piers[pier], option.lengths), "Panjang segmen diganti")

    button = ui.button("Pakai", on_click=use).props("flat dense no-caps no-wrap padding='0 4px'") if small else (
        c.button("Pakai", "check", use).props("dense"))
    button.mark(f"usulan-{i}")


def _ideal(trial: Trial) -> str:
    return f"{c.show(min(trial.ideal), 2)}–{c.show(max(trial.ideal), 2)}"


def _trials(pier: int, found: Proposal) -> None:
    """Semua jumlah segmen yang dicoba, supaya untung-ruginya terlihat."""
    limits, chosen = SESSION.project.rules, found.chosen
    c.section_title("Jumlah segmen yang dicoba")
    with c.table(["Segmen", "Berat sasaran|kN", "Panjang teoretis|m", "Berat hasil|kN", "Selisih|%", "Terberat|%", ""]):
        for trial in found.trials:
            option = trial.option
            with ui.element("tr").classes("terpilih" if trial is chosen else ""):
                cells = [str(trial.count), c.show(trial.target, 0), _ideal(trial)]
                if option:
                    cells += [f"{c.show(min(option.weights), 0)}–{c.show(max(option.weights), 0)}",
                              c.show(option.spread * 100, 1), c.show(option.max_ratio * 100, 1)]
                for k, text in enumerate(cells):
                    with c.cell("" if k else "kiri"):
                        ui.label(text)
                if trial is chosen:
                    with c.cell():
                        ui.label("Disarankan")
                elif option:
                    with c.cell():
                        _use(pier, found.options.index(option), option, small=True)
                else:
                    with c.cell("kiri").props("colspan=4"):
                        ui.label(f"Perlu segmen lebih dari {num(limits.length_max)} m"
                                 if trial.count * limits.length_max < sum(trial.ideal) - 0.01
                                 else "Tidak ada susunan di bawah kapasitas").classes("teks-bantu")
    ui.label("Selisih = segmen terberat − teringan, terhadap rata-ratanya. Panjang teoretis = panjang yang beratnya "
             "persis sama, sebelum dibatasi dan dibulatkan ke kelipatan.").classes("teks-bantu")


def _steps(option: Option, trial: Trial) -> None:
    state = c.view_state("segmentasi")
    total = sum(option.lengths)
    with ui.expansion(f"Langkah iterasi untuk {trial.count} segmen", icon="repeat", value=state.get("iterasi", False),
                      on_value_change=lambda e: state.update(iterasi=e.value)).classes("w-full").props(
                          "dense header-class='px-0'").mark("iterasi"):
        ui.label("Berat sasaran dikoreksi sampai jumlah panjang segmennya sama dengan panjang kantilever.").classes(
            "teks-bantu")
        c.plain_table(["Iterasi", "Berat sasaran|kN", "Jumlah panjang|m", "Selisih|m"],
                      [[str(k), c.show(target, 1), c.show(length, 3), c.show(length - total, 3)]
                       for k, (target, length) in enumerate(trial.steps, 1)])
        ui.label("Panjang teoretis lalu dibulatkan, dengan simpangan berat terkecil terhadap sasaran.").classes(
            "teks-bantu mt-3")
        c.plain_table(["Segmen", "Panjang teoretis|m", "Panjang dipakai|m", "Berat basah|kN", "Terhadap sasaran|%"],
                      [[f"SG{k:02d}", c.show(ideal, 2), num(length), c.show(weight, 0),
                        ("+" if weight >= trial.target else "") + c.show((weight / trial.target - 1) * 100, 1)]
                       for k, (ideal, length, weight) in enumerate(zip(trial.ideal, option.lengths, option.weights), 1)])


def _chart(pier: int, title: str, build: Callable[[list[SegmentRow], bool], dict[str, Any]], height: str) -> None:
    rows = _checked(pier).rows
    if not rows:
        ui.label("Isi segmen dulu.").classes("teks-sub")
        return
    c.chart(build(rows, shell.dark()), f"{title} {SESSION.project.piers[pier].id}", height)


def _pours(pier: int) -> None:
    """Gaya dan momen tambahan di ujung ruas yang sudah keras, sama dengan beban di model."""
    pours = _checked(pier).pours
    if not pours:
        ui.label("Isi segmen dulu.").classes("teks-sub")
        return
    c.plain_table(["Yang dicor", "Dipasang di ujung", "Lengan 0,5 L|m", "Traveller P|kN", "Traveller P × 0,5 L|kNm",
                   "Beton basah P|kN", "Beton basah P × 0,5 L|kNm"],
                  [[p.name, "Pier table" if p.last == 0 else p.tip, c.show(p.arm, 2), c.show(p.traveller, 1),
                    c.show(p.traveller_moment, 1), c.show(p.wet, 1), c.show(p.wet_moment, 1)] for p in pours], left=2)


# --- isian -----------------------------------------------------------------------------

def _traveller() -> None:
    with c.card("Traveller", "precision_manufacturing"), c.fields(130):
        c.number("Kapasitas", "traveller.capacity", optional=True)
        c.choice("Satuan", "traveller.unit", {"t": "ton", "kN": "kN"})
        c.number("Berat / kapasitas", "traveller.weight_ratio", unit="%", factor=100,
                 hint="Dipakai bila berat traveller kosong")
        c.number("Berat traveller", "traveller.weight", unit="kN", optional=True, empty="otomatis",
                 hint="Kosong = dihitung dari persentase kapasitas")


def _rules() -> None:
    with c.card("Aturan segmen", "rule"), c.fields(130):
        c.number("Panjang minimum", "rules.length_min", unit="m")
        c.number("Panjang maksimum", "rules.length_max", unit="m")
        c.number("Kelipatan", "rules.length_step", unit="m")
        c.number("γ beton basah", "rules.gamma_wet", unit="kN/m³", hint="Untuk kapasitas traveller")
        c.number("γ beton keras", "rules.gamma_dry", unit="kN/m³", hint="Untuk momen kantilever")
        c.choice("Rumus volume", "rules.volume", {"simpson": "Simpson", "trapezoid": "Trapesium"},
                 hint="Trapesium = rata-rata luas kedua ujung")


def _loads(pier: int) -> None:
    path = f"piers.{pier}.point_loads"
    with c.card("Beban terpusat", "download", "Diafragma atau blister yang ikut dicor dengan segmennya."):
        rows = SESSION.project.piers[pier].point_loads
        if rows:
            with c.table(["Nama", "Segmen", "Jarak|m", "Berat|kN", ""]):
                for i in range(len(rows)):
                    with ui.element("tr"):
                        with c.cell("kiri"):
                            c.text("", f"{path}.{i}.name", hint="Nama beban").classes("w-28")
                        for name, integer in (("segment", True), ("offset", False), ("weight", False)):
                            with c.cell():
                                c.number(path=f"{path}.{i}.{name}", integer=integer).classes("w-20")
                        with c.cell():
                            c.small_button("delete", f"Hapus beban {i + 1}", lambda i=i: c.attempt(
                                lambda p: p.piers[pier].point_loads.pop(i)))
            ui.label("Segmen 0 = SGPT. Jarak dari sisi pier segmen itu.").classes("teks-bantu")
        c.button("Beban", "add", lambda: c.attempt(lambda p: p.piers[pier].point_loads.append(
            PointLoad(segment=1, offset=0.0, weight=10.0)))).props("dense").mark("tambah-beban")


def build() -> None:
    c.page_title("Segmentasi", "Panjang segmen kantilever dan SGCW, kapasitas traveller, dan momen kantilever", "view_week")
    state = c.view_state("penampang")             # pier yang sama dengan halaman Penampang

    @ui.refreshable
    def content() -> None:
        with ui.row().classes("items-center gap-3 w-full"):
            pier = pier_toggle(state, content.refresh)
            if pier is None:
                ui.label("Isi pier dulu di halaman Tata Letak.").classes("teks-sub")
                return
            copy_button("Salin ke pier lain", "Panjang segmen dan beban terpusat",
                        edit.copy_arm, pier)
        data = SESSION.project.piers[pier]
        with c.card("Kedua lengan", "landscape", "Satu lengan dihitung; lengan lainnya cerminannya."):
            c.live(lambda: _overview(pier))
        with c.card("Segmen", "table_chart",
                    "Momen kantilever di sisi pier setiap segmen. Traveller dan beton basah sudah termasuk momen "
                    "tambahannya di ujung segmen. Momen kapasitas dihitung di halaman Tendon.") as head:
            with head:
                c.button("Segmen", "add", lambda: _add(pier)).props("dense").mark("tambah-segmen")
                if data.segments:
                    c.button("Hapus terakhir", "remove", lambda: _drop(pier)).props("dense").mark("hapus-segmen")
            if data.segments:
                _segment_table(pier)
                c.live(lambda: _total(pier))
            else:
                ui.label("Belum ada segmen. Pakai salah satu usulan di bawah, atau tambah satu per satu.").classes(
                    "teks-sub")
        _spans()
        _part(f"Kantilever {data.id}", "Berat, momen, dan usulan pembagian segmen untuk pier yang dipilih.")
        with c.card("Berat per segmen", "bar_chart", "Berat basah yang dipikul traveller."):
            c.live(lambda: _chart(pier, "Berat per segmen", lambda rows, dark: charts.weight_chart(
                rows, SESSION.project.traveller.capacity_kn, dark), "h-64"))
        with c.columns() as (left, right):
            with left:
                _traveller()
                _rules()
                _loads(pier)
            with right:
                with c.card("Usulan otomatis", "auto_fix_high"):
                    c.live(lambda: _proposals(pier), "w-full gap-1")
        with c.card("Momen kantilever", "show_chart",
                    "Di sisi pier setiap segmen. Beton basah pada pengecoran yang momennya terbesar."):
            c.live(lambda: _chart(pier, "Momen kantilever", charts.moment_chart, "h-80"))
        with c.card("Beban di ujung segmen saat pengecoran", "vertical_align_bottom",
                    "Traveller dan beton basah berada setengah panjang yang dicor di depan ujung segmen yang sudah "
                    "keras, jadi di ujung itu bekerja gaya P dan momen tambahannya."):
            c.live(lambda: _pours(pier))

    content()
