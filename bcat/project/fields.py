"""Isian proyek untuk dibaca dan diubah dari luar layar: letaknya, artinya, batasnya, dan kalimat perubahannya.

Artinya dari komentar di :mod:`bcat.project.model`, batasnya dari aturan Pydantic di sana, dan namanya dari
:mod:`bcat.project.labels`, jadi tidak ada keterangan yang ditulis dua kali.
"""

from __future__ import annotations

import ast
import inspect
import io
import json
import re
import textwrap
import tokenize
from collections.abc import Sequence
from functools import lru_cache
from typing import Any

from pydantic import BaseModel

from bcat.project.labels import LABELS, Label
from bcat.project.model import DECK_END, Project, SpanTendon, segment_name
from bcat.segmentation.issues import num

#: Isi yang lebih panjang dari ini diringkas; dibaca sendiri lewat alamatnya.
LONG = 1500
_RULES = {"exclusiveMinimum": ">", "minimum": "≥", "exclusiveMaximum": "<", "maximum": "≤"}


# --- arti dan batas ---------------------------------------------------------------------------

@lru_cache(maxsize=None)
def notes(kind: type[BaseModel]) -> dict[str, str]:
    """Komentar setiap isian: di belakangnya, atau tepat di atasnya. Isian warisan memakai komentar kelas induknya."""
    out: dict[str, str] = {}
    for base in reversed([k for k in kind.__mro__ if k.__module__ == Project.__module__]):
        source = textwrap.dedent(inspect.getsource(base))
        comments = {t.start[0]: (t.string.lstrip("#: ").strip(), t.line.strip().startswith("#"))
                    for t in tokenize.generate_tokens(io.StringIO(source).readline) if t.type == tokenize.COMMENT}
        body = ast.parse(source).body[0]
        for item in body.body:
            if not isinstance(item, ast.AnnAssign) or not isinstance(item.target, ast.Name):
                continue
            above, line = [], item.lineno - 1
            while line in comments and comments[line][1]:
                above.insert(0, comments[line][0])
                line -= 1
            behind = [comments[k][0] for k in range(item.lineno, item.end_lineno + 1) if k in comments]
            if text := " ".join([*above, *behind]):
                out[item.target.id] = text
    return out


@lru_cache(maxsize=None)
def _schema(kind: type[BaseModel]) -> dict[str, Any]:
    return kind.model_json_schema()


def rule(kind: type[BaseModel], name: str) -> str:
    """``> 0; boleh kosong``, atau ``both | start | end``."""
    found = _schema(kind)["properties"][name]
    options = found.get("anyOf", [found])
    out = []
    for one in options:
        if "enum" in one or "const" in one:
            out.append(" | ".join(map(str, one.get("enum", [one.get("const")]))))
        limits = " dan ".join(f"{sign} {one[key]:g}" for key, sign in _RULES.items() if key in one)
        if limits:
            out.append(limits)
        if one.get("type") == "integer":
            out.append("bilangan bulat")
    if {"type": "null"} in options:
        out.append("boleh kosong (null)")
    return "; ".join(out)


def label(kind: type[BaseModel], name: str) -> Label:
    return LABELS.get(f"{kind.__name__}.{name}", Label(name))


def about(kind: type[BaseModel], name: str) -> str:
    """Nama, satuan, batas, dan arti satu isian dalam satu kalimat."""
    title, note = label(kind, name), notes(kind).get(name, "")
    unit = f"di layar {title.unit}, nilai x {title.factor:g}" if title.factor != 1 else title.unit
    return "; ".join(dict.fromkeys(filter(None, (title.text, unit, rule(kind, name), _plain(note)))))


def _plain(text: str) -> str:
    """Tanpa tanda penulisan docstring."""
    return re.sub(r":\w+:`~?(?:[\w.]+\.)?(\w+)`", r"\1", " ".join(text.split())).replace("``", "")


# --- membaca ----------------------------------------------------------------------------------

def get(project: Project, path: str) -> Any:
    """Isi satu alamat, misalnya ``piers.1.segments.0``; kosong = seluruh proyek."""
    value: Any = project
    for key in filter(None, path.split(".")):
        value = step(value, key)
    return value


def step(target: Any, key: str) -> Any:
    if isinstance(target, dict):
        return target[key]
    return target[int(key)] if isinstance(target, (list, tuple)) else getattr(target, key)


