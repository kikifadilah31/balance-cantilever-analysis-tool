"""Pesan Indonesia untuk penolakan data proyek oleh Pydantic."""

from __future__ import annotations

from pydantic import ValidationError

from bcat.segmentation.issues import num

_LIMITS = {
    "greater_than": ("harus lebih besar dari", "gt"),
    "greater_than_equal": ("paling kecil", "ge"),
    "less_than": ("harus lebih kecil dari", "lt"),
    "less_than_equal": ("paling besar", "le"),
}
_FIXED = {
    "float_parsing": "Isi dengan angka.", "float_type": "Isi dengan angka.",
    "finite_number": "Isi dengan angka.",
    "int_parsing": "Isi dengan bilangan bulat.", "int_type": "Isi dengan bilangan bulat.",
    "int_from_float": "Isi dengan bilangan bulat.",
    "string_type": "Isi dengan teks.",
    "bool_parsing": "Isi dengan true atau false.", "bool_type": "Isi dengan true atau false.",
    "list_type": "Isi dengan daftar.",
    "dict_type": "Isi dengan data berisi isian bernama.", "model_type": "Isi dengan data berisi isian bernama.",
    "model_attributes_type": "Isi dengan data berisi isian bernama.",
    "missing": "Data ini wajib ada.",
    "extra_forbidden": "Data ini tidak dikenal.",
}


def describe(error: dict) -> str:
    """Satu butir ``ValidationError.errors()`` sebagai kalimat."""
    kind = error["type"]
    if kind in _LIMITS:
        words, key = _LIMITS[kind]
        return f"Nilai {words} {num(error['ctx'][key])}."
    if kind in _FIXED:
        return _FIXED[kind]
    if kind == "value_error":
        text = str(error["ctx"]["error"])
        return text[:1].upper() + text[1:].rstrip(".") + "."
    if kind == "too_short":
        return f"Perlu paling sedikit {error['ctx']['min_length']} baris."
    if kind in ("literal_error", "union_tag_invalid"):
        return "Pilihan tidak dikenal."
    return error["msg"]


def first(exc: ValidationError) -> str:
    return describe(exc.errors()[0])
