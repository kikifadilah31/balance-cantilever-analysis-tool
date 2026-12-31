"""Halaman Tulangan Box: tulangan setiap segmen, kapasitas sepanjang dek, rincian satu potongan, dan pengaturannya."""

from __future__ import annotations

import html
import logging
import math
from collections.abc import Callable
from typing import Any

from nicegui import background_tasks, run, ui

from bcat.project.model import Bars, Project, RebarRules, RebarZone
from bcat.rebar import detail, excel
from bcat.rebar.batch import ACROSS, WEBS, ZONES, Checked
from bcat.rebar.gather import seismic_targets
from bcat.rebar.segments import CutResult, RebarDesign, Segment, provided, set_bars, tightest, top_need, twins, wrong_zones
from bcat.segmentation.issues import num
from bcat.ui import charts, files, rebar_drawings, rebar_store, report, shell
from bcat.ui import components as c
from bcat.ui.civil import ACTIVITY, report_area, work
from bcat.ui.pages.analysis import moment, state_line
from bcat.ui.pages.stress import PICK_ROW, SHOW_ROW
from bcat.ui.report.rebar import Case
from bcat.ui.results import Results
from bcat.ui.state import SESSION

log = logging.getLogger(__name__)
OWNER = "tulangan"
START = "Menyiapkan hitungan tulangan"
_TOGGLE = 'no-caps unelevated padding="4px 12px"'
#: Singkatan bagian untuk kepala tabel.
SHORT: dict[RebarZone, str] = {
    "top_cant": "Pelat atas|kantilever", "top_cell": "Pelat atas|dalam sel", "bot": "Pelat bawah|memanjang", "web_left": "Web kiri|memanjang",
    "web_right": "Web kanan|memanjang", "stirrup": "Sengkang|setiap web", "at_top": "Pelat atas|melintang", "at_bot": "Pelat bawah|melintang"}


# --- hitungan -------------------------------------------------------------------------------------------

def ready() -> bool:
    return not rebar_store.obstacle(SESSION.results)


async def calculate() -> None:
    """Hitung kebutuhan dan tulangannya di latar belakang."""
    r = SESSION.results
    found = await run.io_bound(rebar_store.compute, r, ACTIVITY.say)
    count = sum(len(cut.checked) for cut in found.cuts)
    ACTIVITY.tell(f"{len(found.cuts)} potongan dengan semua kombinasinya, {c.show(count, 0)} hitungan selesai.", "check_circle", "positive")
    SESSION.announce()


class _Recheck:
    """Pengecekan ulang sesudah tulangan terpasang berubah. Hanya satu yang berjalan; perubahan di tengahnya ikut di putaran berikutnya."""
    running = False

    def follow(self) -> None:
        if not self.running and rebar_store.state(SESSION.results) == "changed":
            self.running = True
            background_tasks.create(self._run(), name="cek tulangan")

    async def _run(self) -> None:
        try:
            while rebar_store.state(SESSION.results) == "changed":
                await run.io_bound(rebar_store.arrange, SESSION.results)
        except Exception:
            log.exception("cek tulangan gagal")
            return                                # tetap "changed"; dicoba lagi di perubahan berikutnya
        finally:
            self.running = False
        SESSION.announce()


RECHECK = _Recheck()


def name_of(s: Segment) -> str:
    return s.name.replace("_", " ")


def titles(r: Results) -> dict[str, str]:
    return {key: title for key, (title, _) in r.analysable.items()}


def origin(r: Results) -> str:
    """Asal gayanya, untuk ekspor."""
    return f"hasil analisis {moment(max(m.when for m in r.analysis.models.values()))}"


# --- isian tulangan ---------------------------------------------------------------------------------------

def _partners(name: str) -> tuple[str, ...]:
    return twins(SESSION.results.layout.blocks, SESSION.project.rebar.same_arms).get(name, (name,))


def _put(name: str, zone: RebarZone, usual: Callable[[RebarZone], Bars | None], part: str) -> Callable[[Project, Any], None]:
    """Penulis satu angka: jumlah, diameter, atau spasi. Kosong mengembalikan bagian itu ke usulannya."""
    def write(p: Project, value: Any) -> None:
        now = p.rebar.bars.get(name, {}).get(zone) or usual(zone) or _first(p.rebar, zone)
        set_bars(p, SESSION.results.layout.blocks, name, zone, None if value is None else now.model_copy(update={part: value}))
    return write


