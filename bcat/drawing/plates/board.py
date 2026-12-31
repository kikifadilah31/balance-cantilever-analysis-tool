"""Lembar gambar A3: benda 1:1 dalam mm di modelspace, dan lembar berkop dengan viewport berskala di paperspace.

Satu lembar ditulis sekali sebagai fungsi yang menggambar ke :class:`Plate`. Fungsi yang sama mengisi file DXF satu kelompok dan setiap
halaman PDF-nya, jadi isi keduanya tidak bisa berbeda.
"""

from __future__ import annotations

import base64
import io
import math
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from typing import Any, NamedTuple

import ezdxf
import numpy as np
from ezdxf.enums import TextEntityAlignment as Align
from ezdxf.fonts import fonts

from bcat.drawing.sheets import LAYERS as MODEL_LAYERS
from bcat.project.model import Info, ReportSettings
from bcat.segmentation.issues import num

WIDE, HIGH = 420.0, 297.0         # A3 mendatar, mm
LEFT, RIGHT, BOTTOM, TOP = 20.0, 410.0, 10.0, 287.0
HEAD = 26.0                       # tinggi kop di sisi bawah
#: Bidang gambar di atas kop.
AREA = (LEFT + 4, BOTTOM + HEAD + 4, RIGHT - 4, TOP - 4)
SCALES = (5, 10, 15, 20, 25, 30, 40, 50, 60, 75, 100, 125, 150, 200, 250, 300, 400, 500, 600, 750, 1000, 1250, 1500, 2000, 2500, 3000, 4000,
          5000, 7500, 10000)

FONT = "arial.ttf"
STYLE = "BCAT"
TEXT, SMALL, TITLE = 2.0, 1.6, 3.2                         # tinggi huruf di kertas, mm


class Pen(NamedTuple):
    """Warna layer di layar CAD (ACI), warna cetaknya, dan tebal garisnya dalam 1/100 mm."""
    color: int
    ink: str
    weight: int


#: Layer DXF yang sudah ada, dengan tebal garis dan warna cetaknya.
PENS = {
    "BC_SEGMEN": Pen(5, "#1b2733", 35), "BC_PIER_TABLE": Pen(30, "#1b2733", 35), "BC_CLOSURE": Pen(1, "#a32a1d", 35),
    "BC_SGCW": Pen(72, "#1b2733", 35), "BC_RONGGA": Pen(8, "#6b7885", 18), "BC_SOLID": Pen(9, "#8d99a5", 9), "BC_PIER": Pen(8, "#1b2733", 30),
    "BC_BEARING": Pen(6, "#8a2f8f", 35), "BC_AS": Pen(2, "#8a5a00", 18), "BC_SAMBUNGAN": Pen(4, "#1b2733", 18),
    "BC_TENDON_KANTILEVER": Pen(4, "#0b6fa4", 25), "BC_TENDON_BAWAH": Pen(30, "#c05a00", 25), "BC_TENDON_ATAS": Pen(3, "#23803a", 25),
    "BC_TEKS": Pen(7, "#111820", 18), "BC_DIMENSI": Pen(7, "#3a4652", 13)}
#: Layer baru: bingkai dan kop, tabel, viewport (tidak ikut dicetak), tulangan, benda yang sudah ada di stage lain, dan tanda.
PENS |= {
    "BC_BINGKAI": Pen(7, "#111820", 50), "BC_KOP": Pen(7, "#111820", 18), "BC_TABEL": Pen(8, "#6b7885", 13), "BC_VIEWPORT": Pen(8, "#c9d1d9", 9),
    "BC_TULANGAN": Pen(1, "#a32a1d", 35), "BC_SENGKANG": Pen(5, "#1f5fa8", 35), "BC_SELIMUT": Pen(8, "#8d99a5", 9), "BC_TANDA": Pen(1, "#b3261e", 35),
    "BC_ISI_BARU": Pen(30, "#f3c98b", 9), "BC_ISI_LAMA": Pen(9, "#dfe5ea", 9), "BC_ISI_BASAH": Pen(4, "#a9d3ea", 9), "BC_ALAT": Pen(6, "#8a2f8f", 25)}
assert set(MODEL_LAYERS) <= set(PENS)


