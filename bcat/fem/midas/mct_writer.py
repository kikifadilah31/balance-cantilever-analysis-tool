"""Menulis model netral sebagai file MCT (*MIDAS Command Text*) untuk Civil NX."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Literal

from bcat.box.psc_1cell import PSCBox1Cell
from bcat.box.section_model import roles_of
from bcat.fem.midas.group_builder import compress_ids
from bcat.fem.midas.psc_native import ConversionError, flatten, rings_to_psc, sect_mct_lines, slopes
from bcat.fem.midas.section_values import SectionValues, section_values
from bcat.fem.model import (BridgeModel, Combination, LineLoad, LoadCase, Material, PointForce, PrismaticSection, ResponseSpectrum, Shape,
                            TaperedSection)
from bcat.segmentation.issues import Issue, error, num
from bcat.sni.formatting import teks_deskripsi

VERSION = "9.7.5"
SectionFormat = Literal["value", "1cell"]
Progress = Callable[[int, int], None]

CREEP_NAME, STRENGTH_NAME = "CEB_FIP_BOX", "COMP_STRENGTH_BOX"
CODE = {"CEB-FIP 2010": "CEB-FIP(2010)"}
#: Kode semen untuk rangkak-susut dan nomornya untuk kuat tekan.
CEMENT = {"32.5N": ("SL", 3), "32.5R/42.5N": ("NR", 2), "42.5R/52.5N/52.5R": ("RS", 1)}
AGGREGATE = {"basalt": 0, "quartzite": 1, "limestone": 2, "sandstone": 3}
#: Strand di basis data Civil NX: nama, standar, modulus MPa.
STRAND_DB = ("A416-270(Low)", "ASTM(S)", 196501.0)
CASE_TYPE = {"dead": "D", "prestress": "PS", "construction": "CS", "erection": "D", "superimposed": "D", "live": "L", "wind": "W",
             "wind_live": "WL", "temperature": "T", "gradient": "TPG", "settlement": "STL", "temporary": "USER"}
#: Arah :class:`~bcat.fem.model.LineLoad`: tegak global, sumbu x dan y lokal elemen dek.
DIRECTION = {"vertical": "GZ", "longitudinal": "LX", "transverse": "LY", "global_y": "GY"}
#: Arah momen akibat :attr:`~bcat.fem.model.PointForce.ahead`.
#: Ujung yang ditarik lebih dulu, dan bagian tegangannya di awal dan akhir tendon. Ujung yang tidak ditarik diisi 0.
JACKED = {"both": ("BOTH", 1, 1), "start": ("BEGIN", 1, 0), "end": ("END", 0, 1)}
TURN = {"vertical": "LY", "transverse": "LZ", "global_y": "GZ"}
#: Pilihan *STAGE-CTRL sama dengan model acuan: stage terakhir sebagai keadaan akhir, rangkak dan susut
#: dengan langkah waktu otomatis, kehilangan tendon dihitung. ``{}`` diisi beban yang dilaporkan terpisah.
STAGE_CONTROL = """\
   YES, , INTERNAL, NO, NO, YES, NO, NO, NO, NO, NO, , , NO, NO, , NO, NO, NO
   0
   NO
   YES, YES, BOTH, 5, 0.01, YES, NO, YES, YES, 0, NO
   NO, NO, 2, YES, 2, 5, 7, 10, 20
   NO, , , 1, NO
{}
   1, 0, 0
   NO, 0.001, YES, 0.001, YES, 1e-06
   YES, 1, 1, 1, 0
   NO, 50, 0, NO, YES, 1, 4, 0.5, 3
   0"""
#: Pilihan tetap *TDN-PROPERTY, sama dengan model acuan: jenis relaksasi, radius kelengkungan, goyangan duct.
RELAXATION, WOBBLE = 9, "2, 0, 0.005"
#: Daftar kombinasi: tab General dan Concrete Design. Tiap tab merujuk kombinasinya sendiri dengan kode sendiri.
COMBINATION_LIST = {"general": ("GEN", "CB"), "concrete": ("CONC", "CBC")}
TERM = {"static": "ST", "stage": "CS", "spectrum": "RS"}
MPA = 1000.0                      # kN/m2
GRAVITY = 9.806                   # m/s2, nilai yang dipakai Civil NX


def fmt(value: float, digits: int = 6) -> str:
    """``digits`` angka penting tanpa notasi ilmiah, yang tidak selalu diterima pembaca MCT."""
    text = f"{float(value):.{digits}g}"
    if "e" in text:
        text = f"{float(text):.12f}"
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _row(values: Iterable[float], digits: int = 6) -> str:
    return ", ".join(fmt(v, digits) for v in values)


# --- pemeriksaan -------------------------------------------------------------------

def mct_issues(model: BridgeModel, section_format: SectionFormat = "value") -> list[Issue]:
    """Yang membuat model ini tidak bisa ditulis sebagai MCT."""
    out = name_issues(model.materials) + tendon_name_issues(p.name for p in model.tendon_properties)
    if section_format == "1cell":
        out += _native_issues(model)
    return out


def name_issues(materials: Iterable[Material]) -> list[Issue]:
    return [error(m.name, "Nama material hanya boleh memakai huruf, angka, dan tanda baca biasa, "
                          "tanpa koma dan titik koma.")
            for m in materials if re.search(r"[^\x20-\x7e]|[,;]", m.name)]


def tendon_name_issues(names: Iterable[str]) -> list[Issue]:
    return [error("Tendon", f"Nama tipe {name!r} hanya boleh memakai huruf, angka, dan tanda baca biasa, "
                            "tanpa koma dan titik koma.")
            for name in names if not name.strip() or re.search(r"[^\x20-\x7e]|[,;]", name)]


def _shapes(model: BridgeModel, sections: Iterable[TaperedSection] | None = None) -> list[tuple[str, Shape]]:
    """Setiap bentuk satu kali, dengan nama penampang pertama yang memakainya."""
    out: dict[int, tuple[str, Shape]] = {}
    for t in model.sections if sections is None else sections:
        for end in (t.start, t.end):
            out.setdefault(id(end), (t.name, end))
    return list(out.values())


def is_solid(t: TaperedSection) -> bool:
    """Ditulis sebagai PSC Value di kedua format, karena PSC-1CELL selalu berongga."""
    return t.start.solid


def _native_issues(model: BridgeModel) -> list[Issue]:
    where, roles = "Penampang", roles_of(model.base)
    shapes = [(name, shape) for name, shape in _shapes(model) if not shape.solid]
    steepest = max((abs(s) for _, shape in shapes for s in slopes(shape.outer, roles)), default=0.0)
    if steepest > 1e-3:
        return [error(where, f"PSC-1CELL tidak mengenal superelevasi (terbesar {num(steepest)}%). "
                             "Pakai PSC Value.")]
    for name, shape in shapes:
        try:
            native(model, shape)
        except (ConversionError, ArithmeticError, ValueError):
            return [error(where, f"Bentuk di {name} tidak bisa ditulis sebagai PSC-1CELL. Pakai PSC Value.")]
    return []


def native(model: BridgeModel, shape: Shape) -> PSCBox1Cell:
    base = model.base if isinstance(model.base, PSCBox1Cell) else None
    return rings_to_psc(*flatten(shape.outer, shape.inner, roles_of(model.base)), base)


# --- bagian-bagian file ------------------------------------------------------------

def _material(m: Material) -> str:
    kind, damping = ("STEEL", 0.02) if m.kind == "strand" else ("CONC", 0.05)
    head = f"   {m.id}, {kind}, {{name}}, 0, 0, , C, NO, {fmt(damping)}, "
    db, standard, modulus = STRAND_DB
    if is_database_strand(m):
        return head.format(name=db) + f"1, {standard}, , {db}, NO, {fmt(modulus * MPA, 9)}"
    return head.format(name=m.name) + (f"2, {fmt(m.modulus * MPA, 9)}, {fmt(m.poisson)}, {fmt(m.alpha)}, "
                                       f"{fmt(m.gamma)}, 0")


def is_database_strand(m: Material) -> bool:
    """Strand yang ada di basis data Civil NX ditulis dengan nama basis datanya."""
    name, _, modulus = STRAND_DB
    return m.kind == "strand" and _plain(name) in _plain(m.name) and abs(m.modulus - modulus) < 1


def _plain(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", name.upper())


def _time_dependent(model: BridgeModel) -> list[str]:
    if not model.time_dependent:
        return []
    kinds, strengths, links = [], [], []
    for i, t in enumerate(model.time_dependent):
        end = "" if i == 0 else f"_{i + 1}"
        letters, number = CEMENT[t.cement]
        rock, code = AGGREGATE[t.aggregate], CODE[t.code]
        # Nilai umum; setiap elemen punya ukuran nosional sendiri di *ELEM-DEPMATL.
        size = min(e.notional_size for e in model.elements if e.material == t.material)
        kinds.append(f"   NAME={CREEP_NAME}{end}, {code}, {fmt(t.fc * MPA, 9)}, {fmt(t.humidity)}, "
                     f"{fmt(size)}, {letters}, {fmt(t.drying_age)}, {rock}")
        strengths.append(f"   NAME={STRENGTH_NAME}{end}, CODE, {code}, {fmt(t.mean_strength * MPA, 9)}, "
                         f"{number}, {rock}")
        links.append(f"   {t.material}, {CREEP_NAME}{end}, {STRENGTH_NAME}{end}")
    sizes: dict[str, list[int]] = {}
    for e in model.elements:
        if e.notional_size is not None:
            sizes.setdefault(fmt(e.notional_size), []).append(e.id)
    return ["*TDM-TYPE    ; Time Dependent Material", *kinds, "",
            "*TDM-ELAST    ; Time Dependent Material(Comp. Strength)", *strengths, "",
            "*TDM-LINK    ; Time Dependent Material Link", *links, "",
            "*ELEM-DEPMATL    ; Change Element Dependent Material Property",
            *(f"   {compress_ids(ids)}, NSM, {size}" for size, ids in sizes.items()), ""]


def _psc_value(t: TaperedSection, i: SectionValues, j: SectionValues) -> list[str]:
    pad = "       "
    auto = "YES, , YES, , YES, "

    def check(v: SectionValues) -> str:
        return f"{_row(v.shear_check)}, {auto}, {fmt(v.web)}, {auto}"

    lines = [f" SECT= {t.id}, TAPERED, {t.name}, CT, 1, 1, 0, 0, 0, 1, {fmt(i.offset)}, {fmt(j.offset)}, "
             "YES, NO, VALU, 1, 1, NO, NO, "]
    lines += [pad + _row(row) for v in (i, j) for row in (v.stiff1, v.stiff2, v.stiff3)]
    lines += [pad + _row((*i.size, *j.size)), f"{pad}YES, {check(i)}, {check(j)}"]
    for flag, v in (("YES", i), ("NO", j)):
        for word, ring in (("OPOLY", v.outer), ("IPOLY", v.inner)):
            if ring:                              # penampang solid tidak punya IPOLY
                lines.append(f"{pad}{word}={flag}, " + _row(c for point in ring for c in point))
    return lines


def _prismatic(s: PrismaticSection) -> str:
    """Penampang persegi; D1 searah sumbu z lokal, D2 searah y lokal."""
    if s.wall is None:
        shape, size = "SB", [s.depth, s.width]
    else:                                         # H, B, tebal web, tebal sayap, jarak as web, tebal sayap bawah
        shape, size = "B", [s.depth, s.width, s.wall, s.wall, s.width - s.wall, s.wall]
    size += [0.0] * (10 - len(size))
    return f"   {s.id}, DBUSER, {s.name}, {'CT' if s.top else 'CC'}, 0, 0, 0, 0, 0, 0, YES, NO, {shape}, 2, {_row(size)}"


def _sections(model: BridgeModel, section_format: SectionFormat, progress: Progress | None) -> list[str]:
    plain = [_prismatic(s) for s in model.prismatic]
    if section_format == "1cell":
        for t in model.sections:
            if not is_solid(t):
                plain += sect_mct_lines(t.id, t.name, native(model, t.start), native(model, t.end))
    valued = [t for t in model.sections if section_format == "value" or is_solid(t)]
    roles = roles_of(model.base)
    shapes = _shapes(model, valued)
    values = {}
    for k, (_, shape) in enumerate(shapes, 1):
        values[id(shape)] = section_values(shape, roles)
        if progress:
            progress(k, len(shapes))
    out = ["*SECTION    ; Section", *plain, ""] if plain else []
    if valued:
        out.append("*SECT-PSCVALUE    ; PSC Value")
        for t in valued:
            out += _psc_value(t, values[id(t.start)], values[id(t.end)])
        out.append("")
    return out


def _by_group(items: Iterable, key: Callable) -> Iterable[tuple[str, list[int]]]:
    """Node yang datanya sama digabung menjadi satu baris."""
    found: dict = {}
    for item in items:
        found.setdefault(key(item), []).append(item.node)
    return ((row, compress_ids(nodes)) for row, nodes in found.items())


def _boundaries(model: BridgeModel) -> list[str]:
    out: list[str] = []

    def block(title: str, heads: list[str], rows: Iterable[str]) -> None:
        rows = [f"   {row}" for row in rows]
        if rows:
            out.extend([title, *(f"; {head}" for head in heads), *rows, ""])

    def yes(flags: Iterable[bool]) -> str:
        return ", ".join("YES" if f else "NO" for f in flags)

    block("*LOCALAXIS    ; Node Local Axis", ["NODE_LIST, iMETHOD, ANGLE-x, ANGLE-y, ANGLE-z"],
          (f"{node}, 1, 0, 0, {fmt(angle)}" for node, angle in model.node_axes.items()))
    # Derajat bebas ketujuh (warping) ditahan bersama puntir di dasar yang jepit.
    block("*CONSTRAINT    ; Supports", ["NODE_LIST, CONST(Dx,Dy,Dz,Rx,Ry,Rz,Rw), GROUP"],
          (f"{nodes}, {row}" for row, nodes in _by_group(
              model.supports, lambda s: "".join("1" if f else "0" for f in (*s.fixed, all(s.fixed))) + f", {s.group}")))
    springs = [f"{nodes}, {row}" for row, nodes in _by_group(
        model.springs, lambda s: f"LINEAR, {yes([False] * 6)}, {_row(s.stiffness, 9)}, NO, 0, 0, 0, 0, 0, 0, "
                                 f"{s.group}, 0, 0, 0, 0, 0")]
    springs += [f"{nodes}, {row}" for row, nodes in _by_group(
        model.props, lambda s: f"COMP, 5, 0, 0, 0, {fmt(s.stiffness, 9)}, {s.group}, 0, 0, 0, 0, 0")]
    block("*SPRING    ; Point Spring Supports",
          ["NODE_LIST, LINEAR, F_SDx, F_SDy, F_SDz, F_SRx, F_SRy, F_SRz, SDx, SDy, SDz, SRx, SRy, SRz, DAMPING, "
           "Cx, Cy, Cz, CRx, CRy, CRz, GROUP, [DATA1]",
           "NODE_LIST, COMP, Direction, Vx, Vy, Vz, Stiffness, GROUP, [DATA1]"], springs)
    # Sumbu x lokal ke atas dan z lokal ke arah jembatan, jadi SDy melintang dan SDz memanjang.
    links = [f"{b.bottom}, {b.top}, GEN, {fmt(b.angle)}, {yes((True, b.transverse, b.longitudinal, *[False] * 3))}, "
             f"0, 0, 0, 0, 0, 0, NO, 0.5, 0.5, {b.group}" for b in model.bearings]
    links += [f"{f.start}, {f.end}, RIGID, {fmt(f.angle)}, NO, 0.5, 0.5, {f.group}" for f in model.fixed_links]
    block("*ELASTICLINK    ; Elastic Link",
          ["iNO, iNODE1, iNODE2, GEN, ANGLE, R_SDx, R_SDy, R_SDz, R_SRx, R_SRy, R_SRz, SDx, SDy, SDz, SRx, SRy, "
           "SRz, bSHEAR, DRy, DRz, GROUP", "iNO, iNODE1, iNODE2, RIGID, ANGLE, bSHEAR, DRy, DRz, GROUP"],
          (f"{i}, {row}" for i, row in enumerate(links, 1)))
    block("*RIGIDLINK    ; Rigid Link", ["M-NODE, DOF, S-NODE LIST, GROUP"],
          (f"{r.master}, 111111, {compress_ids(r.slaves)}, {r.group}" for r in model.rigid_links))
    return out


def _tendons(model: BridgeModel) -> list[str]:
    if not model.tendons:
        return []
    out = ["*TDN-PROPERTY    ; Tendon Property",
           "; NAME, TYPE, MATL, AREA, DIA, RM, RC, FF, WF, US, YS, LT, ASB, ASE, bBONDED, ALPHA, ..."]
    for p in model.tendon_properties:
        slip = fmt(p.anchor_slip)
        out.append(f"   {p.name}, INTERNAL, {p.material}, {fmt(p.area)}, {fmt(p.duct)}, {RELAXATION}, "
                   f"{fmt(p.relaxation)}, {fmt(p.friction)}, {fmt(p.wobble)}, {fmt(p.fpu * MPA, 9)}, "
                   f"{fmt(p.fpy * MPA, 9)}, POST, {slip}, {slip}, YES, 0, , , ,, 0, NO, {WOBBLE}")
    out += ["", "*TDN-PROFILE    ; Tendon Profile"]
    for t in model.tendons:
        out += [f"   NAME={t.name}, {t.property}, {compress_ids(t.elements)}, 0, 0, SPLINE, 3D",
                "        , AUTO1, , , NO, , 0, 0", f"        ELEMENT, END-I, {t.elements[0]}, I-J",
                "        0, YES, 0, 0"]
        out += [f"        {_row(point, 9)}, NO, 0, 0, 0" for point in t.points]
    return [*out, ""]


def beam_load(p: LineLoad | PointForce) -> tuple[str, list[float], list[float]]:
    """Jenis beban Civil NX, letaknya sepanjang elemen, dan nilainya."""
    if isinstance(p, PointForce):
        return "CONLOAD", [p.position], [p.value]
    return "UNILOAD", [p.start, p.end], list(p.values)


def load_arms(p: LineLoad | PointForce) -> tuple[float, float]:
    """Lengan di ujung awal dan akhir."""
    return p.arms if isinstance(p, LineLoad) else (p.arm, p.arm)


def load_group(p: LineLoad | PointForce) -> str:
    """Group beban; kosong di luar construction stage."""
    return p.group if isinstance(p, LineLoad) else ""


def tip_moment(p: LineLoad | PointForce) -> float:
    """Momen gaya terpusat yang bekerja di depan titiknya; 0 bila tidak ada."""
    return p.moment if isinstance(p, PointForce) else 0.0


def _beam_line(p: LineLoad | PointForce) -> list[str]:
    kind, places, values = beam_load(p)
    pairs = [fmt(v) for pair in zip(places, values) for v in pair]
    (i, j), changes = load_arms(p), isinstance(p, LineLoad) and p.arm_end is not None
    arm = f"YES, 1, L{p.axis.upper()}, {fmt(i)}, {fmt(j)}, {'YES' if changes else 'NO'}" if i or j else "NO, LY, , , "
    out = [f"   {p.element}, BEAM, {kind}, {DIRECTION[p.direction]}, NO, {arm}, "
           f"{', '.join(pairs + ['0'] * (8 - len(pairs)))}, {load_group(p)}, NO, 0, 0, NO, "]
    if moment := tip_moment(p):
        out.append(f"   {p.element}, BEAM, CONMOMENT, {TURN[p.direction]}, NO, NO, LY, , , , {pairs[0]}, {fmt(moment)}, "
                   "0, 0, 0, 0, 0, 0, , NO, 0, 0, NO, ")
    return out


def _case_loads(model: BridgeModel, case: str) -> list[str]:
    out = []
    weights = [w for w in model.self_weight if w.case == case]
    if weights:
        out += ["*SELFWEIGHT    ; Self Weight", "; X, Y, Z, GROUP",
                *(f"   0, 0, -1, {w.group}" for w in weights), ""]
    jacking = [j for j in model.jacking if j.case == case]
    if jacking:
        out += ["*TDN-PRESTRESS    ; Tendon Prestress Loads",
                "; TDN-NAME, FORCE/STRESS, JACKING, BEGIN, END, iGROUTING, GROUP",
                *(f"   {j.tendon}, STRESS, {order}, {fmt(first * j.stress * MPA, 9)}, {fmt(last * j.stress * MPA, 9)}, 0, {j.group}"
                  for j in jacking for order, first, last in (JACKED[j.where],)), ""]
    points = [p for p in model.element_loads if p.case == case]
    static = [line for p in (*model.line_loads, *model.point_forces) if p.case == case for line in _beam_line(p)]
    if points or static:
        out += ["*BEAMLOAD    ; Element Beam Loads",
                "; ELEM_LIST, CMD, TYPE, DIR, bPROJ, [ECCEN], [VALUE], GROUP, [ADDITIONAL]"]
        for p in points:
            for kind, direction, value in (("CONLOAD", "GZ", -p.force), ("CONMOMENT", "LY", p.moment)):
                if value:
                    out.append(f"   {p.element}, BEAM, {kind}, {direction}, NO, NO, LY, , , , {fmt(p.position)}, "
                               f"{fmt(value)}, 0, 0, 0, 0, 0, 0, {p.group}, NO, 0, 0, NO, ")
        out += [*static, ""]
    return [f"*USE-STLD, {case}", "", *out] if (out := out + _environment(model, case)) else []


def _environment(model: BridgeModel, case: str) -> list[str]:
    """Temperatur, gradien, dan penurunan satu load case."""
    out: list[str] = []
    if rows := [t for t in model.temperatures if t.case == case]:
        out += ["*ELTEMPER    ; Element Temperatures", "; ELEM_LIST, TEMPER, GROUP",
                *(f"   {t.element}, {fmt(t.change)}, " for t in rows), ""]
    if rows := [g for g in model.gradients if g.case == case]:
        out += ["*BSTEMPER    ; Beam Section Temperature", "; ELEM_LIST, DIR, REF, NUM, GROUP, bPSC",
                ";   TYPE1, ELAST1, THERMAL1, B1, H11, T11, H21, T21"]
        for g in rows:
            out.append(f"   {g.element}, LZ, Top, {len(g.strips)}, , NO")
            out += [f"      ELEMENT, 0, 0, {_row((s.width, s.top, s.at_top, s.bottom, s.at_bottom))}" for s in g.strips]
        out.append("")
    if rows := [s for s in model.settlements if s.case == case]:
        out += ["*SPDISP    ; Specified Displacements of Supports", "; NODE_LIST, FLAG, Dx, Dy, Dz, Rx, Ry, Rz, GROUP",
                *(f"   {s.node}, 001000, 0, 0, {fmt(-s.down)}, 0, 0, 0, " for s in rows), ""]
    if rows := [f for f in model.node_forces if f.case == case]:
        out += ["*CONLOAD    ; Nodal Loads", "; NODE_LIST, FX, FY, FZ, MX, MY, MZ, GROUP, STRTYPENAME",
                *(f"   {f.node}, 0, 0, {fmt(f.vertical)}, 0, 0, 0, , " for f in rows), ""]
    return out


def _dynamic_control(s: ResponseSpectrum) -> list[str]:
    """Massa dari beban dan analisis ragam. Berat sendiri menjadi massa lewat *STRUCTYPE."""
    mass = ["*LOADTOMASS    ; Load to Mass", "; DIR, bNODAL, bBEAM, bFLOOR, bPRES, GRAV",
            "; LCNAME1, FACTOR1, LCNAME2, FACTOR2, ...", f"   XYZ, YES, YES, YES, YES, {fmt(GRAVITY)}",
            f"   {', '.join(f'{name}, {fmt(factor)}' for name, factor in s.masses)}", ""] if s.masses else []
    return [*mass, "*EIGEN-CTRL    ; Eigenvalue Analysis Control", "; TYPE, iFREQ, iITER, iDIM, TOL, bMINMAX, FRMIN, FRMAX, bSTRUM",
            f"   LANCZOS, {s.modes}, 20, 1, 1e-10, NO, 0, 0, NO", ""]


def _spectrum(s: ResponseSpectrum) -> list[str]:
    out = ["*SFUNCTION    ; Spectrum Function", "; FUNC=NAME, iTYPE, iMETHOD, SCALE/MAX, GRAV, DRATIO, DESC, RMF",
           ";   SPEC_CODE, [CODE_DATA]", ";      PERIOD1, VALUE1, PERIOD2, VALUE2, ..."]
    for f in s.functions:
        points = [f"{fmt(t)}, {fmt(value)}" for t, value in f.points]
        out += [f"   FUNC={f.name}, 1, 0, 1, {fmt(GRAVITY)}, {fmt(s.damping)}, , 1.000000", "   USER",
                *(f"      {', '.join(points[i:i + 2])}" for i in range(0, len(points), 2))]
    out += ["", "*SPLDCASE    ; Spectrum Load Cases",
            "; NAME=NAME, DIR, ANGLE, SCALE, PMFT, bDAMP, bECC, INTERP, DESC, ANGLTYPE, dCQC",
            ";      COMTYPE, bADDSIGN, iSIGNTYPE, bMODE", ";      FUNC1, FUNC2, FUNC3, ...", ";      bUSE1, dFACTOR1, bUSE2, dFACTOR2, ..."]
    for c in s.cases:
        out += [f"   NAME={c.name}, {'Z' if c.vertical else 'XY'}, {fmt(c.angle)}, 1, 1, NO, NO, LOG, , ANGLE, 0.3", "        CQC, YES, 0, YES",
                f"        {c.function}", f"        {', '.join(['YES, 1'] * s.modes)}"]
    return [*out, ""]


def combination_terms(c: Combination, where: str) -> list[tuple[str, str, float]]:
    """Kode jenis, nama, dan faktor empat desimal, seperti generator kombinasi."""
    return [(TERM.get(t.source, COMBINATION_LIST[where][1]), t.name, round(t.factor, 4)) for t in c.terms]


def _combinations(model: BridgeModel) -> list[str]:
    if not model.combinations:
        return []
    out = ["*LOADCOMB    ; Combinations", "; NAME=NAME, KIND, ACTIVE, bES, iTYPE, DESC, iSERV-TYPE, nLCOMTYPE, nSEISTYPE, LcomFactor",
           ";      ANAL1, LCNAME1, FACT1, ..."]
    for where, (kind, _) in COMBINATION_LIST.items():
        for c in model.combinations:
            if where in c.lists:
                terms = [f"{code}, {name}, {fmt(factor)}" for code, name, factor in combination_terms(c, where)]
                out.append(f"   NAME={c.name}, {kind}, ACTIVE, 0, 0, {teks_deskripsi(c.description)}, 0, 0, 0, 1")
                out += [f"        {', '.join(terms[i:i + 4])}" for i in range(0, len(terms), 4)]
    return [*out, ""]


def _wrapped(word: str, pairs: list[str]) -> list[str]:
    """``AELEM=...`` dengan baris lanjutan sebelum menjadi terlalu panjang."""
    lines: list[str] = []
    for pair in pairs:
        if lines and len(lines[-1]) + len(pair) < 84:
            lines[-1] += f", {pair}"
        else:
            lines.append(f"        {pair}" if lines else f"  {word}={pair}")
    return lines


def _stages(model: BridgeModel) -> list[str]:
    if not model.stages:
        return []
    out = ["*STAGE    ; Define Construction Stage",
           "; NAME=NAME, DURATION, bSAVESTAGE, bSAVESTEP, bINCRESTEP, INCRESTEP"]
    for s in model.stages:
        out.append(f"  NAME={s.name}, {fmt(s.duration)}, YES, NO, NO, 5")
        out += _wrapped("AELEM", [f"{n}, {fmt(s.age)}" for n in s.elements])
        out += _wrapped("ABNDR", [f"{n}, DEFORMED" for n in s.boundaries_on])
        out += _wrapped("DBNDR", list(s.boundaries_off))
        out += _wrapped("ALOAD", [f"{n}, FIRST" for n in s.loads_on])
        out += _wrapped("DLOAD", [f"{n}, FIRST" for n in s.loads_off])
    separate = "\n".join(f"   {c.name}, ER, {c.name}" for c in model.load_cases if c.separate)
    return [*out, "", "*STAGE-CTRL    ; Construction Stage Analysis Control Data",
            *STAGE_CONTROL.format(separate).split("\n"), ""]


HEAD = (";  MIDAS Civil NX Text(MCT) File, dibuat oleh bcat", "",
        "*VERSION", f"   {VERSION}", "",
        "*UNIT    ; Unit System", "; FORCE, LENGTH, HEAT, TEMPER", "   KN, M, BTU, C", "")


#: ``File > Import > MCT`` mengganti seluruh model; hanya MCT Command Shell yang menambahkan.
SECTIONS_ONLY = ("; Hanya penampang. Jalankan lewat Tools > MCT Command Shell (Ctrl+F12) di model tujuan.",
                 "; JANGAN lewat File > Import > MCT: cara itu mengganti seluruh isi model yang terbuka.")
LOADS_ONLY = ("; Hanya beban di luar construction stage dan kombinasi. Jalankan lewat Tools > MCT Command Shell (Ctrl+F12)",
              "; di model yang dikirim dari aplikasi ini, dengan node dan elemen yang sama.",
              "; Jalankan satu kali: bila diulang, bebannya bertumpuk. Untuk menggantinya, hapus dulu semua kombinasi dan load case ini.",
              "; JANGAN lewat File > Import > MCT: cara itu mengganti seluruh isi model yang terbuka.")


@dataclass(frozen=True)
class SectionRow:
    """Satu penampang dek dan ruas yang memakainya."""
    section: TaperedSection
    start: float                  # stasiun
    end: float

    @property
    def solid(self) -> bool:
        return is_solid(self.section)


def deck_sections(model: BridgeModel, first: int, only_solid: bool = False) -> list[SectionRow]:
    """Penampang dek menurut stasiun, dinomori urut mulai ``first``."""
    station, section = {n.id: n.station for n in model.nodes}, {t.id: t for t in model.sections}
    used = [(section[e.section], e) for e in model.elements if e.section in section]
    kept = [(t, e) for t, e in used if is_solid(t) or not only_solid]
    return [SectionRow(replace(t, id=first + k), station[e.start], station[e.end]) for k, (t, e) in enumerate(kept)]


def sections_only(model: BridgeModel, rows: Iterable[SectionRow], section_format: SectionFormat) -> BridgeModel:
    """Model yang penampangnya hanya ``rows``, setelah dipastikan bisa ditulis."""
    part = replace(model, sections=[r.section for r in rows], prismatic=[], materials=[], tendon_properties=[])
    if problems := mct_issues(part, section_format):
        raise ValueError("; ".join(f"{p.where}: {p.message}" for p in problems))
    return part


def write_sections(model: BridgeModel, rows: Iterable[SectionRow], section_format: SectionFormat = "value",
                   progress: Progress | None = None) -> str:
    """File MCT yang hanya berisi penampang, untuk ditambahkan ke model yang sudah ada lewat MCT Command Shell."""
    part = sections_only(model, rows, section_format)
    return "\n".join([HEAD[0], *SECTIONS_ONLY, *HEAD[1:], *_sections(part, section_format, progress), "*ENDDATA", ""])


def added_cases(model: BridgeModel) -> list[LoadCase]:
    """Load case di luar construction stage. Berat sendiri, prategang, traveller, beton basah, dan MA milik stage-nya."""
    return [c for c in model.load_cases if not c.staged]


def write_loads(model: BridgeModel, section_format: SectionFormat = "value", progress: Progress | None = None) -> str:
    """File MCT yang hanya berisi beban di luar construction stage dan kombinasi, untuk MCT Command Shell.

    Nomor node dan elemennya harus sama dengan model tujuan, jadi model itu juga dari aplikasi ini.
    """
    cases = added_cases(model)
    if not cases:
        raise ValueError("Tidak ada beban di luar construction stage. Isi di halaman Pembebanan.")
    return "\n".join([HEAD[0], *LOADS_ONLY, *HEAD[1:], *_load_cases(cases), *_loads(model, cases), "*ENDDATA", ""])


def _load_cases(cases: Iterable[LoadCase]) -> list[str]:
    return ["*STLDCASE    ; Static Load Cases", "; LCNAME, LCTYPE, DESC",
            *(f"   {case.name}, {CASE_TYPE[case.kind]}, {teks_deskripsi(case.description)}" for case in cases), ""]


def _loads(model: BridgeModel, cases: Iterable[LoadCase], stages: Iterable[str] = ()) -> list[str]:
    """Beban tiap load case, lalu ``stages``, spektrum, dan kombinasi yang merujuk hasilnya."""
    dynamic, spectrum = (_dynamic_control(model.spectrum), _spectrum(model.spectrum)) if model.spectrum else ([], [])
    return [*dynamic, *(line for case in cases for line in _case_loads(model, case.name)), *stages, *spectrum, *_combinations(model)]


def write_mct(model: BridgeModel, section_format: SectionFormat = "value",
              progress: Progress | None = None) -> str:
    """Isi file MCT. ``progress(selesai, semua)`` dipanggil per penampang yang dihitung.

    Kesalahan dari :func:`mct_issues` menjadi ``ValueError``.
    """
    problems = mct_issues(model, section_format)
    if problems:
        raise ValueError("; ".join(f"{p.where}: {p.message}" for p in problems))
    out = [*HEAD,
           "*STRUCTYPE    ; Structure Type",
           "; iSTYP, iMASS, iSMAS, bMASSOFFSET, bSELFWEIGHT, GRAV, TEMPER, bALIGNBEAM, bALIGNSLAB, "
           "bROTRIGID, nMassAtNode",
           "   0, 1, 1, YES, YES, 9.806, 0, NO, NO, NO, 0", "",
           "*NODE    ; Nodes", "; iNO, X, Y, Z",
           *(f"   {n.id}, {_row((n.x, n.y, n.z), 10)}" for n in model.nodes), "",
           "*ELEMENT    ; Elements", "; iEL, TYPE, iMAT, iPRO, iN1, iN2, ANGLE, iSUB",
           *(f"   {e.id}, BEAM, {e.material}, {e.section}, {e.start}, {e.end}, {fmt(e.angle)}, 0"
             for e in model.elements), "",
           "*GROUP    ; Group", "; NAME, NODE_LIST, ELEM_LIST, PLANE_TYPE",
           *(f"   {g.name}, {compress_ids(g.nodes)}, {compress_ids(g.elements)}, 0" for g in model.groups), "",
           *(["*BNDR-GROUP    ; Boundary Group", "; NAME, AUTOTYPE",
              *(f"   {name}, 0" for name in model.boundary_groups), ""] if model.boundary_groups else []),
           "*LOAD-GROUP    ; Load Group", "; NAME", *(f"   {name}" for name in model.load_groups), "",
           "*MATERIAL    ; Material", *map(_material, model.materials), "",
           *_time_dependent(model), *_sections(model, section_format, progress),
           *_tendons(model), *_boundaries(model),
           *_load_cases(model.load_cases), *_loads(model, model.load_cases, _stages(model)), "*ENDDATA", ""]
    return "\n".join(out)