def _first(rules: RebarRules, zone: RebarZone) -> Bars:
    """Isi awal bagian yang belum bertulangan."""
    if zone in ACROSS:
        return Bars(diameter=rules.torsion_diameter, spacing=rules.torsion_spacing)
    diameter, spacing = (rules.web_diameter, rules.web_spacing) if zone in WEBS else (rules.slab_diameter, rules.slab_spacing)
    return Bars(diameter=diameter, spacing=spacing)


def _bars_table(name: str) -> None:
    """Kebutuhan, usulan, dan isian tulangan satu segmen. Isiannya tetap di tempat saat hasilnya diperbarui."""
    def found() -> Segment | None:
        design = SESSION.results.rebar
        return design and next((s for s in design.segments if s.name == name and not s.solid), None)

    def usual(zone: RebarZone) -> Bars | None:
        s = found()
        return s.proposal[zone].bars if s else None

    def shown(zone: RebarZone, part: str) -> Callable[[Project], Any]:
        def read(p: Project) -> Any:
            bars = p.rebar.bars.get(name, {}).get(zone) or usual(zone)
            return getattr(bars, part) if bars else None
        return read

    def live(text: Callable[[Segment], str], classes: str = "") -> None:
        with c.cell(classes):
            box = ui.html("", sanitize=False)

        def update() -> None:
            if s := found():
                box.set_content(text(s))
        SESSION.listen(box, update)
        update()

    def needed(zone: RebarZone) -> Callable[[Segment], str]:
        def text(s: Segment) -> str:
            tight = tightest(s, zone)
            return c.show(tight[0].amount * _factor(zone), 0) if tight else "-"
        return text

    def given(zone: RebarZone) -> Callable[[Segment], str]:
        def text(s: Segment) -> str:
            tight = tightest(s, zone)
            amount = tight[1] if tight else provided(s.cuts[0], zone, s.bars.get(zone))
            return c.show(amount * _factor(zone), 0) if amount else "-"
        return text

    def used(zone: RebarZone) -> Callable[[Segment], str]:
        def text(s: Segment) -> str:
            tight = tightest(s, zone)
            if tight is None:
                return "-"
            share = tight[0].amount / tight[1] if tight[1] else math.inf
            value = "tidak ada" if math.isinf(share) else f"{c.show(100 * share, 0)}%"
            if zone == "stirrup" and s.too_small:
                return "<span class='salah'>beton kurang</span>"          # sengkangnya sendiri cukup sampai batas webnya
            return f"<span class='salah'>{value}</span>" if share > 1 + 1e-6 or zone in s.layout else value
        return text

    with c.table(["Bagian", "Perlu|mm², melintang mm²/m", "<Usulan", "Batang per ikat|sengkang: kaki", "Diameter|mm", "Spasi|mm",
                  "Terpasang|mm², melintang mm²/m", "Terpakai|perlu / terpasang"]):
        for zone, title in ZONES.items():
            with ui.element("tr"):
                with c.cell("kiri"):
                    ui.label(title)
                live(needed(zone))
                live(lambda s, zone=zone: html.escape(detail.bars_text(zone, s.proposal[zone].bars)), "kiri")
                for part, hint, whole in (("count", "jumlah", True), ("diameter", "diameter", False), ("spacing", "spasi", False)):
                    with c.cell():
                        if part == "count" and zone in ("at_top", "at_bot"):
                            ui.label("1").classes("teks-bantu")
                            continue
                        c.number(hint=f"{title}, {hint}", optional=True, integer=whole, read=shown(zone, part),
                                 write=_put(name, zone, usual, part)).mark(f"tulangan-{zone}-{part}")
                live(given(zone))
                live(used(zone))


def _factor(zone: RebarZone) -> float:
    """Yang melintang ditampilkan per meter panjang jembatan."""
    return 1000.0 if zone in ACROSS else 1.0


# --- tab tulangan per segmen --------------------------------------------------------------------------------

