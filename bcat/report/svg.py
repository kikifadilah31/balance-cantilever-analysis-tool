"""Gambar SVG aplikasi untuk dicetak: warna temanya diganti nilai tema terang, dan hurufnya huruf laporan."""

from __future__ import annotations

import re

#: Nilai tema terang, lihat ``bcat/ui/theme.py``. Dek dan latarnya sedikit lebih gelap supaya terbaca di kertas biru muda.
COLORS = {
    "--latar": "#f5f7fb", "--permukaan": "#ffffff", "--garis": "#c9d0db", "--sorot": "#dbe7fb", "--tinta": "#1b2330", "--redup": "#586174",
    "--seri-1": "#257de0", "--seri-2": "#f47230", "--seri-3": "#1baf7a", "--bahaya": "#dc3c3d", "--awas": "#a16207", "--baik": "#0a7d1b",
    "--beton": "#d5d9e0", "--beton-tepi": "#374151", "--beton-gelap": "#aeb6c3", "--sambung": "#6aabf1", "--perancah": "#b9e6dc",
    "--netral": "#eef0f4", "--tarik": "#d22f2f", "--tekan": "#1c56b0"}
_STYLE = "<style>text{font-family:FACE;fill:#1b2330} .redup{fill:#586174} .salah{fill:#dc3c3d}</style>"
FACE, SHEET_FACE = "'Lato','DejaVu Sans'", "'DejaVu Sans'"            # laporan, dan lembar hitung


def printable(svg: str, face: str = FACE) -> bytes:
    """SVG yang berdiri sendiri."""
    out = re.sub(r"var\((--[a-z0-9-]+)\)", lambda m: COLORS.get(m[1], "#1b2330"), svg)
    out = out.replace("currentColor", COLORS["--tinta"])
    head = re.match(r"\s*<svg[^>]*>", out)
    if head is None:
        raise ValueError("bukan SVG")
    first = head[0] if "xmlns=" in head[0] else head[0].replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)
    return (first + _STYLE.replace("FACE", face) + out[head.end():]).encode("utf-8")
