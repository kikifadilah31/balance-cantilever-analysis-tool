"""Penggambar lembar A3: tabel setiap joint di lembar pertama, diagram dan profil box yang precamber-nya diperbesar di lembar kedua.

Hanya menerima :class:`Sheet`, jadi tidak tahu dari mana angkanya. Susunannya dari ``pcc/export/sheet.py``.
"""

from __future__ import annotations

import io
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from threading import Lock

import numpy as np
from matplotlib import rc_context
from matplotlib.axes import Axes
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure
from matplotlib.text import Text
from matplotlib.patches import Polygon, Rectangle

from bcat.precamber.export.scope import Band, text

A3 = 16.54, 11.69                 # inci, mendatar
PAGES = "Tabel", "Diagram dan profil box"
MAIN, FORM, EDGE = "#1f6fd1", "#c2410c", "#0f8a6a"
GREY, INK, FAINT = "#777777", "#222222", "#c9ced6"
#: Lebar satu angka terhadap ukuran hurufnya, dengan sedikit jarak.
_DIGIT = 0.62
_NAME, _VALUE = 7.5, 6.5          # pt; nama segmen dan nilai di diagram dan profil
#: Matplotlib tidak dijamin aman dipakai dua thread sekaligus.
_LOCK = Lock()
_STYLE = {"pdf.fonttype": 42, "font.family": "DejaVu Sans", "text.color": INK, "axes.labelcolor": INK, "axes.edgecolor": GREY,
          "xtick.color": INK, "ytick.color": INK, "text.parse_math": False}


@dataclass
class Row:
    """Satu baris tabel, satu nilai setiap joint."""
    label: str
    values: np.ndarray
    digits: int = 1
    strong: bool = False
    empty: set[int] = field(default_factory=set)              # joint yang isiannya belum ada: ditulis 0*


@dataclass
class Line:
    label: str
    values: np.ndarray            # setiap joint; NaN memutus garisnya
    color: str
    digits: int = 1
    dashed: bool = False
    dotted: bool = False          # putus-putus rapat, untuk pasangan garis yang ``dashed``
    marks: bool = False           # titiknya saja, tanpa garis
    written: bool = False         # nilainya ditulis di grafik


@dataclass
class Profile:
    """Profil box, diukur dari centerline-nya. ``shift`` letak setiap joint dalam m tampilan, sudah diperbesar."""
    title: str
    shift: np.ndarray
    level: np.ndarray             # garis rencana setiap joint, m, tidak diperbesar
    values: list[str]             # tulisan di setiap joint
    height: np.ndarray            # tinggi box sebenarnya di setiap joint, m
    note: str


@dataclass
class Sheet:
    title: str
    subtitle: str
    axis: str
    x: np.ndarray                 # stasiun setiap joint
    segments: list[str]
    nodes: list[str]
    bands: list[Band]
    piers: list[tuple[float, str]]
    rows: list[Row]
    lines: list[Line]
    unit: str                     # judul sumbu tegak
    profile: Profile | None
    notes: list[str]
    footer: str
    zero: bool = True             # garis nol ikut digambar; tidak untuk elevasi


def _spread(places: Sequence[float], gap: float) -> list[int]:
    """Tulisan yang cukup berjarak supaya tidak bertumpuk."""
    out: list[int] = []
    for i, at in enumerate(places):
        if np.isfinite(at) and (not out or at - places[out[-1]] >= gap):
            out.append(i)
    return out


def _upright(width: float) -> float:
    """Ukuran nama segmen yang tegak supaya tidak menyentuh nama di sebelahnya. ``width``: lebar segmennya, pt."""
    return min(_NAME, (width - 1.6) / 1.2)


