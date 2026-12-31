"""Model netral sebagai isi tabel ``/db`` MIDAS Civil NX, pasangan :mod:`mct_writer`.

Keduanya membaca model yang sama, jadi nomor, nama, dan nilainya juga sama. Bentuk setiap isian
mengikuti yang diekspor Civil NX dari model acuan.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from bcat.box.section_model import roles_of
from bcat.fem.midas.mct_writer import (AGGREGATE, CASE_TYPE, CEMENT, COMBINATION_LIST, CREEP_NAME, DIRECTION, GRAVITY, JACKED, MPA, RELAXATION,
                                       STRAND_DB, STRENGTH_NAME, TURN, Progress, SectionFormat, SectionRow, beam_load,
                                       combination_terms, is_database_strand, is_solid, load_arms, load_group, mct_issues, native,
                                       sections_only, tip_moment)
from bcat.fem.midas.psc_native import sect_json
from bcat.fem.midas.section_values import SectionValues, section_values
from bcat.fem.model import BridgeModel, ConstructionStage, HeatStrip, LineLoad, Material, PrismaticSection, TaperedSection
from bcat.sni.formatting import teks_deskripsi

CREEP_CODE = {"CEB-FIP 2010": "CEB_FIP_2010"}
STRENGTH_CODE = {"CEB-FIP 2010": "CEB-FIP(2010)"}
Items = dict[str, Any]
UNITS = {"FORCE": "KN", "DIST": "M", "HEAT": "BTU", "TEMPER": "C"}


@dataclass(frozen=True)
class Table:
    code: str                     # nama di alamat /db
    title: str
    items: Items


def _numbered(rows: Iterable[Any]) -> Items:
    return {str(i): row for i, row in enumerate(rows, 1)}


def _items(rows: Iterable[tuple[int, dict]]) -> Items:
    """Beberapa isian di satu node atau elemen, masing-masing dengan ``ID`` sendiri."""
    out: Items = {}
    for number, row in rows:
        found = out.setdefault(str(number), {"ITEMS": []})["ITEMS"]
        found.append({"ID": len(found) + 1, **row})
    return out


# --- material dan penampang ----------------------------------------------------------------

def _material(m: Material) -> dict:
    kind, damping = ("STEEL", 0.02) if m.kind == "strand" else ("CONC", 0.05)
    out = {"TYPE": kind, "NAME": m.name, "HE_SPEC": 0.0, "HE_COND": 0.0, "bMASS_DENS": False, "DAMP_RAT": damping}
    if is_database_strand(m):
        name, standard, _ = STRAND_DB
        return out | {"NAME": name, "PARAM": [{"P_TYPE": 1, "STANDARD": standard, "CODE": "", "DB": name}]}
    return out | {"PARAM": [{"P_TYPE": 2, "ELAST": m.modulus * MPA, "POISN": m.poisson, "THERMAL": m.alpha,
                             "DEN": m.gamma}]}


def _time_dependent(model: BridgeModel) -> list[Table]:
    creep, strength, links = [], [], {}
    for i, t in enumerate(model.time_dependent):
        end = "" if i == 0 else f"_{i + 1}"
        letters, number = CEMENT[t.cement]
        rock = AGGREGATE[t.aggregate]
        size = min(e.notional_size for e in model.elements if e.material == t.material)
        creep.append({"NAME": CREEP_NAME + end, "CODE": CREEP_CODE[t.code], "STR": t.fc * MPA, "HU": t.humidity,
                      "AGE": t.drying_age, "MSIZE": size, "CTYPE": letters, "TYPEOFAFFR": rock})
        strength.append({"NAME": STRENGTH_NAME + end, "TYPE": "CODE", "CODENAME": STRENGTH_CODE[t.code],
                         "STRENGTH": t.mean_strength * MPA, "iCTYPE": number, "nAGGRE": rock})
        links[str(t.material)] = {"TDMT_NAME": CREEP_NAME + end, "TDME_NAME": STRENGTH_NAME + end}
    return [Table("TDMT", "Rangkak dan susut", _numbered(creep)),
            Table("TDME", "Perkembangan kuat tekan", _numbered(strength)),
            Table("TMAT", "Material yang bergantung waktu", links)]


def _offset(name: str, center: int, vertical: int, i: float, j: float | None) -> dict:
    out = {"OFFSET_PT": name, "OFFSET_CENTER": center, "USER_OFFSET_REF": center, "HORZ_OFFSET_OPT": 0,
           "USERDEF_OFFSET_YI": 0.0, "VERT_OFFSET_OPT": vertical, "USERDEF_OFFSET_ZI": i}
    if j is not None:
        out |= {"USERDEF_OFFSET_YJ": 0.0, "USERDEF_OFFSET_ZJ": j}
    return out | {"USE_SHEAR_DEFORM": True, "USE_WARPING_EFFECT": False}


def _prismatic(s: PrismaticSection) -> dict:
    size = [s.depth, s.width] if s.wall is None else [s.depth, s.width, s.wall, s.wall, s.width - s.wall, s.wall]
    return {"SECTTYPE": "DBUSER", "SECT_NAME": s.name, "SECT_BEFORE": {
        **_offset("CT" if s.top else "CC", 0, 0, 0.0, None), "SHAPE": "SB" if s.wall is None else "B", "DATATYPE": 2,
        "SECT_I": {"vSIZE": [*size, *[0.0] * (10 - len(size))]}}}


def _psc_value(t: TaperedSection, i: SectionValues, j: SectionValues) -> dict:
    def end(v: SectionValues) -> dict:
        area, asy, asz, rxx, ryy, rzz = v.stiff1
        cyp, cym, czp, czm, qyb, qzb, outside, inside, ybar, zbar = v.stiff2
        return {"vSIZE": list(v.size), "PERIIN": inside, "PERIOUT": outside,
                "STIFF": {"AREA": area, "ASY": asy, "ASZ": asz, "RXX": rxx, "RYY": ryy, "RZZ": rzz, "CYP": cyp,
                          "CYM": cym, "CZP": czp, "CZM": czm, "QYB": qyb, "QZB": qzb,
                          "Y": list(v.stiff3[:4]), "Z": list(v.stiff3[4:])},
                "DESIGN": {"YBAR": ybar, "ZBAR": zbar},
                **{name: [{"VERTEX": [{"X": x, "Y": y} for x, y in ring]}]
                   for name, ring in (("OUTER_POLYGON", v.outer), ("INNER_POLYGON", v.inner)) if ring}}

    every = [[True] * 3, [True] * 3]
    return {"SECTTYPE": "TAPERED", "SECT_NAME": t.name, "SECT_BEFORE": {
        **_offset("CT", 1, 1, i.offset, j.offset), "SHAPE": "VALU", "SECT_I": end(i), "SECT_J": end(j),
        "Y_VAR": 1, "Z_VAR": 1, "SHEAR_CHK": True,
        "SHEAR_CHK_POS": [[v.shear_check[0], 0.0, v.shear_check[1]] for v in (i, j)], "USE_AUTO_QY": every,
        "WEB_THICK": [i.web, j.web], "USE_WEB_THICK_SHEAR": every}}


def _sections(model: BridgeModel, section_format: SectionFormat, progress: Progress | None) -> Items:
    out = {str(s.id): _prismatic(s) for s in model.prismatic}
    roles = roles_of(model.base)
    for k, t in enumerate(model.sections, 1):
        if section_format == "1cell" and not is_solid(t):
            out[str(t.id)] = sect_json(t.name, native(model, t.start), native(model, t.end))
        else:
            out[str(t.id)] = _psc_value(t, section_values(t.start, roles), section_values(t.end, roles))
        if progress:
            progress(k, len(model.sections))
    return out


def section_table(model: BridgeModel, rows: Iterable[SectionRow], section_format: SectionFormat = "value",
                  progress: Progress | None = None) -> Table:
    """Penampang ``rows`` saja, dalam kN dan m, untuk ditambahkan ke model yang sudah ada."""
    return Table("SECT", "Penampang", _sections(sections_only(model, rows, section_format), section_format, progress))


# --- tumpuan ---------------------------------------------------------------------------------

def _boundaries(model: BridgeModel) -> list[Table]:
    skew = {str(node): {"iMETHOD": 1, "ANGLE_X": 0.0, "ANGLE_Y": 0.0, "ANGLE_Z": angle}
            for node, angle in model.node_axes.items()}
    # Derajat bebas ketujuh (warping) ditahan bersama puntir di dasar yang jepit.
    supports = _items((s.node, {"GROUP_NAME": s.group, "CONSTRAINT": "".join(
        "1" if f else "0" for f in (*s.fixed, all(s.fixed)))}) for s in model.supports)
    zero = [0.0, 0.0, 0.0]
    springs = _items([
        *((s.node, {"TYPE": "LINEAR", "GROUP_NAME": s.group, "FormType": 0, "F_S": [False] * 6,
                    "SDR": list(s.stiffness), "DAMPING": False, "Cr": [0.0] * 6}) for s in model.springs),
        *((s.node, {"TYPE": "COMP", "GROUP_NAME": s.group, "FormType": 0, "DIR": 5, "DV": zero,
                    "STIFF": s.stiffness, "EFFAREA": 0.0, "DK": zero}) for s in model.props)])
    # Sumbu x lokal ke atas dan z lokal ke arah jembatan, jadi SDy melintang dan SDz memanjang.
    links = _numbered([
        *({"NODE": [b.bottom, b.top], "BNGR_NAME": b.group, "ANGLE": b.angle, "LINK": "GEN",
           "R_S": [True, b.transverse, b.longitudinal, False, False, False], "SDR": [0.0] * 6, "bSHEAR": False,
           "DR": [0.5, 0.5]} for b in model.bearings),
        *({"NODE": [f.start, f.end], "BNGR_NAME": f.group, "ANGLE": f.angle, "LINK": "RIGID", "bSHEAR": False,
           "DR": [0.5, 0.5]} for f in model.fixed_links)])
    rigid = _items((r.master, {"GROUP_NAME": r.group, "DOF": 111111, "S_NODE": sorted(r.slaves)})
                   for r in model.rigid_links)
    return [Table("SKEW", "Sumbu lokal node", skew), Table("CONS", "Tumpuan", supports),
            Table("NSPR", "Pegas", springs), Table("ELNK", "Bearing dan fiksasi", links),
            Table("RIGD", "Rigid link", rigid)]


# --- beban, tendon, dan stage -----------------------------------------------------------------

def _beam_loads(model: BridgeModel) -> Items:
    rows = []
    for p in model.element_loads:
        for kind, direction, value in (("CONLOAD", "GZ", -p.force), ("CONMOMENT", "LY", p.moment)):
            if value:
                rows.append((p.element, {
                    "LCNAME": p.case, "GROUP_NAME": p.group, "CMD": "BEAM", "TYPE": kind, "DIRECTION": direction,
                    "USE_PROJECTION": False, "USE_ECCEN": False, "D": [p.position, 0.0, 0.0, 0.0],
                    "P": [value, 0.0, 0.0, 0.0]}))
    for p in (*model.line_loads, *model.point_forces):
        kind, places, values = beam_load(p)
        i, j = load_arms(p)
        arm = {"USE_ECCEN": True, "ECCEN_TYPE": 1, "ECCEN_DIR": f"L{p.axis.upper()}", "I_END": i, "J_END": j,
               "USE_J_END": isinstance(p, LineLoad) and p.arm_end is not None} if i or j else {"USE_ECCEN": False}
        rows.append((p.element, {
            "LCNAME": p.case, "GROUP_NAME": load_group(p), "CMD": "BEAM", "TYPE": kind, "DIRECTION": DIRECTION[p.direction],
            "USE_PROJECTION": False, **arm, "D": [*places, *[0.0] * (4 - len(places))],
            "P": [*values, *[0.0] * (4 - len(values))]}))
        if moment := tip_moment(p):
            rows.append((p.element, {
                "LCNAME": p.case, "GROUP_NAME": "", "CMD": "BEAM", "TYPE": "CONMOMENT", "DIRECTION": TURN[p.direction],
                "USE_PROJECTION": False, "USE_ECCEN": False, "D": [p.position, 0.0, 0.0, 0.0], "P": [moment, 0.0, 0.0, 0.0]}))
    return _items(rows)


def _loads(model: BridgeModel) -> list[Table]:
    return [
        Table("STLD", "Kasus beban", _numbered(
            {"NO": i, "NAME": c.name, "TYPE": CASE_TYPE[c.kind], "DESC": teks_deskripsi(c.description)}
            for i, c in enumerate(model.load_cases, 1))),
        Table("BODF", "Berat sendiri", _numbered(
            {"LCNAME": w.case, "GROUP_NAME": w.group, "FV": [0.0, 0.0, -1.0]} for w in model.self_weight)),
        Table("BMLD", "Beban di elemen dek", _beam_loads(model)), *_environment(model)]


def _environment(model: BridgeModel) -> list[Table]:
    """Temperatur, gradien, dan penurunan."""
    def heat(s: HeatStrip) -> dict:
        return {"TYPE": "ELEMENT", "ELAST": 0.0, "THERMAL": 0.0, "VAL_B": s.width, "VAL_H1": s.top, "VAL_H2": s.bottom,
                "VAL_T1": s.at_top, "VAL_T2": s.at_bottom}

    def down(value: float) -> list[dict]:
        return [{"OPT_FLAG": k == 2, "DISPLACEMENT": value if k == 2 else 0.0} for k in range(6)]

    return [
        Table("ETMP", "Temperatur seragam", _items(
            (t.element, {"LCNAME": t.case, "GROUP_NAME": "", "TEMP": t.change}) for t in model.temperatures)),
        Table("BTMP", "Gradien temperatur", _items(
            (g.element, {"LCNAME": g.case, "GROUP_NAME": "", "DIR": "LZ", "REF": "Top", "NUM": len(g.strips), "bPSC": False,
                         "vSECTTMP": [heat(s) for s in g.strips]}) for g in model.gradients)),
        Table("SDSP", "Penurunan tumpuan", _items(
            (s.node, {"LCNAME": s.case, "GROUP_NAME": "", "VALUES": down(-s.down)}) for s in model.settlements)),
        Table("CNLD", "Gaya setara penurunan", _items(
            (f.node, {"LCNAME": f.case, "GROUP_NAME": "", "FX": 0.0, "FY": 0.0, "FZ": f.vertical, "MX": 0.0, "MY": 0.0,
                      "MZ": 0.0}) for f in model.node_forces))]


def _dynamic(model: BridgeModel) -> list[Table]:
    """Massa dari beban, analisis ragam, dan respons spektra."""
    if (s := model.spectrum) is None:
        return []
    mass = {"DIR": "XYZ", "bNODAL": True, "bBEAM": True, "bFLOOR": True, "bPRES": True, "GRAV": GRAVITY,
            "vLC": [{"LCNAME": name, "FACTOR": factor} for name, factor in s.masses]}
    return [
        Table("LTOM", "Massa dari beban", {"1": mass} if s.masses else {}),
        Table("EIGV", "Analisis ragam", {"1": {"TYPE": "LANCZOS", "iFREQ": s.modes, "bMINMAX": False, "bSTRUM": False}}),
        Table("SPFC", "Spektrum gempa", _numbered({
            "NAME": f.name, "iTYPE": 1, "iMETHOD": 0, "SCALE": 1.0, "GRAV": GRAVITY, "DRATIO": s.damping, "DESC": "",
            "STR": {"SPEC_CODE": "USER"}, "aFUNC": [{"PERIOD": t, "VALUE": value} for t, value in f.points]} for f in s.functions)),
        Table("SPLC", "Load case gempa", _numbered({
            "NAME": c.name, "DIR": "Z" if c.vertical else "XY", "ANGLE": c.angle, "SCALE": 1.0, "PMFT": 1.0, "bDAMP": False, "INTERP": "LOG",
            "DESC": "", "COMTYPE": "CQC", "bADDSIGN": True, "iSIGNTYPE": 0, "bMODE": True, "aFUNCNAME": [c.function],
            "aUSEMODE": [{"bUSE": True, "MSFACTOR": 1.0}] * s.modes, "iANGLETYPE": 0, "CQCRATIO": 0.3} for c in s.cases))]


def _combinations(model: BridgeModel) -> list[Table]:
    # Isian aktif di Concrete Design menyebut jenis pemeriksaannya; Civil NX mengisi STRENGTH untuk kombinasi dari MCT.
    active = {"general": {"ACTIVE": "ACTIVE"}, "concrete": {"ACTIVE": "STRENGTH", "bES": False}}
    titles = {"general": "Kombinasi umum", "concrete": "Kombinasi desain beton"}
    return [Table(f"LCOM-{kind}", titles[where], _numbered({
        "NO": i, "NAME": c.name, **active[where], "iTYPE": 0, "DESC": teks_deskripsi(c.description),
        "vCOMB": [{"ANAL": code, "LCNAME": name, "FACTOR": factor} for code, name, factor in combination_terms(c, where)]}
        for i, c in enumerate((c for c in model.combinations if where in c.lists), 1)))
        for where, (kind, _) in COMBINATION_LIST.items()]


def _tendons(model: BridgeModel) -> list[Table]:
    number = {p.name: i for i, p in enumerate(model.tendon_properties, 1)}
    properties = _numbered({
        "NAME": p.name, "TYPE": "INTERNAL", "MATL": p.material, "AREA": p.area, "D_AREA": p.duct, "LT": "POST",
        "ASB": p.anchor_slip, "ASE": p.anchor_slip, "bBONDED": True, "ALPHA": 0.0, "RM": RELAXATION,
        "RV": p.relaxation, "TDMFK": 2, "US": p.fpu * MPA, "YS": p.fpy * MPA, "bRELAX": False, "FF": p.friction,
        "W_TYPE": 0, "WF": p.wobble} for p in model.tendon_properties)
    profiles = _numbered({
        "NAME": t.name, "TDN_PROP": number[t.property], "ELEM": list(t.elements), "BELENG": 0.0, "ELENG": 0.0,
        "CURVE": "SPLINE", "INPUT": "3D", "TDN_GRUP": 0, "LENG_OPT": "AUTO1", "bTP": False, "DeBondBLEN": 0.0,
        "DeBondELEN": 0.0, "SHAPE": "ELEMENT", "XAR_ANGLE": 0.0, "bPJ": True, "INS_PT": "END-I",
        "INS_ELEM": t.elements[0], "AXIS_IJ": "I-J", "OFF_YZ": [0.0, 0.0],
        "PROF": [{"PT": [round(float(v), 9) for v in point], "bFIX": False, "R": [0.0, 0.0], "RADIUS": 0.0}
                 for point in t.points]} for t in model.tendons)
    place = {t.name: i for i, t in enumerate(model.tendons, 1)}
    jacking = {str(place[j.tendon]): {"ITEMS": [{
        "ID": 1, "LCNAME": j.case, "GROUP_NAME": j.group, "TENDON_NAME": j.tendon, "TYPE": "STRESS", "ORDER": JACKED[j.where][0],
        "BEGIN": JACKED[j.where][1] * j.stress * MPA, "END": JACKED[j.where][2] * j.stress * MPA, "GROUTING": 0}]} for j in model.jacking}
    return [Table("TDNT", "Tipe tendon", properties), Table("TDNA", "Lintasan tendon", profiles),
            Table("TDPL", "Prategang", jacking)]


def _stage(number: int, s: ConstructionStage) -> dict:
    out: dict[str, Any] = {"NAME": s.name, "NO": number, "DURATION": s.duration, "bSV_RSLT": True, "bSV_STEP": False,
                           "bLOAD_STEP": False, "ADD_STEP": []}
    for key, rows in (
        ("ACT_ELEM", [{"GRUP_NAME": n, "AGE": s.age} for n in s.elements]),
        ("ACT_BNGR", [{"BNGR_NAME": n, "POS": "DEFORMED"} for n in s.boundaries_on]),
        ("DACT_BNGR", list(s.boundaries_off)),
        ("ACT_LOAD", [{"LOAD_NAME": n, "DAY": "FIRST"} for n in s.loads_on]),
        ("DACT_LOAD", [{"LOAD_NAME": n, "DAY": "FIRST"} for n in s.loads_off])):
        if rows:
            out[key] = rows
    return out


def _stages(model: BridgeModel) -> list[Table]:
    if not model.stages:
        return []
    # Pilihannya sama dengan *STAGE-CTRL di file MCT.
    control = {
        "bLAST_FINAL": True, "CPFC": "INTERNAL", "bCALC_CFF": False, "bCALC_CSP": True, "bAPPLY_IMF": False,
        "bCONV": False, "bITD": False, "GROUP": "", "bSAVE_OCS": False, "bLFFC": False, "bCAMBER": False,
        "bSELFCONS": False, "bCHANGE_CABLE": False, "iINC_NLA": 0, "iNLA_TYPE": 1, "bINC_PDL": False,
        "bINC_TDE": True, "bCNS": True, "TYPE": "BOTH", "iITER_CR": 5, "TOL_CR": 0.01, "bTTLE_CS": True,
        "bRCE": False, "bVAR": True, "bTTLE_ES": True, "iTTLE_ES": 0, "bAPPLY_ELA": False, "bOUCC": False,
        "bITS": False, "iITS": 2, "bATS": True, "iT10": 2, "iT100": 5, "iT1K": 7, "iT5K": 10, "iT10K": 20,
        "bSD": False, "iBSC": 1, "bSDLE": False,
        "vEREC": [{"LTYPECC": c.name, "EREC": "ER", "vLCNAME": [c.name]}
                  for c in model.load_cases if c.separate]}
    return [Table("STAG", "Construction stage", _numbered(_stage(i, s) for i, s in enumerate(model.stages, 1))),
            Table("STCT", "Pengaturan analisis stage", {"1": control})]


def api_tables(model: BridgeModel, section_format: SectionFormat = "value",
               progress: Progress | None = None) -> list[Table]:
    """Tabel menurut urutan pengirimannya: yang dirujuk selalu lebih dulu. Tabel kosong tidak ikut."""
    problems = mct_issues(model, section_format)
    if problems:
        raise ValueError("; ".join(f"{p.where}: {p.message}" for p in problems))
    out = [
        Table("UNIT", "Satuan", {"1": UNITS}),
        Table("STYP", "Tipe struktur", {"1": {
            "STYP": 0, "MASS": 1, "SMASS": 1, "GRAV": 9.806, "TEMP": 0.0, "bALIGNBEAM": False, "bALIGNSLAB": False,
            "bMASSOFFSET": True, "bSELFWEIGHT": True}}),
        Table("NODE", "Node", {str(n.id): {k: round(float(v), 9) for k, v in zip("XYZ", (n.x, n.y, n.z))}
                               for n in model.nodes}),
        Table("MATL", "Material", {str(m.id): _material(m) for m in model.materials}),
        *_time_dependent(model),
        Table("SECT", "Penampang", _sections(model, section_format, progress)),
        Table("ELEM", "Elemen", {str(e.id): {
            "TYPE": "BEAM", "MATL": e.material, "SECT": e.section, "NODE": [e.start, e.end], "ANGLE": e.angle,
            "STYPE": 0} for e in model.elements}),
        Table("EDMP", "Ukuran nosional", {str(e.id): {"TYPE": "NSM", "H_VS": e.notional_size}
                                          for e in model.elements if e.notional_size is not None}),
        Table("GRUP", "Group struktur", _numbered(
            {"NAME": g.name, "P_TYPE": 0, "N_LIST": sorted(g.nodes), "E_LIST": sorted(g.elements)}
            for g in model.groups)),
        Table("BNGR", "Boundary group", _numbered({"NAME": n, "AUTOTYPE": 0} for n in model.boundary_groups)),
        Table("LDGR", "Group beban", _numbered({"NAME": n} for n in model.load_groups)),
        *_boundaries(model), *_loads(model), *_tendons(model), *_stages(model), *_dynamic(model), *_combinations(model)]
    return [t for t in out if t.items]
