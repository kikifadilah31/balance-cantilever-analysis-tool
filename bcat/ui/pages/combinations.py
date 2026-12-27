"""Halaman Kombinasi: faktor beban, kombinasi dasar, target gempa, dan daftar semua kombinasi."""

from __future__ import annotations

import html
import math
from typing import Any, get_args

from nicegui import ui

from bcat.loads.combine import Cell, Combined, Listed, load_label
from bcat.loads.explain import STANDARD
from bcat.project.model import PermanentCode, Project, SeismicTarget
from bcat.segmentation.issues import num, parse_number
from bcat.sni import sni_data
from bcat.ui import components as c
from bcat.ui import files
from bcat.ui.pages.load_tables import WAITING
from bcat.ui.state import SESSION

ROOT = "loads.combinations"
PER_PAGE = 40
SHRINKAGE = {"sni": "0,5 menurut SNI Tabel 21", "effective": "1, inersia efektif (SNI Ps. 6.1)",
             "segmental": "Sama dengan MS (AASHTO segmental)"}
PRESTRESS = {"separate": "Primer dan sekunder terpisah", "total": "Digabung menjadi satu beban PR"}
SUPERIMPOSED = {"general": "Umum", "utilities": "Umum, termasuk utilitas", "supervised": "Khusus, terawasi"}
LIMITS = {True: "Maksimum dan minimum", False: "Maksimum saja"}
DEFORMATION = {False: "Gaya saja", True: "Gaya dan deformasi"}
STRENGTH4 = {False: "Menurut SNI", True: "1,5 (praktik AASHTO)"}
SIGNS = {True: "Bolak-balik, 8 kombinasi per target", False: "Positif saja, 2 kombinasi per target"}
WRAPPING = {"full": "Setiap load case, misalnya C_MS dan C_TB_1", "traffic": "Hanya beban permanen dan lajur D"}
PERIOD = {"layan": "Masa layan, model lengkap", "konstruksi": "Masa konstruksi, kantilever terpanjang"}
EDITION = {"2020": "AASHTO LRFD 2020", "2007": "AASHTO LRFD 2007"}
#: Arti bagian-bagian nama kombinasi masa konstruksi.
BUILDING_TOKENS = (("KA sampai KF", "Kombinasi layan a sampai f"), ("KK1, KK2", "Kekuatan struktur atas, pengaruh maksimum dan minimum"),
                   ("K1_K, K3_K, K5_K", "Kuat I, III, dan V untuk bangunan bawah"), ("EK", "Ekstrem I saat konstruksi"),
                   ("MX, MN", "Faktor beban permanen maksimum, minimum"), ("WP, WN", "Angin ke arah Y positif, Y negatif"),
                   ("STR, PIER, PDS", "Target gempa"),
                   ("X000PN", "Gempa dominan di sumbu X, sudut 0°; tanda komponen dominan positif (P), komponen lainnya negatif (N)"),
                   ("VP, VN", "Gempa vertikal ke bawah, ke atas"),
                   ("C_WC, C_DIFF_WC", "Beton basah segmen terakhir, bagian dari MS dan DIFF. Di KK1 dan KK2 segmen itu masuk sebagai A"))
#: Arti bagian-bagian nama kombinasi.
TOKENS = (("L1, L2, …", "Nomor pola lalu lintas di halaman Pembebanan"), ("MX, MN", "Faktor beban permanen maksimum, minimum"),
          ("TP, TN", "Temperatur naik (EUN_P dan TG_P), turun (EUN_N)"), ("UG, UD", "Faktor EUN untuk gaya, untuk deformasi"),
          ("WP, WN", "Angin ke arah Y positif, Y negatif"), ("S1, S2, …", "Nomor skenario penurunan ES"),
          ("STR, PIER, PDS", "Target gempa"),
          ("X000PN", "Gempa dominan di sumbu X, sudut 0°; tanda komponen dominan positif (P), komponen lainnya negatif (N)"),
          ("C_WC", "Momen terkunci dari beton basah closure, bagian dari MS"), ("C_PL", "Momen terkunci dari traveller"))


def _state() -> dict[str, Any]:
    return c.view_state("kombinasi", masa="layan", tab="faktor", kombinasi=["K1"], beban="MS", kelompok="K", cari="", halaman=1)


def _building(state: dict[str, Any]) -> bool:
    return state["masa"] == "konstruksi"


