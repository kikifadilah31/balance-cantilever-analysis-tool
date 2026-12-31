"""Usulan tendon kantilever otomatis: jumlah pasang di setiap segmen dan letak ductingnya.

Jumlahnya dari momen setiap tahap (:mod:`bcat.segmentation.check`). Untuk setiap jumlah
pasang, :class:`_Demand` mencari pembagian per segmen yang M_kap/M terkecilnya paling besar,
lalu tendonnya sependek mungkin. Yang disarankan jumlah paling sedikit yang memenuhi syarat.

Letaknya mengikuti pola model R07. Pasangan pier table ditumpuk di dalam web. Selebihnya
nomor ganjil di satu sisi web dan genap di sisi lain, yang terpendek paling dekat ke web, hanya
di lebar flens yang diizinkan. Yang tidak cukup di baris pertama masuk baris berikutnya
(:class:`_Split`). Semua diangkur di dekat web. :class:`_Room` memeriksa setiap tempat dengan
lintasan dan titik yang sama seperti cek ducting (:mod:`bcat.tendon.duct_check`).
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import accumulate, islice

import numpy as np

from bcat.fem.superstructure import deck_stations
from bcat.project.model import CantileverTendon, MainPier, Project, segment_index, segment_name
from bcat.segmentation.check import ArmCheck, check_arm
from bcat.segmentation.issues import num
from bcat.segmentation.layout import TOL, Layout, build_layout
from bcat.segmentation.profile import DeckSections, crossfall, web_face
from bcat.tendon.capacity import Joint, duct_depths, stress_issues, tendon_joints
from bcat.tendon.duct_check import STEPS, duct_issues, nearest
from bcat.tendon.plan import Bend, DeckSurface, build_plan, duct_at, keep_stressing, tendon_path

STEEL = 7850.0                    # kg/m3
#: Jarak as ke as ducting yang dicoba lebih dulu bila jaraknya otomatis, m.
PITCH, PITCH_STEP = 0.20, 0.01
#: Baris terdalam paling jauh sebesar ini di bawah baris pertama, m.
DEEPEST = 0.55
#: Pasangan pier table di dalam web: di bawah baris pertama, lalu jarak tumpukannya, m.
ROOT_BELOW, ROOT_STEP = 0.10, 0.50
#: Angkur boleh digeser menjauhi web sebanyak ini × jarak ducting.
SHIFTS = 4
#: Jumlah pasang di bawah dan di atas yang disarankan yang ikut ditampilkan.
AROUND = 2


@dataclass(frozen=True)
class Arrangement:
    """Satu susunan tendon di satu pier."""
    pairs: tuple[int, ...]                        # pasang di SGPT, SG01, ...
    tendons: tuple[CantileverTendon, ...]
    pitch: float                                  # jarak as ke as ducting, m
    weight: float                                 # strand kiri dan kanan, t
    joints: tuple[Joint, ...] = ()                # kosong bila ada tendon yang tidak mendapat tempat
    missing: tuple[str, ...] = ()                 # tendon yang tidak mendapat tempat
    notes: tuple[str, ...] = ()                   # yang menyimpang dari pola
    problems: tuple[str, ...] = ()                # tegangan yang melampaui batas

    @property
    def total(self) -> int:
        return sum(self.pairs)

    @property
    def rows(self) -> int:
        """Baris ducting di pelat atas."""
        return len({t.z for t in self.tendons if segment_index(t.segment)})

    @property
    def fits(self) -> bool:
        return not self.missing

    @property
    def weakest(self) -> Joint | None:
        return min(self.joints, key=lambda j: j.reserve, default=None)


@dataclass
class Proposal:
    trials: list[Arrangement] = field(default_factory=list)       # menurut jumlah pasang
    chosen: Arrangement | None = None             # yang disarankan
    failure: str = ""                             # terisi bila tidak ada yang disarankan
    needs: list[Need] = field(default_factory=list)
    zone: tuple[float, float] | None = None       # y tepi ducting yang diizinkan di pelat atas
    #: Tempat ducting di pelat atas (y, kedalaman): ``places[sisi web][baris]``, dari yang terdekat ke web.
    places: dict[str, list[list[tuple[float, float]]]] = field(default_factory=dict)
    #: Ada baris kedua walaupun baris atas masih punya tempat, dan semua tempat itu hanya cukup tebal
    #: sampai segmen ini. Kosong bila tidak begitu.
    thin: str = ""
    spare: bool = False                           # baris atas punya tempat yang cukup tebal sampai ujung lengan


@dataclass(frozen=True)
class Need:
    """Langkah hitungan di satu potongan, untuk tahap yang perlu tendon paling banyak."""
    name: str
    stage: str
    moment: float
    depth: float                                  # d_p rata-rata
    force: float                                  # gaya yang perlu, kN
    pairs: int                                    # pasang yang perlu melewati potongan ini
    given: int                                    # yang diberikan usulan pada tahap itu


# --- jumlah pasang ----------------------------------------------------------------------

class _Demand:
    """Pasang yang perlu melewati setiap potongan, dan pembagiannya ke ruas angkur.

    Indeks matriksnya [potongan, ruas terakhir yang tendonnya sudah ditarik]."""

    def __init__(self, project: Project, arm: ArmCheck):
        rules, count = project.tendon_rules, len(arm.rows)
        self.count, self.stages = count, arm.stages
        area, inertia, self.ct = (np.array([getattr(r.props, k) for r in arm.rows]) for k in ("area", "inertia", "ct"))
        self.kern = inertia / (area * self.ct)
        self.free = project.limits.tension_limit * 1000 * inertia / self.ct       # momen yang ditahan f_t
        self.pair = 2 * project.tendon_force
        self.moment, self.stage = np.full((count, count), -np.inf), np.zeros((count, count), dtype=int)
        for k, s in enumerate(arm.stages):
            m = np.array(s.moments)
            larger = m > self.moment[:s.last + 1, s.last]
            self.moment[:s.last + 1, s.last][larger], self.stage[:s.last + 1, s.last][larger] = m[larger], k

        # Jumlah pasang paling sedikit dan paling banyak di antara dua ruas mana pun.
        least, most = ([0, rules.root_pairs] + [n] * (count - 1) for n in (rules.pairs_min, rules.pairs_max))
        self.low, self.high = np.cumsum(least, dtype=float), np.cumsum(most, dtype=float)
        ordered = np.triu(np.ones((count + 1, count + 1), dtype=bool), 1)
        self._least = np.where(ordered, self.low[None, :] - self.low[:, None], -np.inf)
        self._most = np.where(ordered, self.high[None, :] - self.high[:, None], np.inf)

    def force(self, reserve: float, depth: np.ndarray) -> np.ndarray:
        """Gaya yang perlu, kN; ``depth`` = d_p rata-rata."""
        lever = self.ct[:, None] - depth + self.kern[:, None]
        need = np.where(np.isfinite(self.moment), reserve * np.maximum(self.moment, 0.0) - self.free[:, None], 0.0)
        return np.where(lever > 0, np.maximum(need, 0.0) / np.maximum(lever, 1e-9), np.inf)

    def pairs(self, reserve: float, depth: np.ndarray) -> np.ndarray:
        return np.ceil(self.force(reserve, depth) / self.pair - 1e-9)

    def divide(self, total: int, reserve: float, depth: np.ndarray) -> tuple[int, ...] | None:
        """``total`` pasang dengan tendon sependek mungkin, atau ``None`` bila syaratnya tidak tercapai.

        ``x[k]`` = jumlah pasang di ``k`` ruas pertama. Semua syaratnya batas selisih dua ``x``, jadi
        nilai terbesar yang memenuhi semuanya bisa dicari dengan mengulang batasnya sampai tetap."""
        need = self._least.copy()
        needed = np.where(np.isfinite(self.moment), self.pairs(reserve, depth), -np.inf)
        need[:-1, 1:] = np.maximum(need[:-1, 1:], needed)
        x = np.minimum(self.high, total)
        while True:
            new = np.minimum(x, (x[None, :] - need).min(axis=1))
            new = np.minimum(new, (new[:, None] + self._most).min(axis=0))
            if new[0] < 0 or new[-1] < total:
                return None
            if (new == x).all():
                return tuple(int(v) for v in np.diff(x))
            x = new

    def best(self, total: int, depth: np.ndarray) -> tuple[int, ...]:
        """Pembagian ``total`` pasang yang M_kap/M terkecilnya paling besar."""
        low, high, found = 0.0, 16.0, self.divide(total, 0.0, depth)
        while high - low > 1e-4:
            middle = (low + high) / 2
            got = self.divide(total, middle, depth)
            low, high, found = (low, middle, found) if got is None else (middle, high, got)
        return found

    def fewest(self, reserve: float, depth: np.ndarray) -> int | None:
        """Jumlah pasang paling sedikit untuk cadangan ini, atau ``None`` bila tidak tercapai."""
        low, high = int(self.low[-1]), int(self.high[-1])
        if self.divide(high, reserve, depth) is None:
            return None
        while low < high:
            middle = (low + high) // 2
            low, high = (middle + 1, high) if self.divide(middle, reserve, depth) is None else (low, middle)
        return low

    def needs(self, pairs: Sequence[int], reserve: float, depth: np.ndarray) -> list[Need]:
        """Di setiap potongan, tahap yang paling mendekati jumlah yang diberikan."""
        force, number = self.force(reserve, depth), self.pairs(reserve, depth)
        given, out = np.concatenate([[0], np.cumsum(pairs)]), []
        for i in range(self.count):
            m = max(range(i, self.count), key=lambda m: number[i, m] - given[m + 1] + given[i])
            out.append(Need(segment_name(i), self.stages[self.stage[i, m]].name, float(self.moment[i, m]),
                            float(depth[i, m]), float(force[i, m]), int(number[i, m]), int(given[m + 1] - given[i])))
        return out


def _mean_depth(depths: np.ndarray, anchors: Sequence[int], fallback: float) -> np.ndarray:
    """d_p rata-rata tendon yang melewati potongan i dan diangkur sampai ruas m, ``[i, m]``."""
    count, anchors = len(depths), np.asarray(anchors, dtype=int)
    steps = np.arange(count)
    active = (anchors >= steps[:, None, None]) & (anchors <= steps[None, :, None])
    number = active.sum(axis=2)
    return np.where(number > 0, (active * depths[:, None, :]).sum(axis=2) / np.maximum(number, 1), fallback)


# --- letak ducting ------------------------------------------------------------------------

Place = tuple[float, float]       # (y, kedalaman)
OTHER = {"outer": "inner", "inner": "outer"}
SIDE_NAME = {"outer": "luar", "inner": "dalam"}


def _margin(points: np.ndarray, rings: Sequence[np.ndarray]) -> np.ndarray:
    """Jarak titik ke muka beton terdekat; negatif bila di luar beton."""
    x0, z0, x1, z1 = np.concatenate([np.hstack([r[:-1], r[1:]]) for r in rings]).T
    dx, dz = x1 - x0, z1 - z0
    px, pz = points[:, 0, None], points[:, 1, None]
    t = np.clip(((px - x0) * dx + (pz - z0) * dz) / np.maximum(dx * dx + dz * dz, 1e-18), 0.0, 1.0)
    distance = np.hypot(px - x0 - t * dx, pz - z0 - t * dz).min(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        crossed = ((z0 > pz) != (z1 > pz)) & (px < x0 + dx * (pz - z0) / dz)
    return np.where(crossed.sum(axis=1) % 2 == 1, distance, -distance)       # lubangnya ikut terhitung


class _Split:
    """Sisi web dan baris setiap tendon, dari yang terpendek.

    Baris atas diisi lebih dulu. Bila tidak cukup, tendon terpendek di sisi itu turun ke baris
    berikutnya: pelat paling tebal di dekat pier, dan tendon panjang tetap paling dangkal. Bila
    semua baris di satu sisi penuh, tendon terpanjangnya pindah ke sisi lain web."""

    def __init__(self, slots: dict[str, list[list[Place]]], sides: Sequence[str | None]):
        self.slots, self.sides = slots, list(sides)              # None = di dalam web
        self.moved: set[int] = set()
        self._start()

    def _start(self) -> None:
        #: Banyaknya tendon terpendek di setiap sisi yang berada di bawah baris ke-r.
        self.below: dict[str, list[int]] = {}
        for side, rows in self.slots.items():
            rest = self.sides.count(side)
            self.below[side] = [rest := max(rest - len(places), 0) for places in rows]

    def _rows(self) -> list[int]:
        count, out = dict.fromkeys(self.slots, 0), []
        for side in self.sides:
            if side is None:
                out.append(-1)
                continue
            out.append(sum(count[side] < n for n in self.below[side]))
            count[side] += 1
        return out

    def places(self) -> list[tuple[str, list[Place]] | None]:
        """Sisi dan tempat yang boleh dipakai setiap tendon; daftarnya kosong bila semua baris penuh."""
        return [None if side is None else (side, self.slots[side][row] if row < len(self.slots[side]) else [])
                for side, row in zip(self.sides, self._rows())]

    def full(self) -> str | None:
        """Sisi yang tendonnya lebih banyak dari tempat di semua barisnya."""
        return next((s for s, n in self.below.items() if (n[-1] if n else self.sides.count(s))), None)

    def lower(self, k: int) -> bool:
        """Tendon ``k`` tidak mendapat tempat: turunkan satu tendon dari barisnya."""
        side = self.sides[k]
        if side is None:                          # di dalam web; baris di pelat tidak menolong
            return False
        below, row = self.below[side], self._rows()[k]
        below[row] += 1
        below[:row] = [max(n, below[row]) for n in below[:row]]
        return True

    def move(self, side: str) -> bool:
        """Pindahkan tendon terpanjang dari ``side`` yang penuh ke sisi lain, bila sisi itu masih menerima."""
        own = [k for k, s in enumerate(self.sides) if s == side]
        if not self.slots[OTHER[side]] or self.moved.intersection(own):
            return False
        self.moved.add(own[-1])
        self.sides[own[-1]] = OTHER[side]
        self._start()
        return True


class _Room:
    """Tempat ducting kantilever satu pier.

    Tendon kiri cerminan kanan dan kedua lengan sama panjang, jadi tempatnya dicari di separuh
    kanan satu lengan. Penampang dan kemiringan dek diperiksa di kedua sisi dan kedua lengan."""

    def __init__(self, project: Project, layout: Layout, pier: MainPier):
        self.project, self.rules = project, project.tendon_rules
        self.duct = project.materials.tendon.duct
        self.need = self.duct + project.ducts.spacing - 1e-6
        self.joints = list(accumulate([pier.end_length, *pier.segments], initial=pier.core_length / 2))
        nodes = np.array([s for s in deck_stations(project, layout) if abs(s - pier.station) <= self.joints[-1] + TOL])
        fine = [np.linspace(a, b, STEPS, endpoint=False) for a, b in zip(nodes, nodes[1:])]
        #: Jarak dari as pier yang diperiksa, sama dengan titik di cek ducting.
        self.at = np.unique(np.round(np.abs(np.concatenate([*fine, nodes[-1:]]) - pier.station), 6))

        sections, found = DeckSections(project, layout), {}
        for s in map(float, nodes):
            for section in (sections.hollow(s, "before"), sections.hollow(s)):     # webnya juga di bagian solid
                near = min(abs(s - pier.station), found.get(id(section), (math.inf,))[0])
                found[id(section)] = near, section, crossfall(project, s)
        #: Penampang yang berbeda: jarak terdekatnya dari as pier, poligonnya, dan kemiringan dek.
        self.sections = sorted(found.values(), key=lambda x: x[0])
        falls = [f / 100 for *_, fall in self.sections for f in fall]
        self._fall = min(falls), max(falls)
        #: Jarak antar-baris terkecil; di dek miring barisnya harus sedikit lebih renggang.
        self.row_need = self.need * math.hypot(1, max(map(abs, self._fall)))
        self.inner = min(web_face(s.inner, self.rules.depth) for _, s, _ in self.sections)
        self.outer = max(web_face(s.outer, self.rules.depth) for _, s, _ in self.sections)
        self.edge = min(float(s.outer[:, 0].max()) for _, s, _ in self.sections)
        self._shapes: dict[tuple[int, float, float, float], np.ndarray] = {}
        self._reach: dict[Place, float] = {}
        self._crowded: list[tuple[int, float]] = []          # (jumlah pasang, jarak) yang sudah pasti tidak muat
        self._others = self._neighbours(layout, pier)

    def _neighbours(self, layout: Layout, pier: MainPier) -> list[tuple[np.ndarray, np.ndarray]]:
        """Tendon atas bentang yang lewat di pelat yang sama, di kedua lengan."""
        out = []
        for t in build_plan(self.project, layout).tendons:
            if t.kind != "top" or t.side != "R":
                continue
            for sign in (-1, 1):
                x = pier.station + sign * self.at
                if (inside := (x >= t.start) & (x <= t.end)).any():
                    out.append(tuple(np.where(inside, duct_at(t, k, x), np.nan) for k in (0, 1)))
        return out

    def _cover(self, places: list[Place]) -> None:
        """Isi ``_reach``: jarak dari as pier tempat selimutnya mulai kurang."""
        new = [p for p in places if p not in self._reach]
        if not new:
            return
        y, z = np.array(new).T
        limit = self.project.ducts.cover + self.project.materials.tendon.duct / 2 - 1e-6
        reach = np.full(len(new), math.inf)
        for near, section, fall in reversed(self.sections):
            for sign, slope in zip((-1, 1), fall):
                points = np.column_stack([sign * y, y * slope / 100 - z])
                reach[_margin(points, (section.outer, section.inner)) < limit] = near
        self._reach.update(zip(new, reach.tolist()))

    def _shape(self, last: int, k: int, duct: float, anchor: float, radius: float) -> np.ndarray:
        """y atau kedalaman (``k``) di sepanjang ``at`` untuk tendon yang diangkur di ruas ``last``."""
        key = last, k, duct, anchor, radius
        if key not in self._shapes:
            a, b = self.joints[last], self.joints[last + 1]
            bend = Bend.between(a, b, anchor - duct, radius)
            self._shapes[key] = np.where(self.at <= b, duct + bend.at(self.at), np.nan)
        return self._shapes[key]

    def _free(self, y: np.ndarray, depth: np.ndarray, placed: list[tuple[np.ndarray, np.ndarray]]) -> int | None:
        """Percobaan ``[n, titik]`` pertama yang cukup jauh dari semua tendon yang sudah dipasang."""
        if not placed:
            return 0
        others = np.array(placed)                            # [tendon, y atau kedalaman, titik]
        coarse = slice(None, None, 5)
        good = self._apart(y[:, None, coarse] - others[:, 0, coarse], depth[:, None, coarse] - others[:, 1, coarse], False)
        # Yang lolos di titik jarang diperiksa di semua titik dan di antaranya, sampai ada yang lolos.
        return next((int(k) for k in np.flatnonzero(good.all(axis=1)) if self._clear(y[k] - others[:, 0], depth[k] - others[:, 1])), None)

    def _clear(self, dy: np.ndarray, dz: np.ndarray) -> bool:
        """Cukup jauh dari semua tendon, juga di antara titik-titiknya. Yang jarak mendatarnya saja sudah cukup di satu sisi tidak dihitung."""
        far = self.need + 1e-9
        near = (dy < far).any(axis=-1) & (dy > -far).any(axis=-1)
        return bool(self._apart(dy[near], dz[near], True).all())

    def _apart(self, dy: np.ndarray, dz: np.ndarray, between: bool) -> np.ndarray:
        """Cukup jauh di semua titik, dan dengan ``between`` juga di antara titik-titiknya."""
        a, b = (dz - dy * fall for fall in self._fall)       # muka dek miring di antara kedua ducting
        gap = np.hypot(dy, np.where(a * b <= 0, 0.0, np.minimum(np.abs(a), np.abs(b))))
        if between:
            for d in (a,) if self._fall[0] == self._fall[1] else (a, b):
                gap = np.fmin(gap, nearest(dy, d)[0])
        return ~(gap < self.need).any(axis=-1)               # NaN: salah satunya tidak sampai di sana

    def zone(self) -> tuple[float, float]:
        """y tepi ducting yang diizinkan, dari as box ke arah ujung flens."""
        r = self.rules
        return (0.0 if r.inner_width is None else max(self.inner - r.inner_width, 0.0),
                self.edge if r.outer_width is None else min(self.outer + r.outer_width, self.edge))

    def _range(self) -> tuple[float, float]:
        """y terkecil dan terbesar untuk as ducting; tendon kiri dan kanan tidak boleh bertemu di as box."""
        low, high = self.zone()
        return max(low + self.duct / 2, self.need / 2) - 1e-6, high - self.duct / 2 + 1e-6

    def problem(self) -> str:
        """Isian jarak yang lebih rapat dari batas ducting."""
        for name, given, need in (("ducting", self.rules.pitch, self.need), ("baris", self.rules.row_pitch, self.row_need)):
            if given is not None and given < need:
                return (f"Jarak antar-{name} {num(given, 3)} m terlalu rapat. Paling kecil "
                        f"{num(math.ceil(round(need * 1000, 2)) / 1000, 3)} m, dari diameter duct dan jarak bersih di "
                        "Batas ducting.")
        return ""

    def slots(self, pitch: float) -> dict[str, list[list[Place]]]:
        """Tempat di setiap sisi web, baris demi baris, dari yang terdekat ke web."""
        r, low, high = self.rules, *self._range()
        row = math.ceil(round(self.row_need * 100, 3)) / 100 if r.row_pitch is None else r.row_pitch
        depths = np.arange(r.depth, r.depth + DEEPEST, row)
        sides = {"outer": np.arange(self.outer + r.web_gap, high, pitch),
                 "inner": np.arange(self.inner - r.web_gap, low, -pitch)}
        out = {side: [[(round(float(y), 3), round(float(z), 3)) for y in ys] for z in depths] for side, ys in sides.items()}
        self._cover([p for rows in out.values() for places in rows for p in places])
        # Baris yang tidak punya tempat sampai ruas pertama tidak dipakai.
        return {side: [places for places in rows if any(map(self.reaches, places))] for side, rows in out.items()}

    def reaches(self, place: Place) -> bool:
        """Selimutnya cukup sampai ruas angkur pertama."""
        return self._reach[place] > self.joints[1] + TOL

    def reach(self, place: Place) -> float:
        """Jarak dari as pier tempat selimutnya mulai kurang; tak hingga bila cukup sampai ujung lengan."""
        return self._reach[place]

    def anchor(self, side: str) -> tuple[float | None, float]:
        """Jarak angkur dari muka web (kosong = di ducting terdekat) dan kedalamannya di satu sisi web."""
        r = self.rules
        return (r.outer_anchor_gap, r.outer_anchor_depth) if side == "outer" else (r.inner_anchor_gap, r.inner_anchor_depth)

    def _tries(self, last: int, side: str, row: list[Place], pitch: float) -> Iterator[tuple[Place, Place, float]]:
        """(ducting, angkur, geseran angkur) di satu baris, menurut urutan yang disukai.

        Angkurnya di letak angkur sisi web itu dan tidak lebih dangkal dari barisnya, jadi belokan
        tendon baris bawah tidak memotong baris di atasnya."""
        first, away, (low, high) = row[0], 1 if side == "outer" else -1, self._range()
        gap, depth = self.anchor(side)
        near = first[0] if gap is None else (self.outer if side == "outer" else self.inner) + away * gap
        depth = depth if first[1] == self.rules.depth else max(depth, first[1])
        for shift in range(SHIFTS):
            anchor = round(near + away * shift * pitch, 3), depth
            if not low <= anchor[0] <= high:
                break
            for duct in row:
                if self._reach[duct] > self.joints[last] + TOL:
                    yield duct, duct if duct == first and gap is None and not shift else anchor, shift * pitch

    def _web_tries(self) -> Iterator[tuple[Place, Place, float]]:
        _, section, _ = self.sections[0]
        depth = round(self.rules.depth + ROOT_BELOW, 3)
        while depth < section.dims.depth / 2:
            y = round((web_face(section.inner, depth) + web_face(section.outer, depth)) / 2, 3)
            self._cover([(y, depth)])
            if self._reach[y, depth] > self.joints[0] + TOL:
                yield (y, depth), (y, depth), 0.0
            depth = round(depth + ROOT_STEP, 3)

    def _fill(self, anchors: Sequence[tuple[int, float]], rows: Sequence[tuple[str, list[Place]] | None],
              pitch: float, whole: bool) -> list[tuple[Place, Place, float] | None]:
        """Tempat setiap tendon di barisnya, dari yang terpendek. Tanpa ``whole``, berhenti di
        tendon pertama yang tidak mendapat tempat."""
        placed, out = list(self._others), []
        for (last, radius), row in zip(anchors, rows):
            if row is None:
                tries = self._web_tries()
            else:
                tries = self._tries(last, *row, pitch) if row[1] else iter(())
            found = None
            while found is None and (group := list(islice(tries, 8))):
                y, depth = (np.array([self._shape(last, k, duct[k], anchor[k], radius) for duct, anchor, _ in group])
                            for k in (0, 1))
                if (k := self._free(y, depth, placed)) is not None:
                    found = group[k]
                    placed.append((y[k], depth[k]))
            out.append(found)
            if found is None and not whole:
                break
        return out

    def place(self, anchors: Sequence[tuple[int, float]], pitch: float,
              whole: bool = True) -> tuple[list[CantileverTendon], list[str], list[str]]:
        """Letak semua tendon. ``anchors`` = (nomor ruas, radius) menurut nomor tendon, dari yang terpendek.
        Hasilnya: tendon yang terpasang, yang tidak mendapat tempat, dan catatan. Tanpa ``whole``,
        daftar yang tidak mendapat tempat hanya berisi satu tendon."""
        odd = self.rules.odd_side
        even = odd if self.rules.anchor_places == 1 else OTHER[odd]
        split = _Split(self.slots(pitch), [None if not last else odd if n % 2 else even
                                            for n, (last, _) in enumerate(anchors, 1)])
        found: list[tuple[Place, Place, float] | None] = []
        while anchors:
            if full := split.full():
                if not split.move(full):
                    break
                continue
            found = self._fill(anchors, split.places(), pitch, whole=False)
            if found[-1] is not None or not split.lower(len(found) - 1):
                break
        if split.full() or None in found:
            found = self._fill(anchors, split.places(), pitch, whole)

        tendons, missing, shifted = [], [], {}
        for k, ((last, radius), place) in enumerate(zip(anchors, found)):
            name = f"T{k + 1:02d}"
            if place is None:
                missing.append(name)
                continue
            duct, anchor, shift = place
            bent = {} if anchor == duct else dict(anchor_y=anchor[0], anchor_z=anchor[1])
            tendons.append(CantileverTendon(segment=segment_name(last), y=duct[0], z=duct[1], radius=radius, **bent))
            if shift:
                shifted.setdefault(num(shift), []).append(name)
        notes = [f"{', '.join(f'T{k + 1:02d}' for k in sorted(split.moved) if split.sides[k] == side)} di sisi "
                 f"{SIDE_NAME[side]} web, karena sisi {SIDE_NAME[OTHER[side]]} penuh"
                 for side in dict.fromkeys(split.sides[k] for k in split.moved)]
        notes += [f"angkur {', '.join(names)} digeser {by} m menjauhi web" for by, names in shifted.items()]
        return tendons, missing, notes

    def pitches(self) -> list[float]:
        """Jarak ducting yang boleh dicoba, dari yang disukai."""
        if self.rules.pitch is not None:
            return [self.rules.pitch]
        tightest = math.ceil(round(self.need / PITCH_STEP, 3))
        return [round(k * PITCH_STEP, 3) for k in range(max(round(PITCH / PITCH_STEP), tightest), tightest - 1, -1)]

    def fit(self, anchors: Sequence[tuple[int, float]]) -> tuple[list[CantileverTendon], list[str], list[str], float]:
        """Susunan dengan jarak ducting paling lebar yang memuat semuanya; bila tidak ada, yang paling rapat."""
        pitches = self.pitches()
        for pitch in pitches:
            tight = pitch == pitches[-1]
            if not tight and any(len(anchors) >= n and pitch >= p for n, p in self._crowded):
                continue
            tendons, missing, notes = self.place(anchors, pitch, whole=tight)
            if not missing:
                break
            self._crowded.append((len(anchors), pitch))
        return tendons, missing, notes, pitch


# --- usulan ---------------------------------------------------------------------------------

def _ready(project: Project, pier: MainPier, layout: Layout) -> str:
    """Yang masih kurang sebelum tendon bisa disusun."""
    if not pier.segments:
        return "Kantilever ini belum dibagi menjadi segmen."
    if project.traveller.weight_kn is None:
        return "Kapasitas atau berat traveller belum diisi."
    return "" if layout.ready else "Tata letak belum benar. Lihat halaman Tata Letak."


def propose(project: Project, pier_id: str) -> Proposal:
    """Usulan tendon kantilever satu pier. Tendon kantilever yang sudah ada tidak berpengaruh."""
    pier, layout = project.main_pier(pier_id), build_layout(project)
    if failure := _ready(project, pier, layout):
        return Proposal(failure=failure)
    unused = {"piers": {"__all__": {"cantilever", "column", "base", "bearings", "bearing_height"}}}
    return _solve(_Case(project.model_dump_json(exclude={"info": True, "durations": True, **unused}), pier_id, project))


@dataclass(frozen=True)
class _Case:
    """Semua masukan yang menentukan usulan; kasus yang sama tidak dihitung dua kali."""
    inputs: str
    pier_id: str
    project: Project = field(compare=False, repr=False)


@lru_cache(maxsize=16)
def _solve(case: _Case) -> Proposal:
    project = case.project
    pier, layout, arm = project.main_pier(case.pier_id), build_layout(project), check_arm(project, case.pier_id)
    if not arm.rows:
        return Proposal(failure=arm.issues[0].message)
    demand, room = _Demand(project, arm), _Room(project, layout, pier)
    if problem := room.problem():
        return Proposal(failure=problem, zone=room.zone())
    starts, goal = [r.s0 for r in arm.rows], project.tendon_rules.reserve
    strand = 2 * STEEL * project.materials.strand.area * 1e-6 * project.materials.tendon.strands / 1000      # t/m
    depth = np.full((demand.count, demand.count), project.tendon_rules.depth)

    def arrange(pairs: tuple[int, ...]) -> Arrangement:
        anchors = [(k, CantileverTendon.model_fields["radius"].default) for k, n in enumerate(pairs) for _ in range(n)]
        tendons, missing, notes, pitch = room.fit(anchors)
        weight = strand * math.fsum(2 * room.joints[k + 1] for k, _ in anchors)
        if missing:
            return Arrangement(pairs, tuple(tendons), pitch, weight, missing=tuple(missing), notes=tuple(notes))
        joints = tendon_joints(project, pier, arm, tendons)
        return Arrangement(pairs, tuple(tendons), pitch, weight, tuple(joints), notes=tuple(notes), problems=tuple(
            f"{i.where}: {i.message}" for i in stress_issues(pier.id, joints, project.limits)))

    def good(a: Arrangement) -> bool:
        return a.fits and not a.problems and a.weakest.reserve >= goal - 1e-6

    # Letak ducting menentukan d_p, dan d_p menentukan jumlahnya; diulang sampai tetap.
    seen: set[tuple[int, ...]] = set()
    while len(seen) < 5:
        total = demand.fewest(goal, depth)
        pairs = demand.best(int(demand.high[-1]) if total is None else total, depth)
        if pairs in seen:
            break
        seen.add(pairs)
        found = arrange(pairs)
        if found.tendons:
            depth = _mean_depth(duct_depths(project, pier, found.tendons, starts),
                                [segment_index(t.segment) for t in found.tendons], project.tendon_rules.depth)

    out, low, high = Proposal(zone=room.zone()), int(demand.low[-1]), int(demand.high[-1])
    crowded = 0
    for n in range(max(low, (high if total is None else total) - AROUND), high + 1):
        trial = arrange(demand.best(n, depth))
        out.trials.append(trial)
        if out.chosen is None and good(trial):
            out.chosen = trial
        crowded = 0 if trial.fits else crowded + 1
        if crowded == AROUND or (out.chosen is not None and n >= out.chosen.total + AROUND):
            break
    if out.trials:
        out.places = {side: [[p for p in row if room.reaches(p)] for row in rows]
                      for side, rows in room.slots((out.chosen or out.trials[-1]).pitch).items()}
    shown = out.chosen or (out.trials[-1] if out.trials else None)
    if shown is not None and (shown.rows > 1 or shown.missing):
        used = {(t.y, t.z) for t in shown.tendons}
        reach = [room.reach(p) for rows in out.places.values() for p in (rows[0] if rows else ()) if p not in used]
        out.spare = math.inf in reach
        if reach and not out.spare:
            out.thin = segment_name(max(k for k, end in enumerate(room.joints[1:]) if k == 0 or end <= max(reach) + TOL))
    if out.chosen is None:
        out.failure = _reason(project, out.trials, total)
    else:
        out.needs = demand.needs(out.chosen.pairs, goal, depth)
    return out


# --- tendon atas bentang yang menghalangi -----------------------------------------------------

@dataclass(frozen=True)
class Blocking:
    """Tendon atas bentang yang membuat baris atas kantilever tidak bisa penuh.

    Tendon kantilever diangkur di dekat web, jadi yang panjang tidak bisa menyeberangi tendon
    bentang yang lewat di antara tempatnya dan web."""
    names: tuple[str, ...]
    y: tuple[float, float]                        # letaknya sekarang
    first: str                                    # segmen pertama yang dilewatinya
    now: int                                      # ducting usulan di baris atas
    then: int                                     # bila tendon bentang itu digeser
    shift: float | None                           # geseran ke arah as box, m; None bila tidak bisa


def _top_rows(project: Project, pier_id: str) -> list[tuple[int, int]]:
    """(bentang, tendon) semua tendon atas di kedua bentang di sebelah pier."""
    at = next(k for k, p in enumerate(project.piers) if p.id == pier_id)
    return [(s, n) for s in (at - 1, at) if 0 <= s < len(project.spans)
            for n, t in enumerate(project.spans[s].tendons) if t.slab == "top"]


def shift_top_tendons(project: Project, pier_id: str, shift: float) -> None:
    """Geser tendon atas bentang di sebelah pier ke arah as box, bersama angkurnya."""
    for s, n in _top_rows(project, pier_id):
        t = project.spans[s].tendons[n]
        t.y = round(t.y - shift, 3)
        t.anchor_y = None if t.anchor_y is None else round(t.anchor_y - shift, 3)


def _on_top(project: Project, found: Proposal) -> int:
    best = found.chosen or found.trials[-1]
    return sum(t.z == project.tendon_rules.depth for t in best.tendons if segment_index(t.segment))


def blocking(project: Project, pier_id: str) -> Blocking | None:
    """Tendon atas bentang yang menghalangi baris atas, dan geseran terkecil yang membebaskannya."""
    rows, found = _top_rows(project, pier_id), propose(project, pier_id)
    if not rows or not found.spare:
        return None
    free = project.model_copy(deep=True)
    for span in free.spans:
        span.tendons = [t for t in span.tendons if t.slab != "top"]
    ideal = propose(free, pier_id)
    if ideal.chosen is None or (then := _on_top(project, ideal)) <= (now := _on_top(project, found)):
        return None

    need = project.materials.tendon.duct + project.ducts.spacing
    inside = min(y for t in ideal.chosen.tendons for y in (t.y, t.anchor[0]))
    spans = [project.spans[s].tendons[n] for s, n in rows]
    ys = [y for t in spans for y in (t.y, t.anchor[0])]
    layout, pier = build_layout(project), project.main_pier(pier_id)
    shift: float | None = math.ceil(round((max(ys) - inside + need) / 0.05, 3)) * 0.05
    if min(ys) - shift < need / 2 - 1e-6:                      # kiri dan kanan akan bertemu di as box
        shift = None
    else:
        shift = round(shift, 2)
        moved = project.model_copy(deep=True)
        shift_top_tendons(moved, pier_id, shift)
        # Yang digeser tidak boleh mendapat temuan baru, misalnya karena pelat di tengah lebih tipis.
        after = propose(moved, pier_id)
        then = _on_top(moved, after) if after.chosen else 0
        if (then <= now
                or _span_findings(moved, layout) - _span_findings(project, layout)):
            shift, then = None, _on_top(project, ideal)
    plan = [t for t in build_plan(project, layout).tendons if t.kind == "top" and t.side == "R"]
    reach = pier.core_length / 2 + pier.end_length + math.fsum(pier.segments)
    near = [t for t in plan if t.start < pier.station + reach and t.end > pier.station - reach]
    if not near:
        return None
    closest = min(max(t.start - pier.station, pier.station - t.end) for t in near)
    joints = list(accumulate([pier.end_length, *pier.segments], initial=pier.core_length / 2))
    first = next((k for k, end in enumerate(joints[1:]) if end > closest + TOL), 0)
    return Blocking(tuple(dict.fromkeys(t.label for t in near)), (min(ys), max(ys)), segment_name(first), now, then, shift)


def _span_findings(project: Project, layout: Layout) -> set[str]:
    """Temuan cek ducting di antara tendon bentang saja."""
    bare = project.model_copy(deep=True)
    for pier in bare.piers:
        if isinstance(pier, MainPier):
            pier.cantilever = []
    plan, sections = build_plan(bare, layout), DeckSections(bare, layout)
    stations = deck_stations(bare, layout)
    surface = DeckSurface(bare, sections, stations)
    paths = {t.name: tendon_path(t, surface) for t in plan.tendons}
    return {i.where for i in duct_issues(bare, sections, plan.tendons, paths, stations)}


def _reason(project: Project, trials: list[Arrangement], total: int | None) -> str:
    """Syarat yang tidak tercapai, dari percobaan yang paling mendekati."""
    rules, fitting = project.tendon_rules, [t for t in trials if t.fits]
    crowded = next((t for t in trials if not t.fits), None)
    if crowded is not None and (total is not None or not fitting):
        ways = [text for text, given in (
            ("perlebar bagian flens untuk ducting", rules.outer_width or rules.inner_width),
            ("rapatkan jarak antar-ducting", rules.pitch), ("rapatkan jarak antar-baris", rules.row_pitch)) if given]
        ways += ["pakai tendon yang lebih besar", "pertebal pelat atas supaya baris berikutnya muat"]
        need = f"Perlu {total} tendon per web, tetapi " if total is not None else ""
        remedy = f"{', '.join(ways[:-1])}, atau {ways[-1]}"
        return (f"{need}{', '.join(crowded.missing)} tidak mendapat tempat di pelat atas dengan jarak "
                f"ducting {num(crowded.pitch)} m. {remedy[0].upper()}{remedy[1:]}.")
    best = max(fitting, key=lambda t: t.weakest.reserve)
    if best.weakest.reserve >= rules.reserve - 1e-6:
        return best.problems[0]
    w = best.weakest
    return (f"Dengan paling banyak {rules.pairs_max} tendon per web di setiap segmen, M_kap/M terbesar "
            f"{num(w.reserve, 2)} (di {w.name} saat {w.stage}), belum mencapai {num(rules.reserve, 2)}. Tambah jumlah "
            "maksimum per segmen, atau pakai tendon yang lebih besar.")


def rearrange(project: Project, pier_id: str) -> list[CantileverTendon]:
    """Susun ulang letak tendon kantilever yang ada. Segmen angkur dan radiusnya tidak berubah."""
    pier, layout = project.main_pier(pier_id), build_layout(project)
    if failure := _ready(project, pier, layout):
        raise ValueError(failure)
    old = sorted(pier.cantilever, key=lambda t: segment_index(t.segment))
    rows = [(segment_index(t.segment), t.radius) for t in old]
    if gone := [segment_name(k) for k, _ in rows if k > len(pier.segments)]:
        raise ValueError(f"{gone[0]} tidak ada di {pier.id}")
    room = _Room(project, layout, pier)
    if problem := room.problem():
        raise ValueError(problem.rstrip("."))
    tendons, missing, _, pitch = room.fit(rows)
    if missing:
        raise ValueError(f"{', '.join(missing)} tidak mendapat tempat dengan jarak ducting {num(pitch)} m; "
                         "letak tendon tidak diubah")
    return keep_stressing(old, tendons)