@dataclass(frozen=True)
class Kop:
    """Isi kop satu kelompok gambar."""
    project: str
    location: str
    settings: ReportSettings
    code: str                     # kelompoknya di nomor gambar: SG

    @classmethod
    def of(cls, info: Info, settings: ReportSettings, code: str) -> Kop:
        return cls(info.name.strip() or "Tanpa nama", info.location.strip(), settings, code)

    @property
    def day(self) -> str:
        return self.settings.date.strip() or today()

    def number(self, k: int) -> str:
        return "-".join(x for x in (self.settings.prefix.strip(), self.code, f"{k:02d}") if x)


MONTHS = ("Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember")


def today() -> str:
    now = date.today()
    return f"{now.day} {MONTHS[now.month - 1]} {now.year}"


@lru_cache(maxsize=8)
def _font(height: float) -> Any:
    return fonts.make_font(FONT, height)


def text_width(text: str, height: float) -> float:
    """Lebar tulisan, dengan satuan tingginya."""
    return _font(1.0).text_width(text) * height


def wrap(text: str, width: float, height: float) -> list[str]:
    """Pecah di spasi supaya setiap barisnya muat."""
    out: list[str] = []
    for word in text.split():
        if out and text_width(f"{out[-1]} {word}", height) <= width:
            out[-1] += f" {word}"
        else:
            out.append(word)
    return out or [""]


def clean(text: str) -> str:
    return re.sub(r"[\x00-\x1f]+", " ", str(text))         # nama proyek bisa memuat ganti baris


def fitting(length: float, space: float) -> int:
    """Skala baku terbesar yang memuat ``length`` m di ``space`` mm kertas."""
    return next((s for s in SCALES if 1000 * length / s <= space + 1e-6), SCALES[-1])


Point = tuple[float, float]


class _Pencil:
    """Yang bisa digambar di kertas maupun di modelspace. ``scale``: satuan gambar untuk 1 mm kertas."""

    def __init__(self, space: Any, scale: float) -> None:
        self.space, self.scale = space, scale

    def _at(self, p: Sequence[float]) -> Point:
        return float(p[0]), float(p[1])

    def poly(self, points: Iterable[Sequence[float]], layer: str, close: bool = False, dashed: bool = False) -> None:
        look = {"layer": layer, **({"linetype": "DASHED", "ltscale": 0.12 * self.scale} if dashed else {})}
        line = self.space.add_lwpolyline([self._at(p) for p in points], close=close, dxfattribs=look)
        if dashed:
            line.dxf.flags |= 128                 # pola garisnya menerus melewati titik

    def line(self, a: Sequence[float], b: Sequence[float], layer: str, dashed: bool = False) -> None:
        look = {"layer": layer, **({"linetype": "DASHED", "ltscale": 0.12 * self.scale} if dashed else {})}
        self.space.add_line(self._at(a), self._at(b), dxfattribs=look)

    def circle(self, at: Sequence[float], radius: float, layer: str, solid: bool = False) -> None:
        """``radius`` dalam satuan gambar."""
        self.space.add_circle(self._at(at), radius, dxfattribs={"layer": layer})
        if solid:
            area = self.space.add_hatch(color=256, dxfattribs={"layer": layer})
            area.paths.add_edge_path().add_ellipse(self._at(at), major_axis=(radius, 0), ratio=1)

    def fill(self, points: Iterable[Sequence[float]], layer: str, pattern: str = "") -> None:
        """Isian penuh, atau arsir ``pattern`` yang jaraknya sama di semua skala."""
        area = self.space.add_hatch(color=256, dxfattribs={"layer": layer})
        if pattern:
            area.set_pattern_fill(pattern, color=256, scale=0.35 * self.scale)
        area.paths.add_polyline_path([self._at(p) for p in points], is_closed=True)

    def text(self, text: str, at: Sequence[float], height: float = TEXT, align: Align = Align.MIDDLE_CENTER, turn: float = 0.0,
             layer: str = "BC_TEKS") -> None:
        """``height`` di kertas, mm."""
        if text := clean(text).strip():
            self.space.add_text(text, height=height * self.scale, rotation=turn, dxfattribs={"layer": layer, "style": STYLE}).set_placement(
                self._at(at), align=align)


