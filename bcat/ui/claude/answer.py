"""Bentuk jawaban ke Claude yang dipakai semua alat: tabel, pembulatan, dan pencarian tempat menurut nama."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import Any

import numpy as np

from bcat.fem.lookup import ModelMap, Part
from bcat.project.model import MainPier, Project
from bcat.segmentation.issues import Issue, joined
from bcat.ui.results import Results


class Refused(ValueError):
    """Permintaan yang tidak bisa dijawab. Pesannya untuk Claude, dan menyebut jalan keluarnya."""


def rounded(value: Any, digits: int = 3) -> Any:
    """Angka secukupnya, juga di dalam daftar. NaN menjadi kosong."""
    if isinstance(value, (bool, str)) or value is None:
        return value
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, (float, np.floating)):
        return None if math.isnan(value) else round(float(value), digits) + 0.0
    if isinstance(value, (int, np.integer)):
        return int(value)
    return [rounded(v, digits) for v in value]


def table(columns: Sequence[str], rows: Iterable[Sequence[Any]], limit: int | None = None, digits: int = 3) -> dict[str, Any]:
    found = [rounded(row, digits) for row in rows]
    out: dict[str, Any] = {"kolom": list(columns), "baris": found if limit is None else found[:limit]}
    if limit is not None and len(found) > limit:
        out["dipotong"] = f"{limit} dari {len(found)} baris. Saring lebih sempit, atau naikkan limit."
    return out


def short(items: Sequence[Any], most: int = 12) -> list[Any]:
    """Awal daftar yang panjang, dan jumlah sisanya."""
    return list(items) if len(items) <= most else [*items[:most], f"dan {len(items) - most} lainnya"]


def issue_rows(issues: Iterable[Issue]) -> list[dict[str, str]]:
    return [{"tingkat": "kesalahan" if i.level == "error" else "peringatan", "di": i.where, "pesan": i.message} for i in issues]


# --- nama ------------------------------------------------------------------------------------

def pier_index(project: Project, name: str, main: bool = False) -> int:
    known = [p.id for p in project.piers if not main or isinstance(p, MainPier)]
    if name not in known:
        raise Refused(f"Pier {name or '(kosong)'} tidak ada" + (" di antara pier utama" if main else "") + f". Yang ada: {', '.join(known) or 'belum ada'}.")
    return next(i for i, p in enumerate(project.piers) if p.id == name)


def span_index(project: Project, name: str) -> int:
    known = [f"S{i + 1:02d}" for i in range(len(project.spans))]
    if name not in known:
        raise Refused(f"Bentang {name or '(kosong)'} tidak ada. Yang ada: {', '.join(known) or 'belum ada'}.")
    return known.index(name)


def model_of(r: Results, key: str) -> ModelMap:
    """Peta satu model; sebabnya bila modelnya belum bisa dibuat."""
    if not r.analysable:
        stops = [f"{i.where}: {i.message}" for i in r.model_issues if i.level == "error"]
        raise Refused("Modelnya belum bisa dibuat dari desain sekarang. " + (" ".join(stops[:3]) or "Isi pier dan segmennya dulu."))
    if key not in r.analysable:
        raise Refused(f"Model {key!r} tidak ada. Yang ada: " + joined([f"{k!r} ({title})" for k, (title, _) in r.analysable.items()]) + ".")
    return r.model_map(key)


def solved(r: Results, key: str) -> ModelMap:
    """Seperti :func:`model_of`, untuk model yang hasil analisisnya berlaku."""
    found = model_of(r, key)
    if key not in r.solved:
        title = r.analysable[key][0]
        why = {"design": "hasilnya dari desain lama"}.get(r.behind.get(key, ""), "belum dianalisis")
        raise Refused(f"Model {title} {why}, jadi hasilnya tidak ditampilkan. Jalankan bcat_run analyse, atau kembalikan desainnya dengan bcat_undo.")
    return found


def places(found: ModelMap, args: Any, station: bool = True) -> list[Part] | None:
    """Bagian model yang disebut; ``None`` bila tidak ada saringan. Salah nama: :class:`Refused`."""
    asked = {name: getattr(args, name) for name in ("pier", "segment", "side", "span", "element", "node", "section", "group", "stage", "tendon")
             if getattr(args, name, None) not in (None, "")}
    if station and getattr(args, "station", None) is not None:
        asked["station"] = args.station
    if not asked:
        return None
    if asked.get("segment") == "SGCW":            # semua segmen SGCW
        parts = [p for p in found.find(**{k: v for k, v in asked.items() if k != "segment"}) if p.kind == "sgcw"]
    else:
        parts = found.find(**asked)
    if not parts:
        words = ", ".join(f"{k} {v}" for k, v in asked.items())
        piers = ", ".join(p.id for p in found.project.piers)
        raise Refused(f"Tidak ada bagian model dengan {words}. Pier: {piers}. Bentang: S01 sampai S{len(found.project.spans):02d}. Segmen kantilever "
                      "disebut bersama pier, closure (SGCL) dan SGCW bersama bentang.")
    return parts
