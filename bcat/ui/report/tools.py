"""Yang dipakai semua bab laporan."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from bcat.report.paper import NOT_OK, OK, Paper, Raw, quoted
from bcat.report.svg import printable
from bcat.segmentation.issues import Issue
from bcat.ui.results import Results


#: Satu pemeriksaan: namanya, yang terbesar, batasnya, rasio, tempatnya, dan memenuhi atau tidak.
Row = tuple[str, str, str, float, str, bool]


def q(value: float, digits: int = 2) -> str:
    """Angka di dalam rumus Typst; titiknya dicetak sebagai koma. Yang negatif dikurung."""
    text = f"{value:.{digits}f}"
    return text if not text.startswith("-") else f"({text})" if float(text) else text[1:]


def signed(value: float, digits: int = 2) -> str:
    """Hasil di ujung rumus Typst, tanpa kurung."""
    return q(value, digits).strip("()")


def unit(name: str) -> str:
    """Satuan di dalam rumus."""
    return f" #u({quoted(name)})"


def said(where: str, message: str) -> Raw:
    """Satu temuan: tempatnya tebal."""
    return Raw(f"[#strong({quoted(where)}): #{quoted(message)}]")


def issues(p: Paper, found: Iterable[Issue], fine: str) -> None:
    """Temuan aplikasi apa adanya di dalam kotak, atau ``fine`` bila tidak ada."""
    found = list(found)
    if found:
        p.box("warning", "Temuan", [said(i.where, i.message) for i in found])
    else:
        p.text(fine)


def drawing(p: Paper, svg: str, caption: str, width: str = "100%") -> None:
    if svg:
        p.figure(printable(svg), "svg", caption, width)


def ok(value: bool) -> Raw:
    return OK if value else NOT_OK


def piers(r: Results) -> list[tuple[str, float]]:
    return [(p.id, p.station) for p in r.project.piers]


def joined(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} dan {names[-1]}" if names else ""


def segment(name: str) -> str:
    """``P02 DS SG05`` dari ``B1_P02_DS_SG05``."""
    return name.partition("_")[2].replace("_", " ")
