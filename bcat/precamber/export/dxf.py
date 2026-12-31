"""DXF dengan isi yang sama seperti lembar A3: profil box, garis precamber, dan tabel setiap joint. Dari ``pcc/export/dxf.py``.

Satuannya mm. Mendatar 1:1; tegak memakai pembesaran yang sama dengan lembar A3. Satu blok gambar setiap bagian dek dan komponen,
lokal lalu global, disusun ke bawah.
"""

from __future__ import annotations

import io
import re
from collections.abc import Sequence

import ezdxf
import numpy as np
from ezdxf.enums import TextEntityAlignment as Align

from bcat.precamber.export.precamber_sheet import conditions, precamber_sheet
from bcat.precamber.export.scope import scopes, text
from bcat.precamber.export.sheet import Row, Sheet
from bcat.precamber.geometry import Precamber

#: Nama layer kalkulator lama dan warnanya (ACI), ditambah FORM.
LAYERS = {"PROFIL": 7, "PRECAMBER": 1, "RENCANA": 8, "JOINT": 8, "PIER": 9, "ANOTASI": 3, "FORM": 30, "TABEL": 4}
_TEXT = 250.0                     # mm
_LABEL = 9000.0                   # lebar kolom judul tabel


class _Drawing:
    def __init__(self) -> None:
        self.doc = ezdxf.new("R2010", setup=True)
        self.doc.units = ezdxf.units.MM
        self.doc.header["$MEASUREMENT"] = 1
        for name, color in LAYERS.items():
            self.doc.layers.add(name, color=color)
        self.doc.styles.new("BCAT", dxfattribs={"font": "arial.ttf"})
        self.msp = self.doc.modelspace()

    def text(self, value: str, x: float, y: float, height: float = _TEXT, layer: str = "ANOTASI", align: Align = Align.MIDDLE_CENTER,
             turn: float = 0.0) -> None:
        if value:
            self.msp.add_text(re.sub(r"[\x00-\x1f]+", " ", value), height=height, rotation=turn,
                              dxfattribs={"layer": layer, "style": "BCAT"}).set_placement((x, y), align=align)

    def path(self, points: Sequence[tuple[float, float]], layer: str, close: bool = False, dashed: bool = False) -> None:
        style = {"layer": layer, "linetype": "DASHED", "ltscale": 40.0} if dashed else {"layer": layer}
        line = self.msp.add_lwpolyline(points, close=close, dxfattribs=style)
        if dashed:
            line.dxf.flags |= 128                 # pola garisnya menerus melewati titik