def _segments_tab(state: dict[str, Any]) -> None:
    def pick(name: str) -> None:
        if name != state["segmen"] and any(s.name == name and not s.solid for s in SESSION.results.rebar.segments):
            state["segmen"] = name
            draw()

    def draw() -> None:
        box.clear()
        with box:
            _one_segment(state["segmen"], pick)
            _all_segments(state, pick)

    box = ui.column().classes("w-full gap-5")
    draw()


def _one_segment(name: str, pick: Callable[[str], None]) -> None:
    with c.card("Potongan dan tulangannya", "crop_landscape"):
        with ui.row().classes("w-full items-center gap-x-4 gap-y-2"):
            ui.select({s.name: name_of(s) for s in SESSION.results.rebar.segments if not s.solid}, value=name, label="Segmen",
                      with_input=True, on_change=lambda e: e.value and pick(e.value)).classes("w-56").mark("pilih-segmen")

        def picture() -> None:
            s = SESSION.results.rebar.segment(name)
            check, one = s.worst.worst
            ui.label(f"Sta {num(s.block.start, 2)} sampai {num(s.block.end, 2)}. Digambar di sta {num(s.worst.data.station, 2)}, potongan yang "
                     f"paling menentukan: {check.name[:1].lower()}{check.name[1:]} {num(100 * check.ratio, 0)}% dari yang tersedia ({one.force.name})."
                     ).classes("text-sm").mark("segmen-penentu")
            c.drawing(rebar_drawings.section(s.worst.data, s.bars, SESSION.project.rebar, wrong_zones(s)), f"Tulangan {name_of(s)}")
            c.issue_list([i for i in SESSION.results.rebar_issues if i.where == name_of(s)], "Memenuhi semua kombinasi.")
        c.live(picture, "w-full gap-3", key=lambda: (id(SESSION.results.rebar), shell.dark()))
        if len(pair := _partners(name)) > 1:
            other = next(n for n in pair if n != name)
            ui.label(f"Sama dengan {other.replace('_', ' ')}. Mengubah satu ikut mengubah yang lain; bisa dipisah di Pengaturan.").classes("teks-bantu")
        c.live(lambda: _bars_table(name), key=lambda: SESSION.generation)
        ui.label("Kosongkan satu angka untuk kembali ke usulan. Perlu = kebutuhan di potongan yang paling mendekati tulangan terpasangnya; "
                 "Terpakai di atas 100% berarti kurang. Tanda \"-\": tidak perlu menurut hitungan ini, tetapi tulangan minimum lain bisa berlaku."
                 ).classes("teks-bantu")

        def reset() -> None:
            def clear(p: Project) -> None:
                for one in _partners(name):
                    p.rebar.bars.pop(one, None)
            c.attempt(clear, "Kembali ke usulan")

        def buttons() -> None:
            if any(n in SESSION.project.rebar.bars for n in _partners(name)):
                c.button("Pakai usulan lagi di segmen ini", "restart_alt", reset).mark("pakai-usulan")
        c.live(buttons, key=lambda: any(n in SESSION.project.rebar.bars for n in _partners(name)))


def _all_segments(state: dict[str, Any], pick: Callable[[str], None]) -> None:
    async def save() -> None:
        r = SESSION.results
        when = origin(r)

        def make(r: Results) -> bytes:
            return excel.workbook(rebar_store.arrange(r), titles(r), r.project.info.name, when)
        await files.export(button, "_tulangan.xlsx", "Excel", make)

    with c.card("Tulangan setiap segmen", "table_rows", "D25-100 = satu batang D25 setiap 100 mm; 2D25 = dua batang diikat. Klik satu baris "
                "untuk gambarnya.") as head:
        with head:
            button = c.button("Unduh Excel", "download", save).mark("unduh-tulangan")

        def rows() -> None:
            ui.html(_table_html(SESSION.results.rebar, state["segmen"]), sanitize=False).classes("w-full simbol rapat").on(
                "click", lambda e: pick(str(e.args)), js_handler=PICK_ROW).mark("tabel-tulangan")
            ui.run_javascript(SHOW_ROW)
        c.live(rows, key=lambda: id(SESSION.results.rebar))


