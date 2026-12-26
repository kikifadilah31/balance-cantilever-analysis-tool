"""Tata letak dek: letak setiap segmen, dan pemeriksaan bahwa bentang menutup.

Syaratnya (PRD bagian 4), dengan ``a`` = jarak as pier ke ujung lengan:

* bentang utama:  ``L = a_p + closure + a_p+1``
* bentang samping: ``L - g = a_p + closure + SGCW``

``L`` selalu dari as ke as pier, dan ``g`` = jarak as Side Pier ke ujung box.

Lengan yang belum dibagi menjadi segmen memakai panjang rencananya (:func:`planned_arm`), jadi
SGCW dan penampang sudah bisa ditentukan sebelum segmentasi.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal

from bcat.project.model import MainPier, Project, TransitionPier
from bcat.segmentation.alignment import alignment_issues
from bcat.segmentation.issues import Issue, error, num, warning

TOL = 1e-6                        # m; hanya untuk galat pembulatan bilangan


@dataclass(frozen=True)
class Block:
    """Satu ruas dek, dari ``start`` ke ``end`` menurut stasiun naik."""
    name: str                     # nama group sesuai konvensi, misalnya B1_P02_DS_SG05
    kind: Literal["core", "end", "segment", "arm", "closure", "sgcw"]     # arm = belum dibagi
    start: float
    end: float
    pier: int | None = None       # indeks di project.piers
    span: int | None = None       # indeks di project.spans
    side: Literal["DS", "US"] | None = None
    index: int = 0                # 1 = SG01 atau SGCW01; 0 = pier table atau SGCW yang tidak dibagi

    @property
    def length(self) -> float:
        return self.end - self.start


@dataclass(frozen=True)
class SpanCheck:
    name: str                     # S01, S02, ...
    required: float               # panjang yang harus diisi
    provided: float | None        # lengan + closure + SGCW; None bila lengannya belum diketahui
    closure: float | None
    sgcw: float | None            # None di bentang utama
    side_span: bool

    @property
    def gap(self) -> float | None:
        """Positif = kurang panjang, negatif = berlebih."""
        return None if self.provided is None else self.required - self.provided


@dataclass
class Layout:
    deck_start: float = 0.0
    deck_end: float = 0.0
    bearing_length: float = 0.0   # antara dua garis bearing ujung
    spans: list[SpanCheck] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    arms: dict[int, float] = field(default_factory=dict)      # indeks pier ke panjang lengan yang berlaku
    undivided: list[str] = field(default_factory=list)        # ID pier yang lengannya belum punya segmen

    @property
    def ready(self) -> bool:
        """Benar dan sudah dibagi menjadi segmen: syarat untuk tendon, stage, dan model."""
        return self.ok and bool(self.blocks) and not self.undivided

    @property
    def ok(self) -> bool:
        return not any(i.level == "error" for i in self.issues)

    @property
    def deck_length(self) -> float:
        return self.deck_end - self.deck_start

    def closure_beside(self, pier: int) -> float | None:
        """Closure terpanjang di kedua sisi pier."""
        near = [s.closure for s in self.spans[max(pier - 1, 0):pier + 1] if s.closure is not None]
        return max(near, default=None)


def inward(index: int) -> int:
    """Arah dek dilihat dari Side Pier: 1 = ke stasiun naik, di pier pertama."""
    return 1 if index == 0 else -1


def bearing_station(project: Project, index: int) -> float:
    """Stasiun garis bearing satu pier; di pier utama sama dengan as piernya."""
    pier = project.piers[index]
    return pier.station + (inward(index) * pier.bearing_offset if isinstance(pier, TransitionPier) else 0.0)


def _structure(project: Project) -> list[Issue]:
    """Kesalahan susunan yang membuat tata letak tidak bisa dihitung sama sekali."""
    piers, out = project.piers, []
    if len(piers) < 3:
        return [error("Pier", "Perlu paling sedikit satu pier utama di antara dua Side Pier.")]
    if len(project.spans) != len(piers) - 1:
        out.append(error("Bentang", f"{len(piers)} pier memerlukan {len(piers) - 1} bentang, "
                                    f"baru ada {len(project.spans)}."))
    codes = [p.code for p in piers]
    for i, p in enumerate(piers):
        if p.code in codes[:i]:
            out.append(error(p.id, f"Nomor {p.code} dipakai lebih dari satu pier."))
        if i and p.station <= piers[i - 1].station:
            out.append(error(p.id, f"Stasiun harus lebih besar dari {piers[i - 1].id}."))
        outer = i in (0, len(piers) - 1)
        if outer and isinstance(p, MainPier):
            out.append(error(p.id, "Pier paling ujung harus Side Pier."))
        if not outer and not isinstance(p, MainPier):
            out.append(error(p.id, "Side Pier hanya boleh di kedua ujung dek."))
    return out


def planned_arm(project: Project, index: int) -> float | None:
    """Panjang lengan dari as pier sebelum ada segmen, atau ``None`` bila belum bisa dihitung.

    Isian pier itu sendiri; bila kosong, dari bentang utama: sisa dari lengan di seberangnya
    bila lengan itu diisi, atau separuhnya. Bila kedua sisi memberi panjang berbeda, diambil
    yang terpendek. Tanpa bentang utama, dari bentang samping yang SGCW-nya diisi.
    """
    piers, spans = project.piers, project.spans
    pier = piers[index]
    if pier.arm is not None:
        return pier.arm
    middle, side = [], []
    for other, i in ((index - 1, index - 1), (index + 1, index)):
        if not (0 <= i < len(spans) and 0 <= other < len(piers)):
            continue
        span, length = spans[i], abs(piers[other].station - pier.station)
        if span.closure is None or span.balance == "closure":
            continue
        if isinstance(piers[other], MainPier):
            opposite = piers[other].arm
            room = length - span.closure
            middle.append(room / 2 if opposite is None else room - opposite)
        elif span.balance is None and span.sgcw is not None:
            side.append(length - piers[other].box_gap - span.closure - span.sgcw)
    return min(middle or side, default=None)


def _arms(project: Project, out: Layout) -> None:
    for i, pier in enumerate(project.piers):
        if not isinstance(pier, MainPier):
            continue
        if pier.segments:
            out.arms[i] = pier.arm_length
            continue
        out.undivided.append(pier.id)
        arm = planned_arm(project, i)
        if arm is None:
            out.issues.append(error(pier.id, "Panjang lengan belum bisa dihitung. Isi panjang lengannya, atau isi "
                                             "closure bentang utama dengan angka, bukan sebagai sisa."))
        elif arm <= pier.root_length + TOL:
            out.issues.append(error(pier.id, f"Lengan {num(arm)} m tidak lebih panjang dari pier table "
                                             f"({num(pier.root_length)} m dari as)."))
        else:
            out.arms[i] = arm


def _check_span(project: Project, i: int, arms: dict[int, float], issues: list[Issue]) -> SpanCheck:
    span, left, right = project.spans[i], project.piers[i], project.piers[i + 1]
    name = f"S{i + 1:02d}"
    mains = [k for k in (i, i + 1) if isinstance(project.piers[k], MainPier)]
    side = len(mains) == 1
    required = right.station - left.station       # di bentang samping hanya panjang boxnya
    if side:
        required -= (left if i + 1 in mains else right).box_gap
    known = all(k in arms for k in mains)         # bila tidak, sebabnya sudah dilaporkan di piernya
    arm = sum(arms.get(k, 0.0) for k in mains)

    closure, sgcw = span.closure, span.sgcw if side else None
    if not side and (span.balance == "sgcw" or span.sgcw):
        issues.append(error(name, "SGCW hanya ada di bentang samping."))
    if span.balance == "closure":
        closure = None
        if known and (not side or sgcw is not None):
            closure = required - arm - (sgcw or 0.0)
            if closure < TOL:
                issues.append(error(name, f"Sisa untuk closure {num(closure)} m; lengan terlalu panjang."))
    elif closure is None:
        issues.append(error(name, "Panjang closure belum diisi."))
    if side:
        if span.balance == "sgcw":
            sgcw = None
            if known and closure is not None:
                sgcw = required - arm - closure
                sgcw = 0.0 if abs(sgcw) <= TOL else sgcw
                if sgcw < 0:
                    issues.append(error(name, f"Sisa untuk SGCW {num(sgcw)} m; lengan terlalu panjang."))
        elif sgcw is None:
            issues.append(error(name, "Panjang SGCW belum diisi."))

    provided = arm + (closure or 0.0) + (sgcw or 0.0) if known else None
    check = SpanCheck(name, required, provided, closure, sgcw, side)
    if known and closure is not None and (sgcw is not None or not side) and abs(check.gap) > TOL:
        word = "kurang" if check.gap > 0 else "berlebih"
        issues.append(error(name, f"Bentang tidak menutup: {word} {num(abs(check.gap))} m "
                                  f"(perlu {num(required)} m, terisi {num(check.provided)} m)."))
    return check


def _pier_blocks(project: Project, i: int, arm: float | None) -> list[Block]:
    pier, b = project.piers[i], f"B{project.info.bridge_number}"
    half = pier.core_length / 2
    out = [Block(f"{b}_{pier.code}_SGPT", "core", pier.station - half, pier.station + half, pier=i)]
    for side, sign in (("DS", -1), ("US", 1)):
        distance = half
        parts = [("SGPT", "end", pier.end_length)] if pier.end_length else []
        parts += [(f"SG{n:02d}", "segment", L) for n, L in enumerate(pier.segments, 1)]
        if not pier.segments and arm is not None:
            parts.append(("SG", "arm", arm - pier.root_length))
        for label, kind, length in parts:
            a, z = sorted((pier.station + sign * distance, pier.station + sign * (distance + length)))
            out.append(Block(f"{b}_{pier.code}_{side}_{label}", kind, a, z, pier=i, side=side,
                             index=int(label[2:]) if kind == "segment" else 0))
            distance += length
    return out


def _sgcw_blocks(project: Project, i: int, check: SpanCheck, out: Layout) -> list[Block]:
    """Segmen cor SGCW, bernomor dari ujung dek; yang terakhir mengisi sisa sampai closure.

    Panjang SGCW mengikuti lengan. Bila segmennya tidak muat lagi, SGCW-nya satu ruas utuh dulu dengan
    peringatan (:func:`bcat.segmentation.sgcw.sgcw_issues`), supaya kantilever dan tendonnya tetap bisa dihitung.
    """
    total, own = check.sgcw, project.spans[i].sgcw_segments
    if math.fsum(own) > total - TOL:
        own = []
    cuts = [0.0, *(math.fsum(own[:k]) for k in range(1, len(own) + 1)), total]
    first = isinstance(project.piers[i + 1], MainPier)
    blocks = []
    for k, (a, z) in enumerate(zip(cuts, cuts[1:]), 1):
        start, end = (out.deck_start + a, out.deck_start + z) if first else (out.deck_end - z, out.deck_end - a)
        blocks.append(Block(f"B{project.info.bridge_number}_{check.name}_SGCW" + (f"{k:02d}" if own else ""), "sgcw",
                            start, end, span=i, index=k if own else 0))
    return blocks


def build_layout(project: Project) -> Layout:
    """Tata letak seluruh dek. Bila bentang tidak menutup, celahnya terlihat di ``blocks``."""
    out = Layout(issues=_structure(project))
    if out.issues:
        return out
    piers, spans = project.piers, project.spans
    out.deck_start = piers[0].station + piers[0].box_gap
    out.deck_end = piers[-1].station - piers[-1].box_gap
    out.bearing_length = bearing_station(project, len(piers) - 1) - bearing_station(project, 0)
    out.issues += [error(p.id, f"Garis bearing {num(p.bearing_offset)} m dari as pier berada di luar box, yang baru mulai "
                               f"{num(p.box_gap)} m dari as pier.") for p in (piers[0], piers[-1]) if p.overhang < -TOL]
    out.issues += alignment_issues(project.alignment, out.deck_start, out.deck_end)
    b = f"B{project.info.bridge_number}"

    _arms(project, out)
    for i, pier in enumerate(piers):
        if isinstance(pier, MainPier):
            out.blocks += _pier_blocks(project, i, out.arms.get(i))
    for i in range(len(spans)):
        check = _check_span(project, i, out.arms, out.issues)
        out.spans.append(check)
        left, right = piers[i], piers[i + 1]
        if check.closure and check.closure > 0 and check.provided is not None:
            # Closure menempel pada ujung lengan; di bentang samping kiri, lengannya di kanan.
            if isinstance(left, MainPier):
                a = left.station + out.arms[i]
            else:
                a = right.station - out.arms[i + 1] - check.closure
            out.blocks.append(Block(f"{b}_{check.name}_SGCL", "closure", a, a + check.closure, span=i))
        if check.sgcw and check.sgcw > 0:
            out.blocks += _sgcw_blocks(project, i, check, out)
        if not check.side_span:
            for word, attr in (("Tinggi", "depth_tip"), ("Tebal pelat bawah", "bottom_tip")):
                p, q = getattr(left.profile, attr), getattr(right.profile, attr)
                if abs(p - q) > TOL:
                    out.issues.append(warning(check.name, f"{word} ujung lengan {left.id} dan {right.id} "
                                                          f"berbeda ({num(p)} dan {num(q)} m)."))
    out.blocks.sort(key=lambda k: k.start)
    return out
