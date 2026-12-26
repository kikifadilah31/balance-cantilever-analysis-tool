"""DXF dari data proyek: penampang di setiap sambungan, tampak memanjang, denah, dan model 3D.

Semua digambar 1:1 dalam meter. Garisnya dari :class:`BridgeGeometry`, jadi ukurannya sama
dengan model yang dikirim ke MIDAS.
"""

from __future__ import annotations

import io
import math
import re
from collections.abc import Iterable

import ezdxf
import numpy as np
from ezdxf.enums import TextEntityAlignment as Align

from bcat.drawing.dxf_3d import FORMAT_MESH, FORMAT_SOLID, add_shell
from bcat.drawing.geometry import BridgeGeometry, deck_axis, edge_r, edge_l, short_name
from bcat.drawing.segment_solids import shell_volume
from bcat.segmentation.issues import num
from bcat.segmentation.layout import TOL
from bcat.segmentation.sgcw import sgcw_name

# Nama layer dan warnanya (ACI).
LAYERS = {"BC_SEGMEN": 5, "BC_PIER_TABLE": 30, "BC_CLOSURE": 1, "BC_SGCW": 72, "BC_RONGGA": 8,
          "BC_SOLID": 9, "BC_PIER": 8,
          "BC_BEARING": 6, "BC_AS": 2, "BC_SAMBUNGAN": 4, "BC_TENDON_KANTILEVER": 4, "BC_TENDON_BAWAH": 30,
          "BC_TENDON_ATAS": 3, "BC_TEKS": 7, "BC_DIMENSI": 7}
BLOCK_LAYER = {"core": "BC_PIER_TABLE", "end": "BC_PIER_TABLE", "segment": "BC_SEGMEN", "closure": "BC_CLOSURE",
               "sgcw": "BC_SGCW"}
TENDON_LAYER = {"cantilever": "BC_TENDON_KANTILEVER", "bottom": "BC_TENDON_BAWAH", "top": "BC_TENDON_ATAS"}
APPID = "BCAT"                    # pemilik XDATA: nama dan volume benda
STYLE = "BCAT"
PER_ROW = 6
DIGITS = 6                        # koordinat ditulis sampai mikrometer


class _Sheet:
    def __init__(self, text: float, version: str = "R2010"):
        self.text_height = text
        self.doc = ezdxf.new(version)
        self.doc.header["$INSUNITS"] = 6          # meter
        self.doc.header["$MEASUREMENT"] = 1
        self.doc.header["$LUNITS"] = 2
        for name, color in LAYERS.items():
            self.doc.layers.add(name, color=color)
        self.doc.linetypes.add("BC_CENTER", [2.0, 1.25, -0.25, 0.25, -0.25], description="Garis as")
        self.doc.layers.get("BC_AS").dxf.linetype = "BC_CENTER"
        self.doc.appids.add(APPID)
        self.doc.styles.new(STYLE, dxfattribs={"font": "arial.ttf"})
        self.doc.dimstyles.new(STYLE, dxfattribs={
            "dimtxsty": STYLE, "dimtxt": text, "dimtsz": text * 0.4, "dimasz": text * 0.6, "dimexe": text * 0.4,
            "dimexo": text * 0.4, "dimgap": text * 0.3, "dimtad": 1, "dimdec": 3, "dimdsep": ord(","), "dimzin": 8,
            "dimtih": 0, "dimtoh": 0, "dimtix": 1, "dimtofl": 1, "dimclrd": 8, "dimclre": 8})
        self.msp = self.doc.modelspace()

    def poly(self, points: Iterable, layer: str, close: bool = False) -> None:
        self.msp.add_lwpolyline([(round(float(p[0]), DIGITS), round(float(p[1]), DIGITS)) for p in points],
                                close=close, dxfattribs={"layer": layer})

    def hatch(self, points: Iterable, layer: str) -> None:
        area = self.msp.add_hatch(dxfattribs={"layer": layer})
        area.set_pattern_fill("ANSI31", scale=0.1)
        area.paths.add_polyline_path([(round(float(p[0]), DIGITS), round(float(p[1]), DIGITS)) for p in points], is_closed=True)

    def path(self, points: Iterable, layer: str, name: str = "") -> None:
        line = self.msp.add_polyline3d([tuple(round(float(v), DIGITS) for v in p) for p in points],
                                       dxfattribs={"layer": layer})
        if name:
            line.set_xdata(APPID, [(1000, name)])

    def line(self, a, b, layer: str) -> None:
        self.msp.add_line(tuple(map(float, a)), tuple(map(float, b)), dxfattribs={"layer": layer})

    def text(self, text: str, at, height: float | None = None, rotation: float = 0.0,
             align: Align = Align.MIDDLE_CENTER) -> None:
        text = re.sub(r"[\x00-\x1f]+", " ", text)  # nama proyek bisa memuat ganti baris
        found = self.msp.add_text(text, height=height or self.text_height, rotation=rotation,
                                  dxfattribs={"layer": "BC_TEKS", "style": STYLE})
        found.set_placement(tuple(map(float, at)), align=align)

    def dimension(self, a, b, base, angle: float = 0.0) -> None:
        """Ukuran sungguhan, jadi angkanya mengikuti bila gambarnya ditarik di CAD."""
        self.msp.add_linear_dim(base=base, p1=a, p2=b, angle=angle, dimstyle=STYLE,
                                dxfattribs={"layer": "BC_DIMENSI"}).render()

    def data(self) -> bytes:
        stream = io.StringIO()
        self.doc.write(stream)
        return stream.getvalue().encode("utf-8")