def _table_html(design: RebarDesign, chosen: str) -> str:
    out = ["<div class='tabel-wadah tabel-tinggi'><table class='tabel pilihan'><thead><tr>", c.table_head("Segmen", True),
           *(c.table_head(SHORT[z], True) for z in ZONES), c.table_head("Terpakai|terbesar"), "</tr></thead><tbody>"]
    for s in design.segments:
        name = html.escape(name_of(s))
        if s.solid:
            out.append(f"<tr><td class='kiri'>{name}</td><td class='kiri' colspan='{len(ZONES) + 1}'>Solid, tidak dihitung</td></tr>")
            continue
        wrong, check = wrong_zones(s), s.worst.worst[0]
        out.append(f"<tr class='{'terpilih' if s.name == chosen else ''}' data-segmen='{html.escape(s.name, quote=True)}'>"
                   f"<td class='kiri'><button type='button'>{name}</button></td>")
        for z in ZONES:
            text = detail.bars_text(z, s.bars.get(z)).replace(" kaki ", "k ")
            out.append(f"<td class='kiri{' salah' if z in wrong else ''}'>{text}{'<small>diisi</small>' if z in s.typed else ''}</td>")
        out.append(f"<td class='{'' if s.ok else 'salah'}'>{c.show(100 * check.ratio, 0)}%</td></tr>")
    return "".join((*out, "</tbody></table></div>"))


# --- tab sepanjang dek --------------------------------------------------------------------------------------

FORCES = {"M": "Momen", "V": "Geser", "T": "Torsi"}


def _runs(cuts: list[CutResult], value: Callable[[CutResult], tuple[float, str] | None]) -> list[tuple[Any, ...]]:
    """Titik grafik: garisnya putus di bagian solid."""
    out: list[tuple[Any, ...]] = []
    last = None
    for cut in cuts:
        d = cut.data
        if last is not None and d.station - last.station > 1e-6 and d.element != last.element:
            out.append((last.station, math.nan))
        got = value(cut)
        out.append((d.station, got[0], f"Sta {num(d.station, 2)}<br>{html.escape(got[1])}") if got else (d.station, math.nan))
        last = d
    return out


def _governing(cut: CutResult, what: str, sign: int) -> Checked | None:
    """Kombinasi yang paling dekat dengan kapasitasnya, menurut arah momennya."""
    def pair(k: Checked) -> tuple[float, float]:
        return k.moment if what == "M" else k.shear if what == "V" else k.torsion[:2]
    found = [k for k in cut.checked if what != "M" or k.force.M * sign > 0]
    return max(found, key=lambda k: abs(pair(k)[0]) / abs(pair(k)[1]) if pair(k)[1] else abs(pair(k)[0]), default=None)


