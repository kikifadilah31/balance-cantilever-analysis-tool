"""Langkah hitungan dan ringkasan beban per elemen untuk ditampilkan. Angka tetapannya dibaca dari data SNI."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import NamedTuple

from bcat.fem.model import HeatStrip, LineLoad, PointForce
from bcat.loads.construction import Construction
from bcat.loads.seismic import Seismic
from bcat.loads.sni_input import DeckElement
from bcat.loads.thermal import Thermal, settled, spring_force
from bcat.loads.traffic import Traffic
from bcat.loads.wind import Wind
from bcat.project.model import DeadLoads, Project
from bcat.segmentation.issues import num
from bcat.sni import sni_data
from bcat.sni.loads import lane_d, spektrum
from bcat.sni.loads.lane_d import HasilPola

STANDARD, SEISMIC_STANDARD, AASHTO = "SNI 1725:2016", "SNI 2833:2016", "AASHTO LRFD 2020"


class Step(NamedTuple):
    name: str
    formula: str                  # sudah berisi angkanya
    result: str
    clause: str


class Applied(NamedTuple):
    """Elemen berurutan yang menerima beban yang sama."""
    case: str
    elements: str
    kind: str
    direction: str
    value: str
    arm: str


def _clause(block: dict) -> str:
    return str(block["sumber"]).replace("Pasal", "Ps.")


def dead_steps(dead: DeadLoads, deck_width: float) -> list[Step]:
    clause = "Ps. 7.3"
    out = []
    if dead.asphalt:
        out.append(Step("Aspal", f"{num(dead.asphalt_thickness)} × {num(dead.asphalt_width)} × {num(dead.asphalt_gamma)}",
                        f"{num(dead.asphalt)} kN/m", clause))
    if e := dead.edge:
        upright = e.height - e.foot_height - e.slope_height
        area = [f"{num(e.top_width)} × {num(upright)}", f"({num(e.top_width)} + {num(e.base_width)}) / 2 × {num(e.slope_height)}",
                f"{num(e.base_width)} × {num(e.foot_height)}", f"{num(e.overhang)} × {num(e.drop)}"]
        where = f"{num(abs(e.inward))} m di {'dalam' if e.inward > 0 else 'luar'} tepi dek"
        out += [Step("Luas barrier", " + ".join(area), f"{num(e.area)} m²", "dari bentuknya"),
                Step("Letak barrier", f"titik berat {where}", f"y = {'±' if len(e.signs) == 2 else '' if e.signs[0] > 0 else '-'}"
                                                              f"{num(deck_width / 2 - e.inward)} m", "dari bentuknya"),
                Step("Barrier di satu tepi", f"{num(e.area)} × {num(e.gamma)}", f"{num(e.weight)} kN/m", clause)]
    return out + [Step(b.name.strip() or f"Beban lain {k}", f"{num(b.area)} × {num(b.gamma)}", f"{num(b.weight)} kN/m", clause)
                  for k, b in enumerate(dead.barriers, 1)]


def traffic_steps(found: Traffic, p: HasilPola) -> list[Step]:
    """Hitungan satu pola, dari panjang terbeban sampai gaya sentrifugal."""
    data, width = sni_data.sni(), found.sni.geometri.lebar_terbeban_m
    lane, impact, brake, bend = data["beban_lajur_d"], data["fbd"], data["gaya_rem"], data["gaya_sentrifugal"]
    btr, length, spans = lane["btr"], p.l_terbeban_m, found.sni.geometri.bentang_m
    clause = _clause(lane)
    q = num(btr["q_kpa_dasar"])
    if length > btr["l_batas_m"]:
        q += f" × ({num(btr['koef_a'])} + {num(btr['koef_b'])} / {num(length)})"
    out = [Step("Panjang terbeban L", " + ".join(num(v) for v in p.l_per_bentang), f"{num(length)} m", clause),
           Step("Intensitas q", q, f"{num(p.q_kpa)} kPa", clause),
           Step("BTR", f"{num(p.q_kpa)} × {num(width)}", f"{num(p.w_btr_kn_per_m)} kN/m", clause)]
    if len(spans) > 1:
        out.append(Step("Bentang ekuivalen", f"√({num(sum(spans) / len(spans))} × {num(max(spans))})",
                        f"{num(found.equivalent_length)} m", _clause(impact)))
    out += [Step("Faktor beban dinamis", f"untuk bentang {num(found.equivalent_length)} m", f"{num(p.fbd * 100, 1)}%", _clause(impact)),
            Step("BGT", f"{num(lane_d.p_bgt_dasar())} × (1 + {num(p.fbd)}) × {num(width)}", f"{num(p.p_bgt_kn)} kN", clause)]
    truck, share, both = brake["berat_truk_kn"], brake["persen_gandar_truk"], brake["persen_truk_btr"]
    first = f"{num(share)}% × {num(truck)}"
    second = f"{num(both)}% × ({num(truck)} + {num(p.q_kpa)} × {num(lane_d.lebar_lajur_m())} × {num(length)})"
    out += [Step("Gaya rem satu lajur", f"terbesar dari {first} dan {second}", f"{num(p.tb_lajur_kn)} kN", _clause(brake)),
            Step("TB", f"{p.n_lajur_rem} lajur × {num(p.faktor_lajur_rem)} × {num(p.tb_lajur_kn)}", f"{num(p.tb_total_kn)} kN",
                 f"{_clause(brake)}, Tabel 14")]
    seen = set()
    for g in p.tr_bentang:                        # satu lengkung bisa melewati beberapa bentang
        if not g.bagian or not g.r_m or (key := (g.r_m, round(g.l_lengkung_m, 6))) in seen:
            continue
        seen.add(key)
        speed = found.sni.beban_tr.kecepatan_kmh / 3.6
        out += [Step("Koefisien sentrifugal C", f"{num(bend['f_selain_fatik'])} × {num(speed)}² / ({num(bend['g_mps2'])} × {num(g.r_m)})",
                     num(g.c, 4), _clause(bend)),
                Step("TR", f"{p.n_lajur_tr} lajur × {num(p.faktor_lajur_tr)} × {num(g.c, 4)} × {num(bend['berat_truk_kn'])} / "
                           f"lengkung {num(g.l_lengkung_m)} m", f"{num(p.w_tr(g))} kN/m", f"{_clause(bend)}, Tabel 14")]
    return out


def wind_steps(found: Wind) -> list[Step]:
    w, data = found.sni, sni_data.sni()["beban_angin"]
    ground, limit = data["tabel_28"][w.kondisi_hulu], data["z_batas_m"]
    if w.z_m <= limit:
        speed = f"elevasi tidak lebih dari {num(limit)} m, jadi sama dengan V10"
    else:
        speed = (f"2,5 × {num(ground['v0_kmh'])} × ({num(w.v_10)} / {num(w.v_b_kmh)}) × ln({num(w.z_m)} / "
                 f"{num(ground['z0_mm'] / 1000)})")
    out = [Step("Kecepatan rencana V_DZ", speed, f"{num(found.speed)} km/jam", "Ps. 9.6.1, Tabel 28"),
           Step("Tekanan rencana P_D", f"{num(found.base_pressure)} × ({num(found.speed)} / {num(w.v_b_kmh)})²",
                f"{num(found.pressure)} kPa", "Ps. 9.6.1.1, Tabel 29")]
    if found.elements:
        for name, pick, ews in (("EWS terkecil", min, found.range[0]), ("EWS terbesar", max, found.range[1])):
            height = pick(h for e in found.elements for h in e.heights)
            text = f"{num(found.pressure)} × {num(height)}"
            if found.pressure * height < found.minimum:
                text += f", kurang dari batas {num(found.minimum)} kN/m"
            out.append(Step(name, text, f"{num(ews)} kN/m", "Ps. 9.6.1.1"))
    return out + [Step("EWL", "melintang, sudut serang 0°", f"{num(found.vehicle)} kN/m", "Ps. 9.6.1.2, Tabel 31")]


def thermal_steps(found: Thermal) -> list[Step]:
    t, clause = found.settings, f"{_clause(sni_data.sni()['beban_temperatur'])}, Tabel 18"
    low, high = t.closure_range
    return [Step("EUN_P", f"{num(t.highest)} - {num(low)}", f"+{num(t.rise)} °C", clause),
            Step("EUN_N", f"{num(t.lowest)} - {num(high)}", f"-{num(t.drop)} °C" if t.drop else "0 °C", clause)]


def heated_rows(found: Thermal) -> list[tuple[str, ...]]:
    """Lapis gradien; elemen berurutan yang lapisnya sama digabung."""
    groups: list[tuple[tuple[HeatStrip, ...], list[DeckElement]]] = []
    for e, layers in found.gradients:
        if groups and groups[-1][0] == layers:
            groups[-1][1].append(e)
        else:
            groups.append((layers, [e]))
    return [(_ids([e.id for e in elements]), *(num(s.width) for s in layers)) for layers, elements in groups]


def settlement_steps(project: Project) -> list[Step]:
    out = []
    for case, pier in settled(project):
        if pier.base:
            force = spring_force(pier)
            out.append(Step(case, f"{num(pier.base.vertical)} kN/m × {num(pier.settlement)} m", f"{num(force)} kN ke bawah",
                            f"{pier.id}, pegas"))
        else:
            out.append(Step(case, "penurunan langsung di tumpuan jepit", f"{num(pier.settlement * 1000)} mm", f"{pier.id}, jepit"))
    return out


def seismic_steps(found: Seismic) -> list[Step]:
    s, p, site = found.sni, found.parameters, found.sni.kelas_situs
    return [Step("Faktor situs F_PGA", f"kelas {site}, PGA {num(s.pga)} g", num(p.f_pga), "Tabel 3"),
            Step("Faktor situs F_a", f"kelas {site}, S_s {num(s.ss)} g", num(p.f_a), "Tabel 3"),
            Step("Faktor situs F_v", f"kelas {site}, S_1 {num(s.s1)} g", num(p.f_v), "Tabel 4"),
            Step("A_s", f"{num(p.f_pga)} × {num(s.pga)}", f"{num(p.a_s, 4)} g", "Ps. 5.4.1"),
            Step("S_DS", f"{num(p.f_a)} × {num(s.ss)}", f"{num(p.s_ds, 4)} g", "Ps. 5.4.1"),
            Step("S_D1", f"{num(p.f_v)} × {num(s.s1)}", f"{num(p.s_d1, 4)} g", "Ps. 5.4.1"),
            Step("T_s", f"{num(p.s_d1, 4)} / {num(p.s_ds, 4)}", f"{num(p.t_s, 4)} detik", "Ps. 5.4.2"),
            Step("T_0", f"{num(sni_data.sni2833()['rasio_t0'])} × {num(p.t_s, 4)}", f"{num(p.t_0, 4)} detik", "Ps. 5.4.2"),
            Step("Zona gempa", f"dari S_D1 {num(p.s_d1, 4)} g", str(p.zona), "Tabel 5")]


def construction_steps(found: Construction, pier: int, seismic: Seismic | None) -> list[Step]:
    """Beban di kantilever satu pier."""
    s, width, clause = found.settings, found.width, "Ps. 5.12.5.3.2"
    heavy, light = found.arm(pier, True), found.arm(pier, False)
    own = sum(w * (e.end - e.start) for e, w in zip(heavy.elements, heavy.own) if heavy.outside(e)) + sum(p[2] for p in heavy.points)
    out = [Step("DIFF", f"{num(s.differential * 100)}% × ({num(own, 1)} + {num(heavy.wet, 1)}) kN di lengan berat",
                f"{num(s.differential * (own + heavy.wet), 1)} kN", clause),
           Step("U", f"beton basah {light.last} tidak ada di lengan ringan", f"{num(light.wet, 1)} kN ke atas", clause),
           Step("CLL lengan berat", f"{num(s.live)} kPa × {num(width)} m", f"{num(s.live * width, 3)} kN/m", clause),
           Step("CLL lengan ringan", f"{num(s.live_light)} kPa × {num(width)} m", f"{num(s.live_light * width, 3)} kN/m", clause),
           *([Step("CEQ", "traveller di kedua ujung, dari hasil construction stage", f"{num(heavy.traveller, 1)} kN per ujung", clause)]
             if heavy.traveller else []),
           Step("WUP", f"{num(s.uplift)} kPa × {num(width)} m, di lengan ringan", f"{num(s.uplift * width, 3)} kN/m ke atas", clause),
           Step("A", f"beton basah {heavy.last} di lengan berat", f"{num(heavy.wet, 1)} kN", clause),
           Step("AI", f"{num(s.impact * 100)}% × {num(heavy.wet, 1)} kN", f"{num(s.impact * heavy.wet, 1)} kN", clause)]
    if w := found.wind:
        p = w.sni
        out += [Step("Tekanan angin konstruksi", f"{num(w.pressure / w.factor)} kPa × (ln {num(p.periode_ulang_konstruksi_tahun)} / "
                     f"ln {num(p.periode_ulang_rencana_tahun)})²", f"{num(w.pressure)} kPa", "PBM 13/2025 Ps. 5.1.9"),
                Step("EWK", f"tekanan × tinggi box {num(min(h for e in w.elements for h in e.heights))}–"
                     f"{num(max(h for e in w.elements for h in e.heights))} m, tanpa barrier", f"{num(w.range[0])}–{num(w.range[1])} kN/m",
                     "SNI 1725 Ps. 9.6.1.1")]
    if seismic:
        clause = "PBM 13/2025 Ps. 5.1.7.2"
        out += [Step("EQK", f"spektrum rencana / {num(spektrum.pembagi_konstruksi())}, arah X dan Y",
                     f"puncak {num(seismic.parameters.s_ds / spektrum.pembagi_konstruksi(), 4)} g", clause),
                Step("EQK_Z", f"{num(spektrum.rasio_vertikal_konstruksi(), 3)} × EQK, arah tegak",
                     f"puncak {num(seismic.parameters.s_ds * spektrum.skala_vertikal_konstruksi(), 4)} g", clause)]
    return out


def _ids(numbers: Sequence[int]) -> str:
    return f"{numbers[0]}–{numbers[-1]}" if len(numbers) > 1 else f"{numbers[0]}"


def _pair(values: tuple[float, float]) -> str:
    """Satu angka bila kedua ujungnya sama."""
    a, b = map(num, values)
    return a if a == b else f"{a} → {b}"


_SIDES = {"vertical": ("ke atas", "ke bawah"), "longitudinal": ("ke stasiun naik", "ke stasiun turun"),
          "transverse": ("ke kiri", "ke kanan"), "global_y": ("Y positif", "Y negatif")}


def applied(loads: Iterable[LineLoad | PointForce], stations: dict[int, tuple[float, float]]) -> list[Applied]:
    """Beban seperti yang ditulis ke model; elemen berurutan yang bebannya sama digabung."""
    groups: list[tuple[tuple, list[int]]] = []
    for p in loads:
        if isinstance(p, PointForce):
            a, b = stations[p.element]
            kind, values, arms = f"Terpusat di stasiun {num(a + p.position * (b - a) + p.ahead)} m", (p.value, p.value), (p.arm, p.arm)
        else:
            values, arms = p.values, p.arms
            kind = "Merata" if num(values[0]) == num(values[1]) else "Linier"
            if (p.start, p.end) != (0, 1):
                kind += f", bagian {num(p.start)}–{num(p.end)}"
        unit = "kN" if isinstance(p, PointForce) else "kN/m"
        key = (p.case, kind, _SIDES[p.direction][p.value < 0], f"{_pair((abs(values[0]), abs(values[1])))} {unit}",
               f"{p.axis} = {_pair(arms)} m" if any(arms) else "di garis elemen")
        if groups and groups[-1][0] == key and groups[-1][1][-1] + 1 == p.element:
            groups[-1][1].append(p.element)
        else:
            groups.append((key, [p.element]))
    return [Applied(k[0], _ids(e), *k[1:]) for k, e in groups]


def of_pattern(loads: Sequence, number: int) -> list:
    return [p for p in loads if p.case.rpartition("_")[2] == str(number)]