def _table(fig: Figure, s: Sheet, top: float, low: float) -> None:
    """Gambar tabelnya dari ``top`` sampai paling rendah ``low`` inci dari bawah."""
    left, width, side, n = 0.55, A3[0] - 1.1, 0.52, len(s.x)
    heads = [("Segmen", s.segments), ("Node", s.nodes), (s.axis, [text(v, 2) for v in s.x])]
    first = 0.15 + 8 / 72 * max([0.64 * len(s.axis), *((0.64 if r.strong else 0.57) * len(r.label) for r in s.rows)])
    each = (width - first - 2 * side) / n
    names = max(map(len, s.segments))
    longest = max([len(text(v, r.digits)) + 0.6 + bool(r.empty) for r in s.rows for v in r.values]
                  + [0.8 + max(map(len, heads[2][1])), 1.25 * names + 0.5])                      # huruf besar tebal lebih lebar
    room = (top - low) / (len(heads) + len(s.rows))           # tinggi baris terbesar
    flat = min(8.5, each * 72 / (longest * _DIGIT))
    turned = flat < 4.6
    size = min(8.5, each * 72 * 0.85, 72 * (room - 0.1) / (longest * _DIGIT)) if turned else flat
    tall = longest * _DIGIT * size / 72 + 0.1 if turned else min(0.34, room)
    height = tall * (len(heads) + len(s.rows))
    ax = fig.add_axes((left / A3[0], (top - height) / A3[1], width / A3[0], height / A3[1]))
    ax.set_xlim(0, width)
    ax.set_ylim(height, 0)
    ax.set_axis_off()
    ax.add_patch(Rectangle((0, 0), width, tall * len(heads), fc="#eef2f8", ec="none"))
    end = first + n * each

    def write(x: float, y: float, value: str, strong: bool = False) -> None:
        ax.text(x, y, value, ha="center", va="center", fontsize=0.93 * size if strong else size, rotation=90 if turned else 0,
                weight="bold" if strong else "normal")

    for k, (label, values) in enumerate(heads):
        y = tall * (k + 0.5)
        ax.text(0.06, y, label, ha="left", va="center", fontsize=8, weight="bold")
        for i, value in enumerate(values):
            write(first + each * (i + 0.5), y, value, k == 0)
    for x, label in ((end + side / 2, "MIN"), (end + 1.5 * side, "MAKS")):
        ax.text(x, tall * len(heads) / 2, label, ha="center", va="center", fontsize=8, weight="bold")
    for k, row in enumerate(s.rows, len(heads)):
        y = tall * (k + 0.5)
        ax.text(0.06, y, row.label, ha="left", va="center", fontsize=8, weight="bold" if row.strong else "normal")
        for i, value in enumerate(row.values):
            write(first + each * (i + 0.5), y, text(value, row.digits) + ("*" if i in row.empty else ""), row.strong)
        if (known := row.values[np.isfinite(row.values)]).size:
            for x, value in ((end + side / 2, known.min()), (end + 1.5 * side, known.max())):
                ax.text(x, y, text(value, row.digits), ha="center", va="center", fontsize=8, weight="bold")
    for k in range(len(heads) + len(s.rows) + 1):
        ax.plot([0, width], [tall * k] * 2, color=INK if k in (0, len(heads), len(heads) + len(s.rows)) else FAINT, lw=0.7, clip_on=False)
    for i in range(n + 1):
        ax.plot([first + each * i] * 2, [0, height], color=INK if i in (0, n) else FAINT, lw=0.5)
    for x in (0, end + side, width):
        ax.plot([x, x], [0, height], color=INK, lw=0.7, clip_on=False)


def _axes(fig: Figure, bottom: float, height: float) -> Axes:
    return fig.add_axes((0.95 / A3[0], bottom / A3[1], (A3[0] - 1.5) / A3[0], height / A3[1]))


def _limits(x: np.ndarray) -> tuple[float, float]:
    pad = 0.02 * (x[-1] - x[0])
    return float(x[0] - pad), float(x[-1] + pad)


def _points(ax: Axes, x: Sequence[float]) -> np.ndarray:
    """Letak mendatar dalam pt, untuk mengukur jarak tulisan."""
    low, high = ax.get_xlim()
    return (np.asarray(x) - low) / (high - low) * ax.get_position().width * A3[0] * 72