def _along_tab(state: dict[str, Any]) -> None:
    def change(key: str) -> Callable[[Any], None]:
        def apply(e: Any) -> None:
            state[key] = e.value
            redraw()
        return apply

    def lines(cuts: list[CutResult]) -> tuple[list[tuple[str, str, list]], tuple[str, ...], str, str]:
        what = state["gaya"]
        if what == "M":
            out = []
            for sign, name, color in ((1, "positif", "one"), (-1, "negatif", "two")):
                def pick(cut: CutResult, k: int, sign: int = sign) -> tuple[float, str] | None:
                    one = _governing(cut, "M", sign)
                    return one and (one.moment[k] / 1000, one.force.name)
                out += [(f"Terfaktor, {name}", color, _runs(cuts, lambda cut, p=pick: p(cut, 0))),
                        (f"Kapasitas, {name}", color, _runs(cuts, lambda cut, p=pick: p(cut, 1)))]
            return [x for x in out if any(v[1] == v[1] for v in x[2])], ("Kapasitas, positif", "Kapasitas, negatif"), "Momen (MNm)", " MNm"

        def part(k: int) -> list[tuple[Any, ...]]:
            def value(cut: CutResult) -> tuple[float, str]:
                one = _governing(cut, what, 1)
                return (one.shear if what == "V" else one.torsion)[k], one.force.name
            return _runs(cuts, value)
        if what == "V":
            return [("Terfaktor", "one", part(0)), ("Kapasitas", "two", part(1))], ("Kapasitas",), "Geser seluruh box (kN)", " kN"
        return ([("Terfaktor", "one", part(0)), ("Kapasitas", "two", part(1)), ("Boleh diabaikan di bawah ini", "three", part(2))],
                ("Kapasitas", "Boleh diabaikan di bawah ini"), "Torsi seluruh box (kNm)", " kNm")

    def draw() -> None:
        r, design = SESSION.results, SESSION.results.rebar
        names = {key: titles(r)[key] for key in dict.fromkeys(cut.data.model for cut in design.cuts)}
        if state["model"] not in names:
            state["model"] = next(iter(names))
        cuts = sorted((cut for cut in design.cuts if cut.data.model == state["model"]), key=lambda k: (k.data.station, k.data.end == "I"))
        piers = [(p.id, p.station) for p in r.project.piers]
        with c.card("Gaya terfaktor dan kapasitasnya", "show_chart"):
            with ui.row().classes("w-full items-center gap-x-4 gap-y-2"):
                ui.toggle(FORCES, value=state["gaya"], on_change=change("gaya")).props(_TOGGLE).mark("pilih-gaya")
                if len(names) > 1:
                    ui.select(names, value=state["model"], label="Model", on_change=change("model")).classes("w-72").mark("pilih-model")
            found, dashed, axis, unit = lines(cuts)
            c.chart(charts.deck_chart(found, piers, axis, unit, 1 if state["gaya"] == "M" else 0, (), shell.dark(), dashed=dashed),
                    f"{FORCES[state['gaya']]} dan kapasitasnya", "h-80").mark("grafik-kapasitas")
            ui.label({"M": "Momen yang menarik serat bawah positif.", "V": "Geser tendon V_p sudah dikurangkan bila melawan gaya luarnya.",
                      "T": "Torsi di bawah garis putus-putus hijau boleh diabaikan, jadi kapasitas di bawahnya bukan kekurangan."}[state["gaya"]]
                     + " Di setiap potongan digambar kombinasi yang paling dekat dengan kapasitasnya, dan kapasitas di kombinasi yang sama. Garis "
                       "putus di bagian solid.").classes("teks-bantu")
        zone: RebarZone = state["bagian"]
        with c.card("Tulangan perlu dan terpasang", "stacked_line_chart"):
            ui.select(ZONES, value=zone, label="Bagian", on_change=change("bagian")).classes("w-72").mark("pilih-bagian")
            unit = "mm²/m" if zone in ACROSS else "mm²"

            def need(cut: CutResult) -> tuple[float, str]:
                top = top_need(cut, zone)
                return (top.amount * _factor(zone), top.cause) if top else (0.0, "Tidak perlu")
            c.chart(charts.deck_chart(
                [("Perlu", "one", _runs(cuts, need)), ("Terpasang", "two", _runs(cuts, lambda cut: (
                    provided(cut, zone, cut.bars.get(zone)) * _factor(zone), detail.bars_text(zone, cut.bars.get(zone)))))],
                piers, f"{ZONES[zone]} ({unit})", f" {unit}", 0, (), shell.dark(), dashed=("Terpasang",)),
                f"Tulangan {ZONES[zone]}", "h-80").mark("grafik-tulangan")
            ui.label({"stirrup": "Luas satu kaki luar per meter panjang jembatan. Kaki luar memikul bagian gesernya dan seluruh torsi.",
                      "at_top": "Luas satu lapis per meter panjang jembatan.", "at_bot": "Luas satu lapis per meter panjang jembatan."}.get(
                          zone, "Luas seluruh batang memanjang di bagian ini, untuk lentur dan torsi.")).classes("teks-bantu")

    redraw = c.live(draw, "w-full gap-5", key=lambda: (id(SESSION.results.rebar), shell.dark()))


# --- tab rincian ----------------------------------------------------------------------------------------------

