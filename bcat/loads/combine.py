"""Kombinasi pembebanan dari beban proyek dan pilihan kombinasinya.

Faktor dan penyusunannya dari :mod:`bcat.sni.combos` (SNI 1725:2016 Tabel 1). Beban yang ikut mengikuti load case yang
benar-benar ada di model, jadi tidak ada kombinasi yang merujuk load case kosong.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any, NamedTuple, get_args

from bcat.fem.construction import TRAVELLER, WET
from bcat.fem.model import Combination, CombinationTerm
from bcat.loads.construction import DIFF_WET, OWN, Construction, Effect
from bcat.loads.permanent import SUPERIMPOSED as MA
from bcat.loads.sni_input import sni_project
from bcat.loads.thermal import settled
from bcat.loads.traffic import Traffic
from bcat.project.model import CONSTRUCTION_CODES, BasicCombination, CombinationSettings, MainPier, PermanentCode, Project
from bcat.segmentation.layout import Layout
from bcat.sni import sni_data
from bcat.sni.combos import Hasil, dimensi_aktif, generate
from bcat.sni.factors import Faktor, Konteks, resolve
from bcat.sni.models import (Eta, Gempa, GempaTarget, Klasifikasi, LoadCaseConfig, Material, OpsiKombinasi, OverrideSel, Proyek,
                             default_load_cases)

IMPORTANCE = {"critical": "sangat_penting", "essential": "penting", "other": "standar"}
SUPERIMPOSED = {"general": "umum", "utilities": "umum_utilitas", "supervised": "khusus_terawasi"}
SHRINKAGE = {"sni": "sni", "effective": "inersia_efektif", "segmental": "segmental"}
#: Mode ``flat`` generator tidak dipakai: ia merujuk load case ``TD_n``, sedangkan di model bebannya BTR_n dan BGT_n.
WRAPPING = {"full": "dua_tingkat_penuh", "traffic": "dua_tingkat"}
SEISMIC = ("E1", "ASD_EQ")
PERMANENT: tuple[str, ...] = get_args(PermanentCode)
SOURCE = {"ST": "static", "CS": "stage", "RS": "spectrum", "CB": "combination"}
#: Kelompok kombinasi menurut huruf pertama kodenya, dan namanya.
GROUPS = {"K": "Kuat", "E": "Ekstrem", "S": "Layan", "F": "Fatik", "A": "ASD fondasi"}
#: Kelompok kombinasi masa konstruksi, di model kantilever terpanjang.
BUILDING_GROUPS = {"KS": "Layan a–f", "KK": "Kekuatan struktur atas", "KB": "Kuat bangunan bawah", "KE": "Ekstrem"}
#: Kombinasi masa konstruksi yang dipakai untuk struktur atas; selebihnya untuk bangunan bawah.
DECK_CODES = ("KA", "KB", "KC", "KD", "KE", "KF", "KK1", "KK2")
#: Nama hasil construction stage di Civil NX, dan load case asalnya.
_ORIGIN = {"Dead Load": OWN, TRAVELLER: TRAVELLER, WET: WET}


def has_tendons(project: Project) -> bool:
    return any(isinstance(p, MainPier) and p.cantilever for p in project.piers) or any(s.tendons for s in project.spans)


def _load_cases(project: Project, traffic: Traffic) -> dict[str, LoadCaseConfig]:
    """Beban yang ada di model. Berat sendiri, beban mati tambahan, prategang, susut, rangkak, dan momen terkunci adalah hasil construction stage.

    Traveller dilepas sesudah strukturnya menerus, jadi sebagian momennya tertinggal (PL, SNI 1725 Ps. 5.8 dan 7.5)."""
    loads, sinking, tendons = project.loads, len(settled(project)), has_tendons(project)
    present = {"MS": True, "MA": loads.dead.works, "PL": project.traveller.weight_kn, "SH": True, "PR": tendons, "PR_SEC": tendons, "TD": True, "TB": True,
               "TR": traffic.curved, "EUN": loads.thermal, "TG": loads.thermal, "ES": sinking, "EWS": loads.wind, "EWL": loads.wind,
               "EQ": loads.seismic}
    cases = default_load_cases()
    for code, case in cases.items():
        case.aktif = bool(present.get(code))
        if code in ("MS", "MA", "PL", "PR", "PR_SEC", "SH"):
            case.sumber = "construction_stage"
    cases["PL"].nama_cs = [TRAVELLER]             # beton basah closure mengikuti MS, lihat Combined._poured
    cases["MA"].nama_cs = [MA]
    cases["TG"].varian = ["P"]                    # gradien hanya positif
    cases["ES"].jumlah_skenario = max(sinking, 1)
    return cases


def _construction_cases(project: Project, piers: Sequence[int]) -> dict[str, LoadCaseConfig]:
    """Beban di model kantilever terpanjang. Traveller (CEQ) adalah hasil construction stage."""
    loads, s = project.loads, project.loads.construction
    tendons = any(project.piers[i].cantilever for i in piers)
    present = {"MS": True, "SH": True, "PR": tendons, "PR_SEC": tendons, "DIFF": s.differential, "U": True, "CLL": s.live or s.live_light,
               "CEQ": project.traveller.weight_kn, "WUP": s.uplift, "EWK": loads.wind, "A": True, "AI": s.impact, "EQK": loads.seismic,
               "EQKZ": loads.seismic}
    cases = default_load_cases()
    for code, case in cases.items():
        case.aktif = bool(present.get(code))
        if code in ("MS", "PR", "PR_SEC", "SH", "CEQ"):
            case.sumber = "construction_stage"
    cases["CEQ"].nama_cs = [TRAVELLER]
    return cases


def combination_input(project: Project, traffic: Traffic) -> Proyek:
    """Masukan mesin kombinasi. Pola lalu lintas dan lengkungnya sama dengan yang dipakai menghitung bebannya."""
    s = project.loads.combinations
    # Tanpa beban gempa, Ekstrem I dan ASD dengan gempa hanya mengulang beban permanennya.
    made = {code for code, b in s.basic.items() if b.active and (project.loads.seismic or code not in SEISMIC)}
    return _input(s, traffic.sni, _load_cases(project, traffic), s.basic, made)


def construction_input(project: Project, layout: Layout, piers: Sequence[int]) -> Proyek:
    """Masukan mesin kombinasi untuk model kantilever terpanjang."""
    s = project.loads.combinations
    made = {code for code, b in s.construction.items() if b.active}
    return _input(s, sni_project(project, layout, []), _construction_cases(project, piers), s.construction, made)


def _input(s: CombinationSettings, base: Proyek, cases: dict[str, LoadCaseConfig], chosen: dict[Any, BasicCombination], made: set[str]) -> Proyek:
    tabs = {code: [name for name, on in (("GEN", b.general), ("CONC", b.concrete)) if on] for code, b in chosen.items()}
    options = OpsiKombinasi(
        kombinasi_aktif={code: code in made for code in sni_data.kombinasi_dasar()},
        gamma_p_min_max=s.both_limits, gamma_eun_gaya_deformasi=s.deformation, kuat_iv_aashto=s.strength4,
        faktor_sh=SHRINKAGE[s.shrinkage], layan_ii="nonaktif", mode_referensi=WRAPPING[s.wrapping],
        tinjau_konstruksi=not made.isdisjoint(CONSTRUCTION_CODES), edisi_aashto=s.aashto)
    options.tab_desain = {**options.tab_desain, **tabs}
    eta = Eta(d=s.ductility, r=s.redundancy, i=s.operational, terapkan=True)
    overrides: dict[str, dict[str, OverrideSel]] = {}
    for o in s.overrides:
        overrides.setdefault(o.combination, {})[o.load] = OverrideSel(nilai=o.factor, alasan=o.reason)
    targets = [GempaTarget(nama=t.name, R=t.r, load_case_permanen=list(t.permanent), rasio_ortogonal_khusus=t.orthogonal, aktif=t.active,
                           untuk_asd=t.foundation, pengali_r_konstruksi=t.construction) for t in s.targets]
    # Mesinnya hanya menyaring beban yang disebut paling sedikit satu target; yang tidak disebut selalu ikut. Target yang
    # tidak aktif ini menyebut semuanya, jadi beban yang tidak dipilih di sebuah target memang tidak ikut di sana.
    targets.append(GempaTarget(nama="-", aktif=False, load_case_permanen=list(PERMANENT)))
    sni = base.model_copy(update={
        "material": Material(kondisi_ma=SUPERIMPOSED[s.superimposed]), "klasifikasi": Klasifikasi(kepentingan=IMPORTANCE[s.importance]),
        "eta": eta, "load_cases": cases, "opsi_kombinasi": options, "matriks_faktor": overrides,
        "gempa": Gempa(rasio_ortogonal=s.orthogonal, ekspansi_tanda=s.signs, target=targets)})
    sni.ganti_mode_prategang("total" if s.prestress == "total" else "terpisah")
    sni.load_cases["PR"].nama = load_label(s, "PR")
    return sni


def load_label(settings: CombinationSettings, code: str) -> str:
    """Nama beban di layar dan di kombinasi. ``PR`` hanya prategang primer selama sekundernya terpisah."""
    return "PR_PRIMER" if code == "PR" and settings.prestress != "total" else code


class Cell(NamedTuple):
    """Faktor satu beban di satu kombinasi dasar."""
    values: tuple[float, ...]     # yang berbeda saja, terbesar dulu; kosong: beban itu tidak ditinjau
    clause: str = ""
    reason: str = ""              # terisi bila faktornya diganti pengguna


class Listed(NamedTuple):
    """Satu kombinasi untuk daftar di layar."""
    name: str
    group: str                    # huruf pertama kode dasarnya; kosong = combo perantara
    title: str
    terms: tuple[CombinationTerm, ...]


@dataclass(frozen=True)
class Combined:
    settings: CombinationSettings
    sni: Proyek
    result: Hasil
    building: bool = False        # kombinasi masa konstruksi

    @property
    def basic(self) -> dict[Any, BasicCombination]:
        """Kombinasi dasar yang berlaku di model ini."""
        return self.settings.construction if self.building else self.settings.basic

    @cached_property
    def codes(self) -> list[str]:
        """Beban yang bisa ikut kombinasi, menurut urutan di Tabel 1."""
        return [code for code in sni_data.tipe_beban() if self.sni.aktif(code)]

    def count(self, code: str) -> int:
        return self.result.jumlah_per_dasar.get(code, 0)

    def cell(self, combination: str, load: str, plain: bool = False) -> Cell:
        """``plain``: faktor SNI, tanpa pengganti dari pengguna."""
        sni = self._plain if plain else self.sni
        info = sni_data.kombinasi_dasar()[combination]
        live = any(self._factor(sni, info, combination, x, "biasa") for x in sni_data.grup_beban_hidup() if sni.aktif(x))
        variants = dimensi_aktif(combination, sni, None)
        limits = ("biasa", "terkurangi") if "gamma_p" in variants else ("biasa",)
        both = ("gaya", "deformasi") if load == "EUN" and "eun" in variants else ("gaya",)
        found = [f for limit in limits for eun in both if (f := self._factor(sni, info, combination, load, limit, live, eun))]
        if not found:
            return Cell(())
        # "Tabel 3 (beton_cor_di_tempat, ultimit_biasa)": keadaan batasnya sudah terbaca dari kombinasinya
        clause = re.sub(r"(\(|, )(default|layan|gaya|ultimit|ekstrem|ultimit_biasa|ultimit_terkurangi)(?=[,)])", r"\1", found[0].sumber)
        clause = re.sub(r"\(, *", "(", re.sub(r"(, )+\)", ")", clause)).replace(" ()", "").replace("_", " ")
        return Cell(tuple(sorted({f.nilai for f in found}, reverse=True)), clause, found[0].alasan)

    @staticmethod
    def _factor(sni: Proyek, info: dict, combination: str, load: str, limit: str, live: bool = True, eun: str = "gaya") -> Faktor | None:
        case = sni.load_cases[load]
        context = Konteks(combination, info["keadaan_batas"], varian_gamma_p=limit, varian_eun=eun, ada_beban_hidup=live)
        return resolve(load, context, sni, varian_beban=case.varian[0] if case.varian else None)

    @cached_property
    def _plain(self) -> Proyek:
        return self.sni.model_copy(update={"matriks_faktor": {}})

    @cached_property
    def listed(self) -> list[Listed]:
        """Combo perantara, lalu semua kombinasi."""
        inner = [Listed(c.nama, "", c.deskripsi, _terms(c.anggota)) for c in self.result.registry.perantara]
        final = self.result.kombinasi
        inner += [Listed(f"C_{name}", "", title, (CombinationTerm(source, load, 1.0),)) for name, (source, load, title) in self._poured.values()]
        group = self._building_group if self.building else lambda code: code[0]
        return inner + [Listed(k.nama, group(k.dasar), k.deskripsi, self._with_poured(k)) for k in final]

    @property
    def groups(self) -> dict[str, str]:
        """Kelompok kombinasi untuk menyaring :attr:`listed`, dan namanya."""
        return BUILDING_GROUPS if self.building else GROUPS

    @staticmethod
    def _building_group(code: str) -> str:
        if code == "E1_K":
            return "KE"
        return "KB" if code.endswith("_K") else "KK" if code.startswith("KK") else "KS"

    @cached_property
    def _poured(self) -> dict[str, tuple[str, tuple[str, str, str]]]:
        """Beton basah yang ikut berat sendiri dan DIFF. Civil NX melaporkannya terpisah dari ``Dead Load``.

        Di model lengkap yang tersisa adalah momen terkuncinya: closure dicor saat lengannya masih kantilever, sedangkan
        ``Dead Load`` menghitung beratnya di struktur yang sudah menerus. Jumlah keduanya berat closure yang sebenarnya,
        jadi faktornya sama (SNI 1725 Ps. 7.5)."""
        what = "Beton basah segmen terakhir" if self.building else "Momen terkunci beton basah closure"
        found = {"MS": ("WC", ("stage", WET, f"{what} - dari construction stage"))}
        if self.sni.aktif("DIFF"):
            found["DIFF"] = (DIFF_WET, ("static", DIFF_WET, "Beban diferensial dari beton basah segmen terakhir"))
        return found

    @staticmethod
    def separate(code: str) -> bool:
        """Kombinasi yang memakai beton basah itu sebagai A, jadi tidak lagi bagian dari MS dan DIFF."""
        return (sni_data.kombinasi_dasar()[code].get("faktor") or {}).get("A") is not None

    def _with_poured(self, k: Any) -> tuple[CombinationTerm, ...]:
        out = []
        for b in k.baris:
            out += _terms([(b.anal, b.load_case, b.faktor)])
            if b.kode_beban in self._poured and not self.separate(k.dasar):
                out.append(CombinationTerm("combination", f"C_{self._poured[b.kode_beban][0]}", b.faktor))
        return tuple(out)

    def combinations(self) -> list[Combination]:
        """Untuk model netral. Combo perantara hanya ditulis di daftar yang memakainya."""
        lists = {"GEN": "general", "CONC": "concrete"}
        final = {k.nama: tuple(lists[tab] for tab in k.tab_desain) for k in self.result.kombinasi}
        users: dict[str, set[str]] = {}
        for x in self.listed:
            for t in x.terms:
                if x.group and t.source == "combination":
                    users.setdefault(t.name, set()).update(final[x.name])
        out = []
        for x in self.listed:
            where = final[x.name] if x.group else tuple(name for name in lists.values() if name in users.get(x.name, ()))
            if where:
                out.append(Combination(x.name, x.title, x.terms, where))
        return out


def _terms(rows) -> tuple[CombinationTerm, ...]:
    return tuple(CombinationTerm(SOURCE[kind], name, factor) for kind, name, factor in rows)


def compute(project: Project, traffic: Traffic) -> Combined:
    """Beban proyek sudah diisi dan tata letaknya sudah benar."""
    if project.loads is None:
        raise ValueError("beban belum diisi")
    sni = combination_input(project, traffic)
    return Combined(project.loads.combinations, sni, generate(sni))


def compute_construction(project: Project, layout: Layout, piers: Sequence[int]) -> Combined:
    """Kombinasi di model kantilever terpanjang dari ``piers``. Beban konstruksinya sudah diisi."""
    if project.loads is None or project.loads.construction is None:
        raise ValueError("beban konstruksi belum diisi")
    sni = construction_input(project, layout, piers)
    return Combined(project.loads.combinations, sni, generate(sni), building=True)


def deck_moments(found: Construction, combined: Combined, pier: int) -> list[tuple[str, Effect]]:
    """Pengaruh setiap kombinasi struktur atas di satu pier, dihitung ulang dari beban dan faktor di model.

    Prategang dan rangkak-susut tidak dihitung di sini, dan angin mendatar serta gempa tidak menambah momen tegak."""
    listed = {x.name: x for x in combined.listed}
    loads = {c.name for c in found.cases}

    def total(terms: Sequence[CombinationTerm]) -> Effect:
        force = root = unbalanced = 0.0
        for t in terms:
            if t.source == "combination":
                part = total(listed[t.name].terms)
            elif t.source == "stage" and t.name in _ORIGIN:
                part = found.effect(_ORIGIN[t.name], pier)
            elif t.source == "static" and t.name in loads:
                part = found.effect(t.name, pier)
            else:
                continue
            force, root, unbalanced = force + t.factor * part.force, root + t.factor * part.root, unbalanced + t.factor * part.unbalanced
        return Effect(force, root, unbalanced)

    first = {}
    for k in combined.result.kombinasi:           # varian arah angin tidak mengubah momen tegaknya
        if k.dasar in DECK_CODES:
            first.setdefault(k.dasar, k.nama)
    return [(code, total(listed[name].terms)) for code, name in first.items()]