class View(_Pencil):
    """Satu gambar berskala. Semua titiknya dalam m menurut sumbunya sendiri, dan ditulis 1:1 dalam mm."""

    def __init__(self, book: _Book, scale: int, window: tuple[float, float, float, float], origin: Point) -> None:
        super().__init__(book.doc.modelspace(), scale)
        self.window, self.origin, self.style = window, origin, book.dimstyle(scale)

    def _at(self, p: Sequence[float]) -> Point:
        return tuple(round(o + 1000.0 * (float(v) - start), 4) for o, v, start in zip(self.origin, p, self.window))

    def paper(self, mm: float) -> float:
        """Ukuran di kertas menjadi m di gambar ini."""
        return mm * self.scale / 1000.0

    def circle(self, at: Sequence[float], radius: float, layer: str, solid: bool = False) -> None:
        super().circle(at, 1000.0 * radius, layer, solid)

    def dimension(self, a: Sequence[float], b: Sequence[float], base: Sequence[float], angle: float = 0.0, text: str = "<>") -> None:
        """Ukuran sungguhan dalam mm, jadi angkanya mengikuti bila gambarnya ditarik di CAD. ``base``: titik di garis ukurnya."""
        self.space.add_linear_dim(base=self._at(base), p1=self._at(a), p2=self._at(b), angle=angle, text=text, dimstyle=self.style,
                                  dxfattribs={"layer": "BC_DIMENSI"}).render()

    def chain(self, stops: Sequence[float], y: float, feet: float | None = None) -> None:
        """Rantai ukuran mendatar di ketinggian ``y``; garis bantunya mulai di ``feet``."""
        feet = y if feet is None else feet
        for a, b in zip(stops, stops[1:]):
            if b - a > 1e-6:
                self.dimension((a, feet), (b, feet), (a, y))

    def balloon(self, text: str, at: Sequence[float], radius: float = 4.0) -> None:
        """Lingkaran as pier; ``radius`` di kertas."""
        self.circle(at, self.paper(radius), "BC_KOP")
        self.text(text, at, min(3.0, 1.5 * radius / max(1.0, text_width(text, 1.0))))


class Column(NamedTuple):
    title: str
    width: float                  # mm
    align: str = "center"         # left, center, right


class Plate(_Pencil):
    """Satu lembar A3. Titiknya mm di kertas dari sudut kiri bawah."""

    def __init__(self, book: _Book, layout: Any) -> None:
        super().__init__(layout, 1.0)
        self.book, self.scales = book, []
        self.right = 0.0                          # lebar bagian modelspace yang sudah dipakai lembar ini

    def view(self, window: tuple[float, float, float, float], scale: int, at: Point, title: str = "", note: str = "") -> View:
        """Gambar ``window`` (kiri, bawah, kanan, atas; m) dengan sudut kiri bawahnya di ``at``."""
        wide, high = (1000.0 * (window[k + 2] - window[k]) for k in (0, 1))
        origin = self.right, self.book.cursor - high              # semua gambar satu lembar rata atas
        self.right += wide + 40 * scale
        self.book.tallest = max(self.book.tallest, high)
        size = wide / scale, high / scale
        port = self.space.add_viewport(center=(at[0] + size[0] / 2, at[1] + size[1] / 2), size=size,
                                       view_center_point=(origin[0] + wide / 2, origin[1] + high / 2), view_height=high, status=2)
        port.dxf.layer = "BC_VIEWPORT"
        self.scales.append(scale)
        if title:
            self.caption(title, at[0] + size[0] / 2, at[1] - 4.0, f"Skala 1:{scale}" + (f". {note}" if note else ""))
        return View(self.book, scale, window, origin)

    def caption(self, title: str, x: float, y: float, under: str = "") -> None:
        self.text(title, (x, y), 2.6)
        half = text_width(title, 2.6) / 2 + 1
        self.line((x - half, y - 2.2), (x + half, y - 2.2), "BC_KOP")
        if under:
            self.text(under, (x, y - 4.2), SMALL)

    def table(self, at: Point, columns: Sequence[Column], rows: Sequence[Sequence[Any]], title: str = "", row: float = 4.0, size: float = SMALL,
              bad: Iterable[int] = ()) -> float:
        """Tabel dengan sudut kiri atas di ``at``; hasilnya tepi bawahnya. ``bad``: baris yang ditulis merah."""
        x0, y = at
        wide, wrong = sum(c.width for c in columns), set(bad)
        if title:
            self.text(title, (x0, y - 1.6), 2.2, Align.MIDDLE_LEFT)
            y -= 4.2
        heads = [wrap(c.title, c.width - 1.2, size) for c in columns]
        tall = max(len(h) for h in heads) * (size + 0.8) + 1.6
        top = y
        self.fill([(x0, y), (x0 + wide, y), (x0 + wide, y - tall), (x0, y - tall)], "BC_ISI_LAMA")
        x = x0
        for c, lines in zip(columns, heads):
            for k, line in enumerate(lines):
                self.text(line, (x + c.width / 2, y - tall / 2 + ((len(lines) - 1) / 2 - k) * (size + 0.8)), _shrunk(line, c.width - 0.8, size))
            x += c.width
        y -= tall
        stops = [top, y]
        for k, cells in enumerate(rows):
            x = x0
            for c, cell in zip(columns, cells, strict=True):
                text = "" if cell is None else clean(cell)
                where = {"left": (x + 1, Align.MIDDLE_LEFT), "right": (x + c.width - 1, Align.MIDDLE_RIGHT)}.get(
                    c.align, (x + c.width / 2, Align.MIDDLE_CENTER))
                self.text(text, (where[0], y - row / 2), _shrunk(text, c.width - 1.4, size), where[1],
                          layer="BC_TANDA" if k in wrong else "BC_TEKS")
                x += c.width
            y -= row
            stops.append(y)
        for stop in stops:
            self.line((x0, stop), (x0 + wide, stop), "BC_TABEL")
        x = x0
        for width in (0.0, *(c.width for c in columns)):
            x += width
            self.line((x, top), (x, y), "BC_TABEL")
        return y

    def notes(self, lines: Sequence[str], at: Point, width: float = 120.0, size: float = SMALL) -> float:
        """Catatan bernomor dengan sudut kiri atas di ``at``; hasilnya tepi bawahnya."""
        x, y = at
        self.text("Catatan", (x, y - 1.4), 2.2, Align.MIDDLE_LEFT)
        y -= 4.6
        for k, line in enumerate(lines, 1):
            self.text(f"{k}.", (x, y - size / 2), size, Align.MIDDLE_LEFT)
            for part in wrap(line, width - 4, size):
                self.text(part, (x + 4, y - size / 2), size, Align.MIDDLE_LEFT)
                y -= size + 1.0
        return y

    def stamp(self, text: str) -> None:
        """Tanda merah di pojok kanan atas."""
        size = 2.6
        wide = text_width(text, size) + 6
        x1, y1 = AREA[2], AREA[3]
        self.poly([(x1 - wide, y1 - 7), (x1, y1 - 7), (x1, y1), (x1 - wide, y1)], "BC_TANDA", close=True)
        self.text(text, (x1 - wide / 2, y1 - 3.5), size, layer="BC_TANDA")