def _detail_tab(state: dict[str, Any]) -> None:
    def change(key: str) -> Callable[[Any], None]:
        def apply(e: Any) -> None:
            if e.value is not None:
                state[key] = e.value
                for later in {"segmen": ("potongan", "kombinasi"), "potongan": ("kombinasi",)}.get(key, ()):
                    state[later] = ""             # mulai lagi dari yang paling menentukan
                redraw()
        return apply

    def draw() -> None:
        r, design = SESSION.results, SESSION.results.rebar
        s, names = design.segment(state["segmen"]), titles(r)
        places = {"|".join(map(str, cut.data.key)): cut for cut in s.cuts}
        at = state["potongan"] if state["potongan"] in places else next(k for k, cut in places.items() if cut is s.worst)
        cut, d = places[at], places[at].data
        ordered = {one.force.name: one for one in sorted(cut.checked, key=lambda k: -k.worst.ratio)}
        chosen = state["kombinasi"] if state["kombinasi"] in ordered else next(iter(ordered))
        one = ordered[chosen]

        async def save() -> None:
            await files.export(button, f"_lembar_hitung_{d.segment}_{num(d.station, 2).replace(',', '-')}_{chosen}.pdf", "PDF",
                               lambda r: report.calculation(r, [Case("", cut, one)]))
        with c.card("Satu potongan, satu kombinasi", "crop_landscape") as head:
            with head:
                button = c.button("Unduh lembar hitung", "download", save).mark("unduh-lembar-potongan")
            with ui.row().classes("w-full items-center gap-x-4 gap-y-2"):
                ui.select({x.name: name_of(x) for x in design.segments if not x.solid}, value=s.name, label="Segmen", with_input=True,
                          on_change=change("segmen")).classes("w-44").mark("rincian-segmen")
                several = len({x.data.model for x in s.cuts}) > 1
                ui.select({k: f"Sta {num(x.data.station, 2)}, elemen {x.data.element} ujung {x.data.end}"
                           + (f", {names[x.data.model][:1].lower()}{names[x.data.model][1:]}" if several else "") for k, x in places.items()},
                          value=at, label="Potongan", on_change=change("potongan")).classes("grow min-w-[240px] max-w-[420px]").mark("rincian-potongan")
                ui.select({n: f"{n} ({num(100 * k.worst.ratio, 0)}%)" for n, k in ordered.items()}, value=chosen, label="Kombinasi, terberat dulu",
                          with_input=True, on_change=change("kombinasi")).classes("w-72").mark("rincian-kombinasi")
            c.drawing(rebar_drawings.section(d, cut.bars, SESSION.project.rebar, wrong_zones(s)), f"Potongan sta {num(d.station, 2)}")
        with c.card("Syarat yang diperiksa", "rule", "Terpakai = perlu dibagi tersedia. Di atas 100% berarti tidak memenuhi."):
            checks = sorted(one.checks, key=lambda k: -k.ratio)
            c.plain_table(["Syarat", "<Pasal AASHTO", "Perlu", "Tersedia", "<Satuan", "Terpakai"],
                          [(k.name, k.clause, _amount(k.demand), _amount(k.capacity), k.unit,
                            f"{num(100 * k.ratio, 0)}%" if math.isfinite(k.ratio) else "tidak ada") for k in checks],
                          left=2, wrong=lambda row, column: column == 5 and not checks[row].ok).mark("tabel-syarat")
        given = (d, one.force, cut.bars, SESSION.project.rebar, SESSION.project.materials)
        diagrams = rebar_drawings.diagrams(*given)
        for title, steps in detail.explain(*given):
            with c.card(title, "calculate"):
                for name, svg, meaning in diagrams.get(title, ()):
                    with ui.element("div").classes("gambar-lebar max-w-[940px] mx-auto"):
                        c.drawing(svg, f"{name}, sta {num(d.station, 2)}, {chosen}").mark(f"diagram-{title.split()[0].lower()}")
                    c.rich(meaning, "teks-bantu")
                c.plain_table(["Besaran", "Rumus", "Pasal", "Nilai", "Satuan", "Arti"],
                              [(x.name, x.formula, x.clause, x.value, x.unit, x.meaning) for x in steps], left=3,
                              align_last=True).mark(f"langkah-{title.lower()}")

    redraw = c.live(draw, "w-full gap-5", key=lambda: (id(SESSION.results.rebar), shell.dark()))


def _amount(value: float) -> str:
    return c.show(value, 0 if abs(value) >= 100 else 2)


# --- tab pengaturan -------------------------------------------------------------------------------------------

