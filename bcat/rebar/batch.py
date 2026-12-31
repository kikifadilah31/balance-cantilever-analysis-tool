"""Desain dan pengecekan tulangan semua kombinasi di satu potongan, dari modul batch kft-calc.

Yang berbeda dari modul asalnya: masukannya dari :mod:`bcat.rebar.gather`, bukan CSV; faktor reduksi di keadaan batas Ekstrem punya nilai
sendiri; dan pengecekan tulangan terpasang memeriksa setiap bagian, jadi tulangan yang diisi pengguna juga dicek."""

from __future__ import annotations

import warnings
from collections.abc import Mapping
from typing import NamedTuple

from bcat.project.model import Bars, Materials, RebarRules, RebarZone
from bcat.rebar.gather import Box, CutData, Force
from bcat.rebar.section import (S_MAX_LONG, S_MAX_TORSION, AsMode, BarMode, BoxGirderInput, BoxGirderOutput, MomentSign, SegmentType, ShearProcedure,
                                TendonLayer, _bar_area, _material, _s_min_long, _section_dict, _torsion_geometry, box_geometry,
                                calculate_box_girder)

ZONES: dict[RebarZone, str] = {
    "top_cant": "Pelat atas, kantilever", "top_cell": "Pelat atas, dalam sel", "bot": "Pelat bawah", "web_left": "Web kiri",
    "web_right": "Web kanan", "stirrup": "Sengkang web", "at_top": "Torsi melintang pelat atas", "at_bot": "Torsi melintang pelat bawah"}
SLABS: tuple[RebarZone, ...] = ("top_cant", "top_cell", "bot")
WEBS: tuple[RebarZone, ...] = ("web_left", "web_right")
#: Melintang: kebutuhannya luas per panjang, bukan luas.
ACROSS: tuple[RebarZone, ...] = ("stirrup", "at_top", "at_bot")
MODES = {"find_diameter": BarMode.SPACING, "find_spacing": BarMode.DIAMETER, "given": BarMode.CHECK}
_WEBS = 2
_CLOSE = 1 + 1e-6

Installed = Mapping[RebarZone, Bars]


class Needs(NamedTuple):
    """Kebutuhan tulangan satu kombinasi. mm2 dan mm; sengkang mm2/mm."""
    force: Force
    areas: dict[RebarZone, tuple[float, float]]   # luas yang dibutuhkan dan panjang tempat batangnya
    flexure: float                # A_s lentur seluruh pelat tarik
    shear: float                  # A_v/s geser di semua kaki, seluruh box, paling banyak yang masih menambah V_n
    torsion: float                # A_t/s torsi, satu dinding
    least: float                  # A_v/s minimum, seluruh box
    spacing: float                # spasi melintang terbesar
    attainable: bool              # lenturnya bisa dipenuhi dengan menambah tulangan


class Check(NamedTuple):
    """Satu syarat di satu kombinasi."""
    name: str
    clause: str
    unit: str
    demand: float
    capacity: float
    ratio: float

    @property
    def ok(self) -> bool:
        return self.ratio <= _CLOSE


class Checked(NamedTuple):
    """Satu kombinasi dengan tulangan terpasang."""
    force: Force
    moment: tuple[float, float]   # M_u dan phi M_n, bertanda, kNm
    shear: tuple[float, float]    # V_u dikurangi V_p dan phi V_n, seluruh box, kN
    torsion: tuple[float, float, float]           # T_u, phi T_n, dan batas torsi diabaikan, kNm
    checks: tuple[Check, ...]

    @property
    def worst(self) -> Check:
        return max(self.checks, key=lambda c: c.ratio)


