"""Komponen bersama: isian yang terikat ke data proyek, kartu, tabel, dan daftar temuan."""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import Any, Literal

from nicegui import app, ui

from bcat.project.model import Project
from bcat.segmentation.issues import Issue, parse_number
from bcat.ui.state import SESSION, Rejected, get_path, set_path

STATUS_COLOR = {"ok": "positive", "attention": "warning", "empty": "grey-6", "error": "negative"}
STATUS_ICON = {"ok": "check_circle", "attention": "error", "empty": "radio_button_unchecked",
               "error": "cancel"}
STATUS_WORD = {"ok": "lengkap", "attention": "perlu perhatian", "empty": "belum diisi", "error": "salah"}


# --- angka -------------------------------------------------------------------------

def format_number(value: float | None) -> str:
    """Isi kotak isian: koma desimal, tanpa pemisah ribuan, tanpa membulatkan nilainya."""
    if value is None:
        return ""
    text = f"{value:.10f}".rstrip("0").rstrip(".") if abs(value) >= 1e-4 or value == 0 else f"{value:g}"
    return ("0" if text == "-0" else text).replace(".", ",")


def show(value: float | None, digits: int = 2) -> str:
    """Angka hasil: ``411.119`` atau ``1.321,54``. Kosong: tanda hubung."""
    if value is None:
        return "-"
    text = f"{value:,.{digits}f}".translate(str.maketrans(",.", ".,"))
    return text[1:] if text.startswith("-") and not text.strip("-0.,") else text


# --- pembaruan ---------------------------------------------------------------------

def view_state(name: str, **defaults: Any) -> dict[str, Any]:
    """Pilihan tampilan sebuah halaman, terpisah untuk setiap tab atau jendela."""
    state = app.storage.client.setdefault(name, {})
    for key, value in defaults.items():
        state.setdefault(key, value)
    return state


def live(build: Callable[[], None], classes: str = "w-full gap-3", key: Callable[[], Any] | None = None) -> Callable[[], None]:
    """Wadah yang isinya digambar ulang setiap proyek berubah. Hanya untuk hasil, bukan
    isian. Mengembalikan fungsi untuk menggambar ulang. ``key``: digambar ulang hanya bila nilainya
    berubah, jadi isinya boleh isian."""
    box, drawn = ui.column().classes(classes), [None]

    def draw() -> None:
        drawn[0] = key() if key else None
        box.clear()
        with box:
            build()

    def follow() -> None:
        if key is None or key() != drawn[0]:
            draw()

    SESSION.listen(box, follow)                     # sebelum isinya; lihat Session.listen
    draw()
    return draw


def live_label(text: Callable[[], str], classes: str = "") -> ui.label:
    label = ui.label(text()).classes(classes)
    SESSION.listen(label, lambda: label.set_text(text()))
    return label


def attempt(change: Callable[[Project], None], done: str = "") -> bool:
    """Perubahan dari tombol. Penolakan tampil sebagai pesan."""
    client = ui.context.client                    # tombolnya bisa ikut terhapus saat digambar ulang
    try:
        SESSION.edit(change)
    except Rejected as exc:
        ui.notify(str(exc), type="negative", position="bottom-right")
        return False
    if done:
        with client:
            ui.notify(done, position="bottom-right")
    return True


# --- isian -------------------------------------------------------------------------

Read = Callable[[Project], Any]
Write = Callable[[Project, Any], None]


def _bound(path: str | None, read: Read | None, write: Write | None) -> tuple[Read, Write]:
    if path is None:
        assert read and write
        return read, write
    return (read or (lambda p: get_path(p, path)),
            write or (lambda p, v: set_path(p, path, v)))


def _follow(field: Any, sync: Callable[[], None]) -> None:
    """Ikuti perubahan dari tempat lain: batalkan, tab lain, isian yang saling terkait."""
    def update() -> None:
        try:
            sync()
        except (LookupError, AttributeError):     # datanya hilang; halaman segera digambar ulang
            pass
    SESSION.listen(field, update)


