"""Plot Tipe 1 sampai 4 dari tabel per stage. Susunannya dari ``pcc/export/plots.py``.

| Tipe | Isi |
| 1 | Satu gambar setiap segmen, semua kode stage dalam satu grafik |
| 2 | Satu gambar setiap segmen, satu grafik setiap stage, dengan nilainya |
| 3 | Satu gambar setiap kode stage, dari stage pertama sampai terakhir |
| 4 | Satu gambar setiap stage, dengan nilainya |
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

import numpy as np
from matplotlib import colormaps
from matplotlib.axes import Axes
from matplotlib.figure import Figure

from bcat.precamber.export.precamber_sheet import conditions
from bcat.precamber.export.scope import PARTS, TABLES, Scope, forms_of, scale, shown_stages, slug, table_of, text
from bcat.precamber.export.sheet import FAINT, FORM, GREY, INK, MAIN, picture
from bcat.precamber.geometry import AXIS, Precamber
from bcat.stages.plan import CODE_NAMES

TYPES = {1: "1 Per segmen", 2: "2 Per segmen, dipisah", 3: "3 Per kode stage", 4: "4 Per stage"}
_WIDE = 16.0                      # inci
_SPREAD = colormaps["viridis"]
_LINES = ("#1f6fd1", "#c2410c", "#0f8a6a", "#7a3fb5", "#8a6d00", "#c0286f")
_SHAPES = ("-", "--", "-.")


@dataclass(frozen=True)
class Plot:
    """Satu gambar yang bisa dibuat. ``draw`` baru menggambar saat dipanggil."""
    title: str                    # SG05, SRS, atau nama stage
    file: str
    draw: Callable[[], Figure]

    def png(self, dpi: int = 150) -> bytes:
        return picture(self.draw, dpi)


class _Data:
    def __init__(self, x: Precamber, s: Scope, kind: str, part: str, level: bool):
        self.x, self.s, self.kind, self.part = x, s, kind, part
        _, self.unit, self.digits = scale(part)
        self.values, self.forms = table_of(x, kind, part)[:, s.rows], None
        self.plan = x.deck.plan[s.rows, AXIS] if level else None
        if kind == "target" and part == "DZ":
            self.forms = forms_of(x)[:, s.rows]
        if level:
            self.values, self.unit, self.digits = self.plan + self.values / 1000, "m", 3
            self.forms = self.plan + self.forms / 1000

    def title(self, number: int, what: str) -> str:
        state = " GLOBAL" if self.plan is not None else ""
        return f"Plot Tipe {number}: {TABLES[self.kind]} {self.part}{state}, {self.s.name}, {what}"


def _write(ax: Axes, d: _Data, values: np.ndarray, color: str = INK) -> None:
    low, high = ax.get_xlim()
    last = -np.inf
    for at, value in zip(d.s.x, values):
        where = (at - low) / (high - low) * _WIDE * 0.9 * 72
        if np.isfinite(value) and where - last >= 7:
            ax.annotate(text(value, d.digits), (at, value), textcoords="offset points", xytext=(0, 5), ha="center", va="bottom", fontsize=6,
                        rotation=90, color=color)
            last = where


def _finish(ax: Axes, d: _Data, last: bool = True) -> None:
    """Sumbu, as pier, batas segmen, dan ruang untuk nilainya."""
    if d.plan is None:
        ax.axhline(0, color=INK, lw=0.7)
    else:
        ax.plot(d.s.x, d.plan, color=GREY, lw=0.9, ls="--", label="Elevasi rencana")
    pad = 0.02 * (d.s.x[-1] - d.s.x[0])
    ax.set_xlim(d.s.x[0] - pad, d.s.x[-1] + pad)
    ax.margins(y=0.16)
    for b in d.s.bands:
        ax.axvline(b.start, color=FAINT, lw=0.4)
    ax.axvline(d.s.bands[-1].end, color=FAINT, lw=0.4)
    for at, name in d.s.piers:
        ax.axvline(at, color=INK, lw=0.9, ls="-.")
        ax.text(at, 1.0, name, transform=ax.get_xaxis_transform(), ha="center", va="bottom", fontsize=8, weight="bold")
    ax.set_xlabel(d.s.axis if last else "", fontsize=9)
    ax.set_ylabel("Elevasi (m)" if d.plan is not None else f"{d.part} ({d.unit})", fontsize=9)
    ax.tick_params(labelsize=8)
    ax.grid(True, axis="y", lw=0.4, color=FAINT)
    ax.spines[["top", "right"]].set_visible(False)
    low, high = ax.get_ylim()
    digits = next((k for k in range(4) if high - low > 5 * 10.0 ** -k), 4)
    ax.yaxis.set_major_formatter(lambda v, _: text(v, digits))
    ax.xaxis.set_major_formatter(lambda v, _: text(v, 0))


def _figure(height: float = 6.5) -> Figure:
    return Figure(figsize=(_WIDE, height), layout="constrained")


def _forms(ax: Axes, d: _Data, k: int, written: bool) -> None:
    if d.forms is not None and np.isfinite(d.forms[k]).any():
        ax.plot(d.s.x, d.forms[k], ls="none", marker="s", ms=4, color=FORM, label="Form traveller")
        if written:
            _write(ax, d, d.forms[k], FORM)


def _together(d: _Data, what: str, stages: Sequence[int]) -> Figure:
    fig = _figure()
    ax = fig.add_subplot()
    for i, k in enumerate(stages):
        ax.plot(d.s.x, d.values[k], color=_LINES[i % len(_LINES)], ls=_SHAPES[i // len(_LINES) % len(_SHAPES)], marker="o", ms=2.6, lw=1.3,
                label=d.x.tables.stages[k])
    _finish(ax, d)
    ax.legend(fontsize=8, loc="center left", bbox_to_anchor=(1.0, 0.5), frameon=False)
    ax.set_title(d.title(1, what), fontsize=11, weight="bold", pad=16)
    return fig


def _apart(d: _Data, what: str, stages: Sequence[int]) -> Figure:
    fig = _figure(3.3 * len(stages) + 0.8)
    axes = np.atleast_1d(fig.subplots(len(stages), 1, sharex=True))
    for ax, k in zip(axes, stages):
        ax.plot(d.s.x, d.values[k], color=MAIN, marker="o", ms=2.6, lw=1.3)
        _finish(ax, d, ax is axes[-1])
        _write(ax, d, d.values[k])
        _forms(ax, d, k, True)
        ax.set_title(d.x.tables.stages[k], fontsize=9, loc="left", pad=14)
    fig.suptitle(d.title(2, what), fontsize=11, weight="bold")
    return fig


def _history(d: _Data, code: str, stages: Sequence[int]) -> Figure:
    fig = _figure()
    ax = fig.add_subplot()
    for i, k in enumerate(stages):
        last = k == stages[-1]
        ax.plot(d.s.x, d.values[k], lw=2.2 if last else 1.0, color=FORM if last else _SPREAD(0.9 * i / max(len(stages) - 1, 1)),
                label=d.x.tables.stages[k])
    _finish(ax, d)
    ax.legend(fontsize=7, loc="center left", bbox_to_anchor=(1.0, 0.5), frameon=False, ncol=1 + len(stages) // 36)
    ax.set_title(d.title(3, f"{code} ({CODE_NAMES[code].lower()})"), fontsize=11, weight="bold", pad=16)
    return fig


def _single(d: _Data, k: int) -> Figure:
    fig = _figure()
    ax = fig.add_subplot()
    ax.plot(d.s.x, d.values[k], color=MAIN, marker="o", ms=2.8, lw=1.4, label=TABLES[d.kind])
    _finish(ax, d)
    _write(ax, d, d.values[k])
    _forms(ax, d, k, True)
    if len(ax.get_legend_handles_labels()[0]) > 1:
        ax.legend(fontsize=8, loc="center left", bbox_to_anchor=(1.0, 0.5), frameon=False)
    ax.set_title(d.title(4, d.x.tables.stages[k]), fontsize=11, weight="bold", pad=16)
    return fig


def _by_part(x: Precamber, s: Scope, stages: Sequence[int], codes: Sequence[str]) -> dict[str, list[int]]:
    """Stage setiap segmen, hanya yang mengerjakan segmen itu di pier ini."""
    out: dict[str, list[int]] = {}
    for k in stages:
        for w in x.works[k]:
            if w.code in codes and (s.pier is None or w.pier in (None, s.pier)) and k not in out.setdefault(w.part, []):
                out[w.part].append(k)
    return out


def plots(x: Precamber, s: Scope, number: int, kind: str, part: str, codes: Sequence[str], level: bool = False) -> list[Plot]:
    """Semua gambar satu tipe. Hanya stage yang ikut precamber dan yang sudah punya joint di bagian ini."""
    d = _Data(x, s, kind, part, level)
    on = np.isfinite(d.values).any(axis=1)
    stages = [k for k in shown_stages(x, codes) if on[k]]
    base = f"{part}_{TABLES[kind].upper()}{'_GLOBAL' if level else ''}_{slug(s.name)}_T{number}"
    found: list[tuple[str, Callable[[], Figure]]] = []
    if number in (1, 2):
        make = _together if number == 1 else _apart
        found = [(name, lambda name=name, own=own: make(d, name, own)) for name, own in _by_part(x, s, stages, codes).items() if own]
    elif number == 3:
        groups = {code: [k for k in stages if code in x.codes[k]] for code in CODE_NAMES if code in codes}
        found = [(code, lambda code=code, own=own: _history(d, code, own)) for code, own in groups.items() if own]
    else:
        found = [(x.tables.stages[k], lambda k=k: _single(d, k)) for k in stages]
    return [Plot(name, f"{base}_{i:03d}_{slug(name)}.png", draw) for i, (name, draw) in enumerate(found, 1)]


def every(x: Precamber, parts: Sequence[Scope], numbers: Sequence[int], kinds: Sequence[str], part: str, codes: Sequence[str]) -> Iterator[tuple[str, Plot]]:
    """``(folder, gambar)`` untuk arsip; Target DZ juga dalam elevasi bila elevasi rencananya ada."""
    for s in parts:
        for kind in kinds:
            for level in conditions(x, part) if kind == "target" else [False]:
                for number in numbers:
                    yield from ((slug(s.name), p) for p in plots(x, s, number, kind, part, codes, level))


def archive(found: Sequence[tuple[str, Plot]]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:                    # PNG sudah padat
        for folder, p in found:
            z.writestr(f"{folder}/{p.file}", p.png())
    return out.getvalue()


__all__ = ["PARTS", "TYPES", "Plot", "archive", "every", "plots"]