def _shrunk(text: str, width: float, size: float) -> float:
    wide = text_width(text, size) if text else 0.0
    return size if wide <= width else max(0.9, size * width / wide)


def table_height(columns: Sequence[Column], rows: int, title: bool = True, row: float = 4.0, size: float = SMALL) -> float:
    lines = max(len(wrap(c.title, c.width - 1.2, size)) for c in columns)
    return 4.2 * title + lines * (size + 0.8) + 1.6 + rows * row


def table_rows(columns: Sequence[Column], space: float, title: bool = True, row: float = 4.0, size: float = SMALL) -> int:
    """Baris yang muat setinggi ``space``."""
    return max(1, math.floor((space - table_height(columns, 0, title, row, size)) / row + 1e-6))


def split(rows: Sequence[Any], most: int) -> list[Sequence[Any]]:
    """Dibagi rata menjadi bagian yang masing-masing paling banyak ``most`` baris."""
    count = max(1, math.ceil(len(rows) / most))
    size, more = divmod(len(rows), count)
    out, start = [], 0
    for k in range(count):
        end = start + size + (k < more)
        out.append(rows[start:end])
        start = end
    return out


# --- satu file DXF -----------------------------------------------------------------------------

class _Book:
    def __init__(self) -> None:
        self.doc = ezdxf.new("R2010", setup=["linetypes"])
        self.doc.units = ezdxf.units.MM
        self.doc.header["$MEASUREMENT"] = 1
        self.doc.header["$LUNITS"] = 2
        self.doc.header["$PSLTSCALE"] = 0         # pola garis sudah diatur menurut skala gambarnya
        for name, pen in PENS.items():
            self.doc.layers.add(name, color=pen.color, lineweight=pen.weight)
        self.doc.layers.get("BC_VIEWPORT").dxf.plot = 0
        self.doc.layers.get("BC_AS").dxf.linetype = "CENTER"
        self.doc.styles.new(STYLE, dxfattribs={"font": FONT})
        self.cursor = self.tallest = 0.0

    def dimstyle(self, scale: int) -> str:
        name = f"BCAT_{scale}"
        if name not in self.doc.dimstyles:
            size = 1.7 * scale
            self.doc.dimstyles.new(name, dxfattribs={
                "dimtxsty": STYLE, "dimtxt": size, "dimtsz": 0.7 * scale, "dimasz": 1.0 * scale, "dimexe": 0.8 * scale, "dimexo": 0.8 * scale,
                "dimgap": 0.7 * scale, "dimtad": 1, "dimdec": 0, "dimrnd": 0, "dimdsep": ord(","), "dimzin": 8, "dimtih": 0, "dimtoh": 0,
                "dimtix": 1, "dimtofl": 1, "dimclrd": 256, "dimclre": 256, "dimclrt": 256})
        return name


