"""Hitungan satu potongan dan satu kombinasi dengan tulangan terpasang, langkah demi langkah: nilai, rumus, pasal, dan artinya."""

from __future__ import annotations

from typing import NamedTuple

from bcat.project.model import Materials, RebarRules, RebarZone
from bcat.rebar.batch import SLABS, ZONES, Installed, installed_area, lengths, solve
from bcat.rebar.gather import CutData, Force
from bcat.segmentation.issues import num


class Step(NamedTuple):
    name: str
    value: str
    unit: str
    formula: str
    clause: str
    meaning: str


def bars_text(zone: RebarZone, bars) -> str:
    """``D25-100``, ``2D25-100`` untuk dua batang per ikat, atau ``2 kaki D19-100`` untuk sengkang."""
    if bars is None:
        return "-"
    size = f"D{num(bars.diameter, 0)}-{num(bars.spacing, 0)}"
    if zone == "stirrup":
        return f"{bars.count} kaki {size}"
    return f"{bars.count}{size}" if bars.count > 1 else size


def _n(value: float, digits: int = 0) -> str:
    """``12.345,6``: pemisah ribuan titik, koma desimal, tanpa nol di belakang koma."""
    text = f"{value:,.{digits}f}"
    if digits:
        text = text.rstrip("0").rstrip(".")
    return "0" if text == "-0" else text.translate(str.maketrans(",.", ".,"))


def _yes(value: bool) -> str:
    return "ya" if value else "tidak"