def _chart(fig: Figure, s: Sheet, bottom: float, height: float) -> None:
    ax = _axes(fig, bottom, height)
    ax.set_xlim(*_limits(s.x))
    known = np.concatenate([line.values for line in s.lines])
    known = known[np.isfinite(known)]
    low, high = (float(known.min()), float(known.max())) if known.size else (0.0, 1.0)
    if s.zero:
        low, high = min(low, 0.0), max(high, 0.0)
        ax.axhline(0, color=INK, lw=0.7)
    room = max(high - low, 1.0 if s.zero else 0.02)
    names = 0.95 * _NAME * max(len(b.name) for b in s.bands)  # pt; tinggi nama segmen yang tegak
    ax.set_ylim(low - 0.12 * room, low - 0.12 * room + 1.16 * room / (1 - (names + 32) / (72 * height)))
    over = ax.get_xaxis_transform()
    for b in s.bands:
        ax.axvline(b.start, color=FAINT, lw=0.5)
    ax.axvline(s.bands[-1].end, color=FAINT, lw=0.5)
    for at, name in s.piers:
        ax.axvline(at, color=INK, lw=0.9, ls="-.")
        ax.text(at, 1 + 4 / (72 * height), name, ha="center", va="bottom", fontsize=9, weight="bold", transform=over)
    middle = [(b.start + b.end) / 2 for b in s.bands]
    widths = np.diff(_points(ax, [s.bands[0].start, *(b.end for b in s.bands)]))
    for b, at, width in zip(s.bands, middle, widths):
        if (size := _upright(width)) >= 4:            # yang lebih sempit dibaca dari tabelnya
            ax.text(at, 1 - 3 / (72 * height), b.name, ha="center", va="top", fontsize=size, color=GREY, rotation=90, transform=over,
                    bbox=dict(fc="white", ec="none", pad=0.6))
    marks = [line.values for line in s.lines if line.marks]
    for line in s.lines:
        on = np.isfinite(line.values)
        thin = line.dashed or line.dotted
        style = dict(marker="s" if line.marks else "o", ms=4 if line.marks else 0 if thin else 2.8,
                     ls="none" if line.marks else ":" if line.dotted else "--" if line.dashed else "-", lw=1.2 if line.dotted else 0.9 if thin else 1.4)
        ax.plot(s.x, line.values, color=line.color, label=line.label, **style)
        if line.written:
            where = _points(ax, s.x)
            where[~on] = np.nan
            for i in _spread(where, 7.2):         # di bawah garis bila di atasnya ada titik form
                under = not line.marks and any(np.isfinite(v[i]) and v[i] > line.values[i] - 0.02 * room for v in marks)
                ax.annotate(text(line.values[i], line.digits), (s.x[i], line.values[i]), textcoords="offset points", xytext=(0, -5 if under else 5),
                            ha="center", va="top" if under else "bottom", fontsize=_VALUE, rotation=90, color=line.color)
    ax.set_xlabel(s.axis, fontsize=9)
    ax.set_ylabel(s.unit, fontsize=9)
    ax.tick_params(labelsize=8)
    ax.xaxis.set_major_formatter(lambda v, _: text(v, 0))
    ticks = ax.get_yticks()                       # desimal sebanyak yang diperlukan angkanya, jadi 0,25 tidak ditulis 0,2
    digits = next((k for k in range(5) if np.allclose(np.round(ticks, k), ticks, rtol=0, atol=1e-9)), 5)
    ax.yaxis.set_major_formatter(lambda v, _: text(v, digits))
    ax.grid(True, axis="y", lw=0.4, color=FAINT)
    ax.spines[["top", "right"]].set_visible(False)
    if len(s.lines) > 1:
        ax.legend(fontsize=8, loc="upper center", bbox_to_anchor=(0.5, -0.42 / height), ncol=len(s.lines), frameon=False)


def _profile(fig: Figure, s: Sheet, bottom: float, height: float) -> None:
    """Box dengan tinggi sebenarnya yang centerline-nya bergeser dari garis rencana; nilainya di atas box."""
    p, ax, half = s.profile, _axes(fig, bottom, height), s.profile.height / 2
    ax.set_xlim(*_limits(s.x))
    line = p.level + p.shift
    on = np.isfinite(line)
    low, high = float(min(p.level.min(), (line - half)[on].min())), float(max(p.level.max(), (line + half)[on].max()))
    legs, over = 0.2 * height, (0.2 + _VALUE * 0.6 * max(map(len, p.values)) / 72) if any(p.values) else 0.1       # inci: pier, dan nilai di atas box
    unit = (high - low) / (height - legs - over)  # m tampilan setiap inci
    ax.set_ylim(low - legs * unit, high + over * unit)
    ax.set_axis_off()
    ax.set_title(p.title, fontsize=10, weight="bold", loc="left")
    wide, ground = 0.02 * (s.x[-1] - s.x[0]), low - legs * unit
    for at, name in s.piers:
        under = float(np.interp(at, s.x, np.where(on, line, p.level) - half))
        ax.add_patch(Rectangle((at - wide / 2, ground), wide, under - ground, fill=False, hatch="////", ec=GREY, lw=0.8))
        ax.text(at + wide, ground + 0.12 * unit, name, ha="left", va="center", fontsize=9, weight="bold")
    letters = _DIGIT * max(6, *(len(b.name) for b in s.bands))
    names = min(_NAME, 0.88 * 72 * float(half.min()) / unit / letters)             # sama di semua segmen, menurut box yang paling rendah
    for b in s.bands:
        inside = (s.x >= b.start - 1e-6) & (s.x <= b.end + 1e-6)
        if not on[inside].all():
            continue
        x, y, h = s.x[inside], line[inside], half[inside]
        ax.add_patch(Polygon([*zip(x, y + h), *zip(x[::-1], (y - h)[::-1])], closed=True, fc="#eef2f8", ec=INK, lw=0.7))
        at, room = (b.start + b.end) / 2, float(np.diff(_points(ax, [b.start, b.end]))[0])
        middle, reach, size = float(np.interp(at, x, y)), float(np.interp(at, x, h)), min(names, _upright(room))
        style = dict(ha="center", va="center", rotation=90)
        if size >= 4.2:                           # nama di atas centerline, panjangnya di bawahnya
            ax.text(at, middle + reach / 2, b.name, fontsize=size, **style)
            ax.text(at, middle - reach / 2, text(b.end - b.start, 2), fontsize=size, **style)
        elif (size := min(_upright(room), 1.7 * 72 * reach / unit / (_DIGIT * len(b.name)))) >= 4:           # box yang rendah: namanya saja
            ax.text(at, middle, b.name, fontsize=size, zorder=3, bbox=dict(fc="#eef2f8", ec="none", pad=0.3), **style)
    ax.plot(s.x, p.level, color=GREY, lw=0.9, ls="--")
    ax.plot(s.x, line, color=MAIN, lw=1.1, marker="o", ms=2.2)
    where = _points(ax, s.x)
    where[[not v for v in p.values]] = np.nan
    for i in _spread(where, 7.2):
        ax.annotate(p.values[i], (s.x[i], line[i] + half[i]), textcoords="offset points", xytext=(0, 4), ha="center", va="bottom", fontsize=_VALUE,
                    rotation=90, color=MAIN)
    ax.annotate(p.note, (1, 1), xycoords="axes fraction", textcoords="offset points", xytext=(0, 6), ha="right", va="bottom", fontsize=7.5, style="italic")


