"""Halaman Construction Stage: garis waktu, gambar setiap stage, durasi, selisih mulai pier, dan urutan closure."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from nicegui import ui

from bcat.fem.stage_marks import StageMark
from bcat.project.model import MainPier, Project, SegmentDays
from bcat.stages.plan import CODE_NAMES, CODES, closure_steps
from bcat.stages.state import StageState, describe
from bcat.ui import components as c
from bcat.ui import drawings
from bcat.ui.model_drawing import INK, model_symbols, model_view, pier_region
from bcat.ui.pages.layout import legend
from bcat.ui.state import SESSION

SHORING = {"stressed": "Sesudah stressing bentang samping", "dismantle": "Bersama pembongkaran traveller"}
FIXITY = {"last": "Sesudah closure di kedua sisinya", "first": "Sesudah closure pertama"}

#: Gambar satu stage: bentuk jembatannya, atau model yang dikirim ke MIDAS.
PICTURES = {"bridge": "Jembatan", "model": "Model"}

SDL_HINT = "Stage-nya ada bila bebannya diisi di halaman Pembebanan"
#: Durasi yang boleh kosong atau butuh keterangan: arti kosongnya, dan keterangannya.
OPTIONAL = {"closure_wet_middle": ("sama", "Closure bentang tengah; kosong = sama dengan closure samping"),
            "barrier": ("", SDL_HINT), "asphalt": ("", SDL_HINT),
            "sgcw_segment": ("sekaligus", "Lama setiap segmen cor SGCW; kosong = semua segmen di satu stage")}


# --- isian ------------------------------------------------------------------------------

def _durations() -> None:
    with c.card("Durasi", "schedule", "Dalam hari."):
        for title, names in (
            ("Pier table", (("Pier", "pier"), ("Pengecoran", "pier_table_cast"), ("Stressing", "pier_table_stress"))),
            ("Siklus segmen", (("Traveller SG01", "traveller_first"), ("Traveller maju", "traveller"),
                               ("Beton basah", "wet_concrete"), ("Segmen aktif", "cast"), ("Stressing", "stress"))),
            ("SGCW", (("Sekaligus", "sgcw"), ("Tiap segmen", "sgcw_segment"))),
            ("Closure", (("Traveller maju", "closure_traveller"), ("Beton basah", "closure_wet"),
                         ("Beton basah tengah", "closure_wet_middle"), ("Closure aktif", "closure_cast"),
                         ("Stressing", "closure_stress"))),
            ("Penyelesaian", (("Bongkar perancah", "shoring"), ("Lepas fiksasi", "fixity"),
                              ("Bongkar traveller", "dismantle"), ("Barrier", "barrier"), ("Aspal", "asphalt"), ("Rangkak-susut", "long_term"))),
        ):
            c.section_title(title)
            with c.fields(130):
                for label, name in names:
                    empty, hint = OPTIONAL.get(name, ("", ""))
                    c.number(label, f"durations.{name}", unit="hari", optional=bool(empty), empty=empty, hint=hint)
            if title == "SGCW":
                ui.label("Bila lama tiap segmen kosong, semua segmen SGCW aktif di satu stage. Bila diisi, setiap segmen "
                         "punya stage sendiri dari ujung dek, dan segmen terakhirnya selesai saat closure samping bisa "
                         "dimulai.").classes("teks-bantu")
        c.section_title("Umur beton")
        with c.fields(130):
            c.number("Saat diaktifkan", "durations.concrete_age", unit="hari")
        _segments()


def _segments() -> None:
    c.section_title("Segmen dengan durasi sendiri")
    rows = SESSION.project.durations.segments
    if rows:
        with c.table(["Segmen", "Traveller|hari", "Beton basah|hari", "Segmen aktif|hari", "Stressing|hari", ""]):
            for i in range(len(rows)):
                path = f"durations.segments.{i}"
                with ui.element("tr"):
                    with c.cell("kiri"):
                        c.number(path=f"{path}.segment", integer=True, hint="Nomor segmen").classes("w-20")
                    for name in ("traveller", "wet_concrete", "cast", "stress"):
                        with c.cell():
                            c.number(path=f"{path}.{name}", optional=True, empty="umum").classes("w-20")
                    with c.cell():
                        c.small_button("delete", "Hapus baris", lambda i=i: c.attempt(
                            lambda p: p.durations.segments.pop(i)))

    def add(p: Project) -> None:
        used = {s.segment for s in p.durations.segments}
        p.durations.segments.append(SegmentDays(segment=next(n for n in range(1, len(used) + 2) if n not in used)))
    c.button("Segmen", "add", lambda: c.attempt(add)).props("dense").mark("tambah-durasi-segmen")


def _order() -> None:
    project = SESSION.project
    with c.card("Urutan", "low_priority"):
        c.section_title("Hari mulai setiap pier")
        with c.fields(110):
            for i, p in enumerate(project.piers):
                c.number(p.id, f"piers.{i}.start_day", unit="hari")
        c.section_title("Urutan closure")
        with c.fields(110):
            for i in range(len(project.spans)):
                step = next(k for k, spans in enumerate(closure_steps(project), 1) if i in spans)
                c.number(f"S{i + 1:02d}", f"spans.{i}.closure_order", optional=True, integer=True, empty=f"{step}")
        ui.label("Kosong berarti dari ujung jembatan ke tengah. Nomor yang sama dikerjakan bersamaan.").classes(
            "teks-bantu")
        c.section_title("Pelepasan penahan sementara")
        c.choice("Perancah SGCW", "stages.shoring_release", SHORING).classes("w-full")
        if any(isinstance(p, MainPier) and p.kind == "bearing" for p in project.piers):
            c.choice("Fiksasi sementara di pier dengan bearing", "stages.fixity_release", FIXITY).classes("w-full")
        c.section_title("Berat closure basah di setiap lengan")
        with c.fields(150):
            c.number("Closure samping", "stages.side_share", unit="%", factor=100,
                     hint="Sisanya dipikul SGCW di perancah")
            c.number("Closure tengah", "stages.middle_share", unit="%", factor=100,
                     hint="50% = dibagi rata ke dua lengan")


# --- hasil ------------------------------------------------------------------------------

def _timeline() -> None:
    r = SESSION.results
    if not r.schedule.stages:
        ui.label("Tersedia setelah tata letak dan tendon benar.").classes("teks-sub")
        return
    end = r.schedule.construction_end

    def days(value: float) -> str:
        return f"{c.show(value, 0 if value == int(value) else 1)} hari"

    with ui.row().classes("gap-x-8 gap-y-3"):
        c.metric("Stage", str(len(r.schedule.stages)))
        c.metric("Pelaksanaan", days(end))
        c.metric("Sampai", days(end + r.project.durations.long_term), "dengan rangkak-susut")
    c.drawing(drawings.timeline(r.project, r.schedule))
    legend([(name, drawings.TIMELINE_FILL[key]) for key, name in drawings.TIMELINE_NAME.items()])


def _table() -> None:
    stages = SESSION.results.schedule.stages
    if not stages:
        ui.label("Belum ada stage.").classes("teks-sub")
        return
    c.plain_table(["Stage", "Hari mulai", "Lama|hari", "Pekerjaan"],
                  [(s.name, c.format_number(s.day), c.format_number(s.duration), describe(SESSION.project, s.events)) for s in stages],
                  align_last=True)
    codes = dict.fromkeys(CODES[e.kind] for s in stages for e in s.events)
    ui.label("Kode: " + "; ".join(f"{k} = {CODE_NAMES[k].lower()}" for k in codes) + ".").classes("teks-bantu")


def _groups(k: int) -> None:
    """Group yang diaktifkan dan dilepas di satu stage, dengan arti dan besarnya."""
    r = SESSION.results
    text = {(m.is_load, m.group): m.text for m in r.stage_marks[k]}
    s, size = r.model.stages[k], {g.name: f"{len(g.elements)} elemen" if g.elements else f"{len(g.nodes)} node" for g in r.model.groups}
    rows = [(title, name, size[name] if load is None else text.get((load, name), "")) for title, names, load in (
        ("Activate elemen", s.elements, None), ("Activate boundary", s.boundaries_on, False),
        ("Deactivate boundary", s.boundaries_off, False), ("Activate beban", s.loads_on, True),
        ("Deactivate beban", s.loads_off, True)) for name in names]
    if rows:
        c.plain_table(["Perubahan", "Group", "Keterangan"], rows, left=2, align_last=True)
    else:
        ui.label("Tidak ada perubahan; hanya waktu yang berjalan.").classes("teks-sub")


def _notation(kinds: set[str], symbols: Callable[[set[str]], list[tuple[str, str]]] = drawings.stage_symbols,
              keep: str = drawings.CHANGE_COLOR["keep"]) -> None:
    """Arti warna dan simbol boundary dan beban."""
    change = drawings.CHANGE_COLOR
    legend([(f"{drawings.CHANGE_NAME[key]} ({sign})", change[key]) for key, sign in (("on", "+"), ("off", "−"))]
           + [("Tetap aktif", keep)])
    with ui.row().classes("keterangan-warna gap-x-4 gap-y-1"):
        for name, picture in symbols(kinds):
            with ui.row().classes("items-center gap-1 no-wrap"):
                ui.html(picture, sanitize=False)
                ui.label(name).classes("teks-bantu")


def stage_picker(names: Sequence[str], view: dict, changed: Callable[[], None]) -> None:
    """Pilih satu stage lewat namanya, penggeser, atau tombol. ``view["stage"]``: nomor urut pilihannya."""
    def go(k: int) -> None:
        k = min(max(int(k), 0), len(names) - 1)
        if k != view["stage"]:
            view["stage"] = k
            slider.set_value(k)
            choice.set_value(k)
            changed()

    with ui.row().classes("w-full items-center gap-3"):
        choice = ui.select(dict(enumerate(names)), value=view["stage"], label="Stage",
                           on_change=lambda e: go(e.value)).props("outlined dense options-dense").classes("w-56").mark("pilih-stage")
        with ui.row().classes("flex-1 min-w-[260px] items-center gap-3 no-wrap"):
            c.small_button("chevron_left", "Stage sebelumnya", lambda: go(view["stage"] - 1)).mark("stage-mundur")
            slider = ui.slider(min=0, max=len(names) - 1, step=1, value=view["stage"], on_change=lambda e: go(e.value)).props(
                'debounce=40 aria-label="Stage"').classes("flex-1").mark("geser-stage")
            c.small_button("chevron_right", "Stage berikutnya", lambda: go(view["stage"] + 1)).mark("stage-maju")


def stage_browser(view: dict, changed: Callable[[], None] = lambda: None, groups: bool = False) -> None:
    """Gambar satu stage dengan penggesernya, dipakai halaman ini dan Pratinjau. ``view["stage"]``:
    stage pilihan; ``groups`` menambah tabel group yang berubah."""
    states = SESSION.results.stage_states
    if not states:
        ui.label("Tersedia setelah tata letak dan tendon benar.").classes("teks-sub")
        return
    if view["stage"] is None or view["stage"] >= len(states):
        view["stage"] = len(states) - 1

    def show() -> None:
        draw()
        changed()

    def pick(key: str, value: str | int) -> None:
        view[key] = value
        part.set_visibility(view["picture"] == "model")
        draw()

    piers = SESSION.project.piers
    if view.setdefault("part", -1) >= len(piers):
        view["part"] = -1
    stage_picker([s.stage.name for s in states], view, show)
    with ui.row().classes("w-full items-center gap-3"):
        ui.toggle(PICTURES, value=view.setdefault("picture", "bridge"), on_change=lambda e: pick("picture", e.value)).props(
            'no-caps unelevated padding="4px 12px"').mark("pilih-gambar")
        part = ui.select({-1: "Seluruh jembatan", **{i: p.id for i, p in enumerate(piers)}}, value=view["part"], label="Bagian",
                         on_change=lambda e: pick("part", e.value)).props("outlined dense options-dense").classes("w-44").mark("pilih-bagian")
        part.set_visibility(view["picture"] == "model")
    box = ui.column().classes("w-full gap-3")

    def draw_bridge(state: StageState, marks: Sequence[Sequence[StageMark]], k: int) -> None:
        r = SESSION.results
        with ui.element("div").classes("gambar-lebar"):
            c.drawing(drawings.stage_view(r.project, r.sections, state, r.tendons.tendons, r.paths, r.surface,
                                          marks=marks[k] if marks else (), every=marks), file=f"stage_{state.stage.name}")
        if marks:
            _notation({m.kind for found in marks for m in found})
        else:
            ui.label("Notasi boundary dan beban tampil setelah semua pier punya kolom dan modelnya tanpa kesalahan.").classes("teks-bantu")
        legend([*drawings.STAGE_LEGEND, *((f"Tendon {name.lower()}", drawings.TENDON_COLOR[key])
                                          for key, name in drawings.TENDON_NAME.items())])

    def draw_model(marks: Sequence[Sequence[StageMark]], k: int) -> None:
        r = SESSION.results
        if not marks:
            ui.label("Gambar model tampil setelah semua pier punya kolom dan modelnya tanpa kesalahan.").classes("teks-sub")
            return
        region = None if view["part"] < 0 else pier_region(r.project, r.layout, view["part"])
        with ui.element("div").classes("gambar-lebar"):
            here = "" if region is None else f" {r.project.piers[view['part']].id}"
            c.drawing(model_view(r.project, r.layout, r.model, k, r.active_elements[k], marks, region),
                      f"Model{here} di stage {r.model.stages[k].name}", f"model{here}_{r.model.stages[k].name}")
        _notation({m.kind for found in marks for m in found}, model_symbols, INK)
        ui.label("Tunjuk node, elemen, link, atau boundary untuk nomor dan ukurannya. Pilih satu pier supaya nomor nodenya tertulis.").classes("teks-bantu")

    def draw() -> None:
        r, k = SESSION.results, view["stage"]
        state, marks = states[k], r.stage_marks
        s = state.stage
        box.clear()
        with box:
            with ui.row().classes("w-full items-baseline gap-x-4 gap-y-1"):
                ui.label(describe(r.project, s.events)).classes("text-sm font-medium").mark("isi-stage")
                ui.label(f"{k + 1} dari {len(states)}, hari {c.format_number(s.day)}, "
                         f"lama {c.format_number(s.duration)} hari").classes("teks-sub angka")
            if view["picture"] == "model":
                draw_model(marks, k)
            else:
                draw_bridge(state, marks, k)
            if groups and marks:
                _groups(k)
    draw()


def build() -> None:
    c.page_title("Construction Stage", "Jadwal pelaksanaan dan urutan aktivasi di model", "timeline")
    if not SESSION.project.piers:
        ui.label("Isi pier dulu di halaman Tata Letak.").classes("teks-sub")
        return
    state = c.view_state("stage", stage=0)
    with c.card("Garis waktu", "timeline"):
        c.live(_timeline)
    with c.card("Tahapan pelaksanaan", "layers", "Yang diaktifkan dan dilepas di setiap stage, sama dengan yang dikirim ke MIDAS."):
        c.live(lambda: stage_browser(state, groups=True))
    with c.columns() as (left, right):
        with left:
            _order()
            _durations()
        with right:
            with c.card("Cek stage", "fact_check"):
                c.live(lambda: c.issue_list(SESSION.results.schedule_issues,
                                            "Setiap group aktif sekali, dan struktur tertahan di semua stage."))
            with c.card("Daftar stage", "list"):
                c.live(_table)
