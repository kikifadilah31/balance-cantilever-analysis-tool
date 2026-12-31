"""Tulangan setiap segmen: usulan dari semua potongan di segmen itu, tulangan yang diisi pengguna, dan pengecekannya."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import NamedTuple

from bcat.project.model import Bars, Materials, Project, RebarRules, RebarZone
from bcat.rebar.batch import (_WEBS, ACROSS, CONCRETE, MODES, SLABS, WEBS, ZONES, Check, Checked, Installed, Needs, design,
                              installed_area, layout_problem, lengths, verify)
from bcat.rebar.gather import CutData, short_name
from bcat.rebar.section import BarMode, _bar_area, _select_bars, _select_transverse
from bcat.segmentation.issues import Issue, num, warning
from bcat.segmentation.layout import Block

#: Bagian waktu untuk menghitung kebutuhan; sisanya pengecekan.
_NEEDS = 0.77
#: Sebab satu usulan tidak cukup, dari mesinnya, dalam kata-kata untuk pengguna.
_WORDS = {"kurang": "luasnya kurang", "spasi < minimum": "spasinya terlalu rapat untuk batang ini", "s > s_max": "spasinya melebihi yang boleh",
          "D terlalu kecil": "diameternya terlalu kecil", "D32 tidak cukup": "D32 tidak cukup pada spasi ini",
          "2D32 tidak cukup": "dua D32 per ikat tidak cukup pada spasi ini"}


class Need(NamedTuple):
    """Kebutuhan terbesar satu bagian di satu tempat: luas mm2, atau mm2/mm untuk yang melintang."""
    amount: float
    cut: CutData
    cause: str                    # nama kombinasinya


class Proposal(NamedTuple):
    bars: Bars | None             # kosong = tidak perlu
    need: Need | None
    problem: str = ""             # sebab usulan ini tetap tidak cukup


@dataclass(eq=False)
class CutResult:
    """Satu potongan: kebutuhan semua kombinasi, dan pengecekan dengan tulangan terpasangnya. Tidak diubah sesudah dibuat."""
    data: CutData
    needs: list[Needs]
    bars: Installed = field(default_factory=dict)
    checked: list[Checked] = field(default_factory=list)

    @cached_property
    def worst(self) -> tuple[Check, Checked]:
        """Syarat yang paling dekat dengan batasnya, atau paling jauh melewatinya."""
        found = max(self.checked, key=lambda c: c.worst.ratio)
        return found.worst, found

    @property
    def ok(self) -> bool:
        return self.worst[0].ok

    def governing(self, name: str) -> tuple[Check, Checked] | None:
        """Kombinasi yang menentukan satu syarat."""
        return max(((k, c) for c in self.checked for k in c.checks if k.name == name), key=lambda x: x[0].ratio, default=None)

    @cached_property
    def failed(self) -> dict[str, tuple[Check, Checked]]:
        """Syarat yang tidak terpenuhi, dan kombinasi terburuknya."""
        out: dict[str, tuple[Check, Checked]] = {}
        for c in self.checked:
            for k in c.checks:
                if not k.ok and (k.name not in out or k.ratio > out[k.name][0].ratio):
                    out[k.name] = k, c
        return out


@dataclass(frozen=True)
class Segment:
    """Satu ruas dek. Tanpa potongan berongga: seluruhnya solid."""
    name: str                     # P02_DS_SG05
    block: Block
    cuts: tuple[CutResult, ...]
    proposal: Mapping[RebarZone, Proposal]
    bars: Mapping[RebarZone, Bars]
    typed: frozenset[RebarZone]   # yang diisi pengguna
    layout: Mapping[RebarZone, str]               # sebab susunannya tidak boleh dipasang

    @property
    def solid(self) -> bool:
        return not self.cuts

    @cached_property
    def worst(self) -> CutResult:
        return max(self.cuts, key=lambda c: c.worst[0].ratio)

    @cached_property
    def failed(self) -> dict[str, tuple[CutResult, Check, Checked]]:
        out: dict[str, tuple[CutResult, Check, Checked]] = {}
        for cut in self.cuts:
            for name, (check, found) in cut.failed.items():
                if name not in out or check.ratio > out[name][1].ratio:
                    out[name] = cut, check, found
        return out

    @property
    def too_small(self) -> bool:
        """Ada batas ukuran beton yang terlampaui, jadi tidak bisa diatasi dengan tulangan."""
        return any(name in CONCRETE for name in self.failed)

    @property
    def ok(self) -> bool:
        return not self.failed and not self.layout


def top_need(cut: CutResult, zone: RebarZone) -> Need | None:
    """Kebutuhan terbesar satu bagian di satu potongan: mm2, atau mm2/mm satu kaki luar untuk yang melintang."""
    legs = _WEBS * (cut.bars["stirrup"].count if "stirrup" in cut.bars else 2)

    def amount(n: Needs) -> float:
        if zone == "stirrup":
            return max(n.shear / legs + n.torsion, n.least / legs)
        return n.torsion if zone in ACROSS else n.areas.get(zone, (0.0, 0.0))[0]
    worst = max(cut.needs, key=amount)
    return Need(amount(worst), cut.data, worst.force.name) if amount(worst) > 0 else None


def provided(cut: CutResult, zone: RebarZone, bars: Bars | None) -> float:
    """Tulangan terpasang satu bagian di satu potongan, dengan satuan yang sama seperti :func:`top_need`."""
    if zone in ACROSS:
        return _bar_area(bars.diameter) / bars.spacing if bars else 0.0
    return installed_area(bars, lengths(cut.data)[zone])


def tightest(s: Segment, zone: RebarZone) -> tuple[Need, float] | None:
    """Kebutuhan yang paling dekat dengan tulangan terpasangnya di satu segmen, dan tulangan terpasang itu. Kosong bila tidak perlu."""
    found = [(need, provided(cut, zone, s.bars.get(zone))) for cut in s.cuts if (need := top_need(cut, zone))]
    return max(found, key=lambda x: x[0].amount / x[1] if x[1] else float("inf"), default=None)


def wrong_zones(s: Segment) -> set[RebarZone]:
    """Bagian yang membuat segmen itu tidak memenuhi."""
    out = set(s.layout)
    for name, (_, _, one) in s.failed.items():
        if name.startswith("Lentur"):
            out |= {z for z in SLABS if (z != "bot") == (one.force.M < 0)}
        elif name.startswith(("Torsi memanjang", "Torsi melintang", "Spasi torsi")):
            out |= {z for z, title in ZONES.items() if name.lower().endswith(title.lower()) or name.endswith(title[:1].lower() + title[1:])}
        else:
            out.add("stirrup")
    return out


# --- usulan --------------------------------------------------------------------------------------------

def _strength(bars: Bars) -> float:
    return bars.count * _bar_area(bars.diameter) / bars.spacing


def _along(zone: RebarZone, cuts: Sequence[CutResult], rules: RebarRules) -> Proposal:
    """Tulangan memanjang yang cukup di semua potongan. Lebar tempatnya bisa berbeda di setiap potongan."""
    mode = MODES[rules.mode]
    spacing, diameter = (rules.web_spacing, rules.web_diameter) if zone in WEBS else (rules.slab_spacing, rules.slab_diameter)
    best: Proposal | None = None
    top: Need | None = None
    for cut in cuts:
        area, length, cause = max(((n.areas[zone][0], n.areas[zone][1], n.force.name) for n in cut.needs if zone in n.areas), default=(0.0, 0.0, ""))
        if area <= 0:
            continue
        chosen = _select_bars(area, length, 1, mode, spacing, diameter)
        need = Need(area, cut.data, cause)
        found = Proposal(Bars(diameter=chosen["D"], spacing=chosen["s"], count=chosen["bundle"]), need,
                         "" if chosen["ok"] else _WORDS.get(chosen["status"], chosen["status"]))
        top = max(top or need, need, key=lambda n: n.amount)
        if best is None or (bool(found.problem), _strength(found.bars)) > (bool(best.problem), _strength(best.bars)):
            best = found
    if best is None:
        return Proposal(_given(spacing, diameter) if mode == BarMode.CHECK else None, None)
    return best._replace(need=top)


def _given(spacing: float, diameter: float, count: int = 1) -> Bars:
    return Bars(diameter=diameter, spacing=spacing, count=count)


def _stirrup(cuts: Sequence[CutResult], rules: RebarRules) -> Proposal:
    """Kaki sesedikit mungkin yang cukup untuk semua kombinasi: geser dibagi semua kaki, torsi hanya di kaki luar."""
    mode = MODES[rules.mode]
    all_needs = [(n, cut.data) for cut in cuts for n in cut.needs]
    longest = min(n.spacing for n, _ in all_needs)
    most = rules.legs if mode == BarMode.CHECK else max(rules.legs, rules.legs_max)
    for legs in range(rules.legs, most + 1):
        q, n, cut = max(((max(n.shear / (_WEBS * legs) + n.torsion, n.least / (_WEBS * legs)), n, c) for n, c in all_needs), key=lambda x: x[0])
        chosen = _select_transverse(q, mode, rules.stirrup_spacing, rules.stirrup_diameter, longest)
        if chosen["ok"]:
            break
    return Proposal(_given(chosen["s"], chosen["D"], legs), Need(q, cut, n.force.name), "" if chosen["ok"] else _WORDS[chosen["status"]])


def _torsion(cuts: Sequence[CutResult], rules: RebarRules) -> Proposal:
    mode = MODES[rules.mode]
    wanted = [(n, cut.data) for cut in cuts for n in cut.needs if n.torsion > 0]
    if not wanted:
        return Proposal(_given(rules.torsion_spacing, rules.torsion_diameter) if mode == BarMode.CHECK else None, None)
    n, cut = max(wanted, key=lambda x: x[0].torsion)
    chosen = _select_transverse(n.torsion, mode, rules.torsion_spacing, rules.torsion_diameter, min(x.spacing for x, _ in wanted))
    return Proposal(_given(chosen["s"], chosen["D"]), Need(n.torsion, cut, n.force.name), "" if chosen["ok"] else _WORDS[chosen["status"]])


def propose(cuts: Sequence[CutResult], rules: RebarRules) -> dict[RebarZone, Proposal]:
    """Tulangan setiap bagian yang cukup untuk semua potongan dan kombinasi itu."""
    across = _torsion(cuts, rules)
    return {**{z: _along(z, cuts, rules) for z in (*SLABS, *WEBS)}, "stirrup": _stirrup(cuts, rules), "at_top": across, "at_bot": across}


# --- seluruh dek ------------------------------------------------------------------------------------------

def twins(blocks: Iterable[Block], same_arms: bool) -> dict[str, tuple[str, ...]]:
    """Segmen yang bertulangan sama dengan setiap segmen, termasuk dirinya."""
    groups: dict[tuple, list[str]] = {}
    for b in blocks:
        paired = same_arms and b.side is not None
        groups.setdefault((b.pier, b.kind, b.index) if paired else (b.name,), []).append(short_name(b.name))
    return {name: tuple(names) for names in groups.values() for name in names}


def set_bars(project: Project, blocks: Iterable[Block], name: str, zone: RebarZone, bars: Bars | None) -> None:
    """Isi tulangan satu bagian di satu segmen dan di lengan pasangannya. ``None``: kembali ke usulan."""
    rules = project.rebar
    for one in twins(blocks, rules.same_arms).get(name, (name,)):
        typed = rules.bars.setdefault(one, {})
        if bars is None:
            typed.pop(zone, None)
        else:
            typed[zone] = bars
        if not typed:
            rules.bars.pop(one)


@dataclass(eq=False)
class RebarDesign:
    """Hasil seluruh dek. Tulangan terpasangnya bisa diganti tanpa menghitung kebutuhannya lagi (:meth:`install`)."""
    blocks: tuple[Block, ...]
    rules: RebarRules
    materials: Materials
    cuts: tuple[CutResult, ...]
    segments: tuple[Segment, ...] = ()

    def segment(self, name: str) -> Segment:
        return next(s for s in self.segments if s.name == name)

    def install(self, rules: RebarRules, report: Callable[[str, int, int], None] | None = None) -> RebarDesign:
        """Hasil yang sama dengan tulangan terpasang menurut ``rules``. Yang tulangannya tidak berubah tidak dicek lagi."""
        inside: dict[str, list[CutResult]] = {}
        for cut in self.cuts:
            inside.setdefault(cut.data.segment, []).append(cut)
        pairs = twins(self.blocks, rules.same_arms)
        proposals: dict[tuple[str, ...], dict[RebarZone, Proposal]] = {}
        segments, cuts = [], []
        for k, b in enumerate(self.blocks):
            name = short_name(b.name)
            here = inside.get(name, [])
            if report:
                report(name, k, len(self.blocks))
            if not here:
                segments.append(Segment(name, b, (), {}, {}, frozenset(), {}))
                continue
            group = pairs[name]
            if group not in proposals:
                proposals[group] = propose([c for other in group for c in inside.get(other, [])], rules)
            typed = rules.bars.get(name, {})
            bars = {z: typed.get(z, p.bars) for z, p in proposals[group].items() if z in typed or p.bars}
            done = []
            for c in here:
                same = c.checked and c.bars == bars
                done.append(c if same else CutResult(c.data, c.needs, bars, verify(c.data, bars, rules, self.materials)))
            cuts += done
            wrong = {z: text for z, one in bars.items() if (text := layout_problem(z, one))}
            segments.append(Segment(name, b, tuple(done), proposals[group], bars, frozenset(typed), wrong))
        order = {c.data.key: c for c in cuts}
        return RebarDesign(self.blocks, rules, self.materials, tuple(order.get(c.data.key, c) for c in self.cuts), tuple(segments))


def compute(cuts: Sequence[CutData], blocks: Sequence[Block], rules: RebarRules, materials: Materials,
            report: Callable[[str, float], None] | None = None) -> RebarDesign:
    """Kebutuhan semua potongan, usulan setiap segmen, dan pengecekannya. ``report``: yang sedang dihitung, dan bagian yang selesai."""
    done = []
    for k, cut in enumerate(cuts):
        if report:
            report(f"Menghitung kebutuhan, sta {cut.station:.1f}".replace(".", ","), _NEEDS * k / len(cuts))
        done.append(CutResult(cut, design(cut, rules, materials)))
    return arrange(RebarDesign(tuple(blocks), rules, materials, tuple(done)), rules, report, _NEEDS)


def arrange(found: RebarDesign, rules: RebarRules, report: Callable[[str, float], None] | None = None, start: float = 0.0) -> RebarDesign:
    """Usulan dan pengecekan menurut ``rules``, dari kebutuhan yang sudah dihitung."""
    return found.install(rules, report and (lambda name, k, n: report(f"Mengecek {name.replace('_', ' ')}", start + (1 - start) * k / n)))


# --- temuan -----------------------------------------------------------------------------------------------

#: Sebab gaya geser besar di atas pier berkolom dua, dan mengapa tulangan tidak menolong.
FRAME = ("Tempat ini di antara kedua dinding pier. Dinding dan deknya bekerja sebagai portal, jadi momen di kepala kedua dinding menjadi pasangan "
         "gaya tegak yang lewat di sini.")


def failures(s: Segment) -> list[tuple[str, CutResult, Check, Checked]]:
    """Syarat yang tidak terpenuhi, yang terparah dulu. Geser yang melewati batas ukuran beton cukup disebut sekali."""
    found = sorted(((name, *rest) for name, rest in s.failed.items()), key=lambda x: -x[2].ratio)
    return [x for x in found if not (x[0] == "Geser" and "Batas atas geser" in s.failed)]


def problems(found: RebarDesign, frames: set[str]) -> list[Issue]:
    """Satu temuan per segmen. ``frames``: ruas di antara dua dinding pier."""
    out = []
    for s in found.segments:
        if s.ok:
            continue
        where, texts = s.name.replace("_", " "), []
        for name, cut, check, one in failures(s):
            texts.append(f"{name[:1].lower()}{name[1:]} {num(check.ratio, 2)} kali yang tersedia di sta {num(cut.data.station, 2)} ({one.force.name})")
        texts += [f"{ZONES[z][:1].lower()}{ZONES[z][1:]} {text}" for z, text in s.layout.items()]
        message = "; ".join(texts) + "."
        if s.too_small:
            message += " Ini batas ukuran beton, jadi tidak bisa diatasi dengan menambah tulangan. Yang menentukan tebal web dan pelatnya."
            if s.block.name in frames:
                message += " " + FRAME
        elif s.typed:
            message += " Tulangannya sebagian diisi sendiri."
        out.append(warning(where, message))
    return out
