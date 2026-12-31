"""Tab Iterasi di halaman Hasil Analisis: jumlah tendon bawah dan tebal web terkecil yang masih memenuhi batas tegangan."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from nicegui import background_tasks, ui

from bcat.analysis import store
from bcat.analysis.check import KINDS
from bcat.analysis.iterate import THICKEST, Search, Tried, WebNeed, span_name
from bcat.analysis.iterate_report import (arm_principal, block_name, bottom_limit, bottom_line, enough, needed_line, principal_line,
                                          segment_rows, span_rows, table_step, web_line, zone_rows)
from bcat.analysis.limits import STATES
from bcat.segmentation.issues import joined, num, parse_number, warning
from bcat.segmentation.web_zones import web_text
from bcat.ui import charts, iterating, shell
from bcat.ui import components as c
from bcat.ui.civil import ACTIVITY, duration, report_area, work
from bcat.ui.iterating import BENCH, OWNER, Board, Pick
from bcat.ui.pages.stress import segment_title
from bcat.ui.state import SESSION

_REASONS = {"principal": "Principal", "shear": "Geser ultimit", "duct": "Ducting", "least": "Web paling tipis"}
#: Isian Dipakai yang masih masuk akal: tendon per web, dan tebal web dalam m.
_MOST = {"tendons": (0.0, 40.0), "webs": (0.15, THICKEST)}
_SOLVED = "Civil NX"


def _origin(tried: Tried) -> str:
    return _SOLVED if tried.exact else "perkiraan"


def _piers() -> list[tuple[str, float]]:
    return [(p.id, p.station) for p in SESSION.project.piers]


# --- pencarian ------------------------------------------------------------------------------------

def searching() -> bool:
    rules = SESSION.project.iteration
    return (rules.tendons or rules.webs) and "" in SESSION.results.solved


def _missing() -> None:
    """Sebab pencariannya belum bisa dijalankan, atau yang perlu diketahui lebih dulu."""
    r, rules = SESSION.results, SESSION.project.iteration
    if "" not in r.solved:
        ui.label("Pencarian berangkat dari hasil analisis desain sekarang, dan hasil itu belum ada. Jalankan analisis dulu di tab "
                 "Analisis.").classes("text-sm").mark("iterasi-tanpa-hasil")
    elif not (rules.tendons or rules.webs):
        ui.label("Pilih Tendon bawah, Tebal web, atau keduanya.").classes("text-sm")
    board = BENCH.board
    if board and board.proposal and board.state == "fits" and board.rules_changed:
        ui.label("Isian di atas berubah sesudah usulan di bawah dibuat. Cari lagi supaya sesuai.").classes("text-sm").mark("iterasi-isian-berubah")


def _round_time() -> str:
    try:
        found = SESSION.results.analysis
    except store.StoreError:
        found = None
    spent = found.models[""].seconds if found and "" in found.models else 0
    return f" Analisis terakhir model lengkap butuh {duration(spent)}." if spent else ""


def _history(board: Board) -> None:
    search = board.search

    def row(number: str, tried: Tried, source: str) -> tuple[str, ...]:
        worst, web = max(tried.spans, key=lambda s: s.over), arm_principal(search, tried)
        return (number, source, " / ".join(map(str, tried.choice.tendons)), " / ".join(map(web_text, tried.choice.webs)),
                f"{c.show(worst.stress)}\nbatas {c.show(worst.bottom.limit)}" if worst.bottom else "-",
                f"{c.show(web.value)}\nbatas {c.show(web.limit)}" if web else "-", c.show(tried.weight, 0))

    rows = [row(str(x.number), x.tried, x.source) for x in board.rounds]
    if board.proposal and not board.proposal.tried.exact:
        rows.append(row("Usulan", board.proposal.tried, "Perkiraan"))
    c.section_title("Riwayat putaran")
    c.plain_table(["Putaran", "Asal", "Tendon bawah|per web", "Tebal web|m", "Tarik serat bawah|MPa", "Principal|MPa", "Berat box|kN"], rows,
                  left=4).mark("riwayat-iterasi")
    ui.label("Tebal web berurutan menurut ruas di tabel Tebal web. Tarik dan principal yang ditulis adalah yang paling dekat dengan "
             "batasnya, dan principal di pier table tidak ikut.").classes("teks-bantu")


def _controls() -> None:
    def stopping() -> None:
        board = BENCH.board
        running = bool(board and board.running and ACTIVITY.owner == OWNER)
        stop.set_visibility(running)
        stop.set_enabled(running and not board.stop)
        stop.set_text("Berhenti sesudah putaran ini" if running and board.stop else "Hentikan sesudah putaran ini")

    def halt() -> None:
        if BENCH.board:
            BENCH.board.stop = True
        stopping()

    def result() -> None:
        _missing()
        if board := _current():
            _history(board)

    with c.card("Cari nilai terkecil", "tune", "Jumlah tendon bawah dan tebal web terkecil yang tegangannya masih memenuhi batas."):
        with ui.row().classes("items-center gap-x-6 gap-y-1"):
            c.switch("Tendon bawah", "iteration.tendons", hint="Jumlah tendon bawah setiap bentang")
            c.switch("Tebal web", "iteration.webs", hint="Tebal web setiap ruas di luar pier table")
        with c.fields(190):
            c.number("Kelipatan tebal web", "iteration.web_step", unit="cm", factor=100)
            c.number("Web paling tipis", "iteration.web_least", unit="m")
            c.number("Sisa sampai batas", "iteration.spare", unit="MPa",
                     hint="Cadangan yang harus tersisa untuk tarik serat bawah dan principal")
        with ui.row().classes("items-center gap-x-3 gap-y-2"):
            look = c.button("Cari perkiraan", "search", lambda: work(OWNER, searching, iterating.estimate)).mark("cari-perkiraan")
            run = c.button("Iterasi dengan Civil NX", "autorenew", lambda: work(OWNER, searching, iterating.iterate), main=True).mark("iterasi")
            stop = c.button("Hentikan sesudah putaran ini", "stop", halt).mark("hentikan-iterasi")
        report_area(OWNER, run, searching, look)
        ui.timer(0.5, stopping)
        stopping()
        c.live_label(lambda: "Cari perkiraan tidak memakai Civil NX, dan biasanya selesai dalam satu sampai dua menit. Iterasi menganalisis "
                     f"usulannya, memperbaiki perkiraan dari hasilnya, dan berulang sampai usulannya tetap, paling banyak {iterating.ROUNDS} "
                     f"putaran.{_round_time()}", "teks-bantu")
        ui.label("Desain Anda tidak berubah sampai Anda menekan Pakai di desain. Model iterasinya disimpan di folder model dengan nama "
                 "sendiri, berakhiran _iterasi.").classes("teks-bantu")
        c.live(result)


def _current() -> Board | None:
    """Pencarian yang masih bisa ditampilkan untuk desain sekarang."""
    board = BENCH.board
    return board if board and board.proposal and board.state != "old" else None


# --- yang dipakai ----------------------------------------------------------------------------------

def _pick(rows: list[Pick], index: int, kind: str, name: str, changed: Callable[[], None]) -> None:
    """Centang dan isian satu baris di kolom Dipakai."""
    whole = kind == "tendons"
    low, high = _MOST[kind]

    def tick(e: Any) -> None:
        rows[index] = Pick(bool(e.value), rows[index].value)
        changed()

    def typed() -> None:
        try:
            value = parse_number(field.value or "")
            if whole and value != int(value):
                raise ValueError("Bilangan bulat.")
            if not low <= value <= high:
                raise ValueError(f"{num(low)}–{num(high)}")
        except ValueError as exc:
            field.error = str(exc)
            return
        field.error = None
        if value != rows[index].value:
            rows[index] = Pick(True, value)
            box.set_value(True)
            changed()

    with ui.row().classes("items-center gap-2 no-wrap w-fit ml-auto"):
        box = ui.checkbox(value=rows[index].on, on_change=tick).props(f'dense aria-label="Pakai {name}"').mark(f"pakai-{kind}-{index}")
        field = ui.input(value=str(int(rows[index].value)) if whole else web_text(rows[index].value)).props(
            f'debounce=350 inputmode=decimal autocomplete=off aria-label="Nilai yang dipakai, {name}"').classes("w-20").mark(
                f"nilai-{kind}-{index}").without_auto_validation()
        field.on_value_change(typed)


# --- tendon bawah ------------------------------------------------------------------------------------

def _tendons(board: Board, changed: Callable[[], None]) -> None:
    proposal = board.proposal
    last, limit = proposal.tried, bottom_limit(board.start)
    with c.card("Tendon bawah", "cable", "Tarik serat bawah di Layan III, dan jumlah tendon bawah terkecil yang memenuhinya."):
        lines = [("Sekarang", "one", bottom_line(board.start))]
        if proposal.choice != board.search.start:
            lines.append((f"Usulan, {_origin(last)}", "two", bottom_line(last)))
        c.chart(charts.deck_chart(lines, _piers(), "Tegangan serat bawah (MPa)", " MPa", 2, [("Batas tarik", limit)] if limit is not None else (),
                                  shell.dark()), "Tegangan serat bawah Layan III", "h-80").mark("grafik-serat-bawah")
        with c.table(["Bentang", "Sekarang|per web", "Tarik terbesar|MPa", "Usulan|per web", f"Tarik terbesar|MPa, {_origin(last)}", "Batas|MPa",
                      "Dipakai|per web"]):
            for x in span_rows(board.search, proposal):
                with ui.element("tr"):
                    for k, text in enumerate((span_name(x.span), str(x.now), _tension(x.before), str(x.count), _tension(x.after),
                                              c.show(x.limit) if x.limit is not None else "-")):
                        over = x.after.over if k == 4 else x.before.over if k == 2 else -1.0
                        with c.cell("kiri" if not k else "salah" if over > 1e-9 else "utama" if k == 3 else ""):
                            ui.label(text)
                    with c.cell():
                        _pick(board.tendons, x.span, "tendons", span_name(x.span), changed)
        c.issue_list([warning(span_name(i), f"tetap {board.search.start.tendons[i]} per web. {text}") for i, text in sorted(proposal.refused.items())]
                     + [warning(span_name(i), text) for i, text in sorted(proposal.clashes.items())])
        ui.label("Letak tendonnya dari generator tendon bawah, menurut aturan di halaman Tendon. Bentang yang jumlahnya tetap tidak "
                 "disentuh. Tekan dan tarik saat pelaksanaan ikut dicek, karena terlalu banyak tendon juga bisa melewati batas.").classes(
                     "teks-bantu")


def _tension(state: Any) -> str:
    return c.show(state.stress) if state.bottom else "-"


# --- tebal web -----------------------------------------------------------------------------------------

def _why(search: Search, need: WebNeed | None, state: str = "") -> str:
    if need is None:
        return _REASONS["least"]
    cause = STATES[state][0] if state else need.shear_cause if need.reason == "shear" else ""
    return f"{_REASONS[need.reason]}, {segment_title(block_name(search, need.element))}\nsta {num(need.station, 1)}{', ' + cause if cause else ''}"


def _use(value: float, limit: float) -> str:
    return f"{c.show(value)}\nbatas {c.show(limit)}"


def _webs(board: Board, changed: Callable[[], None]) -> None:
    proposal, search = board.proposal, board.search
    first, last, moved = board.start, proposal.tried, proposal.choice != search.start
    with c.card("Tebal web", "straighten", "Principal di web terhadap batasnya, dan tebal web terkecil yang memenuhi principal, geser ultimit, dan "
                "ducting."):
        lines = [("Sekarang", "one", principal_line(first)), *([(f"Usulan, {_origin(last)}", "two", principal_line(last))] if moved else [])]
        c.chart(charts.deck_chart(lines, _piers(), "Principal / batas (%)", "%", 0, [("Batas", 100.0)], shell.dark()),
                "Principal di web terhadap batasnya", "h-72").mark("grafik-principal")
        lines = [("Sekarang", "one", web_line(first)), *([("Usulan", "two", web_line(last))] if moved else []),
                 ("Diperlukan", "three", needed_line(last))]
        c.chart(charts.deck_chart(lines, _piers(), "Tebal satu web (m)", " m", 2, (), shell.dark(), dashed=("Diperlukan",)),
                "Tebal web yang ada dan yang diperlukan", "h-72").mark("grafik-tebal-web")
        ui.label("Principal ditampilkan sebagai persen dari batasnya, karena batasnya berbeda saat pelaksanaan dan saat layan. Garis "
                 "Diperlukan menunjukkan ruas mana yang masih bisa dibagi lagi di halaman Penampang.").classes("teks-bantu")
        with c.table(["Ruas", "Sekarang|m", "Principal|MPa", "Usulan|m", f"Principal|MPa, {_origin(last)}", "Geser ultimit|MPa", "<Yang menentukan",
                      "Dipakai|m"]):
            for j, x in enumerate(zone_rows(search, proposal)):
                shear = x.shear.shear if x.shear else None
                texts = ((x.name, "kiri kalimat"), (web_text(x.now), ""), (_use(x.before.value, x.before.limit) if x.before else "-", _red(x.before)),
                         (web_text(x.web), "utama"), (_use(x.after.value, x.after.limit) if x.after else "-", _red(x.after)),
                         (_use(shear.stress, shear.limit) if shear else "-", "salah" if shear and shear.ratio > 1 + 1e-6 else ""),
                         (_why(search, x.governs, x.state), "kiri kalimat"))
                with ui.element("tr"):
                    for text, kind in texts:
                        with c.cell(kind):
                            _two_lines(text)
                    with c.cell():
                        _pick(board.webs, j, "webs", x.name, changed)
        if step := table_step(search, last):
            c.issue_list([warning("Sambungan pier table", f"tebal web pier table tetap {web_text(step[0])} m, dan segmen di sebelahnya menjadi "
                                  f"{web_text(step[1])} m. Periksa peralihannya di halaman Penampang.")])
        with ui.expansion("Kebutuhan setiap segmen").props("dense").classes("w-full text-sm").mark("kebutuhan-segmen"):
            c.plain_table(["Segmen", "Sekarang|m", "Usulan|m", "Diperlukan|m", "Yang menentukan"],
                          [(segment_title(x.name), c.show(x.now), c.show(x.web), c.show(enough(x.need), 3), _reason(x.need))
                           for x in segment_rows(search, last)],
                          align_last=True, tall=True)
        c.rich("Geser ultimit menurut AASHTO LRFD 2020 Ps. 5.12.5.3.8c: tegangan geser V_u terhadap φ 0,995 √f'c dengan φ 0,75, atau bersama "
               "torsinya terhadap 1,245 √f'c, mana yang memerlukan web lebih tebal. Diameter ducting paling besar 0,54 tebal web (Ps. 5.4.6.2).",
               "teks-bantu")
        ui.label("Sengkang, lentur ultimit, dan lentur melintang belum dicek di aplikasi ini. Tebal web usulan masih harus lolos di sana.").classes(
            "teks-bantu").mark("belum-dicek")


def _red(found: Any) -> str:
    return "salah" if found and not found.ok else ""


def _reason(need: WebNeed) -> str:
    return _REASONS[need.reason] if need.needed <= THICKEST else f"{_REASONS[need.reason]}, tidak bisa diatasi tebal web"


def _two_lines(text: str) -> None:
    first, _, more = text.partition("\n")
    ui.label(first)
    if more:
        ui.html(f"<small>{more}</small>", sanitize=False)


# --- yang tersisa ----------------------------------------------------------------------------------------

def _ranges(found: tuple[tuple[float, float], ...]) -> str:
    return ", ".join(num(a, 1) if b - a < 0.05 else f"{num(a, 1)}–{num(b, 1)}" for a, b in found)


def _left(board: Board) -> None:
    proposal = board.proposal
    with c.card("Yang tidak bisa diperbaiki di sini", "report", "Batas yang masih terlampaui sesudah usulan di atas dipakai."):
        rows = [(f"{STATES[p.state][0]}\n{KINDS[p.kind]}", c.show(p.worst.value), c.show(p.worst.bound), num(p.worst.station, 1),
                 _ranges(p.ranges), p.why) for p in proposal.problems]
        if proposal.sheared:
            worst = max(proposal.sheared, key=lambda n: n.shear.ratio)
            names = sorted({n.station for n in proposal.sheared})
            follows = [board.search.shares[n.element, n.end].sum() for n in proposal.sheared]       # 0 = di pier table
            why = ("Tempatnya di pier table, yang tebal webnya tidak diubah di sini." if max(follows) < 1e-9 else
                   "Tebalnya mengikuti pier table, yang tidak diubah di sini." if max(follows) < 1 - 1e-6 else
                   "Tebal web usulannya belum cukup di sini." if board.search.rules.webs else "Tebal web tidak dicentang.")
            rows.append((f"Geser ultimit\n{worst.shear_cause}", c.show(worst.shear.stress), c.show(worst.shear.limit), num(worst.station, 1),
                         _ranges(_runs(names)), f"Perlu web {c.show(max(n.needs['shear'] for n in proposal.sheared))} m. {why}"))
        if rows:
            c.plain_table(["Keadaan", "Terbesar|MPa", "Batas|MPa", "Di sta|m", "Terlampaui di sta|m", "Sebabnya"], rows,
                          align_last=True).mark("tabel-tersisa")
        else:
            c.issue_list([], "Semua batas tegangan terpenuhi dengan usulan ini.")
        if proposal.ducts:
            c.section_title("Temuan ducting yang baru")
            c.issue_list([warning(*text.split(": ", 1)) for text in proposal.ducts])


def _runs(stations: list[float]) -> tuple[tuple[float, float], ...]:
    """Stasiun yang berdekatan menjadi satu ruas."""
    out: list[tuple[float, float]] = []
    for s in stations:
        if out and s - out[-1][1] < 6.0:
            out[-1] = out[-1][0], s
        else:
            out.append((s, s))
    return tuple(out)


# --- pakai ---------------------------------------------------------------------------------------------------

def changes(board: Board) -> list[str]:
    search, new = board.search, board.picked
    out = [f"{span_name(i)}: tendon bawah {a} menjadi {b} per web" for i, (a, b) in enumerate(zip(search.start.tendons, new.tendons)) if a != b]
    return out + [f"{z.name}: web {web_text(a)} menjadi {web_text(b)} m" for z, a, b in zip(search.zones, search.start.webs, new.webs)
                  if abs(a - b) > 1e-9]


def _apply(board: Board) -> Callable[[], None]:
    """Ringkasan yang akan dipakai, dan tombolnya. Mengembalikan fungsi untuk memperbaruinya."""
    search = board.search

    def ready() -> bool:
        return board.state == "fits" and board.picked != search.start and not board.trouble

    @ui.refreshable
    def summary() -> None:
        if board.state == "used":
            ui.label("Usulan ini sudah dipakai di desain. Undo mengembalikan desain sebelumnya.").classes("text-sm").mark("sudah-dipakai")
            return
        if not (rows := changes(board)):
            ui.label("Belum ada yang dicentang di kolom Dipakai, atau nilainya sama dengan yang sekarang.").classes("teks-sub").mark(
                "tidak-ada-yang-dipakai")
            return
        with ui.column().classes("gap-0"):
            for text in rows:
                ui.label(text).classes("text-sm")
        if board.trouble:
            c.issue_list([warning("Tidak bisa dipakai", board.trouble)], "")
            return
        if (seen := board.seen) is None:
            ui.label("Menghitung nilai ini").classes("teks-bantu").mark("menghitung-pilihan")
            return
        worst, web, first = max(seen.spans, key=lambda s: s.over), arm_principal(search, seen), board.start
        with ui.row().classes("gap-x-8 gap-y-2").mark("ringkasan-dipakai"):
            if worst.bottom:
                c.metric("Tarik serat bawah terbesar", f"{c.show(worst.stress)} MPa", f"batas {c.show(worst.bottom.limit)} MPa")
            if web:
                c.metric("Principal di luar pier table", f"{c.show(web.value)} MPa", f"batas {c.show(web.limit)} MPa")
            c.metric("Berat box", f"{c.show(seen.weight, 0)} kN",
                     f"sekarang {c.show(first.weight, 0)} kN, {_percent(seen.weight / first.weight - 1)}")
        thin = [z.name for j, z in enumerate(search.zones) if search.required(seen)[j] > seen.choice.webs[j] + 1e-6]
        loose = [span_name(i) for i, s in enumerate(seen.spans) if s.over > 1e-6]
        c.issue_list([*([warning("Tendon bawah", f"tarik serat bawah {joined(loose)} melewati batas dengan nilai ini.")] if loose else []),
                      *([warning("Tebal web", f"ruas {joined(thin)} belum cukup tebal dengan nilai ini.")] if thin else [])],
                     "Tarik serat bawah dan tebal webnya memenuhi batas" + ("." if seen.exact else " menurut perkiraan."))
        ui.label("Nilai ini sudah dianalisis di Civil NX, jadi hasilnya langsung tampil di semua tab." if iterating.analysed(board, board.picked) else
                 "Nilai ini belum dianalisis di Civil NX. Sesudah dipakai, jalankan analisis lagi.").classes("text-sm").mark("asal-dipakai")

    with c.card("Pakai di desain", "check", "Hanya baris yang dicentang di kolom Dipakai. Nilainya boleh Anda ganti dulu."):
        summary()
        button = c.button("Pakai di desain", "check", lambda: work(f"{OWNER}-pakai", ready, lambda: iterating.use(board)),
                          main=True).mark("pakai-usulan")
        button.set_visibility(board.state != "used")
        report_area(f"{OWNER}-pakai", button, ready)
        ui.label("Bisa dikembalikan dengan Undo. Berat segmen ikut berubah, jadi periksa lagi panjang segmen dan cadangan momen tendon kantilever di "
                 "halaman Segmentasi dan Tendon.").classes("teks-bantu")

    def update() -> None:
        summary.refresh()
        button.set_enabled(ready() and not ACTIVITY.owner)
        button.set_visibility(board.state != "used")
    return update


def _percent(share: float) -> str:
    return f"{'+' if share > 0 else ''}{c.show(share * 100, 1)}%"


def _result() -> None:
    board = BENCH.board
    if board and board.proposal and board.state == "old":
        ui.label("Desain atau batas tegangannya berubah sejak pencarian terakhir, jadi usulannya tidak ditampilkan lagi. Cari lagi.").classes(
            "teks-sub").mark("iterasi-lama")
        return
    if (board := _current()) is None:
        return
    update: list[Callable[[], None]] = []

    def changed() -> None:
        background_tasks.create(iterating.look(board, update[0]), name="nilai yang dipakai")
    _tendons(board, changed)
    _webs(board, changed)
    _left(board)
    update.append(_apply(board))
    if board.seen is None and not board.trouble:  # halamannya ditinggalkan saat nilainya masih dihitung
        changed()


def build_tab(state: dict[str, Any]) -> None:
    _controls()
    c.live(_result, "w-full gap-5")
