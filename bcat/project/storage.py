"""Simpan dan buka file proyek ``.bcat.json``.

MAPI-Key tidak punya tempat di :class:`~bcat.project.model.Project`, dan kunci yang
tidak dikenal ditolak, jadi kunci itu tidak bisa ikut tersimpan lewat jalur ini.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path

from pydantic import ValidationError

from bcat.project.messages import describe
from bcat.project.model import Project, TransitionPier

FORMAT = "bcat"
SCHEMA_VERSION = 14
SUFFIX = ".bcat.json"


def _without_estimates(raw: dict) -> dict:
    """Skema 3: jumlah tendon dan d_p dibaca dari tendonnya, dan batas tarik selalu punya nilai."""
    for pier in raw.get("piers") or []:
        if isinstance(pier, dict):
            pier.pop("tendons", None)
    prestress = raw.get("prestress")
    if isinstance(prestress, dict):
        prestress.pop("depth", None)
        if prestress.get("tension_limit") is None:
            prestress["tension_limit"] = 0.0
    return raw


def _from_centerline(raw: dict) -> dict:
    """Skema 4: stasiun Side Pier di as pier, sebelumnya di garis bearing, dan bagian solid menjadi isian.

    Letak box, bearing, dan kolomnya tidak berubah. Box file lama berongga seluruhnya, jadi solidnya 0."""
    def number(value: object) -> float:
        return value if isinstance(value, (int, float)) else 0.0

    piers, spans = ([x for x in raw.get(name) or [] if isinstance(x, dict)] for name in ("piers", "spans"))
    overhangs = [number(span.pop("overhang", 0.0)) for span in spans]
    for i, pier in enumerate(piers):
        pier["solid"] = 0.0
        if pier.get("role") != "transition":
            continue
        offset = number(pier.pop("column_offset", 0.0))
        if isinstance(pier.get("station"), (int, float)):
            pier["station"] = round(pier["station"] + (offset if i else -offset), 9)
        overhang = overhangs[0 if i == 0 else -1] if overhangs else 0.0
        pier |= {"bearing_offset": offset, "box_gap": round(offset - overhang, 9)}
    return raw


def _with_locked_in(raw: dict) -> dict:
    """Skema 7: momen terkunci dari traveller (PL) ikut di setiap target gempa. Sebelumnya beban itu tidak ada."""
    found: object = raw
    for name in ("loads", "combinations", "targets"):
        found = found.get(name) if isinstance(found, dict) else None
    for target in found if isinstance(found, list) else []:
        loads = target.get("permanent") if isinstance(target, dict) else None
        if isinstance(loads, list) and "PL" not in loads:         # tanpa isian, bawaannya sudah memuat PL
            target["permanent"] = [*(x for x in loads if x in ("MS", "MA")), "PL", *(x for x in loads if x not in ("MS", "MA"))]
    return raw


def _with_two_anchors(raw: dict) -> dict:
    """Skema 8: kedalaman angkur kantilever diisi untuk setiap sisi web. Sebelumnya satu nilai untuk keduanya."""
    rules = raw.get("tendon_rules")
    if isinstance(rules, dict) and "anchor_depth" in rules:
        depth = rules.pop("anchor_depth")
        rules |= {"outer_anchor_depth": depth, "inner_anchor_depth": depth}
    return raw


def _with_true_depth(raw: dict) -> dict:
    """Skema 12: profil box di lembar precamber memakai tinggi box sebenarnya, jadi tingginya tidak lagi diisi."""
    if isinstance(rules := raw.get("precamber"), dict):
        rules.pop("sheet_box", None)
    return raw


#: ``{n: fungsi}`` mengubah isi file skema n menjadi skema n + 1.
MIGRATIONS: dict[int, Callable[[dict], dict]] = {
    1: lambda raw: raw,                           # skema 2 hanya menambah ``arm`` yang boleh kosong
    2: _without_estimates,
    3: _from_centerline,
    4: lambda raw: raw,                           # skema 5 hanya menambah ``loads`` yang boleh kosong
    5: lambda raw: raw,                           # skema 6 hanya menambah ``midas`` yang boleh kosong
    6: _with_locked_in,
    7: _with_two_anchors,
    8: lambda raw: raw,                           # skema 9 hanya menambah ``checks.live_deflection`` yang punya bawaan
    9: lambda raw: raw,                           # skema 10 hanya menambah ``iteration`` yang punya bawaan
    10: lambda raw: raw,                          # skema 11 hanya menambah ``precamber`` yang punya bawaan
    11: _with_true_depth,
    12: lambda raw: raw,                          # skema 13 hanya menambah ``rebar`` yang punya bawaan
    13: lambda raw: raw,                          # skema 14 hanya menambah ``report`` yang punya bawaan
}


class ProjectFileError(ValueError):
    """File tidak bisa dibuka; pesannya untuk pengguna."""


def dumps(project: Project) -> str:
    # validate_assignment tidak menjangkau isi list, jadi periksa ulang sebelum menulis.
    clean = Project.model_validate(project.model_dump())
    head = {"format": FORMAT, "schema_version": SCHEMA_VERSION}
    return json.dumps({**head, **clean.model_dump(mode="json")}, indent=2,
                      ensure_ascii=False, allow_nan=False) + "\n"


def loads(text: str) -> Project:
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise ProjectFileError(f"File bukan JSON yang utuh: {exc}") from None
    if not isinstance(raw, dict) or raw.pop("format", None) != FORMAT:
        raise ProjectFileError("Ini bukan file proyek bcat. File generator lama dibuka lewat impor.")
    version = raw.pop("schema_version", None)
    if type(version) is not int or version < 1:
        raise ProjectFileError("Nomor versi skema di file tidak terbaca.")
    if version > SCHEMA_VERSION:
        raise ProjectFileError(f"File dibuat aplikasi yang lebih baru (skema {version}, "
                               f"aplikasi ini sampai {SCHEMA_VERSION}).")
    for v in range(version, SCHEMA_VERSION):
        raw = MIGRATIONS[v](raw)
    try:
        return Project.model_validate(raw)
    except ValidationError as exc:
        lines = [f"{'.'.join(map(str, e['loc']))}: {describe(e)}" for e in exc.errors()]
        raise ProjectFileError("Isi file tidak valid.\n" + "\n".join(lines)) from None


def moved_spans(text: str, project: Project) -> list[tuple[str, float, float]]:
    """Bentang di file skema lama yang panjangnya sekarang ditulis lain: nama, panjang lama, dan panjang baru."""
    if json.loads(text)["schema_version"] >= 4 or len(project.piers) < 2:
        return []
    out = []
    for name, end, other in (("S01", 0, 1), (f"S{len(project.piers) - 1:02d}", -1, -2)):
        pier, new = project.piers[end], abs(project.piers[other].station - project.piers[end].station)
        if isinstance(pier, TransitionPier) and pier.bearing_offset:
            out.append((name, round(new - pier.bearing_offset, 6), round(new, 6)))
    return out


def save(project: Project, path: str | Path) -> None:
    """Tulis ke file sementara dulu, supaya kegagalan di tengah tidak merusak file lama."""
    path = Path(path)
    text = dumps(project)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def load(path: str | Path) -> Project:
    try:
        return loads(Path(path).read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        raise ProjectFileError("File bukan teks UTF-8.") from None