def number(label: str = "", path: str | None = None, *, unit: str = "", hint: str = "",
           optional: bool = False, empty: str = "", integer: bool = False, factor: float = 1.0,
           read: Read | None = None, write: Write | None = None) -> ui.input:
    """Isian angka. Nilai yang ditolak tetap terlihat bersama alasannya, dan proyek memakai
    nilai terakhir yang sah. ``factor``: nilai tampil = nilai tersimpan x ``factor``.
    ``empty``: arti kotak kosong, tampil di dalamnya."""
    get, put = _bound(path, read, write)

    def stored() -> float | None:
        value = get(SESSION.project)
        return None if value is None else round(value * factor, 10)

    def parse(text: str | None) -> float | None:
        if not (text or "").strip():
            if optional:
                return None
            raise ValueError("Wajib diisi.")
        value = parse_number(text)
        if integer:
            if value != int(value):
                raise ValueError("Isi dengan bilangan bulat.")
            return int(value)
        return value

    def commit() -> None:
        try:
            value = parse(field.value)
            if value != stored():
                SESSION.edit(lambda p: put(p, value if value is None or factor == 1 else value / factor))
            field.error = None
        except ValueError as exc:                 # termasuk Rejected
            field.error = f"{exc} Yang dipakai: {format_number(stored()) or 'kosong'}."
        except (LookupError, AttributeError):
            field.error = "Data ini sudah tidak ada."

    def sync() -> None:
        value = stored()
        try:
            if field.error is None and parse(field.value) == value:
                return
        except ValueError:
            pass
        if field.error is None:
            field.set_value(format_number(value))

    def tidy() -> None:
        if field.error is None:
            field.set_value(format_number(stored()))

    field = ui.input(label or None, value=format_number(stored()), suffix=unit or None)
    field.without_auto_validation().props("debounce=350 inputmode=decimal autocomplete=off")
    if not label:
        field.props(f'aria-label="{html.escape(hint or path or "isian")}"')
    if hint and label:
        field.tooltip(hint)
    if empty:
        field.props(f'stack-label placeholder="{html.escape(empty)}"')
    field.on_value_change(commit).on("blur", tidy)
    if path:
        field.mark(path)
    _follow(field, sync)
    return field


def text(label: str, path: str, *, area: bool = False, hint: str = "") -> ui.element:
    def commit() -> None:
        try:
            SESSION.set(path, field.value or "")
            field.error = None
        except Rejected as exc:
            field.error = str(exc)

    def sync() -> None:
        value = get_path(SESSION.project, path)
        if field.error is None and (field.value or "").strip() != value.strip():
            field.set_value(value)

    value = get_path(SESSION.project, path)
    field = (ui.textarea if area else ui.input)(label or None, value=value)
    field.without_auto_validation().props("debounce=350 autocomplete=off" + (" autogrow" if area else ""))
    if not label:
        field.props(f'aria-label="{html.escape(hint or path)}"')
    field.on_value_change(commit).mark(path)
    _follow(field, sync)
    return field


def choice(label: str, path: str | None, options: dict[Any, str], *, hint: str = "",
           read: Read | None = None, write: Write | None = None) -> ui.select:
    get, put = _bound(path, read, write)

    def commit() -> None:
        try:
            if field.value != get(SESSION.project):
                SESSION.edit(lambda p: put(p, field.value))
            field.error = None
        except Rejected as exc:
            field.error = str(exc)

    def sync() -> None:
        if field.value != get(SESSION.project):
            field.set_value(get(SESSION.project))

    field = ui.select(options, label=label or None, value=get(SESSION.project))
    field.without_auto_validation()
    if hint:
        field.tooltip(hint)
    if not label:
        field.props(f'aria-label="{html.escape(hint or path or "pilihan")}"')
    field.on_value_change(commit)
    if path:
        field.mark(path)
    _follow(field, sync)
    return field


def check(path: str | None, hint: str, *, text: str = "", read: Read | None = None, write: Write | None = None) -> ui.checkbox:
    return _on_off(ui.checkbox(text), path, hint, read, write)


def switch(text: str, path: str | None = None, *, hint: str = "", read: Read | None = None, write: Write | None = None) -> ui.switch:
    """Pilihan ya atau tidak dengan tulisannya."""
    field = _on_off(ui.switch(text), path, text, read, write)
    if hint:
        field.tooltip(hint)
    return field


