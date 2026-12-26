"""Temuan pemeriksaan: kesalahan memblokir, peringatan tidak."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Issue:
    level: Literal["error", "warning"]
    where: str                    # nama bentang, pier, atau segmen
    message: str


def error(where: str, message: str) -> Issue:
    return Issue("error", where, message)


def warning(where: str, message: str) -> Issue:
    return Issue("warning", where, message)


def num(value: float, digits: int = 3) -> str:
    """Angka untuk pesan: koma desimal, tanpa nol di belakang."""
    text = f"{value:.{digits}f}"
    if digits:                                    # tanpa desimal, nol di belakang adalah nilainya
        text = text.rstrip("0").rstrip(".")
    return ("0" if text in ("", "-0") else text).replace(".", ",")


def joined(words: list[str]) -> str:
    """``P2``, ``P2 dan P3``, ``P2, P3 dan P4``."""
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} dan {words[-1]}"


def parse_number(text: str) -> float:
    """``18,5``, ``18.5``, dan ``1.234,5`` dibaca benar. Bukan angka: ``ValueError``."""
    raw = re.sub(r"\s", "", text)
    if "," in raw and "." in raw:                 # yang terakhir adalah tanda desimal
        thousands = "." if raw.rfind(",") > raw.rfind(".") else ","
        raw = raw.replace(thousands, "")
    raw = raw.replace(",", ".")
    if not re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", raw):
        raise ValueError("Isi dengan angka.")
    return float(raw)