def _settings_tab(state: dict[str, Any]) -> None:
    def rules() -> RebarRules:
        return SESSION.project.rebar

    with c.card("Tulangan", "tune"):
        c.live(lambda: c.drawing(rebar_drawings.settings(rules()), "Arti ukuran tulangan"),
               key=lambda: (rules().cover, rules().steel_depth, rules().slab_spacing, rules().web_spacing, rules().stirrup_spacing, rules().legs))
        with c.fields(190):
            c.number("Mutu tulangan", "rebar.fy", unit="MPa", hint="Tulangan pokok dan sengkang, paling besar 420 MPa")
            c.number("Selimut beton", "rebar.cover", unit="mm", hint="Muka beton ke tepi sengkang")
            c.number("Titik berat tulangan lentur", "rebar.steel_depth", unit="mm", hint="Serat tarik ke titik berat tulangan pelat")
        c.section_title("Usulan")
        with c.fields(190):
            c.choice("Yang dicari", "rebar.mode", {"find_diameter": "Diameter, spasi diisi", "find_spacing": "Spasi, diameter diisi",
                                                  "given": "Tidak ada, keduanya diisi"})
            c.number("Kaki sengkang per web", "rebar.legs", integer=True, hint="Paling sedikit")
            c.number("Kaki sengkang terbanyak", "rebar.legs_max", integer=True, hint="Usulan menambah kaki bila diameternya tidak cukup")
        for spacing in (True, False):
            def build(spacing: bool = spacing) -> None:
                if rules().mode == ("find_spacing" if spacing else "find_diameter"):
                    return
                with c.fields(190):
                    kind, word = ("spacing", "Spasi") if spacing else ("diameter", "Diameter")
                    for part, title in (("slab", "memanjang pelat"), ("web", "memanjang web"), ("stirrup", "sengkang"), ("torsion", "melintang pelat")):
                        c.number(f"{word} {title}", f"rebar.{part}_{kind}", unit="mm")
            c.live(build, key=lambda: rules().mode)
        c.switch("Lengan kiri dan kanan satu pier sama", "rebar.same_arms")
    with c.card("Hitungan", "functions", "Mengubah bagian ini membutuhkan hitungan ulang."):
        with c.fields(190):
            c.choice("Prosedur geser", "rebar.procedure", {"segmental": "Box segmental, 5.12.5.3.8", "general": "Umum, 5.7.3"})
            c.number("φ lentur", "rebar.flexure_phi", hint="Penampang terkontrol tarik; berkurang sampai 0,75 bila tidak")
            c.number("φ geser dan torsi", "rebar.shear_phi")
            c.number("φ keadaan batas Ekstrem", "rebar.extreme_phi", hint="Untuk lentur, geser, dan torsi")
        ui.label("Bawaannya, 0,90 untuk lentur dan 0,75 untuk geser dan torsi, mengikuti Pedoman 13/P/BM/2025.").classes("teks-bantu")
        with ui.row().classes("items-center gap-x-6 gap-y-2"):
            c.switch("Kombinasi Kuat", "rebar.strength", hint="Termasuk KK1 dan KK2 di model kantilever")
            c.switch("Kombinasi Ekstrem", "rebar.extreme")
            c.live(_targets, "gap-0", key=lambda: tuple(_known_targets()))
        ui.label(detail.scope_note()).classes("teks-bantu").mark("cakupan")


def _known_targets() -> list[str]:
    r = SESSION.results
    return seismic_targets([r.combined_in(key) for key in r.analysable])


def _targets() -> None:
    known = list(dict.fromkeys([*_known_targets(), *SESSION.project.rebar.targets]))

    def write(e: Any) -> None:
        if (now := [t for t in known if t in (e.value or [])]) != SESSION.project.rebar.targets:
            c.attempt(lambda p: setattr(p.rebar, "targets", now))
    ui.select(known, value=list(SESSION.project.rebar.targets), label="Target gempa", multiple=True, on_change=write).props("use-chips").classes(
        "w-56").tooltip("STR = bangunan atas dan bawah, tanpa pembagian R khusus fondasi atau bearing").mark("pilih-target")


# --- halaman --------------------------------------------------------------------------------------------------

TABS: dict[str, tuple[str, Callable[[dict[str, Any]], None]]] = {
    "segmen": ("Tulangan per segmen", _segments_tab), "dek": ("Sepanjang dek", _along_tab), "rincian": ("Rincian potongan", _detail_tab),
    "atur": ("Pengaturan", _settings_tab)}