def _on_off(field: Any, path: str | None, name: str, read: Read | None, write: Write | None) -> Any:
    get, put = _bound(path, read, write)

    def commit() -> None:
        if bool(field.value) == get(SESSION.project):
            return
        try:
            SESSION.edit(lambda p: put(p, bool(field.value)))
        except Rejected as exc:                   # centangnya kembali ke nilai yang dipakai
            ui.notify(str(exc), type="negative", position="bottom-right")
            field.set_value(get(SESSION.project))

    field.set_value(get(SESSION.project))
    field.props(f'dense aria-label="{html.escape(name)}"').on_value_change(commit)
    if path:
        field.mark(path)
    _follow(field, lambda: field.set_value(get(SESSION.project)))
    return field


def numbers(label: str, path: str, *, hint: str = "", empty: str = "") -> ui.input:
    """Daftar angka dalam satu kotak, dipisah titik koma."""
    def stored() -> list[float]:
        return get_path(SESSION.project, path)

    def parse(text: str | None) -> list[float]:
        return [parse_number(t) for t in (text or "").split(";") if t.strip()]

    def show_list() -> str:
        return "; ".join(map(format_number, stored()))

    def commit() -> None:
        try:
            if parse(field.value) != stored():
                SESSION.set(path, parse(field.value))
            field.error = None
        except Rejected as exc:
            field.error = str(exc)
        except ValueError:
            field.error = "Contoh: 3,2; 2,55; -2,55"

    def sync() -> None:
        if field.error is None and parse(field.value) != stored():
            field.set_value(show_list())

    field = ui.input(label, value=show_list())
    field.without_auto_validation().props("debounce=350 autocomplete=off")
    if hint:
        field.tooltip(hint)
    if empty:
        field.props(f'stack-label placeholder="{html.escape(empty)}"')
    field.on_value_change(commit).mark(path)
    _follow(field, sync)
    return field


# --- stasiun --------------------------------------------------------------------------

def picked_station(state: dict[str, Any]) -> float:
    """Stasiun pilihan, selalu di dalam dek. Mulanya muka inti pier utama pertama."""
    results = SESSION.results
    layout, value = results.layout, state.get("station")
    if value is None:
        pier = results.main_piers[0]
        value = state["station"] = pier.station + pier.core_length / 2
    return min(max(value, layout.deck_start), layout.deck_end)


def station_picker(state: dict[str, Any], redraw: Callable[[], None]) -> None:
    """Penggeser, kotak isian, dan pilihan sisi; disimpan di ``station`` dan ``side``."""
    layout, start = SESSION.results.layout, picked_station(state)

    def move(value: float | None) -> None:
        if value is not None and value != state["station"]:
            state["station"] = value
            slider.set_value(value)
            sync_field()
            redraw()

    with ui.row().classes("w-full items-center gap-x-6 gap-y-2"):
        slider = ui.slider(min=layout.deck_start, max=layout.deck_end, step=0.5, value=start).props(
            'debounce=80 aria-label="Stasiun"').classes("flex-1 min-w-[180px]")
        field = ui.input("Stasiun", value=format_number(start), suffix="m").props("debounce=350").classes(
            "w-36").mark("stasiun").without_auto_validation()
        side = ui.toggle({"before": "Sisi sebelum", "after": "Sisi sesudah"},
                         value=state.setdefault("side", "after")).props(
            'no-caps unelevated padding="4px 12px"').tooltip("Di sambungan, tebal kedua sisinya boleh berbeda")

    def sync_field() -> None:
        field.error = None
        field.set_value(format_number(state["station"]))

    def typed() -> None:
        now = SESSION.results.layout
        try:
            value = parse_number(field.value or "")
        except ValueError as exc:
            field.error = str(exc)
            return
        if not now.deck_start <= value <= now.deck_end:
            field.error = f"{format_number(now.deck_start)}–{format_number(now.deck_end)}"
            return
        field.error = None
        if value != state["station"]:
            state["station"] = value
            slider.set_value(value)
            redraw()

    def switch(e: Any) -> None:
        state["side"] = e.value
        redraw()

    slider.on_value_change(lambda e: move(e.value))
    field.on_value_change(typed)
    side.on_value_change(switch)


