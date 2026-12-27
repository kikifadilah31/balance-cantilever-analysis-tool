"""Halaman Tendon: usulan tendon kantilever, M_kap, letak tendon menurut segmen angkurnya, dan cek ducting."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
from nicegui import ui

from bcat.project import edit
from bcat.project.model import (DECK_END, SGCW, CantileverTendon, MainPier, Project, SpanTendon, Stressing, segment_index,
                                segment_name)
from bcat.segmentation.issues import num
from bcat.segmentation.layout import TOL
from bcat.tendon.duct_check import DuctIssue
from bcat.tendon.plan import DeckTendon, anchor_names, keep_stressing, path_length, unanchored
from bcat.tendon.propose import Arrangement, Proposal, rearrange, shift_top_tendons
from bcat.tendon.propose_bottom import BottomProposal, bottom_count, propose_bottom, use_bottom
from bcat.ui import charts, drawings, files, shell
from bcat.ui import components as c
from bcat.ui.pages.layout import legend
from bcat.ui.state import SESSION, get_path

SLABS = {"bottom": "Bawah", "top": "Atas"}
SHOWN = 12                        # temuan ducting yang langsung terlihat
END_NAME = "Ujung dek"
STRESSING: dict[Stressing, str] = {"both": "Keduanya", "start": "Awal", "end": "Akhir"}
#: Ujung tarik semua tendon sekaligus: tulisan, lalu yang bernomor ganjil dan genap.
PATTERNS: tuple[tuple[str, Stressing, Stressing], ...] = (
    ("Semua dari kedua ujung", "both", "both"), ("Semua dari ujung awal", "start", "start"), ("Semua dari ujung akhir", "end", "end"),
    ("Ganjil dari awal, genap dari akhir", "start", "end"), ("Ganjil dari akhir, genap dari awal", "end", "start"))


# --- bagian yang dipilih ----------------------------------------------------------------

def _scopes() -> dict[str, str]:
    """``p1`` = pier utama di indeks 1, ``s0`` = bentang pertama."""
    p = SESSION.project
    out = {f"p{i}": pier.id for i, pier in enumerate(p.piers) if isinstance(pier, MainPier)}
    return out | {f"s{i}": f"S{i + 1:02d}" for i in range(len(p.spans))} if out else {}


def _rows_path(scope: str) -> str:
    i = scope[1:]
    return f"piers.{i}.cantilever" if scope[0] == "p" else f"spans.{i}.tendons"


def _label(scope: str, i: int) -> str:
    """Nama pasangan di baris ``i``, sama dengan :attr:`DeckTendon.label`."""
    rows, k = get_path(SESSION.project, _rows_path(scope)), int(scope[1:])
    if scope[0] == "p":
        return f"{SESSION.project.piers[k].id} T{i + 1:02d} {rows[i].segment}"
    count = sum(r.slab == rows[i].slab for r in rows[:i + 1])
    return f"S{k + 1:02d} {'B' if rows[i].slab == 'bottom' else 'T'}{count:02d}"


def _shown(scope: str) -> list[DeckTendon]:
    labels = {_label(scope, i) for i in range(len(get_path(SESSION.project, _rows_path(scope))))}
    return [t for t in SESSION.results.tendons.tendons if t.label in labels]


def _region(scope: str) -> tuple[float, float]:
    """Stasiun yang digambar: kedua lengan satu pier, atau satu bentang."""
    p, layout, k = SESSION.project, SESSION.results.layout, int(scope[1:])
    if scope[0] == "p":
        pier = p.piers[k]
        arm = layout.arms.get(k, pier.arm_length)
        return pier.station - arm, pier.station + arm
    return (max(p.piers[k].station, layout.deck_start) if isinstance(p.piers[k], MainPier) else layout.deck_start,
            p.piers[k + 1].station if isinstance(p.piers[k + 1], MainPier) else layout.deck_end)


# --- gambar dan cek -----------------------------------------------------------------------

def _drawing(scope: str, show: Callable[[DuctIssue], None]) -> None:
    """``show`` menampilkan satu temuan dari dekat, saat tandanya di gambar diklik."""
    r = SESSION.results
    if not r.layout.ready:
        ui.label("Kantilevernya belum dibagi menjadi segmen. Lihat halaman Segmentasi." if r.layout.ok
                 else "Tata letak belum benar. Lihat halaman Tata Letak.").classes("teks-sub")
        return
    shown = _shown(scope)
    kinds = [k for k in drawings.TENDON_NAME if any(t.kind == k for t in shown)]
    region, clashes = _region(scope), r.clashes
    c.drawing(drawings.tendon_layout(r.sections, r.tendons.tendons, r.paths, r.surface, region,
                                     {t.label for t in shown}, _zone(scope), clashes), f"Letak tendon {_name(scope)}").on(
        "click", lambda e: show(clashes[int(e.args) - 1]),
        js_handler="(e) => { const g = e.target.closest('[data-temuan]'); if (g) emit(g.dataset.temuan); }")
    with ui.row().classes("items-center gap-4"):
        legend([*((drawings.TENDON_NAME[k], drawings.TENDON_COLOR[k]) for k in kinds), ("Web", drawings.WEB_FILL)])
        if kinds:
            ui.label("Garis tipis: tendon lain di daerah ini." + (" Garis putus merah: batas flens untuk ducting."
                                                                  if _zone(scope) else "")).classes("teks-bantu")
        if any(region[0] - TOL <= i.station <= region[1] + TOL for i in clashes):
            ui.label("Lingkaran bernomor: temuan di Cek ducting. Klik untuk melihatnya dari dekat.").classes("teks-bantu")


def _name(scope: str) -> str:
    """Nama bagian yang dipilih: P2 atau S01."""
    i = int(scope[1:])
    return SESSION.project.piers[i].id if scope[0] == "p" else f"S{i + 1:02d}"


def _schematic(scope: str) -> None:
    r = SESSION.results
    if not r.tendons.tendons:
        ui.label("Belum ada tendon.").classes("teks-sub")
        return
    with ui.element("div").classes("gambar-lebar"):
        c.drawing(drawings.tendon_schematic(SESSION.project, r.sections, r.tendons.tendons,
                                            {t.label for t in _shown(scope)}), f"Skematik tendon {_name(scope)}")
    with ui.row().classes("items-center gap-4"):
        legend([(drawings.TENDON_NAME[k], drawings.TENDON_COLOR[k]) for k in drawings.TENDON_NAME
                if any(t.kind == k for t in r.tendons.tendons)])
        ui.label("Segitiga: ujung yang ditarik. Garis tegak saja: ujung mati.").classes("teks-bantu")


def _zone(scope: str) -> tuple[float, float] | None:
    """Bagian pelat atas untuk ducting kantilever menurut Usulan otomatis."""
    return SESSION.results.tendon_proposal(SESSION.project.piers[int(scope[1:])].id).zone if scope[0] == "p" else None


def _findings(state: dict[str, Any], show: Callable[[DuctIssue], None]) -> None:
    """Daftar temuan bernomor, dan yang dipilih digambar dari dekat di sebelahnya."""
    r = SESSION.results
    if not r.tendons.tendons and not r.tendons.issues:
        ui.label("Belum ada tendon.").classes("teks-sub")
        return
    clashes = r.clashes
    if others := [*r.tendons.issues, *(i for i in r.duct_issues if not isinstance(i, DuctIssue))]:
        c.issue_list(others)
    elif not clashes:
        c.issue_list([], "Tidak ada ducting yang bertabrakan atau terlalu dekat ke muka beton.")
    if not clashes:
        return
    chosen = next((i for i in clashes if i.where == state.get("temuan")), clashes[0])

    def row(number: int, issue: DuctIssue) -> None:
        wrong = issue.level == "error"
        with ui.item(on_click=lambda: show(issue)).props("clickable dense").classes(
                "nav-item" + (" nav-aktif" if issue is chosen else "")).mark(f"temuan-{number}"):
            with ui.item_section().props("avatar"):
                ui.label(str(number)).classes("nomor-temuan").style(
                    f"border-color:{drawings.LEVEL_COLOR[issue.level]}").props(
                        f'aria-label="{"Kesalahan" if wrong else "Peringatan"} {number}"')
            with ui.item_section():
                c.rich(f"{issue.where}: {issue.message}", "text-sm")

    with c.columns() as (left, right):
        with left, ui.list().classes("w-full"):
            for n, issue in enumerate(clashes[:SHOWN], 1):
                row(n, issue)
            if len(clashes) > SHOWN:
                with ui.expansion(f"{len(clashes) - SHOWN} temuan lain", value=chosen in clashes[SHOWN:]).props(
                        "dense").classes("w-full text-sm"):
                    for n, issue in enumerate(clashes[SHOWN:], SHOWN + 1):
                        row(n, issue)
        with right:
            section = r.sections.at(chosen.station, chosen.side)
            c.drawing(drawings.duct_detail(section, chosen, r.tendons.tendons, r.paths,
                                           SESSION.project.materials.tendon.duct),
                      f"Temuan ducting {chosen.where} di stasiun {num(chosen.station, 2)}")
            side = next(t.side for t in r.tendons.tendons if t.name == chosen.tendons[0])
            ui.label(f"Temuan {clashes.index(chosen) + 1} dari dekat: potongan di stasiun {num(chosen.station, 2)}, sisi "
                     f"{'kiri' if side == 'L' else 'kanan'}, menurut skala.").classes("teks-bantu")


def _totals() -> None:
    r, m = SESSION.results, SESSION.project.materials
    lengths = [path_length(p) for p in r.paths.values()]
    weight = sum(lengths) * m.tendon.strands * m.strand.area * 1e-6 * 7850 / 1000
    with ui.row().classes("gap-x-8 gap-y-3"):
        c.metric("Tendon", str(len(lengths)), "kiri dan kanan")
        c.metric("Panjang tendon", f"{c.show(sum(lengths), 0)} m", "antara kedua angkur")
        c.metric("Berat strand", f"{c.show(weight, 1)} t", "7.850 kg/m³")


def _rules() -> None:
    with c.card("Batas ducting", "rule"):
        with c.fields(150):
            c.number("Diameter duct", "materials.tendon.duct", unit="m")
            c.number("Selimut ke tepi duct", "ducts.cover", unit="m")
            c.number("Jarak bersih", "ducts.spacing", unit="m", hint="Antara dua ducting")
        ui.label("Selimut diperiksa di bagian lurus. Di segmen angkur tendon masuk ke blister, jadi di sana "
                 "hanya jarak antar-ducting yang diperiksa.").classes("teks-bantu")
        c.live(_totals)


def _section(state: dict[str, Any], scope: str) -> Callable[[float], None]:
    """Ducting di satu stasiun; bawaannya as pier atau tengah bentang. Hasilnya fungsi untuk
    pindah ke stasiun lain."""
    region = _region(scope)
    place = state.setdefault("stasiun", {})
    place.setdefault(scope, round(sum(region) / 2, 3))

    def pick(e: Any) -> None:
        try:
            value = c.parse_number(e.value)
            if not SESSION.results.layout.deck_start <= value <= SESSION.results.layout.deck_end:
                raise ValueError
        except ValueError:
            layout = SESSION.results.layout
            box.error = f"{num(layout.deck_start)}–{num(layout.deck_end)}"
            return
        box.error = None
        place[scope] = value
        draw()

    def content() -> None:
        r, station = SESSION.results, place[scope]
        if not r.layout.ready or not r.layout.deck_start <= station <= r.layout.deck_end:
            ui.label("Stasiun ini tidak berada di dek.").classes("teks-sub")
            return
        block = next(b for b in r.layout.blocks if b.start - TOL <= station <= b.end + TOL)
        labels = {t.name: t.label for t in r.tendons.tendons}
        clash = {labels[name]: drawings.LEVEL_COLOR[i.level] for i in reversed(r.clashes)
                 if abs(i.station - station) < 0.01 for name in i.tendons}
        ui.label(f"{block.name}, {_count(station)} tendon di kedua web. Yang digambar sisi kiri; angkanya nomor tendon."
                 + (" Garis putus merah: batas flens untuk ducting." if _zone(scope) and region[0] <= station <= region[1]
                    else "") + (" Lingkaran merah atau kuning: yang punya temuan di stasiun ini." if clash else "")).classes(
                        "teks-bantu")
        c.drawing(drawings.duct_section(r.sections.at(station), station, r.tendons.tendons, r.paths,
                                        SESSION.project.materials.tendon.duct,
                                        _zone(scope) if region[0] <= station <= region[1] else None, clash),
                  f"Letak ducting di stasiun {num(station, 2)}")
        legend([(drawings.TENDON_NAME[k], drawings.TENDON_COLOR[k]) for k in drawings.TENDON_NAME])

    box = ui.input("Stasiun", value=c.format_number(place[scope]), suffix="m").props(
        "debounce=350 inputmode=decimal autocomplete=off").classes("w-36").mark("stasiun-tendon")
    box.without_auto_validation()
    box.on_value_change(pick)
    draw = c.live(content)
    return lambda station: box.set_value(c.format_number(round(station, 3)))


def _count(station: float) -> int:
    return sum(t.start - TOL <= station <= t.end + TOL for t in SESSION.results.tendons.tendons)


# --- usulan otomatis ----------------------------------------------------------------------

def _proposal_rules(pier: int) -> None:
    def force() -> str:
        p = SESSION.project
        return (f"Gaya efektif satu tendon {p.materials.tendon.name}: {c.show(p.tendon_force, 0)} kN "
                f"({p.materials.tendon.strands} × {num(p.materials.strand.area)} mm² × "
                f"{num(p.prestress.fpe_ratio * 100)}% × {num(p.materials.strand.fpu)} MPa). "
                "Tipe tendon dan strand diisi di halaman Material.")

    def count() -> str:
        r = SESSION.project.tendon_rules
        low, high = r.pairs_min, r.pairs_max
        each = (f"{2 * low} tendon ({low} per web)" if low == high else f"{2 * low}–{2 * high} tendon ({low}–{high} per web)")
        return (f"Per web = di satu web box. Box punya dua web, jadi di setiap segmen diangkur {each}, dan di SGPT "
                f"{2 * r.root_pairs} tendon ({r.root_pairs} per web). Setiap tendon diangkur di segmen yang sama "
                "di kedua lengan.")

    def zone() -> str:
        p, r = SESSION.project, SESSION.results
        found = r.tendon_proposal(p.piers[pier].id).zone
        if found is None:
            return "Baris pertama diisi lebih dulu. Yang tidak cukup masuk baris berikutnya."
        edge = float(r.sections.builder.base_section().outer[:, 0].max())
        return (f"Ducting mengisi y {num(found[0], 2)}–{num(found[1], 2)} m dari as box; ujung flens di {num(edge, 2)} m. "
                "Baris pertama diisi lebih dulu. Yang tidak cukup masuk baris berikutnya, mulai dari tendon terpendek.")

    c.section_title("Syarat kekuatan")
    with c.fields(175):
        c.number("M_kap / M minimum", "tendon_rules.reserve",
                 hint="Ruang untuk beban mati tambahan, beban hidup, dan rangkak, yang belum dihitung di sini. "
                      "1,15 dari proyek contoh, bukan dari peraturan")
        c.number("f_pe / f_pu", "prestress.fpe_ratio", unit="%", factor=100)
        c.number("Batas tarik", "prestress.tension_limit", unit="MPa", optional=True, empty=f"{num(SESSION.project.early_tension, 2)} (otomatis)",
                 hint="Kosong = 0,25 √f'ci, batas saat tendon baru ditarik (AASHTO Ps. 5.9.2.3.1). 0 = tanpa tarik. Selama siklus "
                      "segmen, serat bawah selalu dibatasi 0,25 √f'ci")
        c.number("Batas tekan", "prestress.compression_limit", unit="MPa", optional=True, empty="tidak dicek",
                 hint="Ditulis positif. Kosong = tekan tidak diperiksa")
    c.live_label(force, "teks-bantu")
    c.section_title("Jumlah tendon di setiap web")
    with c.fields(175):
        c.number("Minimum per segmen", "tendon_rules.pairs_min", unit="per web", integer=True,
                 hint="1 per web = 2 tendon per segmen, satu di web kiri dan satu di web kanan")
        c.number("Maksimum per segmen", "tendon_rules.pairs_max", unit="per web", integer=True,
                 hint="2 per web = 4 tendon per segmen")
        c.number("Di SGPT", "tendon_rules.root_pairs", unit="per web", integer=True,
                 hint="Ditumpuk di dalam web")
    c.live_label(count, "teks-bantu")
    c.section_title("Letak ducting")
    with c.fields(175):
        c.number("Jarak antar-ducting", "tendon_rules.pitch", unit="m", optional=True, empty="otomatis",
                 hint="Mendatar dalam satu baris, as ke as. Kosong = 0,20 m, lalu dirapatkan bila perlu")
        c.number("Jarak antar-baris", "tendon_rules.row_pitch", unit="m", optional=True, empty="otomatis",
                 hint="Tegak, as ke as. Kosong = serapat yang diizinkan Batas ducting")
        c.number("Flens luar untuk ducting", "tendon_rules.outer_width", unit="m", optional=True, empty="semua",
                 hint="Lebarnya dari muka luar web ke arah ujung flens, sampai tepi ducting terluar. Kosong = sampai "
                      "ujung flens")
        c.number("Flens dalam untuk ducting", "tendon_rules.inner_width", unit="m", optional=True, empty="semua",
                 hint="Lebarnya dari muka dalam web ke arah as box, sampai tepi ducting terjauh. Kosong = sampai as box")
        c.number("Muka web ke as ducting", "tendon_rules.web_gap", unit="m", hint="Ducting yang terdekat")
        c.number("Kedalaman baris pertama", "tendon_rules.depth", unit="m", hint="As ducting dari muka atas dek")
    c.live(lambda: _guide(pier), "w-full gap-1")
    c.live_label(zone, "teks-bantu")
    c.section_title("Letak angkur")
    c.live(lambda: _anchor_picture(pier), "w-full gap-1")
    with c.fields(200):
        c.choice("Jumlah angkur per web", "tendon_rules.anchor_places", {2: "2, luar dan dalam", 1: "1, satu sisi web"},
                 hint="Banyaknya letak angkur yang berbeda di setiap web")
        c.choice("Tendon ganjil ke", "tendon_rules.odd_side", {"outer": "Angkur 1, luar web", "inner": "Angkur 2, dalam web"},
                 hint="Yang genap ke angkur lainnya. Dengan 1 angkur, semua tendon ke sini. Ductingnya di sisi web yang sama")
    with c.fields(200):
        for number, side, where in ((1, "outer", "luar"), (2, "inner", "dalam")):
            c.number(f"Angkur {number}, dari muka web", f"tendon_rules.{side}_anchor_gap", unit="m", optional=True, empty="otomatis",
                     hint=f"Mendatar, dari muka {where} web ke as angkur. Kosong = di ducting yang terdekat ke web")
            c.number(f"Angkur {number}, kedalaman", f"tendon_rules.{side}_anchor_depth", unit="m",
                     hint="Dari muka atas dek ke as angkur. Tendon baris bawah diangkur sedalam barisnya bila barisnya lebih dalam")


def _anchor_picture(pier: int) -> None:
    """Letak kedua angkur di pier ini, dan tendon usulan yang memakainya."""
    p, r = SESSION.project, SESSION.results
    data, found = p.piers[pier], r.tendon_proposal(p.piers[pier].id)
    if found.zone is None:
        return
    section = r.sections.builder.flat(r.sections.at(data.station).dims)
    with ui.element("div").classes("gambar-lebar"):
        c.drawing(drawings.anchor_guide(section, p.tendon_rules, p.materials.tendon.duct, found.chosen.tendons if found.chosen else ()),
                  f"Letak angkur tendon kantilever {data.id}")
    legend([("Angkur", "color-mix(in srgb, var(--seri-2) 35%, var(--beton))"),
            ("Ducting usulan", "color-mix(in srgb, var(--seri-1) 25%, var(--beton))")])
    ui.label("Web kiri, dilihat di ujung segmen, menurut skala. Web kanan cerminannya. Tendon di SGPT diangkur di dalam web.").classes("teks-bantu")


def _guide(pier: int) -> None:
    """Gambar arti isian Letak ducting, dari penampang di pier ini."""
    p, r = SESSION.project, SESSION.results
    data, found = p.piers[pier], r.tendon_proposal(p.piers[pier].id)
    if found.zone is None:
        return
    section = r.sections.builder.flat(r.sections.at(data.station).dims)
    with ui.element("div").classes("gambar-lebar"):
        c.drawing(drawings.duct_guide(section, p.tendon_rules, p.materials.tendon.duct, found.zone, found.places,
                                      found.chosen.tendons if found.chosen else ()), f"Letak ducting tendon kantilever {data.id}")
    legend([("Flens untuk ducting", "color-mix(in srgb, var(--seri-1) 25%, var(--beton))"),
            ("Ducting usulan", "var(--seri-1)"), ("Tempat yang masih kosong", "var(--permukaan)")])
    ui.label(f"Separuh kiri penampang di {data.id}, menurut skala. Ukurannya mengikuti isian di atas.").classes("teks-bantu")
    _blocked(data.id)


def _blocked(pier_id: str) -> None:
    """Kenapa baris atas masih punya tempat kosong, dan tombol yang membebaskannya."""
    found = SESSION.results.blocking(pier_id)
    if found is None:
        if thin := SESSION.results.tendon_proposal(pier_id).thin:
            ui.label(f"Tempat kosong di baris atas hanya cukup tebal sampai {thin}, jadi tidak bisa dipakai tendon yang "
                     "lebih panjang. Tendon pendek tetap di dekat web supaya angkurnya tidak bersilangan.").classes("teks-bantu")
        return
    names, (low, high) = " dan ".join(found.names), found.y
    where = f"y {num(low, 2)} m" if high - low < TOL else f"y {num(low, 2)}–{num(high, 2)} m"
    text = (f"Baris atas belum bisa penuh karena terhalang tendon atas bentang {names} di {where}, mulai {found.first}. "
            "Tendon kantilever yang lebih panjang tidak bisa menyeberanginya untuk diangkur di dekat web. ")
    if found.shift is None:
        text += "Pindahkan tendon itu di tab bentangnya, atau perlebar flens luar."
    else:
        text += (f"Bila digeser {num(found.shift, 2)} m ke arah as box, bersama angkurnya, baris atas berisi {found.then} "
                 f"tendon per web, sekarang {found.now}.")
    with ui.row().classes("w-full items-center gap-3 no-wrap py-1"):
        ui.icon("warning", color="warning", size="xs").props('role=img aria-label="Peringatan"')
        ui.label(text).classes("text-sm flex-1 min-w-0")
        if found.shift is not None:
            c.button("Geser tendon bentang", "swap_horiz", lambda: c.attempt(
                lambda p: shift_top_tendons(p, pier_id, found.shift),
                f"{names} digeser {num(found.shift, 2)} m. Usulan disusun ulang.")).props("dense").mark("geser-bentang")


def _use(pier: int, found: Arrangement, small: bool = False) -> None:
    data = SESSION.project.piers[pier]
    wanted = keep_stressing(data.cantilever, found.tendons)       # ujung tarik yang sudah dipilih tidak ikut berubah
    if data.cantilever == wanted:
        ui.label("Dipakai").classes("teks-sub")
        return

    def change(p: Project) -> None:
        p.piers[pier].cantilever = wanted

    def use() -> None:
        c.attempt(change, f"Tendon kantilever {data.id} diganti")

    button = ui.button("Pakai", on_click=use).props("flat dense no-caps no-wrap padding='0 4px'") if small else (
        c.button("Pakai", "check", use).props("dense"))
    button.mark("pakai-tendon" if not small else f"pakai-{found.total}")


def _proposal(pier: int) -> None:
    found = SESSION.results.tendon_proposal(SESSION.project.piers[pier].id)
    if found.chosen is None:
        with ui.row().classes("items-start gap-2 no-wrap"):
            ui.icon("cancel", color="negative", size="xs").classes("mt-0.5")
            c.rich(found.failure, "text-sm")
    else:
        best, w = found.chosen, found.chosen.weakest
        with ui.row().classes("w-full items-center gap-3 no-wrap py-1"):
            with ui.column().classes("flex-1 gap-0 min-w-0"):
                ui.label(f"{best.total} tendon per web, {2 * best.total} tendon di kedua web").classes(
                    "text-sm font-medium angka")
                c.rich(f"M_kap/M terkecil {num(w.reserve, 2)} di {w.name} saat {w.stage}. Ducting berjarak "
                       f"{num(best.pitch)} m dalam {best.rows} baris, semuanya muat.", "teks-bantu")
                if best.notes:
                    ui.label(f"Di luar pola: {'; '.join(best.notes)}.").classes("teks-bantu")
            _use(pier, best)
    if found.trials:
        _trials(pier, found)
    if found.needs:
        _steps(found)


def _trials(pier: int, found: Proposal) -> None:
    """Jumlah di sekitar yang disarankan, supaya untung-ruginya terlihat."""
    c.section_title("Jumlah yang dicoba")
    with c.table(["Tendon|per web", "Tendon|kedua web", "<Per web di SGPT, SG01, SG02, ...", "M_kap/M terkecil",
                  "<Letaknya", "Tarik atas terbesar|MPa", "Berat strand|t", "Jarak ducting|m", "Baris", ""]):
        for trial in found.trials:
            w = trial.weakest
            with ui.element("tr").classes("terpilih" if trial is found.chosen else ""):
                cells = [str(trial.total), str(2 * trial.total), " ".join(map(str, trial.pairs))]
                if w:
                    cells += [c.show(w.reserve, 2), f"{w.name}, {w.stage}",
                              c.show(max(j.top_tension.value for j in trial.joints), 2)]
                else:
                    cells += ["-", f"{', '.join(trial.missing)} tidak mendapat tempat", "-"]
                cells += [c.show(trial.weight, 1), c.show(trial.pitch, 2), str(trial.rows)]
                short = w is not None and w.reserve < 1 - 1e-9
                for k, text in enumerate(cells):
                    with c.cell("kiri" if k in (0, 2, 4) else "salah" if k == 3 and short else ""):
                        ui.label(text)
                with c.cell():
                    if trial is found.chosen:
                        ui.label("Disarankan")
                    elif trial.fits:
                        _use(pier, trial, small=True)
    c.rich("Untuk setiap jumlah tendon ditampilkan pembagian yang M_kap/M terkecilnya paling besar, lalu yang "
           "tendonnya paling pendek.", "teks-bantu")


def _steps(found: Proposal) -> None:
    state, goal = c.view_state("tendon"), SESSION.project.tendon_rules.reserve
    with ui.expansion("Langkah hitungan jumlah tendon", icon="functions", value=state.get("langkah", False),
                      on_value_change=lambda e: state.update(langkah=e.value)).classes("w-full").props(
                          "dense header-class='px-0'").mark("langkah-tendon"):
        c.rich(f"Gaya perlu P = ({num(goal)} M − f_t I/c_t) / (c_t − d_p + I/(A c_t)), lalu dibagi gaya dua tendon, satu di setiap web. "
               "Setiap baris adalah tahap yang paling dekat ke batasnya; tendon segmen yang sedang dicor belum "
               "bekerja.", "teks-bantu")
        c.plain_table(["Potongan", "Tahap", "M|kNm", "d_p|m", "P perlu|kN", "Perlu|per web", "Bekerja|per web"],
                      [[n.name, n.stage, c.show(n.moment, 0), c.show(n.depth, 3), c.show(n.force, 0), str(n.pairs),
                        str(n.given)] for n in found.needs], left=2)


# --- M_kap -------------------------------------------------------------------------------------

def _capacity(pier: int) -> None:
    data, r = SESSION.project.piers[pier], SESSION.results
    found, limits = r.capacity(data.id), SESSION.project.limits
    if not found.joints:
        if found.issues:
            c.issue_list(found.issues)
        else:
            ui.label("Menunggu segmentasi.").classes("teks-sub")
        return
    if missing := unanchored(data):
        c.issue_list(missing)
    c.issue_list(found.issues, "M_kap melebihi momen di semua potongan dan semua tahap.")
    c.chart(charts.capacity_chart(r.arm(data.id).rows, found.joints, shell.dark()), f"Kapasitas momen kantilever {data.id}", "h-72")
    joints, fc = found.joints, limits.compression_limit

    def wrong(row: int, column: int) -> bool:
        j = joints[row]
        if column in (6, 7):
            return j.reserve < 1 - 1e-9
        if column == 8:
            return j.top_tension.value > limits.tension_limit + 1e-6
        return column == 9 and fc is not None and -j.bottom_compression.value > fc + 1e-6

    c.plain_table(["Potongan", "Tahap yang menentukan", "Tendon baru|kedua web", "Tendon lewat|kedua web", "d_p|m", "M|kNm", "M_kap|kNm",
                   "M_kap / M", "Serat atas|MPa", "Serat bawah|MPa"],
                  [["SGPT" if j.index == 0 else j.name, j.stage, str(j.anchored), str(j.passing), c.show(j.depth, 3),
                    c.show(j.moment, 0), c.show(j.capacity, 0), c.show(j.reserve, 2), c.show(j.top_tension.value, 2),
                    c.show(j.bottom_compression.value, 2)] for j in joints], left=2, wrong=wrong)
    ui.label("Serat atas = tegangan paling tarik, serat bawah = paling tekan, di semua tahap. Tarik positif.").classes(
        "teks-bantu")


# --- usulan tendon bawah --------------------------------------------------------------------

def _middle_spans(span: int) -> list[int]:
    """Bentang tengah lain, yang kedua ujungnya kantilever."""
    piers = SESSION.project.piers
    middle = [i for i in range(len(piers) - 1) if isinstance(piers[i], MainPier) and isinstance(piers[i + 1], MainPier)]
    return [i for i in middle if i != span] if span in middle else []


def _bottom_rules(span: int) -> None:
    p = SESSION.project
    arms = [len(x.segments) for x in p.piers[span:span + 2] if isinstance(x, MainPier)]
    last = min(arms, default=0)
    names = {None: f"Otomatis ({segment_name(max(last - 1, 1))})"} | {k: segment_name(k) for k in range(last, 0, -1)}

    def write(q: Project, value: int | None) -> None:
        q.spans[span].bottom_count = value
    with c.fields(200):
        c.number("Jumlah per web", None, unit="per web", integer=True, optional=True, empty="isi jumlahnya",
                 read=lambda q: bottom_count(q, span) or None, write=write,
                 hint="Tendon bawah di satu web. Jumlah di kedua web dua kalinya. Kosong = sebanyak di tabel").mark("jumlah-bawah")
        c.choice("Maks. per segmen", "bottom_rules.per_segment", {None: "Otomatis", 1: "1 per web", 2: "2 per web"},
                 hint="Otomatis = 1 selama semua angkurnya di luar seperlima lengan yang terdekat ke pier, selebihnya 2")
        c.choice("Segmen angkur pertama", f"spans.{span}.bottom_first", names, hint="Tendon terpendek. Berikutnya makin panjang ke arah pier")
    c.section_title("Letak ducting dan angkur")
    c.live(lambda: _bottom_picture(span), "w-full gap-1")
    with c.fields(200):
        c.number("Jarak antar-ducting", "bottom_rules.pitch", unit="m", optional=True, empty="otomatis",
                 hint="Mendatar, as ke as. Kosong = 0,20 m, lalu dirapatkan bila perlu")
        c.number("Tinggi ducting", "bottom_rules.height", unit="m", hint="Dari sisi bawah box ke as ducting baris terbawah")
        c.number("Muka web ke as ducting", "bottom_rules.web_gap", unit="m", hint="Ducting yang terdekat")
    with c.fields(200):
        for number, name in ((1, "first"), (2, "second")):
            where = "ke as angkur. Kosong = 0,30 m" if number == 1 else "ke as angkur. Kosong = 0,50 m dari Angkur 1"
            c.number(f"Angkur {number}, dari muka web", f"bottom_rules.{name}_gap", unit="m", optional=True, empty="otomatis",
                     hint=f"Mendatar, dari muka dalam web {where}" + (". Dipakai bila ada dua tendon di satu segmen" if number == 2 else ""))
            c.number(f"Angkur {number}, tinggi", f"bottom_rules.{name}_height", unit="m", optional=True, empty="otomatis",
                     hint="Dari sisi bawah box ke as angkur. Kosong = 0,20 m di atas pelat bawah, paling rendah 0,75 m")
    ui.label("Letak ini berlaku untuk usulan di semua bentang. Jumlah dan segmen pertamanya sendiri-sendiri.").classes("teks-bantu")


def _bottom_picture(span: int) -> None:
    p, r = SESSION.project, SESSION.results
    found = r.bottom_proposal(span)
    if found.failure:
        return
    first = found.laid[0]
    station, side = (first.straight[0], "before") if first.start != first.straight[0] else (first.straight[1], "after")
    section = r.sections.builder.flat(r.sections.hollow(station, side).dims)
    with ui.element("div").classes("gambar-lebar"):
        c.drawing(drawings.bottom_guide(section, p.bottom_rules, p.materials.tendon.duct, found), f"Letak tendon bawah usulan S{span + 1:02d}")
    legend([("Ducting usulan", "color-mix(in srgb, var(--seri-2) 35%, var(--beton))"),
            ("Angkur", "color-mix(in srgb, var(--seri-1) 30%, var(--beton))")])
    ui.label("Web kiri di segmen angkur tendon terpendek, menurut skala. Web kanan cerminannya. Angka di ducting = nomor tendon.").classes(
        "teks-bantu")
    trial = p.model_copy(update={"spans": [s.model_copy() for s in p.spans]})
    use_bottom(trial, span, found.tendons)
    c.drawing(drawings.tendon_schematic(trial, r.sections, found.laid, {t.label for t in found.laid}, span),
              f"Skematik tendon bawah usulan S{span + 1:02d}")


def _bottom_proposal(span: int) -> None:
    p, found = SESSION.project, SESSION.results.bottom_proposal(span)
    if found.failure:
        with ui.row().classes("items-start gap-2 no-wrap"):
            ui.icon("info" if not bottom_count(p, span) else "cancel", color="primary" if not bottom_count(p, span) else "negative",
                    size="xs").classes("mt-0.5")
            c.rich(found.failure, "text-sm")
        return
    n, ends = len(found.tendons), [(t.start, t.end) for t in (found.tendons[0], found.tendons[-1])]
    where = [" dan ".join(dict.fromkeys(e for e in pair if e != DECK_END)) for pair in ends]
    others = _middle_spans(span)
    with ui.row().classes("w-full items-center gap-3 py-1"):
        with ui.column().classes("flex-1 gap-0 min-w-[260px]"):
            ui.label(f"{n} tendon per web, {2 * n} tendon di kedua web").classes("text-sm font-medium angka")
            ui.label(f"Diangkur di {where[0]}" + (f" sampai {where[1]}" if where[1] != where[0] else "")
                     + f". Ducting berjarak {num(found.pitch)} m dalam {found.rows} baris, semuanya muat dan tanpa temuan ducting.").classes(
                         "teks-bantu")
        trial = p.model_copy(update={"spans": [s.model_copy() for s in p.spans]})
        use_bottom(trial, span, found.tendons)
        if trial.spans[span].tendons == p.spans[span].tendons:
            ui.label("Dipakai").classes("teks-sub")
        else:
            c.button("Pakai", "check", lambda: c.attempt(lambda q: use_bottom(q, span, found.tendons), f"Tendon bawah S{span + 1:02d} diganti")).props(
                "dense").mark("pakai-bawah")
        if others:
            c.button("Pakai di semua bentang tengah", "done_all", lambda: _use_in_all([span, *others], n)).props("dense").tooltip(
                "Jumlah dan segmen angkur pertama yang sama, disusun menurut segmen setiap bentang").mark("pakai-bawah-semua")


def _use_in_all(spans: list[int], count: int) -> None:
    first = SESSION.project.spans[spans[0]].bottom_first
    failed: list[str] = []

    def change(q: Project) -> None:
        for i in spans:
            q.spans[i].bottom_count, q.spans[i].bottom_first = count, first
        for i in spans:
            found: BottomProposal = propose_bottom(q, i)
            if found.failure:
                failed.append(f"S{i + 1:02d}: {found.failure}")
            else:
                use_bottom(q, i, found.tendons)
    names = [f"S{i + 1:02d}" for i in sorted(spans)]
    client = ui.context.client
    if c.attempt(change) and client:
        with client:
            ui.notify(f"Tendon bawah {', '.join(names)} diganti." if not failed else "Tidak semua bentang bisa disusun. " + " ".join(failed),
                      position="bottom-right", multi_line=True, timeout=12000 if failed else 5000, type="warning" if failed else None)


# --- tabel ----------------------------------------------------------------------------------

def _anchors(pier: int, current: str) -> dict[str, str]:
    """Pilihan segmen; nama tersimpan yang segmennya sudah dihapus tetap terlihat."""
    names = anchor_names(SESSION.project, pier)
    return {n: n for n in names} | ({} if current in names else {current: f"{current} (tidak ada)"})


def _end_choice(path: str, name: str, pier: int, row: SpanTendon) -> ui.select:
    current = getattr(row, name)
    if isinstance(SESSION.project.piers[pier], MainPier):
        options = _anchors(pier, current)
        options = {k: (END_NAME if k == DECK_END else v) for k, v in options.items()}
    else:
        parts = len(SESSION.project.spans[0 if pier == 0 else -1].sgcw_cast)
        options = {DECK_END: END_NAME} | {n: n for n in (f"{SGCW}{k:02d}" for k in range(1, parts + 2 if parts else 0))}
        options |= {} if current in options else {current: f"{current} (tidak ada)"}

    def write(p: Project, value: str) -> None:
        t = get_path(p, path)
        if DECK_END not in (value, t.end if name == "start" else t.start):
            t.offset = 0.0                        # hanya berlaku di ujung dek
        setattr(t, name, value)
    return c.choice("", None, options, hint="Segmen angkur", read=lambda p: getattr(get_path(p, path), name), write=write).classes(
        "w-24" if DECK_END in options else "w-20").mark(f"{path}.{name}")


def _table(scope: str) -> None:
    rows_path, k, cantilever = _rows_path(scope), int(scope[1:]), scope[0] == "p"
    rows = get_path(SESSION.project, rows_path)
    if not rows:
        ui.label("Belum ada tendon di sini.").classes("teks-sub")
        return
    side = not cantilever and not all(isinstance(p, MainPier) for p in SESSION.project.piers[k:k + 2])
    where = ["<Segmen angkur"] if cantilever else ["<Pelat", "<Awal", "<Akhir", *(["Dari ujung dek|m"] if side else [])]
    deep = "Kedalaman" if cantilever else "z"
    with ui.element("div").classes("w-full rapat tabel-tendon"), c.table(
            ["Tendon", *where, "y ducting|m", f"{deep} ducting|m", "y angkur|m", f"{deep} angkur|m", "Radius|m", "<Ditarik dari", "Panjang|m", ""]):
        for i, row in enumerate(rows):
            path = f"{rows_path}.{i}"
            with ui.element("tr"):
                with c.cell("kiri"):
                    c.live_label(lambda i=i: _label(scope, i).split()[1], "font-medium")
                if cantilever:
                    with c.cell("kiri"):
                        c.choice("", f"{path}.segment", _anchors(k, row.segment), hint="Segmen angkur").classes("w-32")
                else:
                    with c.cell("kiri"):
                        c.choice("", f"{path}.slab", SLABS, hint="Pelat").classes("w-20")
                    for name, pier in (("start", k), ("end", k + 1)):
                        with c.cell("kiri"):
                            field = _end_choice(path, name, pier, row)
                        if not isinstance(SESSION.project.piers[pier], MainPier):
                            edge = field
                    if side:
                        with c.cell():
                            c.number(path=f"{path}.offset", hint="Jarak angkur dari ujung dek. Hanya untuk tendon yang berujung di "
                                     "ujung dek").classes("w-14").bind_enabled_from(edge, "value", lambda v: v == DECK_END)
                for name, hint in (("y", "y ducting"), ("z", "z ducting"), ("anchor_y", "y angkur"),
                                   ("anchor_z", "z angkur"), ("radius", "Radius")):
                    optional = name.startswith("anchor")
                    with c.cell():
                        c.number(path=f"{path}.{name}", optional=optional, empty="sama" if optional else "",
                                 hint=hint).classes("w-14" if side else "w-16")
                with c.cell("kiri"):
                    c.choice("", f"{path}.stressing", STRESSING, hint="Awal = ujung di stasiun yang lebih kecil").classes("w-24")
                with c.cell():
                    c.live_label(lambda i=i: _length(scope, i))
                with c.cell():
                    c.small_button("delete", f"Hapus tendon baris {i + 1}", lambda i=i: c.attempt(
                        lambda p: get_path(p, rows_path).pop(i)))


def _length(scope: str, i: int) -> str:
    try:
        label = _label(scope, i)
    except LookupError:                           # barisnya baru dihapus; tabel segera digambar ulang
        return "-"
    r = SESSION.results
    found = next((t for t in r.tendons.tendons if t.label == label), None)
    path: np.ndarray | None = r.paths.get(found.name) if found else None
    return "-" if path is None else c.show(path_length(path), 2)


def _add(scope: str) -> None:
    k = int(scope[1:])

    def toward(name: str, step: int, count: int) -> str:
        return name if name == DECK_END or name.startswith(SGCW) else segment_name(min(max(segment_index(name) + step, 0), count))

    def change(p: Project) -> None:
        rows = get_path(p, _rows_path(scope))
        if scope[0] == "p":
            count = len(p.piers[k].segments)
            rows.append(rows[-1].model_copy(update=dict(segment=toward(rows[-1].segment, 1, count)))
                        if rows else CantileverTendon(segment="SGPT", y=2.0, z=0.15))
            return
        counts = [len(x.segments) if isinstance(x, MainPier) else None for x in p.piers[k:k + 2]]
        if rows:                                  # tendon berikutnya lebih panjang satu segmen
            last = rows[-1]
            rows.append(last.model_copy(update={name: toward(getattr(last, name), -1, n or 0)
                                                for name, n in zip(("start", "end"), counts)}))
        else:
            start, end = (DECK_END if n is None else segment_name(max(n - 1, 0)) for n in counts)
            rows.append(SpanTendon(start=start, end=end, y=2.0, z=0.15))
    c.attempt(change)


def _tools(scope: str) -> None:
    p, k = SESSION.project, int(scope[1:])
    rows = get_path(p, _rows_path(scope))
    c.button("Tendon", "add", lambda: _add(scope)).props("dense").mark("tambah-tendon")
    if rows:
        with c.button("Ditarik dari", "swap_horiz", None).props("dense").tooltip(
                "Ujung tarik semua tendon di tabel ini. Ujung awal = di stasiun yang lebih kecil").mark("tarik-semua"), ui.menu():
            for n, (text, odd, even) in enumerate(PATTERNS):
                ui.menu_item(text, on_click=lambda text=text, odd=odd, even=even: c.attempt(
                    lambda q: edit.set_stressing(get_path(q, _rows_path(scope)), odd, even), text)).mark(f"tarik-{n}")
    if scope[0] == "p":
        if rows:
            def change(q: Project) -> None:
                q.piers[k].cantilever = rearrange(q, q.piers[k].id)
            c.button("Susun ulang ducting", "auto_fix_high", lambda: c.attempt(change, "Letak ducting disusun ulang")).props(
                "dense").tooltip("Segmen angkur dan radius tetap. y dan kedalaman ducting serta angkur disusun lagi "
                                 "menurut Usulan otomatis.").mark("susun-ducting")
        return
    other = edit.mirror_span(p, k)
    if rows and other is not None:
        c.button(f"Cerminkan ke S{other + 1:02d}", "flip", lambda: c.attempt(
            lambda q: edit.mirror_span_tendons(q, k), f"Disalin terbalik ke S{other + 1:02d}")).props(
                "dense").mark("cerminkan")


def _copy(source: str, target: str | None) -> None:
    """Salin tendon kantilever ``source`` ke ``target``, atau ke semua pier utama lain."""
    p = SESSION.project
    last = max(segment_index(t.segment) for t in p.main_pier(source).cantilever)
    short = [x.id for x in SESSION.results.main_piers if x.id != source and target in (None, x.id) and len(x.segments) < last]
    done = f"Tendon {source} disalin ke {target or 'semua pier utama lain'}."
    if short:
        done += f" {', '.join(short)} tidak punya {segment_name(last)}; ubah segmen angkurnya di tabel tendon."
    client = ui.context.client                    # butir menunya ikut terhapus saat halaman digambar ulang
    if not c.attempt(lambda q: edit.copy_cantilever(q, source, target)):
        return
    hit = [x.id for x in SESSION.results.main_piers if x.id != source and target in (None, x.id) and _crossing(x.id)]
    if hit:
        done += (f" Di {' dan '.join(hit)} ada yang bertabrakan dengan tendon atas bentang. Buka tab {hit[0]}, lalu pilih "
                 "Geser tendon bentang atau Susun ulang ducting.")
    with client:
        ui.notify(done, position="bottom-right", multi_line=True, timeout=12000 if hit or short else 5000,
                  type="warning" if hit or short else None)


def _crossing(pier_id: str) -> bool:
    """Ada tendon kantilever pier itu yang bertabrakan dengan tendon atas bentang."""
    r = SESSION.results
    kind = {t.name: (t.kind, t.label.split()[0]) for t in r.tendons.tendons}
    return any(i.level == "error" and ("cantilever", pier_id) in (found := [kind[n] for n in i.tendons])
               and "top" in {k for k, _ in found} for i in r.clashes)


def _copy_menu(pier: int) -> None:
    here = SESSION.project.piers[pier]
    others = [x for x in SESSION.results.main_piers if x.id != here.id]
    ways: list[tuple[str, str, str | None]] = []
    if here.cantilever:
        ways += [(f"{here.id} ke {x.id}", here.id, x.id) for x in others]
        if len(others) > 1:
            ways.append((f"{here.id} ke semua pier lain", here.id, None))
    ways += [(f"{x.id} ke {here.id}", x.id, here.id) for x in others if x.cantilever]
    if not ways:
        return
    with c.button("Salin tendon", "content_copy", None).props("dense").tooltip(
            "Jumlah, segmen angkur, dan letak tendon kantilever. Tendon di pier tujuan diganti.").mark("salin-tendon"):
        with ui.menu():
            for text, source, target in ways:
                ui.menu_item(text, on_click=lambda source=source, target=target: _copy(source, target)).mark(
                    f"salin-{source}-{target or 'semua'}")


def _file_menu() -> None:
    with c.button("Impor / unduh", "import_export", None).props("dense").mark("berkas-tendon"), ui.menu():
        for text, action, mark in (("Impor CSV…", files.import_tendon_csv, "impor-csv"),
                                   ("Unduh CSV", files.save_tendon_csv, "unduh-csv"),
                                   ("Impor dari generator lama…", files.import_tendon_file, "impor-lama")):
            ui.menu_item(text, on_click=action).mark(mark)


def build() -> None:
    c.page_title("Tendon", "Jumlah dan letak menurut segmen angkur, serta momen kapasitasnya", "cable")
    state = c.view_state("tendon")

    @ui.refreshable
    def content() -> None:
        scopes = _scopes()
        with ui.row().classes("items-center gap-3 w-full"):
            if not scopes:
                ui.label("Isi pier dulu di halaman Tata Letak.").classes("teks-sub")
                return
            if state.get("bagian") not in scopes:
                state["bagian"] = next(iter(scopes))
            scope = state["bagian"]

            def pick(e: Any) -> None:
                state["bagian"] = e.value
                content.refresh()

            ui.toggle(scopes, value=scope, on_change=pick).props("no-caps unelevated").mark("bagian-tendon")
            if scope[0] == "p":
                _copy_menu(int(scope[1:]))
            ui.space()
            _file_menu()

        def show(issue: DuctIssue, jump: bool = False) -> None:
            state["temuan"] = issue.where
            draw_findings()
            go(issue.station)
            if jump:
                ui.run_javascript("document.querySelector('.kartu-temuan')?.scrollIntoView({behavior: 'smooth', block: 'center'})")

        with c.card("Letak", "timeline"):
            c.live(lambda: _drawing(scope, lambda issue: show(issue, jump=True)))
        with c.card("Skematik tendon", "view_timeline",
                    "Satu garis = satu tendon di satu web, dari angkur ke angkur. Web kiri dan kanan sama, jadi hanya satu "
                    "yang digambar. Tendon atas di atas girder, tendon bawah di bawahnya."):
            c.live(lambda: _schematic(scope))
        if scope[0] == "p":
            pier = int(scope[1:])
            with c.card("Usulan otomatis", "auto_fix_high",
                        "Jumlah tendon kantilever dari momen setiap tahap, dan letak ductingnya di kedua sisi web."):
                _proposal_rules(pier)
                c.live(lambda: _proposal(pier), "w-full gap-1")
            with c.card("Momen dan M_kap", "show_chart",
                        "Di sisi pier setiap segmen, dengan tendon di tabel bawah, pada tahap yang M_kap/M-nya paling "
                        "kecil."):
                c.live(lambda: _capacity(pier))
        else:
            span = int(scope[1:])
            with c.card("Usulan tendon bawah", "auto_fix_high",
                        "Isi jumlahnya saja. Segmen angkur dan letak ductingnya disusun otomatis, dan hanya tendon bawah bentang ini "
                        "yang diganti."):
                _bottom_rules(span)
                c.live(lambda: _bottom_proposal(span), "w-full gap-1")
        caption = ("Satu baris = satu tendon per web, jadi dua tendon: kiri dan kanan. Tendon berjalan dari ujung segmen angkur di "
                   "DS ke ujung segmen yang sama di US. y dari as box, kedalaman dari muka atas dek."
                   if scope[0] == "p" else
                   "Satu baris = satu tendon per web, jadi dua tendon: kiri dan kanan. y dari as box. z tendon bawah dari sisi "
                   "bawah box, z tendon atas dari muka atas dek.")
        with c.card(f"Tendon {scopes[scope]}", "table_chart", caption) as head:
            with head:
                _tools(scope)
            _table(scope)
            ui.label("Angkur kosong = sama dengan ducting, tendonnya lurus. Belokan ke angkur ada di dalam "
                     "segmen angkur.").classes("teks-bantu")
        _rules()
        with c.card("Cek ducting", "fact_check", "Seluruh jembatan, di tempat terburuk setiap tendon. Nomornya sama dengan "
                    "di gambar Letak. Pilih satu temuan untuk melihatnya dari dekat.", "kartu-temuan"):
            draw_findings = c.live(lambda: _findings(state, show))
        with c.card("Ducting di penampang", "crop_landscape"):
            go = _section(state, scope)

    content()