def view() -> dict[str, Any]:
    state = c.view_state("tulangan", tab="segmen", segmen="", potongan="", kombinasi="", gaya="M", model="", bagian="top_cell")
    if (design := SESSION.results.rebar) and design.cuts:
        known = [s for s in design.segments if not s.solid]
        if state["segmen"] not in {s.name for s in known}:
            state["segmen"] = max(known, key=lambda s: s.worst.worst[0].ratio).name
    return state


def _signature() -> Any:
    """Kerangka halamannya: ada hasilnya atau tidak."""
    r = SESSION.results
    return SESSION.generation, bool(r.solved), r.rebar is not None, r.status["/tulangan"].text if r.rebar is None else ""


def _missing() -> None:
    with c.card():
        old = SESSION.results.status["/hasil"].text != "Belum dianalisis"
        ui.label("Tulangan hanya dihitung dari hasil yang sesuai desain sekarang. Jalankan analisis lagi, atau kembalikan desainnya dengan Undo."
                 if old else "Tulangan dihitung dari gaya dalam hasil analisis. Jalankan analisis lebih dulu.").classes("teks-sub").mark("tanpa-tulangan")

        def go() -> None:
            c.view_state("hasil", tab="analisis")["tab"] = "analisis"
            ui.navigate.to("/hasil")
        c.button("Ke Hasil Analisis", "query_stats", go).mark("ke-analisis")


def _run_card() -> None:
    """Tombol hitung, kemajuannya, dan cakupan hitungannya."""
    def note() -> str:
        if why := rebar_store.obstacle(SESSION.results):
            return why
        return {"none": "Tulangan belum dihitung untuk hasil analisis ini.", "old": "Pengaturannya berubah sesudah dihitung. Hitung lagi.",
                "changed": "Mengecek ulang tulangan yang berubah.", "ready": "Sesuai pengaturan dan hasil analisis sekarang."}[
                    rebar_store.state(SESSION.results)]
    with c.card():
        with ui.row().classes("w-full items-center gap-3"):
            button = c.button("Hitung tulangan", "calculate", lambda: work(OWNER, ready, calculate, START), main=True).mark("hitung-tulangan")
            c.live_label(note, "text-sm grow").mark("keadaan-tulangan")
        report_area(OWNER, button, ready)
        c.live(_sheets_row, "w-full", key=lambda: id(SESSION.results.rebar))
        ui.label(detail.scope_note()).classes("teks-bantu").mark("cakupan")


def _sheets_row() -> None:
    """Unduhan lembar hitung potongan yang menentukan."""
    if not (SESSION.results.rebar and SESSION.results.rebar.cuts):
        return

    async def save() -> None:
        await files.export(button, "_lembar_hitung_tulangan.pdf", "PDF", report.calculation)
    with ui.row().classes("w-full items-center gap-x-3 gap-y-2"):
        button = c.button("Unduh lembar hitung", "download", save).mark("unduh-lembar-hitung")
        ui.label("PDF hitungan lengkap di potongan yang paling menentukan untuk lentur positif, lentur negatif, geser, dan torsi. Potongan lain diunduh dari Rincian potongan."
                 ).classes("teks-bantu grow basis-[320px]")


def build() -> None:
    c.page_title("Tulangan Box", "Lentur, geser, dan torsi memanjang di setiap segmen", "grid_on")
    c.live(state_line)
    watcher = ui.element("div").classes("hidden")
    SESSION.listen(watcher, RECHECK.follow)
    RECHECK.follow()

    def content() -> None:
        if not SESSION.results.solved:
            _missing()
            return
        _run_card()
        state = view()

        @ui.refreshable
        def tab() -> None:
            if state["tab"] != "atur" and not (SESSION.results.rebar and SESSION.results.rebar.cuts):
                with c.card():
                    ui.label("Tekan Hitung tulangan untuk mengisi bagian ini.").classes("teks-sub").mark("belum-dihitung")
                return
            view()
            TABS[state["tab"]][1](state)

        def pick(e: Any) -> None:
            state["tab"] = e.value
            tab.refresh()

        with ui.tabs(value=state["tab"], on_change=pick).props(
                "no-caps inline-label align=left active-color=primary").classes("w-full").mark("tab-tulangan"):
            for key, (title, _) in TABS.items():
                ui.tab(key, label=title)
        with ui.column().classes("w-full gap-5"):
            tab()

    c.live(content, "w-full gap-5", key=_signature)