def draw(s: Sheet, page: int) -> Figure:
    """``page``: nomornya di :data:`PAGES`, dari 0."""
    fig = Figure(figsize=A3)
    fig.text(0.5, 1 - 0.36 / A3[1], s.title, ha="center", va="center", fontsize=14, weight="bold")
    if s.subtitle:
        fig.text(0.5, 1 - 0.66 / A3[1], s.subtitle, ha="center", va="center", fontsize=10, color=MAIN, weight="bold")
    foot = 0.45 + 0.15 * len(s.notes)
    for k, note in enumerate(s.notes):
        fig.text(0.55 / A3[0], (foot - 0.15 * (k + 1) + 0.02) / A3[1], note, ha="left", va="bottom", fontsize=7.5)
    fig.text(1 - 0.55 / A3[0], 0.2 / A3[1], f"{s.footer}  |  Lembar {page + 1} dari {len(PAGES)}", ha="right", va="bottom", fontsize=7, color=GREY)
    top = A3[1] - 0.9
    if page == 0:
        _table(fig, s, top, foot + 0.2)
        return fig
    top -= 0.3                                    # nama pier di atas diagram
    gap = 0.9                                     # tulisan sumbu dan legenda
    chart = (top - foot - gap - 0.4) * 0.5 if s.profile else top - foot - gap
    _chart(fig, s, top - chart, chart)
    if s.profile:
        _profile(fig, s, foot + 0.1, top - chart - gap - foot - 0.4)
    return fig


def image(s: Sheet, page: int, dpi: int = 200) -> bytes:
    """PNG satu lembar."""
    return picture(lambda: draw(s, page), dpi)


def _plain(fig: Figure) -> Figure:
    """Tanpa huruf gabungan fi dan fl: sebagian pembaca PDF salah menggambarnya, dan katanya tidak bisa dicari."""
    for t in fig.findobj(Text):
        if hasattr(t, "set_fontfeatures"):        # sejak matplotlib 3.11; sebelumnya hurufnya memang tidak digabung
            t.set_fontfeatures(("-liga",))
    return fig


def picture(make: Callable[[], Figure], dpi: int) -> bytes:
    out = io.BytesIO()
    with _LOCK, rc_context(_STYLE):
        _plain(make()).savefig(out, format="png", dpi=dpi)
    return out.getvalue()


def pdf(sheets: Iterable[Sheet], title: str = "") -> bytes:
    """Tabel, lalu diagram dan profilnya, untuk setiap isi."""
    out = io.BytesIO()
    with PdfPages(out, metadata={"Title": title, "Creator": "bcat"}) as book:
        for s in sheets:
            for page in range(len(PAGES)):
                with _LOCK, rc_context(_STYLE):
                    book.savefig(_plain(draw(s, page)))
    return out.getvalue()