#: Syarat yang tidak bisa dipenuhi dengan menambah tulangan: yang kurang ukuran betonnya.
CONCRETE = ("Batas atas geser", "Batas geser dan torsi bersama", "Tebal dinding sel")
_NAMES = {
    "Lentur, M_u <= M_r": "Lentur", "Tulangan minimum, min(1.33 M_u, M_cr) <= M_r": "Lentur minimum",
    "Geser per web, V_u <= phi V_n": "Geser", "Geser seluruh box, V_u* <= phi V_n": "Geser", "Spasi sengkang, s <= s_max": "Spasi sengkang",
    "Tulangan transversal minimum": "Sengkang minimum", "Tulangan transversal perlu (geser)": "Luas sengkang",
    "Tulangan longitudinal akibat geser": "Tarik memanjang akibat geser", "Kaki sengkang luar (geser + torsi)": "Kaki sengkang luar",
    "Spasi sengkang torsi": "Spasi sengkang torsi", "Batas kombinasi tegangan geser + torsi": "Batas geser dan torsi bersama",
    "Batas atas geser, V_u/phi <= V_n,maks": "Batas atas geser", "Batas atas geser box, V_u*/phi <= V_n,maks": "Batas atas geser",
    "Tebal dinding efektif, b_e <= A_cp/p_c": "Tebal dinding sel"}


def tendon_shear(cut: CutData, force: Force) -> tuple[float, float]:
    """V_u dan V_p, kN. Gaya geser tendon yang melawan gaya luar menjadi V_p; yang searah dengannya menambah V_u."""
    own = cut.primary[1]
    return (abs(force.V), abs(own)) if own * force.V < 0 else (abs(force.V) + abs(own), 0.0)


def build_input(cut: CutData, force: Force, rules: RebarRules, materials: Materials, **more) -> BoxGirderInput:
    """Masukan mesin untuk satu kombinasi, dalam N, mm, dan MPa."""
    b, strand, up = cut.box, materials.strand, force.M < 0
    duct = 1000 * max((d.diameter for d in cut.cut.ducts), default=0.0)
    fpe = cut.fpe or 0.6 * strand.fpu                          # tanpa tendon nilainya tidak dipakai
    shear, own = tendon_shear(cut, force)
    segmental = rules.procedure == "segmental"
    phi = (rules.extreme_phi,) * 3 if force.extreme else (rules.flexure_phi, rules.shear_phi, 0.75)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")                        # mutu beton di luar daftar baku sudah dipilih pengguna
        return BoxGirderInput(**{
            "fc": cut.fc, "fpu": strand.fpu, "fpy_ratio": strand.fpy / strand.fpu, "fpe": max(fpe, 0.5 * strand.fpu), "Ep": strand.modulus,
            "fy": rules.fy, "h": b.depth, "b_top": b.top_width, "b_cant": b.overhang, "t_top": b.top_slab, "t_web": b.web,
            "b_bot": b.bottom_width, "t_bot": b.bottom_slab, "d_duct": duct,
            "tendons": [TendonLayer(id=f"T{k}", A_ps=steel, y_p=y, x_p=x, f_pe=fpe) for k, (x, y, steel) in enumerate(cut.tendons, 1)],
            "allow_low_fpe": True, "d_s": b.depth - rules.steel_depth, "d_stirrup": rules.stirrup_diameter, "s": rules.stirrup_spacing,
            "n_legs": rules.legs, "n_legs_max": max(rules.legs_max, rules.legs), "M_u": abs(force.M), "V_u": shear, "V_p": own,
            "T_u": abs(force.T), "N_u": force.N, "moment_sign": MomentSign.NEGATIVE if up else MomentSign.POSITIVE,
            "segment_type": SegmentType.SEGMENTAL_CIP, "shear_procedure": ShearProcedure.SEGMENTAL if segmental else ShearProcedure.GENERAL,
            "As_mode": AsMode.DESIGN, "bar_mode": MODES[rules.mode], "s_slab_bar": rules.slab_spacing, "D_slab_bar": rules.slab_diameter,
            "s_web_bar": rules.web_spacing, "D_web_bar": rules.web_diameter, "s_at": rules.torsion_spacing, "D_at": rules.torsion_diameter,
            "cover": rules.cover, "phi_flexure_max": phi[0], "phi_v": phi[1], "phi_c": phi[2],
            "A_g_override": 1e6 * cut.cut.gross.area, "I_g_override": 1e12 * cut.cut.gross.iy, "y_t_override": 1000 * (cut.top - cut.cut.gross.y),
            "f_cpe_override": cut.pressed(up) if cut.steel else None, "b_e_override": thinnest_wall(b, duct, up), **more})


