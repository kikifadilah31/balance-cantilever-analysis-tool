"""Rangka elastis dari model netral, untuk menaksir perubahan gaya tanpa program analisis.

Yang dihitung: berat sendiri, beton basah, dan prategang di sepanjang construction stage, dengan elemen, tumpuan, dan sambungan yang aktif
di setiap stage. Rangkak, susut, dan pertambahan modulus tidak dihitung, jadi hasilnya dipakai untuk **membandingkan** dua desain;
nilainya sendiri tetap dari program analisis (:mod:`bcat.analysis.estimate`).

Selama construction stage Civil NX memakai modulus dek dari CEB-FIP 2010, yang tergantung jenis agregatnya, bukan modulus
materialnya. Dengan agregat basal f'c 50 MPa menjadi 46.400 MPa, bukan 33.200 MPa. Bagian momen yang dipikul kaki pier
tergantung perbandingan itu.

Satuan kN dan m. Gaya penampang berurutan :data:`~bcat.analysis.forces.COMPONENTS` di titik beratnya, tarik positif, dan momen
positif menarik serat bawah. Seperti di Civil NX, gaya aksialnya searah garis yang menghubungkan titik berat kedua ujung elemen,
jadi di box yang tingginya berubah sebagian gaya aksial mendatar menjadi geser.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from functools import cached_property
from typing import NamedTuple

import numpy as np
import shapely

from bcat.fem.model import BridgeModel, Element, PrismaticSection, Shape, TaperedSection, TimeDependent

_AT, _WEIGHT = np.polynomial.legendre.leggauss(5)
_AT, _WEIGHT = (_AT + 1) / 2, _WEIGHT / 2          # di panjang 0 sampai 1
#: Kekakuan arah yang ditahan. Cukup besar dibanding jembatannya, dan masih teliti dihitung.
_HELD = 1e10
_SLAB = 0.25                      # m; tebal dinding terbesar di hitungan torsi
_STEEP = 0.9                      # elemen yang arahnya setegak ini adalah kolom
#: Koefisien modulus menurut agregatnya, CEB-FIP 2010 Tabel 5.1-6.
_AGGREGATE = {"basalt": 1.2, "quartzite": 1.0, "limestone": 0.9, "sandstone": 0.7}

N, VY, VZ, T, MY, MZ = range(6)


class Load(NamedTuple):
    """Beban di setiap elemen model, dengan ujung akhirnya dianggap bebas."""
    strain: np.ndarray            # [elemen, 6] gerak ujung akhir akibat beban itu
    support: np.ndarray           # [elemen, 6] gaya di ujung awal yang menahannya, sumbu lokal
    inside: np.ndarray            # [elemen, 2, 6] gaya penampang akibat beban itu, di garis elemen


def stage_modulus(time: TimeDependent) -> float:
    """Modulus beton 28 hari di construction stage, MPa (CEB-FIP 2010 Pers. 5.1-20)."""
    return 21_500 * _AGGREGATE[time.aggregate] * (time.mean_strength / 10) ** (1 / 3)


def _cut_width(shape: Shape) -> float:
    """Jumlah lebar kedua web di titik berat."""
    x0, _, x1, _ = shapely.Polygon(shape.outer).bounds
    y = float(shape.properties["cy"])
    return shapely.Polygon(shape.outer, [shape.inner]).intersection(shapely.LineString([(x0 - 1, y), (x1 + 1, y)])).length


def cell(shape: Shape) -> tuple[float, float]:
    """Luas yang dikelilingi garis tengah dinding box, dan kelilingnya."""
    middle = shapely.Polygon(shape.inner).buffer(min(_cut_width(shape) / 2, 2 * _SLAB) / 2, join_style="mitre")
    return middle.area, middle.length


def _tapered(s: TaperedSection) -> np.ndarray:
    """``[titik Gauss, 8]``: luas, luas geser y dan z, torsi, inersia terhadap sumbu mendatar dan tegak, lalu letak titik
    beratnya ke kiri dan ke atas dari garis elemen."""
    ends = []
    for shape in (s.start, s.end):
        g, height = shape.properties, float(np.ptp(shape.outer[:, 1]))
        area, flat, upright = float(g["area"]), float(g["ixx_c"]), float(g["iyy_c"])
        if shape.solid:
            web, side, twist = area * 5 / 6, area * 5 / 6, flat + upright
        else:
            web = _cut_width(shape) * height
            enclosed, around = cell(shape)
            side, twist = max(area - web, area / 4), 4 * enclosed ** 2 * min(_cut_width(shape) / 2, _SLAB) / around
        ends.append((area, side, web, twist, flat ** (1 / 3), upright, float(g["cx"]), float(g["cy"])))
    out = np.array(ends[0]) + _AT[:, None] * (np.array(ends[1]) - np.array(ends[0]))
    out[:, 4] **= 3                                # inersia box mengikuti pangkat tiga tingginya
    return out


def _prismatic(s: PrismaticSection) -> np.ndarray:
    """Seperti :func:`_tapered`, untuk kolom dan pierhead."""
    def inertia(b: float, d: float) -> float:
        hollow = 0.0 if s.wall is None else (b - 2 * s.wall) * (d - 2 * s.wall) ** 3
        return (b * d ** 3 - hollow) / 12

    long, short = max(s.depth, s.width) / 2, min(s.depth, s.width) / 2
    if s.wall is None:
        twist = long * short ** 3 * (16 / 3 - 3.36 * short / long * (1 - short ** 4 / (12 * long ** 4)))
    else:
        twist = 2 * s.wall * ((s.width - s.wall) * (s.depth - s.wall)) ** 2 / (s.width + s.depth - 2 * s.wall)
    row = (s.area, s.area * 5 / 6, s.area * 5 / 6, twist, inertia(s.width, s.depth), inertia(s.depth, s.width), 0.0,
           -s.depth / 2 if s.top else 0.0)
    return np.tile(row, (len(_AT), 1))


def _carry(rest: np.ndarray) -> np.ndarray:
    """``[..., 6, 6]``: gaya penampang sejauh ``rest`` dari ujung akhir, dari gaya di ujung itu menurut kaidah tangan kanan."""
    out = np.zeros((*np.shape(rest), 6, 6))
    out[..., range(6), range(6)] = 1, 1, 1, 1, -1, 1
    out[..., MY, VZ] = out[..., MZ, VY] = rest
    return out


def _shift(x: float, y: float, z: float) -> np.ndarray:
    """Gerak satu titik yang menempel kaku, dari gerak titik induknya. ``x, y, z``: letaknya dari induk itu."""
    out = np.eye(6)
    out[:3, 3:] = [[0, z, -y], [-z, 0, x], [y, -x, 0]]
    return out


class Members:
    """Kekakuan setiap elemen model, dihitung sekali dan dipakai di semua stage. ``staged``: modulus construction stage."""

    def __init__(self, model: BridgeModel, staged: bool = True):
        self.model, self.place = model, {e.id: i for i, e in enumerate(model.elements)}
        self.at = {n.id: np.array([n.x, n.y, n.z]) for n in model.nodes}
        material = {m.id: m for m in model.materials}
        self.length = np.array([model.length(e) for e in model.elements])
        self.axes = np.array([self._axes(e) for e in model.elements])
        kinds = {s.id: _tapered(s) for s in model.sections} | {s.id: _prismatic(s) for s in model.prismatic}
        self.shape = np.array([kinds[e.section] for e in model.elements])                # [elemen, titik Gauss, 8]
        self.gamma = np.array([material[e.material].gamma for e in model.elements])
        #: Titik berat di kedua ujung, ke kiri dan ke atas dari garis elemen: [elemen, 2, 2]
        self.centre = np.array([self._centres(e) for e in model.elements])
        rise = (self.centre[:, 1, 1] - self.centre[:, 0, 1]) / self.length
        self.level = np.tile(np.eye(6), (len(rise), 1, 1))       # dari sumbu elemen ke garis titik beratnya
        self.level[:, N, N] = self.level[:, VZ, VZ] = 1 / np.hypot(1, rise)
        self.level[:, N, VZ], self.level[:, VZ, N] = rise / np.hypot(1, rise), -rise / np.hypot(1, rise)

        aging = {t.material: stage_modulus(t) for t in model.time_dependent} if staged else {}
        modulus = np.array([aging.get(e.material, material[e.material].modulus) * 1000 for e in model.elements])
        shear = modulus / 2 / (1 + np.array([material[e.material].poisson for e in model.elements]))
        area, side, web, twist, flat, upright, left, up = np.moveaxis(self.shape, -1, 0)
        stiff = np.zeros((*area.shape, 6, 6))
        arm = np.stack((np.ones_like(up), -up, -left), axis=-1)
        bend = area[..., None, None] * arm[..., None] * arm[..., None, :]
        bend[..., 1, 1] += flat
        bend[..., 2, 2] += upright
        stiff[..., np.ix_([N, MY, MZ], [N, MY, MZ])[0], [N, MY, MZ]] = bend * modulus[:, None, None, None]
        for k, value in ((VY, side), (VZ, web), (T, twist)):
            stiff[..., k, k] = value * shear[:, None]
        flexible = np.linalg.inv(stiff)
        #: [elemen, titik Gauss, 6, 6]: regangan ujung akhir akibat gaya penampang di titik itu.
        self.pull = np.einsum("g,e,egji,egjk->egik", _WEIGHT, self.length, _carry(self.length[:, None] * (1 - _AT)), flexible)
        free = np.einsum("egij,egjk->eik", self.pull, _carry(self.length[:, None] * (1 - _AT)))
        self.end = np.linalg.inv(free)             # gaya ujung akhir akibat geraknya, ujung awal dijepit
        back = np.tile(np.eye(6), (len(area), 1, 1))
        back[:, 4, 2], back[:, 5, 1] = -self.length, self.length
        self.gather = np.concatenate((-back, np.tile(np.eye(6), (len(area), 1, 1))), axis=1)         # [elemen, 12, 6]
        self.turn = np.zeros((len(area), 12, 12))
        for k in range(4):
            self.turn[:, 3 * k:3 * k + 3, 3 * k:3 * k + 3] = self.axes

    def _axes(self, e: Element) -> np.ndarray:
        """Sumbu lokal: searah elemen, ke kiri, dan ke atas. Untuk kolom sumbu ketiganya searah jembatan."""
        along = self.at[e.end] - self.at[e.start]
        x = along / np.linalg.norm(along)
        if abs(x[2]) > _STEEP:
            z = np.array([math.cos(math.radians(e.angle)), math.sin(math.radians(e.angle)), 0.0])
        else:
            z = np.array([0.0, 0.0, 1.0]) - x[2] * x
            z /= np.linalg.norm(z)
        return np.array([x, np.cross(z, x), z])

    def _centres(self, e: Element) -> list[tuple[float, float]]:
        s = self.model.section(e)
        if isinstance(s, PrismaticSection):
            return [(0.0, -s.depth / 2 if s.top else 0.0)] * 2
        return [(float(g.properties["cx"]), float(g.properties["cy"])) for g in (s.start, s.end)]

    def at_centre(self, line: np.ndarray) -> np.ndarray:
        """Gaya penampang ``[elemen, 2, 6]`` dari garis elemen ke titik beratnya."""
        out = np.array(line, dtype=float)
        out[..., MY] += out[..., N] * self.centre[..., 1]
        out[..., MZ] += out[..., N] * self.centre[..., 0]
        return np.einsum("eij,ekj->eki", self.level, out)

    def at_line(self, forces: np.ndarray) -> np.ndarray:
        """Kebalikan :meth:`at_centre`."""
        out = np.einsum("eji,ekj->eki", self.level, np.asarray(forces, dtype=float))
        out[..., MY] -= out[..., N] * self.centre[..., 1]
        out[..., MZ] -= out[..., N] * self.centre[..., 0]
        return out

    # --- beban ----------------------------------------------------------------------------

    def strained(self, forces: np.ndarray) -> Load:
        """Gaya penampang ``[elemen, 2, 6]`` di titik berat yang sudah ada di elemen, misalnya dari tendonnya sendiri. Yang
        dihitung lalu gaya sekundernya."""
        line = self.at_line(forces)
        along = line[:, None, 0] + _AT[None, :, None] * (line[:, None, 1] - line[:, None, 0])
        zero = np.zeros((len(line), 2, 6))
        return Load(np.einsum("egij,egj->ei", self.pull, along), zero[:, 0], zero)

    def weighed(self, elements: Collection[int]) -> Load:
        """Berat sendiri elemen-elemen itu."""
        chosen = np.array([e.id in elements for e in self.model.elements], dtype=float)
        first, last = (self._area(k) * self.gamma * chosen for k in (0, 1))              # kN/m
        down = -self.axes[..., 2]                  # arah tarikan bumi di sumbu lokal
        rest = 1 - _AT

        def beyond(r: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            """Jumlah berat dan momennya di sebelah luar potongan yang sejauh ``r`` kali panjang dari ujung akhir."""
            size = self.length[:, None] * r
            near = last[:, None] + (first - last)[:, None] * r
            return size * (near + last[:, None]) / 2, size ** 2 * (near + 2 * last[:, None]) / 6

        def section(r: np.ndarray) -> np.ndarray:
            total, moment = beyond(r)
            out = np.zeros((*total.shape, 6))
            out[..., :3] = total[..., None] * down[:, None]
            out[..., MY], out[..., MZ] = moment * down[:, None, 2], moment * down[:, None, 1]
            return out

        inside = section(np.array([1.0, 0.0]))
        support = np.zeros((len(first), 6))
        support[:, :3] = -inside[:, 0, :3]
        support[:, 4], support[:, 5] = inside[:, 0, MY], -inside[:, 0, MZ]               # kaidah tangan kanan
        return Load(np.einsum("egij,egj->ei", self.pull, section(rest)), support, inside)

    def _area(self, end: int) -> np.ndarray:
        def area(s: TaperedSection | PrismaticSection) -> float:
            return s.area if isinstance(s, PrismaticSection) else (s.start, s.end)[end].area
        return np.array([area(self.model.section(e)) for e in self.model.elements])


class _Holder(NamedTuple):
    """Tumpuan atau sambungan: geraknya yang ditahan, dan kekakuannya."""
    group: str
    nodes: tuple[int, ...]
    rows: np.ndarray              # [arah, 6 x node]
    stiffness: np.ndarray         # [arah]


def _holders(model: BridgeModel) -> list[_Holder]:
    def axes(angle: float) -> np.ndarray:
        a = math.radians(angle)
        return np.kron(np.eye(2), [[math.cos(a), math.sin(a), 0], [-math.sin(a), math.cos(a), 0], [0, 0, 1]])

    out = []
    for s in model.supports:
        rows = axes(model.node_axes.get(s.node, 0.0))[list(s.fixed)]
        out.append(_Holder(s.group, (s.node,), rows, np.full(len(rows), _HELD)))
    for p in model.springs:
        out.append(_Holder(p.group, (p.node,), axes(model.node_axes.get(p.node, 0.0)), np.array(p.stiffness, dtype=float)))
    out += [_Holder(p.group, (p.node,), np.eye(6)[2:3], np.array([p.stiffness])) for p in model.props]
    for b in model.bearings:
        rows = axes(b.angle)[[b.longitudinal, b.transverse, True, False, False, False]]
        out.append(_Holder(b.group, (b.bottom, b.top), np.hstack((-rows, rows)), np.full(len(rows), _HELD)))
    for f in model.fixed_links:
        rows = axes(f.angle)
        out.append(_Holder(f.group, (f.start, f.end), np.hstack((-rows, rows)), np.full(6, _HELD)))
    return out


class _Structure:
    """Struktur dengan elemen, tumpuan, dan sambungan kaku yang aktif."""

    def __init__(self, members: Members, active: Sequence[int], links: Mapping[int, int], holders: Mapping[int, _Holder]):
        self.members, self.active = members, np.array(active, dtype=int)
        self.links, self._found = links, dict[int, tuple[int, np.ndarray]]()
        elements = [members.model.elements[i] for i in active]
        pairs = [(self._root(e.start), self._root(e.end)) for e in elements]
        holding = {k: [self._root(n) for n in h.nodes] for k, h in holders.items()}
        known = {root for pair in pairs for root, _ in pair}
        self.first = {node: 6 * k for k, node in enumerate(sorted(known))}
        self.holding = {k: found for k, found in holding.items() if all(root in known for root, _ in found)}
        self.size = 6 * len(known)
        stiffness = np.zeros((self.size, self.size))

        joint = np.zeros((len(pairs), 12, 12))
        for k, (a, b) in enumerate(pairs):
            joint[k, :6, :6], joint[k, 6:, 6:] = a[1], b[1]
        self.dof = np.array([[*range(self.first[a], self.first[a] + 6), *range(self.first[b], self.first[b] + 6)]
                             for (a, _), (b, _) in pairs], dtype=int).reshape(-1, 12)
        #: [elemen, 6, 12]: regangan ujung akhir dari gerak node induknya.
        self.move = np.einsum("eji,ejk,ekl->eil", members.gather[self.active], members.turn[self.active], joint)
        self.fix = np.einsum("ejk,ekl->ejl", members.turn[self.active], joint)
        np.add.at(stiffness, (self.dof[:, :, None], self.dof[:, None, :]),
                  np.einsum("eji,ejk,ekl->eil", self.move, members.end[self.active], self.move))
        self.held: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        for k, found in self.holding.items():
            h = holders[k]
            rows = np.zeros((len(h.rows), self.size))
            for j, (root, moved) in enumerate(found):
                rows[:, self.first[root]:self.first[root] + 6] += h.rows[:, 6 * j:6 * j + 6] @ moved
            stiffness += (rows.T * h.stiffness) @ rows
            self.held[k] = rows, h.stiffness
        # Arah yang belum ditahan apa pun, misalnya putaran node yang hanya disentuh bearing.
        loose = np.abs(np.diag(stiffness)) < 1e-6
        stiffness[loose, loose] = 1.0
        self.inverse = np.linalg.inv(stiffness)

    def _root(self, node: int) -> tuple[int, np.ndarray]:
        """Node yang menggerakkannya lewat sambungan kaku, dan hubungan geraknya."""
        if node not in self._found:
            if node in self.links:
                root, moved = self._root(master := self.links[node])
                at = self.members.at
                self._found[node] = root, _shift(*(at[node] - at[master])) @ moved
            else:
                self._found[node] = node, np.eye(6)
        return self._found[node]

    def solve(self, load: Load, nodal: np.ndarray) -> tuple[np.ndarray, dict[int, np.ndarray]]:
        """``[elemen model, 2, 6]`` gaya penampang di titik berat, dan gaya di setiap tumpuan dan sambungan."""
        m, on = self.members, self.active
        strain = load.strain[on]
        acting = nodal.copy()
        np.add.at(acting, self.dof, np.einsum("eji,ejk,ek->ei", self.move, m.end[on], strain)
                  - np.einsum("eji,ej->ei", self.fix[:, :6], load.support[on]))
        moved = self.inverse @ acting
        end = np.einsum("eij,ej->ei", m.end[on], np.einsum("eij,ej->ei", self.move, moved[self.dof]) - strain)
        out = np.zeros((len(m.length), 2, 6))
        rest = np.stack((m.length[on], np.zeros(len(on))), axis=1)
        out[on] = np.einsum("ekij,ej->eki", _carry(rest), end) + load.inside[on]
        return m.at_centre(out), {k: stiffness * (rows @ moved) for k, (rows, stiffness) in self.held.items()}


class StagedFrame:
    """Satu model di sepanjang construction stage-nya. ``staged=False``: modulus material, seperti untuk beban layan."""

    def __init__(self, model: BridgeModel, staged: bool = True):
        self.model, self.members = model, Members(model, staged)
        self._holders = _holders(model)
        self._structures: dict[tuple, _Structure] = {}

    @cached_property
    def stages(self) -> list[tuple[frozenset[int], frozenset[str]]]:
        """Elemen dan group tumpuan yang aktif di setiap stage. Penyangga hanya menahan tekan, jadi dianggap sudah lepas
        sejak tendon di atasnya ditarik."""
        groups = {g.name: g.elements for g in self.model.groups}
        resting, above, pulled = {p.node: p.group for p in self.model.props}, dict[str, set[int]](), dict[str, set[int]]()
        for e in self.model.elements:
            for node in {e.start, e.end} & resting.keys():
                above.setdefault(resting[node], set()).add(e.id)
        through = {t.name: t.elements for t in self.model.tendons}
        for j in self.model.jacking:
            pulled.setdefault(j.group, set()).update(through[j.tendon])
        elements, held, out = set[int](), set[str](), []
        for s in self.model.stages:
            elements |= {e for name in s.elements for e in groups[name]}
            held = held - set(s.boundaries_off) | set(s.boundaries_on)
            held -= {g for g, on in above.items() if any(on & pulled.get(name, set()) for name in s.loads_on)}
            out.append((frozenset(elements), frozenset(held)))
        return out

    def structure(self, stage: int) -> _Structure:
        if (key := self.stages[stage]) not in self._structures:
            elements, held = key
            links = {s: r.master for r in self.model.rigid_links if r.group in held for s in r.slaves}
            self._structures[key] = _Structure(self.members, [i for i, e in enumerate(self.model.elements) if e.id in elements], links,
                                               {k: h for k, h in enumerate(self._holders) if h.group in held})
        return self._structures[key]

    def run(self, loads: Mapping[int, Load], points: Mapping[int, Sequence[tuple[int, np.ndarray]]] | None = None) -> np.ndarray:
        """``[stage, elemen model, 2, 6]``: gaya di akhir setiap stage, bila ``loads`` bekerja di awal stage-nya. ``points``: gaya
        global di node, yang bekerja bersamanya.

        Tumpuan dan sambungan sementara yang dilepas mengembalikan gaya yang sudah dipikulnya ke struktur yang tersisa."""
        count = len(self.model.elements)
        none = Load(np.zeros((count, 6)), np.zeros((count, 6)), np.zeros((count, 2, 6)))
        out, total = [], np.zeros((count, 2, 6))
        carried, points = dict[int, np.ndarray](), points or {}
        for k, (_, held) in enumerate(self.stages):
            released = {j: f for j, f in carried.items() if self._holders[j].group not in held and np.abs(f).max(initial=0) > 1e-6}
            if k in loads or k in points or released:
                s = self.structure(k)
                nodal = np.zeros(s.size)
                for node, force in points.get(k, ()):
                    root, moved = s._root(node)
                    nodal[s.first[root]:s.first[root] + 6] += moved.T @ force
                for j, force in released.items():
                    h = self._holders[j]
                    for i, node in enumerate(h.nodes):
                        root, moved = s._root(node)
                        if root in s.first:
                            nodal[s.first[root]:s.first[root] + 6] += (h.rows[:, 6 * i:6 * i + 6] @ moved).T @ force
                    del carried[j]
                change, forces = s.solve(loads.get(k, none), nodal)
                total = total + change
                for j, force in forces.items():
                    carried[j] = carried.get(j, 0.0) + force
            out.append(total)
        return np.array(out)

    def weight(self) -> np.ndarray:
        """Berat sendiri dek, bekerja saat elemennya diaktifkan."""
        deck, before, loads = {e.id for e in self.model.elements if isinstance(self.model.section(e), TaperedSection)}, frozenset(), {}
        for k, (elements, _) in enumerate(self.stages):
            if new := (elements - before) & deck:
                loads[k] = self.members.weighed(new)
            before = elements
        return self.run(loads)

    def temporary(self, case: str) -> np.ndarray:
        """Beban titik ``case`` di ujung elemen, seperti beton basah: bekerja sejak groupnya diaktifkan sampai dilepas lagi."""
        groups: dict[str, list[tuple[int, np.ndarray]]] = {}
        for x in self.model.element_loads:
            if x.case == case:
                i = self.members.place[x.element]
                e, end = self.model.elements[i], x.position > 0.5
                moment = x.moment + x.force * (x.position - end) * self.members.length[i]
                force = np.array([0.0, 0.0, -x.force, *(moment * self.members.axes[i, 1])])
                groups.setdefault(x.group, []).append((e.end if end else e.start, force))
        points: dict[int, list[tuple[int, np.ndarray]]] = {}
        for k, s in enumerate(self.model.stages):
            for names, sign in ((s.loads_on, 1), (s.loads_off, -1)):
                if found := [(node, sign * force) for name in names for node, force in groups.get(name, ())]:
                    points.setdefault(k, []).extend(found)
        return self.run({}, points)

    def secondary(self, primary: Mapping[int, np.ndarray]) -> np.ndarray:
        """Gaya sekunder dari gaya tendon ``[elemen model, 2, 6]`` yang mulai bekerja di setiap stage."""
        return self.run({k: self.members.strained(forces) for k, forces in primary.items()})

    def final(self, load: Load) -> np.ndarray:
        """``[elemen model, 2, 6]`` untuk beban di struktur stage terakhir."""
        s = self.structure(len(self.stages) - 1)
        return s.solve(load, np.zeros(s.size))[0]