# --- tata letak halaman --------------------------------------------------------------

def page_title(title: str, caption: str, icon: str) -> None:
    with ui.row().classes("items-center gap-3 w-full no-wrap"):
        with ui.element("div").classes("rounded-xl p-2 bg-primary/10"):
            ui.icon(icon, size="md").classes("text-primary")
        with ui.column().classes("gap-0"):
            ui.label(title).classes("text-2xl font-bold")
            ui.label(caption).classes("teks-sub")


@contextmanager
def card(title: str = "", icon: str = "", caption: str = "", classes: str = "") -> Iterator[ui.row | None]:
    """Kartu berjudul. Nilainya baris judul, untuk menambah tombol di kanannya."""
    with ui.card().classes(f"kartu w-full p-5 gap-3 {classes}").props("flat"):
        head = None
        if title:
            with ui.row().classes("items-center gap-2 w-full") as head:
                if icon:
                    ui.icon(icon, size="sm").classes("text-primary")
                rich(title, "judul-kartu")
                ui.space()
            if caption:
                rich(caption, "teks-bantu -mt-2")
        yield head


@contextmanager
def columns() -> Iterator[tuple[ui.column, ui.column]]:
    with ui.element("div").classes("tata-wadah"), ui.element("div").classes("tata"):
        yield ui.column().classes("w-full gap-5"), ui.column().classes("w-full gap-5")


def fields(width: int = 150) -> ui.element:
    """Kisi isian; jumlah kolom mengikuti lebarnya."""
    return ui.element("div").classes("isian").style(f"--lebar: {width}px")


def section_title(title: str) -> None:
    ui.label(title).classes("judul-bagian mt-1")


def button(label: str, icon: str, action: Callable[..., Any] | None, *, main: bool = False) -> ui.button:
    return ui.button(label, icon=icon, on_click=action).props(
        "unelevated no-caps color=primary" if main else "outline no-caps").classes("rounded-lg px-3")


def small_button(icon: str, tip: str, action: Callable[..., Any]) -> ui.button:
    return ui.button(icon=icon, on_click=action).props(
        f'flat round dense size=sm aria-label="{html.escape(tip)}"').tooltip(tip)


def metric(label: str, value: str, note: str = "") -> None:
    with ui.column().classes("gap-0 min-w-[110px]"):
        ui.label(label).classes("teks-bantu")
        ui.label(value).classes("text-lg font-semibold angka")
        if note:
            ui.label(note).classes("teks-bantu")


def issue_list(issues: Iterable[Issue], fine: str = "", limit: int = 12) -> None:
    """Kesalahan dulu, lalu peringatan."""
    ordered = sorted(issues, key=lambda i: i.level != "error")
    if not ordered:
        if fine:
            with ui.row().classes("items-center gap-2 no-wrap"):
                ui.icon("check_circle", color="positive", size="xs")
                rich(fine, "text-sm")
        return

    def line(issue: Issue) -> None:
        wrong = issue.level == "error"
        with ui.row().classes("items-start gap-2 no-wrap"):
            ui.icon("cancel" if wrong else "error", color="negative" if wrong else "warning",
                    size="xs").classes("mt-0.5").props(
                        f'aria-label="{"Kesalahan" if wrong else "Peringatan"}"')
            rich(f"{issue.where}: {issue.message}", "text-sm")

    with ui.column().classes("w-full gap-1"):
        for issue in ordered[:limit]:
            line(issue)
        if len(ordered) > limit:
            with ui.expansion(f"{len(ordered) - limit} temuan lain").props("dense").classes("w-full text-sm"):
                for issue in ordered[limit:]:
                    line(issue)


# --- tabel --------------------------------------------------------------------------

def _symbols(text: str) -> str:
    """HTML dengan ``M_kap`` bersubskrip. Nama group seperti ``B1_P02_SG01`` tidak ikut."""
    text = re.sub(r"(?<![\w])([MIVNTAPKShbtpfdecε])_([a-zε]+)\b", r"\1<sub>\2</sub>", html.escape(text))
    return re.sub(r"\b([xyA])0\b", r"\1<sub>0</sub>", text)