def thinnest_wall(b: Box, duct: float, up: bool) -> float:
    """Dinding sel tertipis untuk torsi, mm. Setengah diameter ducting dikurangkan di web dan di pelat yang memuat tendon tariknya."""
    top, bottom = (duct / 2, 0.0) if up else (0.0, duct / 2)
    return min(b.web - duct / 2, b.top_wall - top, b.bottom_slab - bottom)


def lengths(cut: CutData) -> dict[RebarZone, float]:
    """Panjang tempat tulangan memanjang setiap bagian, mm."""
    b = cut.box
    slope = (b.bottom_width - (b.top_width - 2 * b.overhang)) / 2 / b.depth
    side = (b.depth - (b.top_slab + b.bottom_slab) / 2) * (1 + slope ** 2) ** 0.5
    return {"top_cant": 2 * b.overhang, "top_cell": b.top_width - 2 * b.overhang, "bot": b.bottom_width, "web_left": side, "web_right": side}


def installed_area(bars: Bars | None, length: float) -> float:
    """Luas satu lapis tulangan memanjang di bagian sepanjang ``length``, mm2."""
    return 0.0 if bars is None else (int(length // bars.spacing) + 1) * bars.count * _bar_area(bars.diameter)


def design(cut: CutData, rules: RebarRules, materials: Materials) -> list[Needs]:
    """Kebutuhan tulangan setiap kombinasi."""
    out, places = [], lengths(cut)
    for force in cut.forces:
        res = calculate_box_girder(build_input(cut, force, rules, materials))
        out.append(_needs(force, res, places))
    return out


def _needs(force: Force, res: BoxGirderOutput, places: Mapping[RebarZone, float]) -> Needs:
    whole = res.shear_segmental
    sh, webs = (whole, 1) if whole else (res.shear_general, _WEBS)
    st, tor = res.stirrup_design, res.torsion
    shear = sh.Av_s_req
    if st.vn_exceeded:                            # sengkang yang lebih banyak tidak lagi menambah V_n
        own = 0.0 if whole else sh.V_p_web
        shear *= max(0.0, st.vn_max - sh.V_c - own) / (st.vn_demand - sh.V_c - own)
    flexure = res.as_design.A_s_req
    areas = {r.zone: (r.A_req, places[r.zone]) for r in res.schedule if r.zone in places}
    return Needs(force, areas, flexure, webs * shear, tor.At_s_req or 0.0, webs * sh.Av_s_min, tor.s_max or sh.s_max,
                 res.as_design.A_s_req < 0.05 * res.section.A_g * 0.999)


def solve(cut: CutData, force: Force, bars: Installed, rules: RebarRules, materials: Materials) -> tuple[BoxGirderInput, BoxGirderOutput]:
    """Hitungan lengkap satu kombinasi dengan tulangan terpasang."""
    places = lengths(cut)
    top = sum(installed_area(bars.get(z), places[z]) for z in ("top_cant", "top_cell"))
    bottom = installed_area(bars.get("bot"), places["bot"])
    st = bars.get("stirrup")
    across = [_bar_area(b.diameter) / b.spacing if (b := bars.get(z)) else 0.0 for z in ("at_top", "at_bot")]
    inp = build_input(cut, force, rules, materials, As_mode=AsMode.GIVEN, bar_mode=BarMode.CHECK, A_s=0.0,
                      **({"d_stirrup": st.diameter, "s": st.spacing, "n_legs": st.count} if st else {}))
    # Sebagian tulangan pelat tarik dipakai torsi, dan sisanya menahan lentur.
    geo = box_geometry(inp)
    around = geo["w_top_cl"] + geo["w_bot_cl"] + 2 * geo["l_web_cl"]
    tor = _torsion_geometry(inp, _section_dict(inp), _material(inp))
    spent = inp.T_u * 1e6 * tor["p_h"] / (2 * inp.phi_v * tor["A_o"] * inp.fy) if tor["required"] else 0.0
    up = inp.moment_sign == MomentSign.NEGATIVE
    share = (geo["w_top_cl"] if up else geo["w_bot_cl"]) / around
    given = (top if up else bottom) - spent * share
    more: dict[str, float] = {"A_s": max(0.0, given)}
    if weakest := min(across):
        more |= {"D_at": 16.0, "s_at": _bar_area(16.0) / weakest}
    else:
        more |= {"D_at": 16.0, "s_at": 1e9}                    # tanpa tulangan torsi melintang
    inp = inp.model_copy(update=more)
    return inp, calculate_box_girder(inp)


def verify(cut: CutData, bars: Installed, rules: RebarRules, materials: Materials) -> list[Checked]:
    """Semua kombinasi dengan tulangan terpasang."""
    places = lengths(cut)
    return [_checked(cut, force, bars, places, *solve(cut, force, bars, rules, materials)) for force in cut.forces]


def _checked(cut: CutData, force: Force, bars: Installed, places: Mapping[RebarZone, float], inp: BoxGirderInput, res: BoxGirderOutput) -> Checked:
    checks = [Check(_NAMES[c.name], c.clause, c.unit.replace("kN.m", "kNm").replace("mm2", "mm²"), c.demand, c.capacity,
                    c.demand / c.capacity if c.capacity > 0 else
                    (float("inf") if c.demand > 0 else 0.0)) for c in res.checks if c.name in _NAMES]
    tor, rb = res.torsion, res.rebar

    def need(name: str, clause: str, unit: str, demand: float, capacity: float) -> None:
        checks.append(Check(name, clause, unit, demand, capacity, demand / capacity if capacity > 0 else float("inf")))

    if tor.required and tor.A_l:
        up = rb.tension_slab == "top"
        for zone, share in (("top_cell", rb.A_l_top), ("bot", rb.A_l_bot), ("web_left", rb.A_l_web_left), ("web_right", rb.A_l_web_right)):
            tension = zone == ("top_cell" if up else "bot")
            need(f"Torsi memanjang, {ZONES[zone][:1].lower()}{ZONES[zone][1:]}", "5.7.3.6.3", "mm²", share, installed_area(bars.get(zone), places[zone]))
            if tension and checks[-1].ok:                      # sudah dikurangkan dari tulangan lentur
                checks.pop()
        for zone in ("at_top", "at_bot"):
            b = bars.get(zone)
            need(ZONES[zone], "C5.7.3.6.2", "mm²/mm", tor.At_s_req, _bar_area(b.diameter) / b.spacing if b else 0.0)
            if b:
                need(f"Spasi {ZONES[zone][:1].lower()}{ZONES[zone][1:]}", "5.7.2.6", "mm", b.spacing, min(tor.s_max, S_MAX_TORSION))
    c = res.capacity
    return Checked(force, (c.M_u, c.phi_M_n), (inp.V_u - inp.V_p, c.phi_V_n - (inp.V_p * inp.phi_v if res.shear_general else 0.0)),
                   (c.T_u, c.phi_T_n, c.T_lim), tuple(checks))


def layout_problem(zone: RebarZone, bars: Bars) -> str:
    """Sebab tulangan memanjang itu tidak boleh dipasang, atau kosong."""
    if zone in ACROSS:
        return ""
    if bars.spacing < (least := _s_min_long(bars.diameter, bars.count)) - 1e-9:
        return f"spasinya di bawah {least:.0f} mm, jarak terkecil untuk batang ini (5.10.3.1)"
    return f"spasinya di atas {S_MAX_LONG:.0f} mm (5.10.3.2)" if bars.spacing > S_MAX_LONG else ""