@dataclass(frozen=True)
class Spec:
    """Satu lembar: judulnya, dan yang menggambarnya."""
    title: str
    draw: Callable[[Plate], None]
    stamp: str = ""


@dataclass(frozen=True)
class PlateSet:
    """Satu kelompok gambar."""
    key: str
    title: str
    kop: Kop
    specs: tuple[Spec, ...] = field(default=())

    def number(self, k: int) -> str:
        return self.kop.number(k + 1)

    def _plate(self, book: _Book, k: int) -> Plate:
        spec = self.specs[k]
        layout = book.doc.layouts.new(self.number(k))
        layout.page_setup(size=(WIDE, HIGH), margins=(0, 0, 0, 0), units="mm")
        plate = Plate(book, layout)
        spec.draw(plate)
        _frame(plate, self.kop, spec.title, self.number(k), k + 1, len(self.specs))
        if spec.stamp:
            plate.stamp(spec.stamp)
        return plate

    def document(self) -> Any:
        book = _Book()
        for k in range(len(self.specs)):          # setiap lembar di bawah yang sebelumnya
            book.tallest = 0.0
            plate = self._plate(book, k)
            following = 40.0 * max(plate.scales, default=1)
            book.cursor -= book.tallest + following
        book.doc.layouts.delete("Layout1")
        if self.specs:
            book.doc.layouts.set_active_layout(self.number(0))
        return book.doc

    def dxf(self) -> bytes:
        out = io.StringIO()
        self.document().write(out)
        return out.getvalue().encode("utf-8")

    def page(self, k: int) -> tuple[Any, Any]:
        """Dokumen yang hanya berisi satu lembar, dan lembarnya. Untuk digambar menjadi PDF atau PNG."""
        book = _Book()
        return book.doc, self._plate(book, k).space


def _frame(p: Plate, kop: Kop, title: str, number: str, k: int, count: int) -> None:
    """Bingkai dan kop."""
    s, y0, y1 = kop.settings, BOTTOM, BOTTOM + HEAD
    p.poly([(0, 0), (WIDE, 0), (WIDE, HIGH), (0, HIGH)], "BC_VIEWPORT", close=True)
    p.poly([(LEFT, BOTTOM), (RIGHT, BOTTOM), (RIGHT, TOP), (LEFT, TOP)], "BC_BINGKAI", close=True)
    p.line((LEFT, y1), (RIGHT, y1), "BC_BINGKAI")
    stops = [LEFT, LEFT + 34, LEFT + 132, LEFT + 192, LEFT + 292, LEFT + 338, RIGHT]
    for x in stops[1:-1]:
        p.line((x, y0), (x, y1), "BC_KOP")
    half = y0 + HEAD / 2

    def cell(x0: float, x1: float, low: float, high: float, label: str, value: str, size: float = 2.4) -> None:
        p.text(label, (x0 + 1.2, high - 1.7), 1.3, Align.MIDDLE_LEFT)
        room, most = x1 - x0 - 2.4, max(1, int((high - low - 3.0) / (size + 0.8)))
        value = clean(value).strip()
        lines = wrap(value, room, size) if value else []
        while len(lines) > most and size > 1.4:                # nama panjang mengecil sampai muat
            size -= 0.2
            most = max(1, int((high - low - 3.0) / (size + 0.8)))
            lines = wrap(value, room, size)
        middle = (low + high - 2.6) / 2
        for i, line in enumerate(lines[:most]):
            p.text(line, (x0 + 1.2, middle + ((len(lines[:most]) - 1) / 2 - i) * (size + 0.8)), _shrunk(line, room, size), Align.MIDDLE_LEFT)

    def rows(x0: float, x1: float, items: Sequence[tuple[str, str]], size: float = 2.2) -> None:
        tall = HEAD / len(items)
        for i, (label, value) in enumerate(items):
            high = y1 - i * tall
            if i:
                p.line((x0, high), (x1, high), "BC_KOP")
            cell(x0, x1, high - tall, high, label, value, size)

    rows(stops[1], stops[2], [("CLIENT", s.client), ("PROJECT", kop.project)], 2.6)
    rows(stops[2], stops[3], [("PROJECT NO", s.project_number), ("JOB", s.job or kop.location)])
    used = sorted(set(p.scales))
    scale = " , ".join(f"1:{v}" for v in used[:4]) if used else "-"
    p.line((stops[3], half - 4), (stops[4], half - 4), "BC_KOP")
    cell(stops[3], stops[4], half - 4, y1, "DRAWING TITLE", title, 3.0)
    cell(stops[3], stops[4], y0, half - 4, "SCALE (A3)", scale)
    rows(stops[4], stops[5], [("ENGINEER", s.engineer), ("CHECKED BY", s.checked_by), ("REVIEWER", s.reviewer)])
    p.line((stops[5], half), (stops[6], half), "BC_KOP")
    cell(stops[5], stops[6], half, y1, "DRAWING NO", number, 4.2)
    x = stops[5]
    for label, value, wide in (("SHEET", f"{k} / {count}", 13.0), ("VERSION", s.version, 13.0), ("DATE", kop.day, stops[6] - stops[5] - 26.0)):
        if x > stops[5]:
            p.line((x, y0), (x, half), "BC_KOP")
        cell(x, x + wide, y0, half, label, value, 2.0)
        x += wide


