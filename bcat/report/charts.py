"""Grafik laporan dengan matplotlib, untuk dicetak: huruf menjadi garis, latar putih, warna sama dengan di aplikasi."""

from __future__ import annotations

import io
import re
from collections.abc import Sequence
from functools import lru_cache
from importlib import resources
from typing import Any, NamedTuple

import numpy as np

BLUE, ORANGE, GREEN, RED, INK, MUTED, GRID = "#257de0", "#f47230", "#1baf7a", "#c62828", "#1b2330", "#586174", "#dfe4ec"
WIDTH = 7.0                       # inci; setara lebar isi halaman


class Line(NamedTuple):
    name: str
    x: Sequence[float]
    y: Sequence[float]
    color: str = BLUE
    dashed: bool = False          # batas atau kapasitas


@lru_cache(maxsize=1)
def _face() -> list[str]:
    """Huruf laporan, didaftarkan ke matplotlib dari berkas paketnya."""
    from matplotlib import font_manager

    font_manager.fontManager.addfont(str(resources.files("bcat.report") / "fonts" / "Lato-Regular.ttf"))
    return ["Lato", "DejaVu Sans"]


def _symbol(name: str) -> str:
    """``M_kap`` dengan indeks bawah."""
    return re.sub(r"\b([A-Za-z])_(\w+)", r"$\\mathit{\1}_{\\mathrm{\2}}$", name)


def _axes(height: float) -> tuple[Any, Any]:
    from matplotlib.figure import Figure

    figure = Figure(figsize=(WIDTH, height), facecolor="white", layout="constrained")
    ax = figure.add_subplot()
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#9aa3b2")
    ax.tick_params(colors=MUTED, labelsize=8, length=3, labelfontfamily=_face())
    ax.grid(axis="y", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    return figure, ax


def _comma(value: float, _: int) -> str:
    """Koma desimal, titik ribuan."""
    return f"{value:,.10g}".translate(str.maketrans(",.", ".,"))


def _finish(figure: Any, ax: Any, names: int) -> bytes:
    if names > 1:
        ax.legend(prop={"family": _face(), "size": 8}, frameon=False, loc="lower center", bbox_to_anchor=(0.5, 1.07), ncols=4, labelcolor=INK, handlelength=2.2)
    ax.yaxis.set_major_formatter(_comma)
    out = io.BytesIO()
    figure.savefig(out, format="svg")
    return out.getvalue()


def along(lines: Sequence[Line], piers: Sequence[tuple[str, float]], label: str, height: float = 2.5, zero: bool = False) -> bytes:
    """Nilai sepanjang jembatan. Garis putus di tempat yang nilainya NaN."""
    figure, ax = _axes(height)
    for x in lines:
        ax.plot(x.x, x.y, color=x.color, linewidth=1.1 if x.dashed else 1.5, linestyle=(0, (5, 2.5)) if x.dashed else "-", label=_symbol(x.name),
                solid_joinstyle="round")
    if zero:
        ax.axhline(0, color="#9aa3b2", linewidth=0.8)
    for name, at in piers:
        ax.axvline(at, color="#b8c0cc", linewidth=0.7, linestyle=(0, (1, 2)), zorder=0)
        ax.annotate(name, (at, 1), xycoords=("data", "axes fraction"), xytext=(0, 2), textcoords="offset points", ha="center", fontsize=8, family=_face(), color=MUTED)
    every = np.concatenate([np.asarray(x.x, dtype=float) for x in lines]) if lines else np.zeros(1)
    places = [at for _, at in piers]                       # seluruh jembatan, juga bila datanya hanya sebagian
    ax.set_xlim(min(float(np.nanmin(every)), *places), max(float(np.nanmax(every)), *places))
    ax.margins(y=0.08)
    ax.xaxis.set_major_formatter(_comma)
    ax.set_xlabel("Stasiun (m)", fontsize=8.5, family=_face(), color=MUTED)
    ax.set_ylabel(_symbol(label), fontsize=8.5, family=_face(), color=MUTED)
    return _finish(figure, ax, len(lines))


def bars(names: Sequence[str], groups: Sequence[tuple[str, Sequence[float], str]], label: str, limit: tuple[str, float] | None = None,
         height: float = 2.3) -> bytes:
    """Batang per segmen; ``limit`` garis batas mendatar dengan namanya."""
    figure, ax = _axes(height)
    wide = 0.72 / len(groups)
    for k, (name, values, color) in enumerate(groups):
        at = np.arange(len(names)) + (k - (len(groups) - 1) / 2) * wide
        ax.bar(at, values, wide * 0.92, color=color, label=_symbol(name))
    if limit:
        ax.axhline(limit[1], color=RED, linewidth=1.1, linestyle=(0, (5, 2.5)), label=limit[0])
    ax.set_xticks(range(len(names)), names, rotation=90 if len(names) > 12 else 0)
    ax.margins(x=0.01)
    ax.set_ylabel(_symbol(label), fontsize=8.5, family=_face(), color=MUTED)
    return _finish(figure, ax, len(groups) + bool(limit))