def rich(text: str, classes: str = "") -> ui.html:
    """Teks yang boleh memuat simbol bersubskrip."""
    return ui.html(_symbols(text), sanitize=False).classes(f"simbol {classes}")


def _head(text: str) -> str:
    """``W basah|kN`` menjadi judul dengan satuan di bawahnya."""
    name, _, unit = text.partition("|")
    name = _symbols(name)
    return name + (f"<small>{html.escape(unit)}</small>" if unit else "")


@contextmanager
def table(heads: Iterable[str], left: int = 1) -> Iterator[ui.element]:
    """Tabel HTML yang selnya bisa berisi isian. ``left`` kolom pertama rata kiri, juga judul
    yang diawali ``<``."""
    with ui.element("div").classes("tabel-wadah"), ui.element("table").classes("tabel"):
        with ui.element("thead"), ui.element("tr"):
            for i, head in enumerate(heads):
                with ui.element("th").classes("kiri" if i < left or head.startswith("<") else ""):
                    ui.html(_head(head.removeprefix("<")), sanitize=False).classes("simbol")
        with ui.element("tbody") as body:
            yield body


def cell(classes: str = "") -> ui.element:
    return ui.element("td").classes(classes)


def table_head(text: str, left: bool = False) -> str:
    return f"<th class='{'kiri' if left else ''}'>{_head(text.removeprefix('<'))}</th>"


def plain_table(heads: list[str], rows: Iterable[Iterable[str]], left: int = 1, chosen: int = -1,
                wrong: Callable[[int, int], bool] = lambda row, column: False, align_last: bool = False, tall: bool = False,
                strong: Callable[[int, int], bool] = lambda row, column: False) -> ui.html:
    """Tabel baca-saja sebagai satu elemen, supaya ringan saat digambar ulang.
    ``align_last``: kolom terakhir berisi kalimat, jadi rata kiri dan boleh turun baris. ``chosen``: baris yang disorot. ``strong``: angka
    yang ditebalkan.
    ``tall``: tabel panjang, digulir di tempatnya. Baris kedua di dalam satu sel tampil kecil di bawahnya."""
    words = len(heads) - 1 if align_last else -1
    out = [f"<div class='tabel-wadah{' tabel-tinggi' if tall else ''}'><table class='tabel'><thead><tr>"]
    out += [table_head(h, i < left or i == words) for i, h in enumerate(heads)]
    out.append("</tr></thead><tbody>")
    for r, row in enumerate(rows):
        out.append("<tr class='terpilih'>" if r == chosen else "<tr>")
        for c, value in enumerate(row):
            kind = " ".join(w for w, on in (("kiri", c < left or c == words), ("kalimat", c == words), ("salah", wrong(r, c)), ("utama", strong(r, c))) if on)
            text, _, more = str(value).partition("\n")
            out.append(f"<td class='{kind}'>{_symbols(text)}{f'<small>{html.escape(more)}</small>' if more else ''}</td>")
        out.append("</tr>")
    out.append("</tbody></table></div>")
    return ui.html("".join(out), sanitize=False).classes("w-full simbol")


@contextmanager
def picture(kind: Literal["svg", "grafik", "3d"], title: str = "", file: str = "") -> Iterator[None]:
    """Wadah satu gambar dengan tombol simpannya; pekerjaannya di :mod:`bcat.ui.save_script`. Grafik dan model 3D di dalamnya
    ditandai kelas ``isi-gambar``. ``title`` kosong: ``aria-label`` gambarnya; ``file`` kosong: judulnya."""
    with ui.element("div").classes("wadah-gambar") as box:
        box.props.update({"data-jenis": kind, "data-judul": title, "data-berkas": file})
        yield
        ui.element("button").classes("simpan-gambar").props(
            'type=button aria-label="Simpan gambar" title="Simpan gambar" aria-haspopup=menu aria-expanded=false')


def drawing(svg: str, title: str = "", file: str = "") -> ui.html:
    with picture("svg", title, file):
        return ui.html(svg, sanitize=False).classes("gambar")


def chart(options: dict[str, Any], title: str, classes: str, on_click: Callable[..., Any] | None = None) -> ui.echart:
    with picture("grafik", title):
        return ui.echart(options, on_click=on_click).classes(f"isi-gambar w-full {classes}")
