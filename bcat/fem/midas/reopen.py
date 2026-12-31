"""Mencocokkan model yang sudah dianalisis dengan desain, supaya hasilnya bisa dibaca tanpa menghitung ulang.

Sesudah dianalisis, Civil NX hanya menjawab boundary yang aktif di stage terakhir. Perancah dan fiksasi sementara yang sudah
dilepas tidak terbaca lewat tabelnya, jadi dicari di ekspor MCT-nya, yang selalu lengkap.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from bcat.fem.midas import sender
from bcat.fem.midas.api_tables import Table
from bcat.fem.midas.client import Midas
from bcat.fem.model import BridgeModel

#: Tabel yang isinya mengikuti stage, dan bloknya di MCT.
_BLOCKS = {"CONS": "CONSTRAINT", "NSPR": "SPRING", "ELNK": "ELASTICLINK"}
_RANGE = re.compile(r"(\d+)(?:to(\d+)(?:by(\d+))?)?")
Report = Callable[[str, int, int], None]


def released(model: BridgeModel) -> set[str]:
    """Boundary group yang tidak aktif lagi di stage terakhir."""
    on: set[str] = set()
    for s in model.stages:
        on = (on | set(s.boundaries_on)) - set(s.boundaries_off)
    return {g for s in model.stages for g in s.boundaries_off} - on


def differences(api: Midas, model: BridgeModel, tables: Sequence[Table], copy: Path, report: Report) -> list[str]:
    """Perbedaan model yang terbuka dengan ``tables``, satu kalimat per tabel. ``copy``: file sementara untuk ekspornya."""
    gone, out = released(model), []
    unseen: list[tuple[Table, str, dict[str, Any]]] = []
    for k, table in enumerate(tables):
        report(table.title, k, len(tables))
        found, sent = api.db(table.code), table.items
        if table.code in _BLOCKS:
            hidden = {n: item for n, item in sent.items() if n not in found and _entry(item)[0] in gone}
            unseen += [(table, n, item) for n, item in hidden.items()]
            sent = {n: item for n, item in sent.items() if n not in hidden}
        out += _sentence(table, sender.compare(sent, found))
    if unseen:
        text = _export(api, copy)
        lines = {code: _block(text, name) for code, name in _BLOCKS.items()}
        for table in {id(t): t for t, *_ in unseen}.values():
            out += _sentence(table, [f"nomor {n} tidak ada atau berbeda" for t, n, item in unseen
                                     if t is table and not any(_same(t.code, n, item, line) for line in lines[t.code])])
    return out


def _sentence(table: Table, found: list[str]) -> list[str]:
    more = f" (dan {len(found) - 1} perbedaan lain)" if len(found) > 1 else ""
    return [f"{table.title}: {found[0]}{more}"] if found else []


def _entry(item: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Group dan isian satu boundary."""
    one = item if "BNGR_NAME" in item else item["ITEMS"][0]
    return one.get("BNGR_NAME") or one.get("GROUP_NAME", ""), one


# --- MCT --------------------------------------------------------------------------------------

def _export(api: Midas, path: Path) -> str:
    try:
        sender.backup(api, path, "Jalankan analisis lagi.")
        return path.read_text(encoding="utf-8", errors="replace")
    finally:
        path.unlink(missing_ok=True)


def _block(text: str, name: str) -> list[list[str]]:
    """Isian setiap baris di blok itu."""
    out, inside = [], False
    for line in text.splitlines():
        row = line.partition(";")[0].strip()
        if row.startswith("*"):
            inside = row[1:].split()[0] == name
        elif inside and row:
            out.append([x.strip() for x in row.split(",")])
    return out


def _numbers(text: str) -> set[int]:
    """``1004to1007 1010`` menjadi nomornya."""
    return {n for a, b, step in _RANGE.findall(text) for n in range(int(a), int(b or a) + 1, int(step or 1))}


def _same(code: str, number: str, item: dict[str, Any], row: list[str]) -> bool:
    group, one = _entry(item)
    if group not in row:
        return False
    try:
        if code == "ELNK":
            return [int(row[1]), int(row[2])] == one["NODE"] and row[3] == one["LINK"]
        if int(number) not in _numbers(row[0]):
            return False
        if code == "CONS":
            return row[1] == one["CONSTRAINT"]
        return row[1] == one["TYPE"] and (one["TYPE"] != "COMP" or int(row[2]) == one["DIR"]
                                          and math.isclose(float(row[6]), one["STIFF"], rel_tol=1e-5))
    except (IndexError, ValueError):
        return False
