"""Segmen cor SGCW: pembagian panjangnya, dan volume serta berat setiap segmen.

SGCW dicor bertahap di atas perancah, jadi beratnya tidak dipikul traveller dan tidak dicek
terhadap kapasitasnya. Segmennya bernomor dari ujung dek.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from bcat.project.model import Project
from bcat.segmentation.check import block_volume
from bcat.segmentation.issues import Issue, num, warning
from bcat.segmentation.layout import TOL, Block, Layout
from bcat.segmentation.profile import DeckSections

LONGEST = 3.5                     # m; segmen terpanjang di pembagian yang disarankan, seperti di model R07
FAR = 1.5                         # segmen sisa dianggap janggal di luar 1/FAR sampai FAR kali segmen lainnya


@dataclass(frozen=True)
class SgcwRow:
    block: Block
    volume: float                 # m³
    wet_weight: float             # kN

    @property
    def name(self) -> str:
        return sgcw_name(self.block.index)


def sgcw_name(index: int) -> str:
    """``SGCW03``; tanpa nomor bila SGCW-nya tidak dibagi."""
    return f"SGCW{index:02d}" if index else "SGCW"


def sgcw_blocks(layout: Layout, span: int) -> list[Block]:
    """Segmen SGCW satu bentang, dari ujung dek ke closure."""
    return sorted((b for b in layout.blocks if b.kind == "sgcw" and b.span == span), key=lambda b: b.index)


def suggested_count(length: float) -> int:
    return max(1, math.ceil(length / LONGEST - TOL))


def divide(length: float, count: int, step: float) -> list[float]:
    """Panjang semua segmen selain yang terakhir, dari ujung dek; yang terakhir adalah sisanya.

    Dibagi rata dengan kelipatan ``step``. Bila tidak habis dibagi, yang lebih pendek di ujung dek.
    """
    whole, over = divmod(math.floor(length / step + TOL), max(count, 1))
    if count < 1 or whole < 1:
        raise ValueError(f"SGCW {num(length)} m tidak bisa dibagi menjadi {count} segmen dengan kelipatan {num(step)} m")
    return [round((whole + (k >= count - over)) * step, 9) for k in range(count - 1)]


def sgcw_rows(sections: DeckSections, span: int) -> list[SgcwRow]:
    """Volume dan berat basah setiap segmen, dipecah di batas solid dan di titik perubahan tebalnya."""
    layout, rules, data = sections.layout, sections.project.rules, sections.project.spans[span]
    turns = {p.distance for rule in (data.sgcw_web, data.sgcw_top, data.sgcw_bottom) if rule for p in rule.points}
    out = []
    for b in sgcw_blocks(layout, span):
        left = b.start < layout.deck_start + layout.deck_length / 2
        cuts = {layout.deck_start + d if left else layout.deck_end - d for d in turns} | set(sections.cuts(b.start, b.end))
        points = [b.start, *sorted(s for s in cuts if b.start + TOL < s < b.end - TOL), b.end]
        amount = sum(block_volume(sections, b, p, q) for p, q in zip(points, points[1:]))
        out.append(SgcwRow(b, amount, amount * rules.gamma_wet))
    return out


def sgcw_issues(project: Project, layout: Layout) -> list[Issue]:
    out = []
    for i, span in enumerate(layout.spans):
        blocks, own = sgcw_blocks(layout, i), project.spans[i].sgcw_cast
        if not blocks or project.spans[i].sgcw_whole:
            continue
        *others, last = [b.length for b in blocks]
        if own and not others:
            out.append(warning(span.name, f"Segmen SGCW yang diisi berjumlah {num(math.fsum(own))} m, tidak menyisakan segmen "
                                          f"terakhir dari SGCW {num(last)} m. Sampai dibagi ulang, SGCW dianggap satu ruas."))
        elif not others:
            if last > LONGEST + TOL:
                out.append(warning(span.name, f"SGCW {num(last)} m belum dibagi menjadi segmen cor."))
        elif not min(others) / FAR - TOL <= last <= max(others) * FAR + TOL:
            out.append(warning(span.name, f"{sgcw_name(blocks[-1].index)} sebagai sisa menjadi {num(last)} m, jauh berbeda "
                                          "dari segmen lainnya."))
    return out