# --- penampang --------------------------------------------------------------------------

def sections_dxf(g: BridgeGeometry) -> bytes:
    """Penampang di setiap sambungan, berjajar menurut stasiun. Titik (0, 0) setiap penampang di as muka dek."""
    sheet = _Sheet(0.2)
    joints = g.joints
    wide = max(float(np.ptp(j.section.outer[:, 0])) for j in joints)
    deep = max(float(np.ptp(j.section.outer[:, 1])) for j in joints)
    pitch_x, pitch_y = math.ceil(wide + 6), math.ceil(deep + 6)
    duct = g.project.materials.tendon.duct
    top = max(float(j.section.outer[:, 1].max()) for j in joints)
    sheet.text(f"PENAMPANG DI SETIAP SAMBUNGAN {g.project.info.name}".strip(), (-wide / 2, top + 4.2), 0.6,
               align=Align.LEFT)
    sheet.text("Dilihat ke arah stasiun turun. Satuan meter.", (-wide / 2, top + 3.4), 0.3, align=Align.LEFT)
    for k, joint in enumerate(joints):
        x, y = float(k % PER_ROW * pitch_x), float(-(k // PER_ROW) * pitch_y)
        s, d = joint.section, joint.section.dims
        for ring, layer in zip(s.rings, ("BC_SEGMEN", "BC_RONGGA")):
            points = ring[:-1] if np.allclose(ring[0], ring[-1]) else ring
            sheet.poly(points + [x, y], layer, close=True)
        left, right = float(s.outer[:, 0].min()), float(s.outer[:, 0].max())
        high, low = float(s.outer[:, 1].max()), float(s.outer[:, 1].min())
        sheet.line((x, y + high + 0.4), (x, y + low - 0.4), "BC_AS")
        for t, path, _ in g.tendons:
            if t.start - TOL <= joint.station <= t.end + TOL:
                at = [float(np.interp(joint.station, path[:, 0], path[:, i])) for i in (1, 2)]
                sheet.msp.add_circle((x + at[0], y + at[1]), duct / 2, dxfattribs={"layer": TENDON_LAYER[t.kind]})
        points = {i: s.outer[np.argmin(s.outer[:, 0]) if i == 0 else np.argmax(s.outer[:, 0])] for i in (0, 1)}
        sheet.dimension((x + left, y + float(points[0][1])), (x + right, y + float(points[1][1])), (x, y + high + 0.8))
        side = x + right + 0.7
        sheet.dimension((x, y), (x, y - d.depth), (side + 0.6, y), 90)
        if s.solid:
            sheet.hatch(s.outer[:-1] + [x, y], "BC_SOLID")
        else:
            sheet.dimension((x, y), (x, y - d.top), (side, y), 90)
            sheet.dimension((x, y - d.depth + d.bottom), (x, y - d.depth), (side, y), 90)
        sheet.text(joint.name, (x, y + high + 1.9), 0.3)
        sheet.text(f"STA {num(joint.station, 3)}", (x, y + high + 1.45), 0.22)
        parts = "Solid" if s.solid else (f"Pelat atas {num(d.top, 3)}   Pelat bawah {num(d.bottom, 3)}   "
                                         f"Web {num(d.web, 3)}")
        sheet.text(f"Tinggi {num(d.depth, 3)}   {parts}   A {num(s.props.area, 3)} m²", (x, y + low - 0.75), 0.18)
    return sheet.data()


# --- tampak memanjang ---------------------------------------------------------------------

def elevation_dxf(g: BridgeGeometry) -> bytes:
    """Potongan di as box. Mendatar = stasiun, tegak = elevasi, dengan skala yang sama."""
    sheet = _Sheet(0.45)
    layout, piers = g.layout, g.project.piers
    for b in g.blocks:
        s, layer = b.stations, BLOCK_LAYER[b.block.kind]
        top, bottom = b.at_axis(False), b.at_axis(True)
        sheet.poly([*zip(s, top), *reversed(list(zip(s, bottom)))], layer, close=True)
        for part in b.parts:
            at = slice(part.first, part.last + 1)
            if part.solid:
                sheet.hatch([*zip(s[at], top[at]), *reversed(list(zip(s[at], bottom[at])))], "BC_SOLID")
                continue
            ceiling, floor = (b.void_at_axis(part, low) for low in (False, True))
            sheet.poly(zip(s[at], ceiling), "BC_RONGGA")
            sheet.poly(zip(s[at], floor), "BC_RONGGA")
            for k, inside in ((0, part.first > 0), (-1, part.last < len(s) - 1)):
                if inside:                        # rongganya berhenti di batas solid
                    sheet.line((s[at][k], floor[k]), (s[at][k], ceiling[k]), "BC_RONGGA")
        name = {"segment": f"SG{b.block.index:02d}", "closure": "CL", "sgcw": sgcw_name(b.block.index), "core": "SGPT",
                "end": ""}[b.block.kind]
        if name:
            middle = (b.block.start + b.block.end) / 2
            sheet.text(name, (middle, float(np.interp(middle, s, [(t + u) / 2 for t, u in zip(top, bottom)]))))
    for t, path, points in g.tendons:
        sheet.poly(zip(path[:, 0], points[:, 2]), TENDON_LAYER[t.kind])
    high = max(max(b.levels) for b in g.blocks)
    foot = min([*(p.z[0] for p in g.prisms), *(min(b.at_axis(True)) for b in g.blocks)])
    for p in g.prisms:
        (a, b), (low, up) = p.stations, p.z
        sheet.poly([(a, low), (b, low), (b, up), (a, up)], "BC_PIER", close=True)
        if p.wall:
            for v in (a + p.wall, b - p.wall):
                sheet.line((v, low), (v, up), "BC_RONGGA")
    for _, station, bottom, top in g.bearings:
        sheet.line((station, bottom[2]), (station, top[2]), "BC_BEARING")

    # Stasiun sambungan dan as pier di atas dek, rantai ukuran di atas dan di bawahnya.
    levels = {s: z for b in g.blocks for s, z in zip(b.stations, b.levels)}
    joints = [layout.blocks[0].start, *(b.end for b in layout.blocks)]
    for s in joints:
        sheet.line((s, levels[s] + 0.3), (s, high + 1.0), "BC_SAMBUNGAN")
        sheet.text(f"STA {num(s, 3)}", (s, high + 1.2), 0.35, 90, Align.MIDDLE_LEFT)
    chain, axes = foot - 2.0, foot - 4.0
    for a, b in zip(joints, joints[1:]):
        sheet.dimension((a, chain + 0.5), (b, chain + 0.5), (a, chain))
    for p in piers:
        sheet.line((p.station, high + 6.5), (p.station, axes - 1.0), "BC_AS")
        sheet.msp.add_circle((p.station, high + 7.6), 1.1, dxfattribs={"layer": "BC_TEKS"})
        sheet.text(p.id, (p.station, high + 7.6), 0.8)
    for a, b in zip(piers, piers[1:]):
        sheet.dimension((a.station, axes + 0.5), (b.station, axes + 0.5), (a.station, axes))
    sheet.dimension((layout.deck_start, axes - 1.5), (layout.deck_end, axes - 1.5), (layout.deck_start, axes - 2.0))
    for p in g.prisms:
        if p.part == "kolom":
            sheet.dimension((p.stations[1], p.z[0]), (p.stations[1], p.z[1]), (p.stations[1] + 1.2, 0), 90)
    for k, b in enumerate(g.blocks):              # tinggi box di muka inti, ujung lengan, dan ujung dek
        if b.block.kind == "core" or k in (0, len(g.blocks) - 1):
            s = b.stations[0] if k == 0 else b.stations[-1]
            end = 0 if k == 0 else -1
            beside = -1.2 if b.block.kind == "core" or k == 0 else 1.2
            sheet.dimension((s, b.at_axis(True)[end]), (s, b.at_axis(False)[end]), (s + beside, 0), 90)
    sheet.text(f"TAMPAK MEMANJANG {g.project.info.name}".strip(), (layout.deck_start, axes - 4.5), 1.0,
               align=Align.LEFT)
    sheet.text("Potongan di as box. Mendatar = stasiun, tegak = elevasi. Satuan meter.",
               (layout.deck_start, axes - 5.8), 0.5, align=Align.LEFT)
    return sheet.data()


# --- denah ----------------------------------------------------------------------------------

def plan_dxf(g: BridgeGeometry) -> bytes:
    """Denah di koordinat alinyemen, bertumpuk dengan DXF 3D."""
    sheet = _Sheet(0.45)
    axis, left, right = (g.edge(p) for p in (deck_axis, edge_r, edge_l))    # kiri di denah = R
    index = {s: k for k, s in enumerate(g.stations)}
    for points, layer in ((axis, "BC_AS"), (left, "BC_SEGMEN"), (right, "BC_SEGMEN")):
        sheet.poly(points, layer)
    blocks = g.layout.blocks
    for s in (blocks[0].start, *(b.end for b in blocks)):
        a, b = left[index[s]], right[index[s]]
        sheet.line(a[:2], b[:2], "BC_SAMBUNGAN")
        out = (a - b)[:2] / np.linalg.norm((a - b)[:2])
        turn = math.degrees(math.atan2(out[1], out[0]))
        sheet.text(f"STA {num(s, 3)}", a[:2] + out * 0.4, 0.35, turn, Align.MIDDLE_LEFT)
    for b in blocks:
        f = g.frames([(b.start + b.end) / 2])[0]
        turn = math.degrees(math.atan2(f.s, f.c))
        name = short_name(g.project, b).split()[-1]
        if b.kind != "end":
            sheet.text("SGPT" if b.kind == "core" else name, f.at(0.0, 0.7, 0.0)[:2], rotation=turn)
    for p in g.prisms:
        for inset in (0.0, *([p.wall] if p.wall else [])):
            sheet.poly([p.frame.at(a, c, 0.0) for a, c in p.outline(inset)], "BC_PIER", close=True)
    for _, _, bottom, _ in g.bearings:
        sheet.msp.add_circle((float(bottom[0]), float(bottom[1])), 0.2, dxfattribs={"layer": "BC_BEARING"})
    for t, _, points in g.tendons:
        sheet.poly(points, TENDON_LAYER[t.kind])
    reach = float(np.abs(g.blocks[0].rings[0][:, 0]).max())
    piers = g.project.piers
    for p, f in zip(piers, g.frames([p.station for p in piers], beyond=True)):
        sheet.line(f.at(0, -reach - 3, 0)[:2], f.at(0, reach + 5, 0)[:2], "BC_AS")
        at = f.at(0, -reach - 4.1, 0)[:2]
        sheet.msp.add_circle(tuple(map(float, at)), 1.1, dxfattribs={"layer": "BC_TEKS"})
        sheet.text(p.id, at, 0.8)
    for a, b in zip(piers, piers[1:]):
        f = g.frames([(a.station + b.station) / 2], beyond=True)[0]
        sheet.text(f"{a.id}–{b.id}  L = {num(b.station - a.station, 3)} m", f.at(0, -reach - 2, 0)[:2], 0.7,
                   math.degrees(math.atan2(f.s, f.c)))
    return sheet.data()


# --- 3D ---------------------------------------------------------------------------------------

def model_dxf(g: BridgeGeometry, solid: bool = False) -> bytes:
    """Setiap segmen, kolom, dan pierhead satu benda tertutup; tendon dan as berupa garis 3D.
    Segmen yang sebagian solid menjadi satu benda untuk setiap bagiannya.

    ``solid``: 3DSOLID (ACIS). Selain itu MESH, yang di AutoCAD diubah dengan ``CONVTOSOLID``.
    """
    # Koordinat 3DSOLID baru ditulis penuh mulai R2013; lihat bcat.drawing.dxf_3d.
    sheet = _Sheet(0.5, "R2013" if solid else "R2010")
    parts = [(b.block.name + (" solid" if part.solid else ""), BLOCK_LAYER[b.block.kind], shell,
              f"STA {b.stations[part.first]:.3f} - {b.stations[part.last]:.3f}") for b in g.blocks for part, shell in b.bodies()]
    parts += [(f"{g.project.piers[p.pier].id} {p.part}", "BC_PIER", p.shell(), "") for p in g.prisms]
    for name, layer, (vertices, faces), where in parts:
        body = add_shell(sheet.msp, np.round(vertices, 9), faces, FORMAT_SOLID if solid else FORMAT_MESH,
                         {"layer": layer})
        body.set_xdata(APPID, [(1000, name), (1000, where), (1040, round(shell_volume(vertices, faces), 6))])
    for t, _, points in g.tendons:
        sheet.path(points, TENDON_LAYER[t.kind], t.name)
    for _, _, bottom, top in g.bearings:
        sheet.line(bottom, top, "BC_BEARING")
    sheet.path(g.edge(deck_axis), "BC_AS", "As dek")
    return sheet.data()
