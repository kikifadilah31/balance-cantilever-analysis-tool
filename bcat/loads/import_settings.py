"""Pilihan kombinasi dari berkas generator kombinasi (``.sniproj.json``).

Yang diambil hanya pilihan kombinasinya. Bentang, load case, dan besar beban tetap dari proyek yang terbuka.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import get_args

from pydantic import ValidationError

from bcat.loads import combine
from bcat.project.model import (BASIC_CODES, CONSTRUCTION_CODES, BasicCombination, CombinationSettings, ConstructionLoadCode,
                                FactorOverride, LoadCode, Project, SeismicTarget)
from bcat.segmentation.issues import num
from bcat.sni.models import Proyek
from bcat.sni.naming import sanitasi_nama

KEPT = "Bentang, load case, dan besar beban tetap dari proyek yang terbuka."


class SettingsFileError(ValueError):
    """Berkasnya bukan pengaturan generator kombinasi, atau isinya tidak bisa dipakai."""


@dataclass(frozen=True)
class SettingsFile:
    settings: CombinationSettings
    taken: list[str]              # satu kalimat per kelompok pilihan
    skipped: list[str]            # pilihan di berkas yang tidak berlaku di sini

    def apply(self, project: Project) -> None:
        if project.loads is None:
            raise ValueError("isi dulu beban di halaman Pembebanan")
        project.loads.combinations = self.settings.model_copy(deep=True)


def _reversed(names: dict[str, str]) -> dict[str, str]:
    return {theirs: ours for ours, theirs in names.items()}


def _target_name(name: str, used: set[str]) -> str:
    short = sanitasi_nama(name).replace("_", "").replace("-", "").upper()[:8] or "T"
    while short in used:
        short = f"{short[:7]}{len(used) + 1}"[:8]
    used.add(short)
    return short


def _load(text: str) -> Proyek:
    try:
        raw = json.loads(text)
    except ValueError:
        raise SettingsFileError("Berkas ini bukan JSON.") from None
    if not isinstance(raw, dict) or "opsi_kombinasi" not in raw or "schema_version" not in raw:
        raise SettingsFileError("Berkas ini bukan pengaturan generator kombinasi (.sniproj.json).")
    try:
        return Proyek.from_json(text)
    except ValidationError as exc:                # isinya diubah tangan
        where = ".".join(map(str, exc.errors()[0]["loc"]))
        raise SettingsFileError(f"Isi berkas tidak bisa dibaca di bagian {where}.") from None
    except Exception as exc:                      # misalnya versi yang belum dikenal
        raise SettingsFileError(f"Isi berkas tidak bisa dibaca: {str(exc).splitlines()[0]}") from None


def read_settings(text: str) -> SettingsFile:
    """Baca berkas skema versi mana pun; :class:`SettingsFileError` bila tidak bisa."""
    old = _load(text)
    options, quake, skipped = old.opsi_kombinasi, old.gempa, []

    def chosen(code: str, on: bool) -> BasicCombination:
        tabs = options.tab_desain.get(code, ["GEN"])
        concrete = "CONC" in tabs
        return BasicCombination(active=on, general="GEN" in tabs or not concrete, concrete=concrete)

    # E1_K tidak termasuk kelompok kombinasi AASHTO, jadi tidak ikut pilihan tinjau_konstruksi.
    building = options.tinjau_konstruksi
    basic = {code: chosen(code, options.menyala(code)) for code in BASIC_CODES}
    construction = {code: chosen(code, options.menyala(code) and (building or code == "E1_K")) for code in CONSTRUCTION_CODES}

    known, overrides, lost = {*get_args(LoadCode), *get_args(ConstructionLoadCode)}, [], []
    for combination, cells in old.matriks_faktor.items():
        for load, cell in cells.items():
            if combination in (*BASIC_CODES, *CONSTRUCTION_CODES) and load in known:
                overrides.append(FactorOverride(combination=combination, load=load, factor=cell.nilai, reason=cell.alasan))
            else:
                lost.append(f"{combination} {load}")

    # Di generator, beban permanen yang tidak disebut target mana pun ikut di semua target.
    named = {code for t in quake.target for code in t.load_case_permanen}
    used: set[str] = set()
    targets = [SeismicTarget(name=_target_name(t.nama, used), r=t.R, orthogonal=t.rasio_ortogonal_khusus, foundation=t.untuk_asd,
                             construction=t.pengali_r_konstruksi,
                             permanent=[c for c in combine.PERMANENT if c in t.load_case_permanen or c not in named], active=t.aktif) for t in quake.target]
    eta = old.eta if old.eta.terapkan else None
    settings = CombinationSettings(
        basic=basic, construction=construction, aashto=options.edisi_aashto, both_limits=options.gamma_p_min_max, deformation=options.gamma_eun_gaya_deformasi, strength4=options.kuat_iv_aashto,
        shrinkage=_reversed(combine.SHRINKAGE)[options.faktor_sh], prestress="total" if old.mode_prategang == "total" else "separate",
        superimposed=_reversed(combine.SUPERIMPOSED)[old.material.kondisi_ma],
        importance=_reversed(combine.IMPORTANCE)[old.klasifikasi.kepentingan],
        ductility=eta.d if eta else 1.0, redundancy=eta.r if eta else 1.0, operational=eta.i if eta else 1.0,
        orthogonal=quake.rasio_ortogonal, signs=quake.ekspansi_tanda, targets=targets,
        wrapping=_reversed(combine.WRAPPING).get(options.mode_referensi, "traffic"))
    for o in overrides:
        settings.replace_factor(o.combination, o.load, o.factor, o.reason)

    if lost:
        skipped.append(f"Faktor pengganti {', '.join(lost)}, karena kombinasi atau bebannya tidak ada di aplikasi ini.")
    if any(options.menyala(code) and old.aktif(load) for code, load in (("E2", "TC"), ("E2", "TV"), ("E2", "EU"))):
        skipped.append("Ekstrem II, karena beban tumbukan dan banjir belum ada di aplikasi ini.")
    if options.layan_ii == "aktif" or old.material.is_baja:
        skipped.append("Layan II, karena hanya untuk struktur baja.")
    if any(old.aktif(load) for load in ("CLE", "IE", "WE")):
        skipped.append("Beban CLE, IE, dan WE saat konstruksi, karena belum dihitung di aplikasi ini.")
    if old.pola.mode != "auto":
        skipped.append("Pilihan pola papan catur. Polanya mengikuti halaman Pembebanan.")
    if quake.sudut_deg != [0.0]:
        skipped.append("Sudut serang gempa selain 0°.")
    if quake.mode_analisis != "response_spectrum":
        skipped.append("Gempa statik ekuivalen. Aplikasi ini memakai respons spektra.")
    if options.mode_referensi == "flat":
        skipped.append("Kombinasi tanpa combo perantara, karena lajur D di model terbagi menjadi BTR dan BGT.")
    if options.tipe_kombinasi_midas:
        skipped.append("Tipe kombinasi selain penjumlahan.")
    return SettingsFile(settings, _summary(settings), skipped)


def _summary(s: CombinationSettings) -> list[str]:
    loads = list(dict.fromkeys(o.load for o in s.overrides))
    out = [f"Kombinasi dasar: {', '.join(code for code, b in s.basic.items() if b.active) or 'tidak ada'}.",
           f"Masa konstruksi (AASHTO {s.aashto}): {', '.join(code for code, b in s.construction.items() if b.active) or 'tidak ada'}.",
           f"Faktor pengganti: {len(s.overrides)}, untuk {' dan '.join(loads) if len(loads) < 3 else ', '.join(loads)}." if s.overrides
           else "Faktor pengganti: tidak ada, semuanya menurut SNI."]
    targets = [f"{t.name} (R {num(t.r)}{', fondasi' if t.foundation else ''})" for t in s.targets if t.active]
    return [*out, f"Target gempa: {', '.join(targets) or 'tidak ada'}.",
            "Pilihan faktor susut dan rangkak, prategang, MA, kelas kepentingan jembatan, dan combo perantara."]