def explain(cut: CutData, force: Force, bars: Installed, rules: RebarRules, materials: Materials) -> list[tuple[str, list[Step]]]:
    """Langkah-langkahnya menurut kelompok, berurutan seperti dihitung."""
    inp, o = solve(cut, force, bars, rules, materials)
    m, s, f, r, t = o.material, o.section, o.flexure, o.min_reinf, o.torsion
    up, places, extreme = force.M < 0, lengths(cut), force.extreme
    tension, pressed = ("atas", "bawah") if up else ("bawah", "atas")
    slab = [z for z in SLABS if (z != "bot") == up]
    laid = sum(installed_area(bars.get(z), places[z]) for z in slab)
    ok = o.flexure_governing == "approx"
    groups = [("Gaya terfaktor", [
        Step("M_u", _n(force.M, 0), "kNm", "jumlah faktor × beban", "", f"Momen {'negatif, serat atas' if up else 'positif, serat bawah'} tertarik. "
             "Momen akibat gaya tendon sendiri (prategang primer) tidak ikut, karena tendonnya sudah menjadi tahanan"),
        Step("V_u", _n(inp.V_u, 0), "kN", "" if inp.V_p or abs(inp.V_u - abs(force.V)) < 1e-6 else "|V| + |V_p|", "", "Gaya geser seluruh box"
             + ("" if inp.V_p or abs(inp.V_u - abs(force.V)) < 1e-6 else ", ditambah geser tendon yang searah dengannya")),
        Step("V_p", _n(inp.V_p, 0), "kN", "", "5.7.3.3", "Komponen tegak gaya tendon yang melawan V_u" if inp.V_p >= 0.5 else
             "Nol, karena tendonnya tidak melawan V_u di sini"),
        Step("T_u", _n(inp.T_u, 0), "kNm", "", "", "Torsi seluruh box"),
        Step("N_u", _n(inp.N_u, 0), "kN", "", "", "Gaya aksial, tarik positif"),
    ]), ("Penampang dan tendon", [
        Step("h", _n(inp.h, 0), "mm", "", "", "Tinggi box di as"),
        Step("b", _n(s.b_comp, 0), "mm", "", "", f"Lebar sayap tekan, pelat {pressed}. Lebar penuh, belum dikurangi shear lag"),
        Step("h_f", _n(s.hf, 0), "mm", "", "", f"Tebal pelat {pressed}" + ("" if up else " rata-rata, supaya luas penampangnya sama")),
        Step("t_w", _n(inp.t_web, 0), "mm", "", "", "Tebal satu web, tegak lurus asnya, yang tertipis"),
        Step("A_ps", _n(s.A_ps, 0), "mm²", "", "", f"Luas {len(cut.tendons)} tendon di potongan ini"),
        Step("d_p", _n(s.d_p, 0), "mm", "", "", f"Serat tekan ({pressed}) ke titik berat semua tendon"),
        Step("f_pe", _n(s.f_pe_avg, 0), "MPa", "P_e / A_ps", "", "Tegangan efektif tendon rata-rata sesudah semua kehilangan, dari hasil analisis"),
        Step("A_s", _n(inp.A_s, 0), "mm²", f"{_n(laid, 0)} − bagian torsi" if laid - inp.A_s > 1 else "", "",
             f"Tulangan pelat {tension} yang menahan lentur" + (", sesudah dikurangi yang dipakai torsi" if laid - inp.A_s > 1 else "")),
        Step("d_s", _n(inp.d_s, 0), "mm", "", "", "Serat tekan ke titik berat tulangan itu"),
    ]), ("Lentur", [
        Step("k", _n(m.k, 3), "", "2 (1,04 − f_py / f_pu)", "5.6.3.1.1-2", "Sifat strand relaksasi rendah"),
        Step("β1", _n(m.beta1, 3), "", "0,85 − 0,05 (f'c − 28) / 7", "5.6.2.2", "Tinggi blok tekan terhadap c"),
        Step("c", _n(f.c, 0), "mm", "gaya tarik = gaya tekan", "5.6.3.1.1-4" if f.is_rectangular else "5.6.3.1.1-3",
             "Kedalaman garis netral. Bloknya " + ("masih di dalam pelat" if f.is_rectangular else "sampai ke web")),
        Step("f_ps", _n(f.fps, 0), "MPa", "f_pu (1 − k c / d_p)", "5.6.3.1.1-1", "Tegangan tendon saat kapasitas lentur tercapai"),
        Step("M_n", _n(f.M_n, 0), "kNm", "A_ps f_ps (d_p − a/2) + A_s f_y (d_s − a/2)" + ("" if f.is_rectangular else " + bagian sayap"),
             "5.6.3.2.2-1", "Momen nominal"),
        Step("φ", _n(f.phi, 3), "", "0,75 + 0,25 (ε_t − 0,002) / 0,003" if f.phi < inp.phi_flexure_max - 1e-9 else "", "5.5.4.2",
             f"Faktor reduksi, paling besar {_n(inp.phi_flexure_max, 2)}" + (" di keadaan batas Ekstrem" if extreme else "")),
        Step("φ M_n", _n(o.M_r_governing, 0), "kNm", "", "5.6.3.2.1-1", "Kapasitas momen" + ("" if ok else ", dari kompatibilitas regangan karena "
                                                                                         "tulangannya belum leleh")),
        *([Step("φ M_n pembanding", _n(o.strain_compat.M_r, 0), "kNm", "kompatibilitas regangan", "5.6.3.2.5",
                "Hitungan yang lebih teliti, untuk pembanding. Biasanya sedikit lebih besar")] if o.strain_compat and ok else []),
        Step("f_cpe", _n(r.fcpe, 2), "MPa", "P_e/A + P_e e y/I", "5.6.3.3", f"Tekan akibat tendon di serat {tension}"),
        Step("M_cr", _n(r.M_cr, 0), "kNm", "γ3 (γ1 f_r + γ2 f_cpe) S", "5.6.3.3-1", "Momen saat betonnya retak"),
        Step("M minimum", _n(r.M_min, 0), "kNm", "terkecil 1,33 M_u dan M_cr", "5.6.3.3", "φ M_n tidak boleh lebih kecil dari ini"),
    ])]
    g = o.shear_segmental
    if g:
        shear = [
            Step("d", _n(g.d, 0), "mm", "terbesar 0,8 h dan d_p", "5.12.5.3.8c", "Tinggi efektif geser"),
            Step("b_v", _n(g.b_v, 0), "mm", "2 t_w", "5.12.5.3.8c", "Tebal kedua web"),
            Step("K", _n(g.K, 2), "", "√(1 + f_pc / (0,166 √f'c)), paling besar 2", "5.12.5.3.8c-3", "Pengaruh tekan prategang"),
            Step("V_c", _n(g.V_c, 0), "kN", "0,166 K √f'c b_v d", "5.12.5.3.8c-3", "Tahanan geser beton"),
            Step("A_v/s", _n(g.Av_s_prov, 2), "mm²/mm", f"perlu {_n(g.Av_s_req, 2)}, minimum {_n(g.Av_s_min, 2)}", "5.12.5.3.8c-4",
                 "Sengkang terpasang di semua kaki kedua web"),
            Step("V_s", _n(g.V_s, 0), "kN", "A_v f_y d / s", "5.12.5.3.8c-4", "Tahanan geser sengkang"),
            Step("V_n maksimum", _n(g.V_n_max, 0), "kN", "1,0 √f'c b_v d", "5.12.5.3.8c", "Batas dari ukuran web. Sengkang tidak bisa melewatinya"),
            Step("φ V_n", _n(g.phi_V_n, 0), "kN", "φ × terkecil (V_c + V_s) dan V_n maksimum", "5.12.5.3.8c-1",
                 f"Dibandingkan dengan V_u − V_p = {_n(g.V_u_star, 0)} kN")]
    else:
        g = o.shear_general
        shear = [
            Step("d_v", _n(g.d_v, 0), "mm", "terbesar d_e − a/2, 0,9 d_e, dan 0,72 h", "5.7.2.8", "Tinggi efektif geser"),
            Step("ε_s", _n(1000 * g.eps_s, 3), "‰", "", "5.7.3.4.2-4", "Regangan memanjang di tulangan tarik"),
            Step("θ", _n(g.theta, 1), "°", "29 + 3.500 ε_s", "5.7.3.4.2-3", "Sudut strut tekan"),
            Step("β", _n(g.beta, 2), "", "4,8 / (1 + 750 ε_s)", "5.7.3.4.2-1", "Kemampuan beton retak menyalurkan tarik"),
            Step("V_c", _n(g.V_c, 0), "kN", "0,083 β √f'c b_v d_v", "5.7.3.3-3", "Tahanan geser beton, satu web"),
            Step("A_v/s", _n(g.Av_s_prov, 2), "mm²/mm", f"perlu {_n(g.Av_s_req, 2)}, minimum {_n(g.Av_s_min, 2)}", "5.7.3.3-4",
                 "Sengkang terpasang di satu web"),
            Step("V_s", _n(g.V_s, 0), "kN", "(A_v − 2 A_t) f_y d_v cot θ / s", "5.7.3.3-4", "Tahanan geser sengkang, satu web"),
            Step("V_n maksimum", _n(g.V_n_max, 0), "kN", "0,25 f'c b_v d_v + V_p", "5.7.3.3-2", "Batas dari ukuran web. Sengkang tidak bisa melewatinya"),
            Step("φ V_n", _n(g.phi_V_n, 0), "kN", "φ × terkecil (V_c + V_s + V_p) dan V_n maksimum", "5.7.3.3",
                 f"Dibandingkan dengan V_u satu web = {_n(g.V_u_web, 0)} kN")]
    groups.append(("Geser", shear))
    torsion = [
        Step("A_o", _n(t.A_o / 1e6, 2), "m²", "", "5.7.2.1", "Luas di dalam garis tengah dinding sel"),
        Step("b_e", _n(t.b_e, 0), "mm", "", "5.7.2.1", "Tebal dinding sel yang tertipis, sesudah dikurangi setengah ducting di web dan pelat tarik"),
        Step("0,25 φ T_cr", _n(t.T_lim, 0), "kNm", "", "5.7.2.1-3", "Torsi di bawah ini boleh diabaikan"),
        Step("Torsi dihitung", _yes(t.required), "", "T_u > 0,25 φ T_cr", "5.7.2.1-3", "")]
    if t.required:
        torsion += [
            Step("A_t/s", _n(t.At_s_req, 3), "mm²/mm", "T_u / (φ 2 A_o f_y)", "5.12.5.3.8d-2" if rules.procedure == "segmental" else "5.7.3.6.2",
                 "Tulangan melintang torsi yang dibutuhkan di setiap dinding sel"),
            Step("A_l", _n(t.A_l, 0), "mm²", "T_u p_h / (2 φ A_o f_y)", "5.7.3.6.3", "Tulangan memanjang torsi, dibagi menurut panjang sisi sel"),
            Step("φ T_n", _n(o.capacity.phi_T_n, 0), "kNm", "φ 2 A_o A_t f_y / s", "5.7.3.6.2", "Dari kaki luar sengkang yang tersisa sesudah geser")]
        if t.stress_combo is not None:
            torsion.append(Step("Geser + torsi", _n(t.stress_combo, 2), "MPa", "V_u/(b_v d) + T_u/(2 A_o b_e)", "5.12.5.3.8c-6",
                                f"Batasnya 1,25 √f'c = {_n(t.stress_limit, 2)} MPa, dari ukuran dinding sel"))
    groups.append(("Torsi", torsion))
    return groups


def scope_note() -> str:
    """Yang belum dimuat di semua angka ini."""
    return ("Hanya lentur, geser, dan torsi memanjang. Lentur melintang pelat dan web (roda, berat sendiri melintang), daerah angkur, diafragma, dan "
            "tulangan susut dan suhu belum termasuk, jadi sengkang dan tulangan pelat ini belum final.")


def rows_of_zones(bars: Installed) -> list[tuple[str, str]]:
    return [(title, bars_text(zone, bars.get(zone))) for zone, title in ZONES.items()]
