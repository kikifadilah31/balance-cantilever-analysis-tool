"""Usulan panjang segmen otomatis untuk satu lengan: berat setiap segmen dibuat seragam.

Untuk setiap jumlah segmen, berat sasarannya dicari dengan iterasi: dari tepi luar SGPT,
panjang setiap segmen ditentukan supaya beratnya sama dengan sasaran, lalu sasarannya
dikoreksi sampai jumlah panjangnya tepat (:func:`_even`). Panjang teoretis itu kemudian
dibulatkan ke kelipatan yang boleh dipakai dengan simpangan berat terkecil (:class:`_Division`).

Syarat wajib: berat basah setiap segmen tidak melebihi kapasitas traveller, panjang di
dalam batas dan sesuai kelipatan, tidak turun ke arah ujung, dan jumlahnya tepat.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import accumulate

from bcat.project.model import MainPier, Project, SegmentRules
from bcat.segmentation.check import ArmSections, volume
from bcat.segmentation.issues import num
from bcat.segmentation.layout import build_layout, planned_arm

TOL = 1e-6
#: Selisih ketidakseragaman yang dianggap setara; di antaranya dipilih segmen paling sedikit.
SAME = 0.01
#: Jumlah segmen yang masih dicoba sesudah yang paling seragam, dan yang hanya ditampilkan
#: karena panjangnya melewati batas maksimum.
BEYOND, BELOW = 3, 3
#: Jarak titik hitung berat untuk mencari panjang teoretis, m.
GRID = 0.5


@dataclass(frozen=True)
class Option:
    lengths: tuple[float, ...]
    weights: tuple[float, ...]    # berat basah, kN
    capacity: float               # kN
    target: float                 # berat sasaran, kN
    simplest: bool = False        # ukuran panjangnya paling sedikit

    @property
    def max_ratio(self) -> float:
        """Berat basah terbesar / kapasitas."""
        return max(self.weights) / self.capacity

    @property
    def heaviest(self) -> int:
        """Nomor segmen terberat, 1 = SG01."""
        return self.weights.index(max(self.weights)) + 1

    @property
    def uneven(self) -> float:
        """Simpangan berat (akar rata-rata kuadrat) terhadap berat sasaran."""
        return math.sqrt(statistics.fmean((w - self.target) ** 2 for w in self.weights)) / self.target

    @property
    def spread(self) -> float:
        """Selisih segmen terberat dan teringan terhadap berat rata-ratanya."""
        return (max(self.weights) - min(self.weights)) / statistics.fmean(self.weights)


@dataclass(frozen=True)
class Trial:
    """Satu jumlah segmen yang dicoba."""
    target: float                 # berat yang sama untuk semua segmen, kN
    ideal: tuple[float, ...]      # panjang teoretis, sebelum batas dan kelipatan, m
    steps: tuple[tuple[float, float], ...]       # iterasinya: (berat sasaran, jumlah panjang)
    option: Option | None = None  # sesudah dibulatkan; None bila tidak ada yang memenuhi syarat

    @property
    def count(self) -> int:
        return len(self.ideal)


@dataclass
class Proposal:
    options: list[Option] = field(default_factory=list)      # yang disarankan di depan
    trials: list[Trial] = field(default_factory=list)        # menurut jumlah segmen
    failure: str = ""                                        # terisi bila options kosong

    @property
    def chosen(self) -> Trial:
        """Percobaan yang menghasilkan usulan pertama."""
        return next(t for t in self.trials if t.option and len(t.option.lengths) == len(self.options[0].lengths))


Weight = Callable[[int, float, float], float]                # (nomor, awal dari SG01, panjang) -> kN
Cost = tuple[float, float]


def _even(n: int, total: float, weight: Weight) -> Trial:
    """Berat sasaran dan panjang teoretis ``n`` segmen yang beratnya sama dan jumlahnya ``total``."""
    target = math.fsum(weight(i + 1, i * total / n, total / n) for i in range(n)) / n
    steps, lengths = [], []
    for _ in range(40):
        at, lengths = 0.0, []
        for i in range(1, n + 1):
            length = lengths[-1] if lengths else total / n
            for _ in range(40):
                last, length = length, max(length * target / weight(i, min(at, total), length), 0.01)
                if abs(length - last) < 1e-5:
                    break
            lengths.append(length)
            at += length
        steps.append((target, at))
        if abs(at - total) < 5e-4:
            break
        target *= total / at
    return Trial(target, tuple(lengths), tuple(steps))


class _Division:
    """Membagi ``goal`` langkah menjadi ``n`` segmen ``lo``-``hi`` langkah yang tidak memendek,
    dengan jumlah kuadrat simpangan berat terhadap ``target`` paling kecil."""

    def __init__(self, n: int, goal: int, lo: int, hi: int, weigh: Callable[[int, int, int], float],
                 capacity: float, target: float):
        self.n, self.goal, self.lo, self.hi = n, goal, lo, hi
        self.weigh, self.capacity, self.target = weigh, capacity, target
        self._rest: dict[tuple[int, int, int], float] = {}
        self._sizes: dict[tuple[int, int, int], tuple[Cost, int]] = {}

    def cost(self, i: int, at: int, k: int) -> float:
        w = self.weigh(i, at, k)
        return math.inf if w > self.capacity * (1 + 1e-9) else (w - self.target) ** 2

    def _closed(self, i: int, at: int, last: int) -> float | None:
        """Biaya bila sudah pasti: selesai, atau sisanya tidak bisa dibagi. ``None`` bila perlu dicari."""
        left, room = self.n - i + 1, self.goal - at
        if left == 0:
            return 0.0 if room == 0 else math.inf
        return None if left * last <= room <= left * self.hi else math.inf

    def rest(self, i: int, at: int, last: int) -> float:
        """Biaya terkecil segmen ``i`` sampai terakhir, bila panjangnya paling sedikit ``last``."""
        closed = self._closed(i, at, last)
        if closed is not None:
            return closed
        key = i, at, last
        if key not in self._rest:
            here = self.rest(i + 1, at + last, last)
            if here < math.inf:
                here += self.cost(i, at, last)
            self._rest[key] = min(here, self.rest(i, at, last + 1))
        return self._rest[key]

    def best(self) -> tuple[int, ...] | None:
        """Susunan dengan biaya terkecil, atau ``None`` bila tidak ada yang memenuhi syarat."""
        if self.rest(1, 0, self.lo) == math.inf:
            return None
        path, at, last = [], 0, self.lo
        for i in range(1, self.n + 1):
            # Biaya sisanya naik begitu ``last`` melewati panjang terbaik untuk segmen ini.
            here = self.rest(i, at, last)
            while self.rest(i, at, last + 1) == here:
                last += 1
            path.append(last)
            at += last
        return tuple(path)

    def _fewest(self, i: int, at: int, last: int) -> tuple[Cost, int]:
        """(jumlah pergantian ukuran, biaya) terkecil dan panjang segmen ``i``-nya, minimal ``last``."""
        closed = self._closed(i, at, last)
        if closed is not None:
            return (closed, closed), 0
        key = i, at, last
        if key not in self._sizes:
            self._sizes[key] = min((self._keep(i, at, last), last), self._fewest(i, at, last + 1))
        return self._sizes[key]

    def _keep(self, i: int, at: int, k: int) -> Cost:
        """Seperti :meth:`_fewest`, bila segmen ``i`` sepanjang ``k``."""
        here = self.cost(i, at, k)
        if here == math.inf or self.rest(i + 1, at + k, k) == math.inf:
            return math.inf, math.inf
        if i == self.n:
            return 0, here
        same = self._keep(i + 1, at + k, k) if self._closed(i + 1, at + k, k) is None else (math.inf, math.inf)
        other = self._fewest(i + 1, at + k, k + 1)[0]
        changes, cost = min(same, (other[0] + 1, other[1]))
        return changes, cost + here

    def simplest(self) -> tuple[int, ...]:
        """Susunan dengan ukuran paling sedikit; di antaranya, yang beratnya paling merata."""
        path, at = [], 0
        (changes, _), k = self._fewest(1, 0, self.lo)
        while True:
            path.append(k)
            at += k
            if len(path) == self.n:
                return tuple(path)
            i = len(path) + 1
            same = self._keep(i, at, k) if self._closed(i, at, k) is None else (math.inf, math.inf)
            other, following = self._fewest(i, at, k + 1)
            if (other[0] + 1, other[1]) < same:
                k = following


def search(total: float, weight: Weight, capacity: float, rules: SegmentRules) -> Proposal:
    """Cari susunan yang beratnya paling seragam sepanjang ``total``.

    Jumlah segmen dicoba dari yang paling sedikit sampai menambah segmen tidak lagi membuat
    beratnya lebih seragam. Usulan pertama: yang paling seragam; bila beberapa setara, yang
    segmennya paling sedikit. Sesudahnya: susunan dengan ukuran panjang paling sedikit untuk
    jumlah segmen yang sama, lalu jumlah segmen lain."""
    step = rules.length_step
    lo = math.ceil(rules.length_min / step - TOL)
    hi = math.floor(rules.length_max / step + TOL)
    goal = round(total / step)
    if abs(goal * step - total) > TOL:
        return Proposal(failure=f"Panjang {num(total)} m bukan kelipatan {num(step)} m.")
    if hi < lo:
        return Proposal(failure=f"Tidak ada kelipatan {num(step)} m di antara {num(rules.length_min)} "
                                f"dan {num(rules.length_max)} m.")
    counts = [n for n in range(max(1, math.ceil(goal / hi)), goal // lo + 1)] if goal > 0 else []
    if not counts:
        return Proposal(failure=f"Panjang {num(total)} m tidak bisa dibagi menjadi segmen "
                                f"{num(lo * step)}–{num(hi * step)} m.")

    @lru_cache(maxsize=None)
    def weigh(i: int, at: int, k: int) -> float:
        return weight(i, at * step, k * step)

    coarse = max(1, round(GRID / step))

    def smooth(i: int, at: float, length: float) -> float:
        """Berat untuk panjang sembarang, linier di antara titik hitung setiap ``GRID``."""
        u, v = at / step / coarse, length / step / coarse
        a, k = min(int(u), max(0, goal // coarse - 1)), max(1, int(v))
        near, far = (weigh(i, x * coarse, k * coarse) * (k + 1 - v) + weigh(i, x * coarse, (k + 1) * coarse) * (v - k)
                     for x in (a, a + 1))
        return max(near * (a + 1 - u) + far * (u - a), 1e-9)

    def option(path: tuple[int, ...], target: float) -> Option:
        starts = accumulate(path, initial=0)
        return Option(tuple(round(k * step, 9) for k in path),
                      tuple(weigh(i, at, k) for i, (at, k) in enumerate(zip(starts, path), 1)), capacity, target)

    trials, best = [], None
    for n in counts:
        if best is not None and n > best.count + BEYOND:
            break
        trial = _even(n, total, smooth)
        path = _Division(n, goal, lo, hi, weigh, capacity, trial.target).best()
        if path is not None:
            trial = replace(trial, option=option(path, trial.target))
            if best is None or trial.option.uneven < best.option.uneven:
                best = trial
        trials.append(trial)
    if best is None:
        return Proposal(failure=_reason(goal, lo, hi, step, lambda i, at, k: weigh(i, at, k) / capacity, capacity))

    found = [t for t in trials if t.option]
    chosen = next(t for t in found if t.option.uneven <= best.option.uneven + SAME)
    simple = option(_Division(chosen.count, goal, lo, hi, weigh, capacity, chosen.target).simplest(), chosen.target)
    simple, first = replace(simple, simplest=True), chosen.option
    options = [replace(first, simplest=True)] if simple.lengths == first.lengths else [first, simple]
    options += [t.option for t in found if t is not chosen]
    fewer = [_even(n, total, smooth) for n in range(max(1, counts[0] - BELOW), counts[0])]
    return Proposal(options, [t for t in fewer if t.target <= capacity] + trials)


def _reason(goal: int, lo: int, hi: int, step: float, ratio, capacity: float) -> str:
    """Segmen dan syarat yang menghentikan pencarian."""
    def closes(rest: int, k: int) -> bool:
        """Sisa ``rest`` bisa dibagi habis tanpa segmen yang lebih pendek dari ``k``."""
        return rest == 0 or math.ceil(rest / hi) <= rest // k

    states, heavy, i = {(0, lo)}, [], 0                      # (panjang terisi, ukuran terkecil berikutnya)
    while states:
        i += 1
        following = set()
        for at, last in states:
            for k in range(last, min(hi, goal - at) + 1):
                if not closes(goal - at - k, k):
                    continue
                if ratio(i, at, k) <= 1 + 1e-9:
                    following.add((at + k, k))
                else:
                    heavy.append((ratio(i, at, k), i, at, k))
        states = following
    if not heavy:
        return (f"Tidak ada susunan yang jumlahnya tepat {num(goal * step)} m tanpa segmen "
                f"yang memendek ke arah ujung.")
    r, i, at, k = min(heavy)
    return (f"Kapasitas traveller {num(capacity, 1)} kN terlampaui di setiap susunan. Yang paling "
            f"dekat memenuhi: SG{i:02d} sepanjang {num(k * step)} m, mulai {num(at * step)} m dari "
            f"tepi luar SGPT, beratnya {num(r * capacity, 1)} kN.")


def available_length(project: Project, pier_id: str) -> float | None:
    """Panjang kantilever menurut Tata Letak yang harus diisi segmen di satu lengan, atau
    ``None`` bila data bentangnya belum cukup."""
    if not build_layout(project).spans:
        return None
    pier = project.main_pier(pier_id)
    arm = planned_arm(project, project.piers.index(pier))
    return None if arm is None else arm - pier.root_length


def propose(project: Project, pier_id: str, total: float | None = None) -> Proposal:
    """Usulan segmen untuk satu pier. ``total`` = panjang SG01 sampai segmen terakhir."""
    pier: MainPier = project.main_pier(pier_id)
    capacity = project.traveller.capacity_kn
    if capacity is None:
        return Proposal(failure="Kapasitas traveller belum diisi.")
    if total is None:
        total = available_length(project, pier_id)
        if total is None:
            return Proposal(failure="Panjang lengan belum diketahui. Isi panjang lengannya di Tata Letak, atau "
                                    "isi closure bentang utama dengan angka, bukan sebagai sisa.")
    if total <= 0:
        return Proposal(failure=f"Tidak ada ruang untuk segmen: tersisa {num(total)} m.")
    inputs = (total, capacity, project.rules.model_dump_json(), project.section.model_dump_json(),
              pier.model_dump_json(include={"station", "core_length", "end_length", "profile", "point_loads"}),
              *(c.model_dump_json() for c in project.alignment.crossfall))
    return _solve(_Case(inputs, project, pier))


@dataclass(frozen=True)
class _Case:
    """Semua masukan yang menentukan usulan; kasus yang sama tidak dihitung dua kali."""
    inputs: tuple[float | str, ...]               # panjang total dan kapasitas di depan
    project: Project = field(compare=False, repr=False)
    pier: MainPier = field(compare=False, repr=False)


@lru_cache(maxsize=32)
def _solve(case: _Case) -> Proposal:
    project, pier = case.project, case.pier
    total, capacity, *_ = case.inputs
    rules, root = project.rules, pier.root_length
    sections = ArmSections(project, pier, arm_length=root + total)
    extra: dict[int, float] = {}
    for load in pier.point_loads:
        extra[load.segment] = extra.get(load.segment, 0.0) + load.weight

    def weight(index: int, start: float, length: float) -> float:
        seg = sections.segment(index, root + start, length)
        vol = volume(seg.start.area, seg.middle_area, seg.end.area, length, rules.volume)
        return rules.gamma_wet * vol + extra.get(index, 0.0)

    return search(total, weight, capacity, rules)