def _block(d: _Drawing, s: Sheet, top: float, scale: float) -> float:
    """Satu lembar mulai ``top`` ke bawah; hasilnya letak lembar berikutnya. ``scale``: mm gambar untuk 1 mm precamber."""
    p, x, half = s.profile, 1000 * s.x, 500 * s.profile.height       # tinggi box sebenarnya dari centerline-nya, seperti di lembar A3
    left = float(x[0])
    lift = 1000 * (p.level + p.shift)
    base = top - 5200 - float((lift + half).max())  # letak elevasi rencana terendah
    y = base + lift
    d.text(s.title, left, top, 2.4 * _TEXT, align=Align.TOP_LEFT)
    d.text(f"{s.footer}  |  {p.note}", left, top - 1100, align=Align.TOP_LEFT)
    under = min(base, float((y - half).min()))
    for at, name in s.piers:
        head = float(np.interp(1000 * at, x, y - half))
        corners = [(1000 * at - 1500, under - 3500), (1000 * at + 1500, under - 3500), (1000 * at + 1500, head), (1000 * at - 1500, head)]
        d.path(corners, "PIER", close=True)
        hatch = d.msp.add_hatch(dxfattribs={"layer": "PIER"})
        hatch.set_pattern_fill("ANSI31", scale=60.0)
        hatch.paths.add_polyline_path(corners, is_closed=True)
        d.text(name, 1000 * at + 1900, under - 2900, 1.8 * _TEXT, "PIER", Align.MIDDLE_LEFT)
    size = min(_TEXT, 0.9 * float(half.min()) / max(6, *(len(b.name) for b in s.bands)))                   # nama segmen muat di setengah tinggi box
    for b in s.bands:
        on = (s.x >= b.start - 1e-6) & (s.x <= b.end + 1e-6)
        u, over, below = x[on].tolist(), (y + half)[on].tolist(), (y - half)[on].tolist()
        d.path([*zip(u, over), *zip(reversed(u), reversed(below))], "PROFIL", close=True)
        middle, wide = 500 * (b.start + b.end), 1000 * (b.end - b.start)
        center, reach, tall = float(np.interp(middle, x, y)), float(np.interp(middle, x, half)), min(size, 0.7 * wide)
        d.text(b.name, middle, center + reach / 2, tall, turn=90)             # di atas centerline, panjangnya di bawahnya
        d.text(text(wide, 0), middle, center - reach / 2, tall, turn=90)
    ends = {round(1000 * at, 3) for b in s.bands for at in (b.start, b.end)}
    for u, v, h in zip(x, y, half):
        if round(u, 3) in ends:
            d.path([(u, v + h), (u, v - h)], "JOINT")
    d.path(list(zip(x.tolist(), y.tolist())), "PRECAMBER")
    d.path([(u, base + 1000 * v) for u, v in zip(x.tolist(), p.level.tolist())], "RENCANA", dashed=True)
    tops = y + half
    for line in s.lines:                          # form sebelum dicor, dengan pembesaran yang sama
        if line.marks:
            forms = y + (line.values - s.lines[0].values) * (1 if s.zero else 1000) * scale
            tops = np.fmax(tops, forms)
            for u, at in zip(x[np.isfinite(forms)], forms[np.isfinite(forms)]):
                d.msp.add_circle((u, at), 120, dxfattribs={"layer": "FORM"})
                d.path([(u - 250, at), (u + 250, at)], "FORM")
    for u, v, value in zip(x, tops, p.values):    # di atas tanda formnya
        d.text(value, u, v + 250, 0.8 * _TEXT, align=Align.MIDDLE_LEFT, turn=90)
    return _table(d, s, under - 4800) - 8000


def _table(d: _Drawing, s: Sheet, top: float) -> float:
    x = 1000 * s.x
    near = min(float(np.diff(x).min()), 700.0) if len(x) > 1 else 700.0
    size, tall = min(0.8 * _TEXT, 0.6 * near), 1500.0
    left, right = float(x[0]) - _LABEL, float(x[-1]) + 700
    rows = [Row("Segmen", s.x), Row("Node", s.x), Row(s.axis, s.x, 2), *s.rows]
    for k, row in enumerate(rows):
        y = top - tall * (k + 0.5)
        d.path([(left, top - tall * k), (right, top - tall * k)], "TABEL")
        d.text(row.label, left + 200, y, layer="TABEL", align=Align.MIDDLE_LEFT)
        for i, u in enumerate(x):
            value = s.segments[i] if k == 0 else s.nodes[i] if k == 1 else text(row.values[i], row.digits) + ("*" if i in row.empty else "")
            d.text(value, u, y, size, "TABEL", turn=90)
    under = top - tall * len(rows)
    d.path([(left, under), (right, under), (right, top), (left, top)], "TABEL", close=True)
    d.path([(float(x[0]) - 700, top), (float(x[0]) - 700, under)], "TABEL")
    for k, note in enumerate(s.notes):
        d.text(note, left, under - 500 - 450 * k, align=Align.MIDDLE_LEFT)
    return under - 450 * len(s.notes)


def drawing(x: Precamber, parts: Sequence[str] = ("DZ",), origin: str = "") -> bytes:
    """``parts``: komponennya. Putaran tidak punya profil, jadi tidak ikut."""
    d, top = _Drawing(), 0.0
    for s in scopes(x):
        for part in parts:
            if part[0] == "D":
                for level in conditions(x, part):
                    top = _block(d, precamber_sheet(x, s, part, level, origin), top, x.deck.project.precamber.sheet_scale)
    out = io.StringIO()
    d.doc.write(out)
    return out.getvalue().encode("utf-8")