def _found(state: dict[str, Any]) -> Combined | None:
    """Kombinasi di model yang dipilih."""
    return SESSION.results.building if _building(state) else SESSION.results.combined


def _title(code: str) -> str:
    return sni_data.kombinasi_dasar()[code]["nama"].partition(" (")[0]


def _load_name(code: str) -> str:
    return sni_data.tipe_beban()[code]["nama"]


def _label(code: str) -> str:
    """Nama beban di layar, sama dengan di kombinasi yang ditulis."""
    return load_label(SESSION.project.loads.combinations, code)


def _values(cell: Cell) -> str:
    return " / ".join(num(v, 3) for v in cell.values) or "tidak ditinjau"


# --- faktor beban -------------------------------------------------------------------------

def _tip(found: Combined, code: str, load: str, cell: Cell) -> str:
    lines = [f"{_title(code)}, {_label(load)}: {_values(cell)}"]
    if cell.reason:
        lines += [f"Menurut SNI: {_values(found.cell(code, load, plain=True))}", f"Alasan: {cell.reason}"]
    elif cell.clause:
        lines.append(cell.clause)
    return "\n".join(lines)


def _matrix_html(found: Combined, state: dict[str, Any]) -> str:
    codes = [code for code, b in found.basic.items() if b.active]
    out = ["<div class='tabel-wadah'><table class='tabel matriks'><thead><tr><th class='kiri'>Kombinasi</th>"]
    out += [f"<th data-tip='{html.escape(_load_name(x))}'>{_label(x)}</th>" for x in found.codes]
    out.append("</tr></thead><tbody>")
    for code in codes:
        out.append(f"<tr><td class='kiri'><b>{code}</b><small>{html.escape(_title(code))}</small></td>")
        for load in found.codes:
            cell = found.cell(code, load)
            kinds = [word for word, on in (("diganti", cell.reason), ("nol", not any(cell.values)),
                                           ("dipilih", code in state["kombinasi"] and load == state["beban"])) if on]
            text = "<br>".join(num(v, 3) for v in cell.values) or "-"
            out.append(f"<td><button type='button' class='{' '.join(kinds)}' data-sel='{code}.{load}' "
                       f"data-tip='{html.escape(_tip(found, code, load, cell), quote=True)}' "
                       f"aria-label='{html.escape(f'{_title(code)}, {_label(load)}: {_values(cell)}', quote=True)}'>{text}</button></td>")
        out.append("</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def _factor_card(state: dict[str, Any]) -> None:
    pick = "(e) => { const b = e.target.closest('[data-sel]'); if (b) emit(b.dataset.sel); }"

    def choose(e: Any) -> None:
        code, load = str(e.args).split(".")
        state.update(kombinasi=[code], beban=load)
        redraw()
        editor.refresh()

    def matrix() -> None:
        if (found := _found(state)) is None:
            ui.label(WAITING).classes("teks-sub")
            return
        if not any(b.active for b in found.basic.values()):
            ui.label("Belum ada kombinasi dasar yang dibuat. Pilih di tab Kombinasi dasar.").classes("teks-sub")
            return
        ui.html(_matrix_html(found, state), sanitize=False).classes("w-full").on("click", choose, js_handler=pick).mark("matriks")
        ui.label("Dua angka: faktor maksimum di atas, minimum di bawah. Faktor EQ masih dibagi R setiap target gempa. "
                 "Yang berwarna sudah diganti dari nilai SNI.").classes("teks-bantu")

    @ui.refreshable
    def editor() -> None:
        found = _found(state)
        if found is None:
            return
        active = {code: f"{code} {_title(code)}" for code, b in found.basic.items() if b.active}
        state["kombinasi"] = [x for x in state["kombinasi"] if x in active] or list(active)[:1]
        if state["beban"] not in found.codes:
            state["beban"] = found.codes[0]
        if not active:
            return
        load, chosen = state["beban"], state["kombinasi"]
        old = next((o for o in map(lambda code: found.settings.override(code, load), chosen) if o), None)

        def select(name: str) -> Any:
            def change(e: Any) -> None:
                state[name] = e.value
                redraw()
                editor.refresh()
            return change

        def replace() -> None:
            reason.error = None if len((reason.value or "").strip()) >= 3 else "Alasan wajib diisi."
            try:
                value, factor.error = parse_number(factor.value or ""), None
            except ValueError as exc:
                factor.error = str(exc)
            if factor.error or reason.error:
                return

            def change(p: Project) -> None:
                for code in chosen:
                    p.loads.combinations.replace_factor(code, load, value, reason.value)
            c.attempt(change, f"Faktor {_label(load)} diganti di {', '.join(chosen)}")

        def restore() -> None:
            def change(p: Project) -> None:
                for code in chosen:
                    p.loads.combinations.replace_factor(code, load, None)
            c.attempt(change, f"Faktor {_label(load)} kembali menurut SNI di {', '.join(chosen)}")

        with c.fields(170):
            ui.select(active, multiple=True, value=chosen, label="Kombinasi dasar", on_change=select("kombinasi")).tooltip(
                "Bisa lebih dari satu").mark("pilih-kombinasi")
            ui.select({x: f"{_label(x)}, {_load_name(x)}" for x in found.codes}, value=load, label="Beban", on_change=select("beban")).mark("pilih-beban")
            factor = ui.input("Faktor pengganti", value=c.format_number(old.factor) if old else "").props(
                "inputmode=decimal autocomplete=off").without_auto_validation().mark("faktor-pengganti")
        reason = ui.input("Alasan", value=old.reason if old else "").props(
            "autocomplete=off").classes("w-full").without_auto_validation().mark("alasan")
        plain = {code: found.cell(code, load, plain=True) for code in chosen}
        ui.label("Menurut SNI: " + "; ".join(f"{code} {_values(x)}" + (f", {x.clause}" if x.clause else "") for code, x in plain.items())
                 + ".").classes("teks-bantu").mark("faktor-sni")
        with ui.row().classes("gap-2"):
            c.button("Ganti faktor", "edit", replace, main=True).mark("ganti-faktor")
            if old:
                c.button("Kembalikan ke SNI", "undo", restore).mark("kembalikan-faktor")

    source = f"{EDITION[SESSION.project.loads.combinations.aashto]} Tabel 5.12.5.3.3-1" if _building(state) else f"{STANDARD} Tabel 1"
    with c.card("Matriks faktor beban", "grid_on", f"{source}. Klik satu faktor untuk melihat pasalnya dan menggantinya."):
        redraw = c.live(matrix)
        c.section_title("Ganti satu faktor")
        editor()
        SESSION.listen(ui.element("div").classes("hidden"), editor.refresh)
        c.live(lambda: _overrides(_found(state)))


def _overrides(found: Combined | None) -> None:
    replaced = [o for o in found.settings.overrides if o.combination in found.basic] if found else []
    if not replaced:
        return
    # Satu baris per keputusan: beban, faktor, dan alasan yang sama di beberapa kombinasi.
    groups: dict[tuple[str, str, float, str], list[str]] = {}
    for o in replaced:
        plain = _values(found.cell(o.combination, o.load, plain=True)) if o.load in found.codes else "-"
        groups.setdefault((o.load, plain, o.factor, o.reason), []).append(o.combination)

    def restore(load: str, codes: list[str]) -> None:
        def change(p: Project) -> None:
            for code in codes:
                p.loads.combinations.replace_factor(code, load, None)
        c.attempt(change, f"Faktor {_label(load)} kembali menurut SNI di {', '.join(codes)}")

    c.section_title("Faktor yang diganti")
    with c.table(["Beban", "<Kombinasi", "SNI", "Dipakai", "<Alasan", ""]):
        for (load, plain, factor, reason), codes in groups.items():
            with ui.element("tr"):
                for text, kind in ((_label(load), "kiri"), (", ".join(codes), "kiri"), (plain, ""), (num(factor, 3), ""), (reason, "kiri kalimat")):
                    with c.cell(kind):
                        ui.label(text)
                with c.cell():
                    c.small_button("undo", f"Kembalikan {_label(load)} di {', '.join(codes)} ke SNI",
                                   lambda load=load, codes=codes: restore(load, codes))


def _options_card() -> None:
    live = sni_data.sni()["gamma_EQ"]["nilai"]
    names = {"critical": ("Sangat penting", "sangat_penting"), "essential": ("Penting", "penting"), "other": ("Standar", "standar")}
    with c.card("Pilihan faktor", "tune"):
        with c.fields(250):
            c.choice("Susut dan rangkak (SH)", f"{ROOT}.shrinkage", SHRINKAGE, hint="Di Kuat dan Ekstrem; di Layan selalu 1")
            c.choice("Prategang (PR)", f"{ROOT}.prestress", PRESTRESS)
            c.choice("Keadaan MA", f"{ROOT}.superimposed", SUPERIMPOSED, hint="SNI 1725 Tabel 4")
            c.choice("Kepentingan jembatan", f"{ROOT}.importance", {
                key: f"{title}, γ_EQ = {num(float(live[code]))}" for key, (title, code) in names.items()},
                hint="γ_EQ: faktor beban hidup saat gempa, di Ekstrem I dan ASD dengan gempa")
            c.choice("Faktor beban permanen", f"{ROOT}.both_limits", LIMITS, hint="Minimum dipakai bila beban itu mengurangi pengaruh total")
            c.choice("Faktor temperatur EUN", f"{ROOT}.deformation", DEFORMATION,
                     hint="Dengan deformasi, setiap kombinasi yang memakai EUN menjadi dua: UG dan UD")
            c.choice("Kuat IV", f"{ROOT}.strength4", STRENGTH4, hint="Faktor maksimum MS dan MA")
        c.section_title("Faktor pengubah respons, Ps. 5.5 sampai 5.7")
        with c.fields(170):
            c.number("Daktilitas η_D", f"{ROOT}.ductility")
            c.number("Redundansi η_R", f"{ROOT}.redundancy")
            c.number("Kepentingan operasional η_I", f"{ROOT}.operational")
        ui.label("Hasil kalinya mengalikan semua faktor di Kuat I sampai V, dan membaginya di kombinasi dengan beban permanen minimum.").classes("teks-bantu")


def _factors_tab(state: dict[str, Any]) -> None:
    _options_card()                               # di atas, karena menentukan isi matriksnya
    _factor_card(state)


# --- kombinasi dasar ----------------------------------------------------------------------

def _basic_tab(state: dict[str, Any]) -> None:
    building = _building(state)

    def count(code: str) -> str:
        found = _found(state)
        return str(found.count(code)) if found else "-"

    with c.card("Kombinasi dasar yang dibuat", "checklist", "Umum dan Desain beton adalah dua daftar kombinasi di Civil NX "
                                                           "(General dan Concrete Design)."):
        with c.table(["Kode", "<Nama", "<Untuk", "Dibuat", "Umum", "Desain beton", "Jumlah"]):
            chosen, name_of = SESSION.project.loads.combinations, "construction" if building else "basic"
            for code in getattr(chosen, name_of):
                info = sni_data.kombinasi_dasar()[code]
                with ui.element("tr"):
                    for text, kind in ((code, "kiri"), (_title(code), "kiri"), (info["deskripsi"].partition(";")[0], "kiri kalimat")):
                        with c.cell(kind):
                            ui.label(text)
                    for name, hint in (("active", "Buat"), ("general", "Tulis di daftar umum"), ("concrete", "Tulis di daftar desain beton")):
                        with c.cell():
                            c.check(f"{ROOT}.{name_of}.{code}.{name}", f"{hint}: {_title(code)}")
                    with c.cell("angka"):
                        c.live_label(lambda code=code: count(code)).mark(f"jumlah-{code}")
        ui.label("a sampai f, KK1, dan KK2 untuk struktur atas; Kuat dan Ekstrem untuk bangunan bawah. MA belum ada saat konstruksi." if building else
                 "Ekstrem II (tumbukan dan banjir) belum ada karena bebannya belum dihitung. Layan II hanya untuk struktur baja.").classes("teks-bantu")
        with c.fields(300):
            if building:
                c.choice("Edisi AASHTO", f"{ROOT}.aashto", EDITION, hint="Edisi 2007: faktor angin c sampai f lebih kecil, KK1 tanpa CLL, dan tanpa K1_K sampai K5_K")
            c.choice("Combo perantara", f"{ROOT}.wrapping", WRAPPING, hint="Kombinasi merujuk combo ini, bukan load case-nya langsung")


# --- target gempa -------------------------------------------------------------------------

def _targets_tab(state: dict[str, Any]) -> None:
    path, building = f"{ROOT}.targets", _building(state)

    def add(p: Project) -> None:
        found = p.loads.combinations.targets
        used = {t.name for t in found}
        found.append(SeismicTarget(name=next(f"T{k}" for k in range(1, len(found) + 2) if f"T{k}" not in used)))

    def member(k: int, load: str) -> None:
        def write(p: Project, on: bool) -> None:
            t = p.loads.combinations.targets[k]
            t.permanent = [x for x in get_args(PermanentCode) if (on if x == load else x in t.permanent)]
        c.check(None, f"{_label(load)} ikut di target {k + 1}", read=lambda p: load in p.loads.combinations.targets[k].permanent, write=write)

    with c.card("Target gempa", "vibration", "Setiap target mendesain bagian yang berbeda, dengan faktor modifikasi respons R sendiri. "
                                             "Kombinasinya dibuat terpisah."):
        c.live(lambda: None if SESSION.project.loads.seismic else ui.label(
            "Gempa belum diisi di halaman Pembebanan, jadi target ini belum dipakai.").classes("teks-sub"))
        with ui.element("div").classes("w-full rapat"), c.table(
                ["Nama", "R", *(["Pengali R konstruksi"] if building else []), "Rasio ortogonal", *map(_label, get_args(PermanentCode)), "ASD fondasi", "Dipakai", ""]):
            for k in range(len(SESSION.project.loads.combinations.targets)):
                with ui.element("tr"):
                    with c.cell("kiri"):
                        c.text("", f"{path}.{k}.name", hint=f"Nama target {k + 1}").classes("w-24")
                    with c.cell():
                        c.number(path=f"{path}.{k}.r", hint=f"R target {k + 1}").classes("w-20")
                    if building:
                        with c.cell():
                            c.number(path=f"{path}.{k}.construction", hint=f"Pengali R konstruksi target {k + 1}").classes("w-20")
                    with c.cell():
                        c.number(path=f"{path}.{k}.orthogonal", hint=f"Rasio ortogonal target {k + 1}", optional=True, empty="umum").classes("w-20")
                    for load in get_args(PermanentCode):
                        with c.cell():
                            member(k, load)
                    for name, hint in (("foundation", "Ikut ASD dengan gempa"), ("active", "Dipakai")):
                        with c.cell():
                            c.check(f"{path}.{k}.{name}", f"{hint}: target {k + 1}")
                    with c.cell():
                        c.small_button("delete", f"Hapus target {k + 1}",
                                       lambda k=k: c.attempt(lambda p: p.loads.combinations.targets.pop(k)))
        ui.label("MS sampai SH: beban permanen yang ikut di target itu. ASD fondasi: target yang dipakai di kombinasi ASD dengan "
                 "gempa, untuk daya dukung fondasi.").classes("teks-bantu")
        c.button("Target", "add", lambda: c.attempt(add)).props("dense").mark("tambah-target")
        c.section_title("Arah gempa")
        with c.fields(250):
            c.number("Rasio ortogonal umum", f"{ROOT}.orthogonal", hint="Bagian gempa arah lain yang bekerja bersamaan")
            c.choice("Arah", f"{ROOT}.signs", SIGNS)


# --- daftar -------------------------------------------------------------------------------

def _content(x: Listed) -> str:
    out = ""
    for t in x.terms:
        out += (" - " if t.factor < 0 else " + ") + ("" if abs(t.factor) == 1 else f"{num(abs(t.factor), 4)} ") + t.name
    return out.removeprefix(" + ").replace(" - ", "-", 1) if out.startswith(" - ") else out.removeprefix(" + ")


def _list_tab(state: dict[str, Any]) -> None:
    def matching(found: Combined) -> list[Listed]:
        words = state["cari"].upper().split()
        return [x for x in found.listed if (x.group or "-") == state["kelompok"]
                and all(w in x.name.upper() or any(w == t.name.upper() for t in x.terms) for w in words)]

    @ui.refreshable
    def rows() -> None:
        found = _found(state)
        if found is None:
            return
        shown = matching(found)
        pages = max(1, math.ceil(len(shown) / PER_PAGE))
        page = state["halaman"] = min(state["halaman"], pages)

        def turn(e: Any) -> None:
            state["halaman"] = e.value
            rows.refresh()

        if not shown:
            ui.label("Tidak ada kombinasi yang cocok.").classes("teks-sub")
            return
        first = (page - 1) * PER_PAGE
        c.plain_table(["Nama", "Isi"], ((x.name, _content(x)) for x in shown[first:first + PER_PAGE]), align_last=True)
        with ui.row().classes("w-full items-center gap-4"):
            ui.label(f"{first + 1}–{min(first + PER_PAGE, len(shown))} dari {len(shown)}").classes("teks-bantu").mark("jumlah-tampil")
            if pages > 1:
                ui.pagination(1, pages, value=page, on_change=turn, direction_links=True)

    def filters() -> None:
        found = _found(state)
        if found is None:
            ui.label(WAITING).classes("teks-sub")
            return
        counts = {key: sum(x.group == key for x in found.listed) for key in found.groups}
        with ui.row().classes("gap-x-8 gap-y-2"):
            c.metric("Kombinasi", str(found.result.jumlah))
            for where, name in (("general", "Daftar umum"), ("concrete", "Daftar desain beton")):
                c.metric(name, str(sum(where in x.lists for x in found.combinations())), "dengan combo perantara")
        options = {key: f"{title} ({counts[key]})" for key, title in found.groups.items() if counts[key]}
        options["-"] = f"Combo perantara ({len(found.listed) - sum(counts.values())})"
        if state["kelompok"] not in options:
            state["kelompok"] = next(iter(options))

        def pick(e: Any) -> None:
            state.update(kelompok=e.value, halaman=1)
            rows.refresh()

        def search(e: Any) -> None:
            state.update(cari=e.value or "", halaman=1)
            rows.refresh()

        with ui.row().classes("w-full items-center gap-x-4 gap-y-2"):
            ui.toggle(options, value=state["kelompok"], on_change=pick).props(
                'no-caps unelevated padding="4px 12px"').mark("pilih-kelompok")
            ui.input("Cari", value=state["cari"], on_change=search).props("debounce=250 clearable autocomplete=off").classes(
                "w-56").tooltip("Bagian nama kombinasi atau nama beban, misalnya L7 MX atau C_EWS_P").mark("cari-kombinasi")
        rows()

    with c.card("Semua kombinasi", "list_alt", "Nama dan isinya sama dengan yang ditulis ke MIDAS."):
        c.live(filters)
        with ui.expansion("Arti nama kombinasi").props("dense").classes("w-full text-sm"):
            c.plain_table(["Bagian nama", "Arti"], BUILDING_TOKENS if _building(state) else TOKENS, align_last=True)


# --- halaman ------------------------------------------------------------------------------

def _empty() -> None:
    with c.card("Beban belum diisi", "functions"):
        ui.label("Kombinasi disusun dari beban di halaman Pembebanan. Isi bebannya dulu.").classes("teks-sub")
        c.button("Ke halaman Pembebanan", "arrow_forward", lambda: ui.navigate.to("/pembebanan"), main=True).mark("ke-pembebanan")


def build() -> None:
    c.page_title("Kombinasi", f"Kombinasi pembebanan menurut {STANDARD}, dari beban di halaman Pembebanan", "functions")
    if SESSION.project.loads is None:
        _empty()
        return
    with ui.row().classes("w-full items-start no-wrap gap-4"):
        c.live(lambda: c.issue_list(SESSION.results.combination_issues, "Semua beban yang diisi ikut di kombinasi."
                                    if SESSION.results.combined else WAITING))
        c.button("Impor pengaturan", "upload_file", files.import_combination_settings).props("dense").classes(
            "shrink-0").mark("impor-pengaturan").tooltip("Dari berkas .sniproj.json generator kombinasi")
    state = _state()
    tabs = {"faktor": ("Faktor beban", _factors_tab), "dasar": ("Kombinasi dasar", _basic_tab),
            "gempa": ("Target gempa", _targets_tab), "daftar": ("Daftar kombinasi", _list_tab)}

    @ui.refreshable
    def content() -> None:
        if _building(state) and SESSION.project.loads.construction is None:
            with c.card("Beban konstruksi belum diisi", "construction"):
                ui.label("Kombinasi masa konstruksi disusun dari beban di halaman Pembebanan, tab Konstruksi.").classes("teks-sub")
            return
        tabs[state["tab"]][1](state)

    def period(e: Any) -> None:
        state["masa"] = e.value
        content.refresh()

    def pick(e: Any) -> None:
        state["tab"] = e.value
        content.refresh()

    ui.toggle(PERIOD, value=state["masa"], on_change=period).props('no-caps unelevated padding="4px 12px"').mark("pilih-masa")
    with ui.tabs(value=state["tab"], on_change=pick).props(
            "no-caps inline-label align=left active-color=primary").classes("w-full").mark("tab-kombinasi"):
        for key, (title, _) in tabs.items():
            ui.tab(key, label=title)
    with ui.column().classes("w-full gap-5"):
        content()