# --- cetak ---------------------------------------------------------------------------------------

def _draw(doc: Any, layout: Any, dpi: int = 100, logo: str = "") -> Any:
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import BackgroundPolicy, Configuration, HatchPolicy, LineweightPolicy
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=(WIDE / 25.4, HIGH / 25.4), dpi=dpi)
    FigureCanvasAgg(figure)
    ax = figure.add_axes((0, 0, 1, 1))
    context = RenderContext(doc)

    def inks(layers: Iterable[Any]) -> None:
        for layer in layers:
            if pen := PENS.get(layer.layer):
                layer.color, layer.is_visible = pen.ink, layer.layer != "BC_VIEWPORT"
    context.set_layer_properties_override(inks)
    config = Configuration(background_policy=BackgroundPolicy.WHITE, hatch_policy=HatchPolicy.NORMAL, min_lineweight=0.1,
                           lineweight_policy=LineweightPolicy.ABSOLUTE, lineweight_scaling=1.0)
    Frontend(context, MatplotlibBackend(ax, adjust_figure=False), config=config).draw_layout(layout, finalize=True)
    ax.set_axis_off()
    ax.set_xlim(0, WIDE)
    ax.set_ylim(0, HIGH)
    ax.set_aspect("auto")
    if logo:
        _logo(figure, logo)
    return figure


def _logo(figure: Any, logo: str) -> None:
    from PIL import Image, UnidentifiedImageError
    try:
        picture = np.asarray(Image.open(io.BytesIO(base64.b64decode(logo.partition(",")[2]))).convert("RGBA"))
    except (UnidentifiedImageError, OSError, ValueError):      # file rusak: kopnya tetap jadi
        return
    box = figure.add_axes(((LEFT + 2) / WIDE, (BOTTOM + 2) / HIGH, 30 / WIDE, (HEAD - 4) / HIGH))
    box.imshow(picture, interpolation="lanczos")
    box.set_axis_off()


def png(plates: PlateSet, k: int, dpi: int = 110) -> bytes:
    out = io.BytesIO()
    _draw(*plates.page(k), dpi, plates.kop.settings.logo).savefig(out, format="png", dpi=dpi)
    return out.getvalue()


def pdf(sets: Sequence[PlateSet], report: Callable[[float], None] | None = None) -> bytes:
    """Semua lembar kelompok itu dalam satu PDF."""
    from matplotlib.backends.backend_pdf import PdfPages

    pages = [(s, k) for s in sets for k in range(len(s.specs))]
    out = io.BytesIO()
    with PdfPages(out, metadata={"Title": f"{sets[0].kop.project}: {', '.join(s.title for s in sets)}", "Creator": "bcat"}) as book:
        for i, (s, k) in enumerate(pages):
            if report:
                report(i / len(pages))
            book.savefig(_draw(*s.page(k), logo=s.kop.settings.logo))
    return out.getvalue()


def mm(value: float) -> str:
    """m menjadi mm bulat."""
    return num(1000 * value, 0)