def _dumped(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump()
    if isinstance(value, dict):
        return {k: _dumped(v) for k, v in value.items()}
    return [_dumped(v) for v in value] if isinstance(value, (list, tuple)) else value


def _table(rows: Sequence[BaseModel]) -> dict[str, Any] | None:
    """Daftar baris yang isinya hanya nilai: kolomnya cukup disebut sekali."""
    dumped = [r.model_dump() for r in rows]
    if not dumped or any(isinstance(v, (dict, list)) for r in dumped for v in r.values()) or len({tuple(r) for r in dumped}) > 1:
        return None
    return {"kolom": list(dumped[0]), "baris": [list(r.values()) for r in dumped]}


def _short(value: Any, path: str) -> Any:
    """Isi satu isian, atau ringkasannya bila panjang."""
    out = _table(value) if isinstance(value, list) and value and isinstance(value[0], BaseModel) else None
    out = _dumped(value) if out is None else out
    if len(json.dumps(out, ensure_ascii=False)) <= LONG:
        return out
    size = f"{len(value)} baris" if isinstance(value, (list, dict)) else "panjang"
    return f"({size}, baca path {path})"


def read(project: Project, path: str) -> dict[str, Any]:
    """Isi, arti, dan batas satu bagian proyek. Alamat yang tidak ada: ``LookupError`` atau ``AttributeError``."""
    value = get(project, path)
    if isinstance(value, BaseModel):
        kind, inside = type(value), f"{path}." if path else ""
        out = {"path": path, "isi": {name: _short(getattr(value, name), inside + name) for name in kind.model_fields},
               "arti": {name: about(kind, name) for name in kind.model_fields}}
        if kind.__doc__ and kind.__doc__ != BaseModel.__doc__:
            out["keterangan"] = _plain(kind.__doc__)
        return out
    if isinstance(value, list) and value and isinstance(value[0], BaseModel):
        table = _table(value)
        out = {"path": path, "nomor": "baris pertama = 0", "isi": table or [_short(v, f"{path}.{i}") for i, v in enumerate(value)]}
        return out | {"arti": {name: about(type(value[0]), name) for name in table["kolom"]}} if table else out
    return {"path": path, "isi": _dumped(value)}


# --- menyebut perubahan -----------------------------------------------------------------------

def _tendon(rows: Sequence[SpanTendon], index: int) -> str:
    row = rows[index]
    return f"{'B' if row.slab == 'bottom' else 'T'}{sum(t.slab == row.slab for t in rows[:index + 1]):02d}"


#: Wadah yang namanya tidak perlu disebut, karena nama isian di dalamnya sudah jelas.
_SILENT = {"piers", "spans", "loads", "materials", "profile", "column", "base", "pierhead"}


def place(project: Project, path: str) -> tuple[str, Label]:
    """Tempat dan nama satu isian: ``("P2", Tinggi di pier)`` atau ``("P2 SG05", Panjang)``."""
    where: list[str] = []                         # P2, SG05
    within: list[str] = []                        # nama wadahnya, bila isiannya bertingkat
    name, value = Label("Proyek"), project
    keys = path.split(".")
    for k, key in enumerate(keys):
        parent, value = value, step(value, key)
        holder = keys[k - 1] if k else ""         # wadah tempat ``key`` berada
        if isinstance(parent, list):
            row = int(key)
            if holder == "piers":
                where.append(value.id)
            elif holder == "spans":
                where.append(f"S{row + 1:02d}")
            elif holder == "segments" and isinstance(value, float):
                where.append(segment_name(row + 1))
                name = Label("", "m")
            elif holder == "sgcw_segments":
                where.append(f"SGCW{row + 1:02d}")
                name = Label("", "m")
            elif holder == "cantilever":
                where.append(f"T{row + 1:02d} {value.segment}")
            elif holder == "tendons":
                where.append(_tendon(parent, row))
            else:
                within.append(f"{name.text} baris {row + 1}")
            continue
        if holder and not holder.isdigit() and holder not in _SILENT:
            within.append(name.text)
        name = Label(key, name.unit, name.factor) if isinstance(parent, dict) else label(type(parent), key)
    # "Kombinasi" tidak perlu disebut lagi di depan "Kombinasi dasar baris 2"
    kept = [text for text, inner in zip(within, [*within[1:], name.text]) if not inner.lower().startswith(text.lower())]
    return ", ".join(filter(None, (" ".join(where), *kept))), name


def lower(text: str) -> str:
    """Untuk di tengah kalimat; singkatan tetap huruf besar."""
    return text[0].lower() + text[1:] if text[1:2].islower() else text


def shown(value: Any, title: Label = Label("")) -> str:
    """Nilai seperti di layar: ``3,5 m``, ``60 %``, ``ya``, ``kosong``."""
    unit = f" {title.unit}" if title.unit else ""
    if value is None:
        return "kosong"
    if isinstance(value, bool):
        return "ya" if value else "tidak"
    if isinstance(value, (int, float)):
        return num(value * title.factor, 6) + unit
    if isinstance(value, str):
        return {"": "kosong", DECK_END: "ujung dek"}.get(value, value)
    if isinstance(value, list) and all(isinstance(v, (int, float)) for v in value):
        return "; ".join(num(v, 4) for v in value) + unit if value else "kosong"
    return f"{len(value)} baris" if isinstance(value, (list, dict)) else "terisi"


def changed(before: Project, after: Project, path: str) -> str:
    """``P2 SG05: 3 menjadi 3,5 m``. ``path`` harus ada di salah satunya."""
    values = []
    for p in (before, after):
        try:
            values.append(get(p, path))
        except (LookupError, AttributeError, ValueError):
            values.append(None)
    where, title = place(after if values[1] is not None or values[0] is None else before, path)
    old, new = (shown(v, title) for v in values)
    if old == new:
        old, new = "", "isinya diganti"
    elif title.unit and all(isinstance(v, (int, float)) for v in values):
        old = old.removesuffix(f" {title.unit}")  # satuannya cukup sekali
    first, *more = [text for text in (*where.split(", "), title.text) if text]
    return f"{', '.join([first, *map(lower, more)])}: {f'{old} menjadi {new}' if old else new}"
