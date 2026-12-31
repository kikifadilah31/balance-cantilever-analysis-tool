"""Model netral: isi model jembatan tanpa istilah software analisis mana pun.

Satuan kN, m, dan MPa. Setiap software mendapat satu adaptor yang membaca model ini
(PRD bagian 7).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import cached_property
from typing import Literal

import numpy as np

from bcat.box.box_girder_logic import BoxGirderParams
from bcat.box.psc_1cell import PSCBox1Cell
from bcat.box.section_properties import polygon_geometric_properties
from bcat.stages.plan import Event

#: Isian yang ditambahkan sesudah ada hasil analisis tersimpan; lihat :func:`bcat.analysis.forces.fingerprint`.
LATER = {"later": True}


@dataclass(frozen=True)
class Node:
    id: int
    x: float
    y: float
    z: float
    station: float


@dataclass(frozen=True, eq=False)
class Shape:
    """Penampang box di satu ujung elemen; x = 0 dan y = 0 di as muka atas dek."""
    outer: np.ndarray             # tertutup
    inner: np.ndarray             # tanpa titik bila solid

    @property
    def solid(self) -> bool:
        return not len(self.inner)

    @cached_property
    def properties(self) -> dict:
        return polygon_geometric_properties(self.outer, self.inner)

    @property
    def area(self) -> float:
        return float(self.properties["area"])

    @property
    def notional_size(self) -> float:
        """h = 2A/u; keliling dalam dihitung setengah karena rongga box hampir tertutup."""
        g = self.properties
        return 2 * self.area / (float(g["perim_out"]) + float(g["perim_in"]) / 2)


@dataclass(frozen=True, eq=False)
class TaperedSection:
    id: int
    name: str
    start: Shape
    end: Shape


@dataclass(frozen=True)
class PrismaticSection:
    """Persegi panjang, pejal atau berongga. ``depth`` searah jembatan untuk kolom, tegak untuk
    pierhead."""
    id: int
    name: str
    depth: float
    width: float
    wall: float | None = None     # tebal dinding; kosong = pejal
    top: bool = False             # garis elemen di tengah sisi atas, bukan di titik berat

    @property
    def area(self) -> float:
        hole = 0.0 if self.wall is None else (self.depth - 2 * self.wall) * (self.width - 2 * self.wall)
        return self.depth * self.width - hole


@dataclass(frozen=True)
class Material:
    id: int
    name: str
    kind: Literal["concrete", "strand"]
    modulus: float                # MPa
    poisson: float
    alpha: float                  # per derajat C
    gamma: float                  # kN/m3


@dataclass(frozen=True)
class TimeDependent:
    """Rangkak, susut, dan perkembangan kuat tekan satu material beton."""
    material: int
    code: Literal["CEB-FIP 2010"]
    fc: float                     # MPa
    humidity: float               # %
    drying_age: float             # hari
    cement: str
    aggregate: str

    @property
    def mean_strength(self) -> float:
        return self.fc + 8.0      # CEB-FIP 2010: f_cm = f_ck + 8 MPa


@dataclass(frozen=True)
class Element:
    id: int
    start: int                    # nomor node
    end: int
    section: int
    material: int
    notional_size: float | None = None            # m, rata-rata kedua ujung; hanya dek
    angle: float = 0.0            # derajat, putaran penampang elemen tegak dari sumbu X ke arah jembatan


@dataclass(frozen=True)
class Group:
    name: str
    nodes: tuple[int, ...]
    elements: tuple[int, ...]


# --- tumpuan dan sambungan ------------------------------------------------------------
# Enam arah selalu berurutan: memanjang, melintang, tegak, lalu putaran terhadap ketiganya.
# Untuk node yang ada di ``node_axes``, arahnya menurut sumbu lokal itu.

@dataclass(frozen=True)
class Support:
    node: int
    fixed: tuple[bool, ...]
    group: str


@dataclass(frozen=True)
class PointSpring:
    node: int
    stiffness: tuple[float, ...]  # kN/m dan kNm/rad
    group: str


@dataclass(frozen=True)
class CompressionSpring:
    """Pegas di bawah node yang hanya menahan gerak turun."""
    node: int
    stiffness: float              # kN/m
    group: str


@dataclass(frozen=True)
class RigidLink:
    master: int
    slaves: tuple[int, ...]
    group: str


@dataclass(frozen=True)
class BearingLink:
    """Bearing dari node bawah ke node atas. Arah yang tidak ditahan bebas."""
    bottom: int
    top: int
    angle: float                  # derajat, arah memanjang bearing dari sumbu X
    longitudinal: bool            # ditahan
    transverse: bool
    group: str


@dataclass(frozen=True)
class FixedLink:
    """Sambungan kaku yang bisa dilepas, untuk fiksasi sementara."""
    start: int
    end: int
    angle: float
    group: str


# --- beban dan tendon -----------------------------------------------------------------

@dataclass(frozen=True)
class LoadCase:
    name: str
    #: ``construction``: beban sementara di construction stage; ``erection``: beban tetap yang dipasang di satu stage. Hasil
    #: keduanya terpisah dari berat sendiri. ``superimposed``: beban tetap di model tanpa stage; ``temporary``: beban statik saat konstruksi.
    kind: Literal["dead", "prestress", "construction", "erection", "superimposed", "live", "wind", "wind_live", "temperature",
                  "gradient", "settlement", "temporary"]
    description: str = ""

    @property
    def separate(self) -> bool:
        """Hasilnya dilaporkan sendiri di construction stage, tidak digabung dengan berat sendiri."""
        return self.kind in ("construction", "erection")

    @property
    def staged(self) -> bool:
        """Bekerja di construction stage, jadi bukan beban statik di luarnya."""
        return self.separate or self.kind in ("dead", "prestress")


@dataclass(frozen=True)
class SelfWeight:
    case: str
    group: str                    # group beban


@dataclass(frozen=True)
class ElementLoad:
    """Gaya ke bawah dan momen di satu titik elemen dek.

    Momen terhadap sumbu y lokal menurut kaidah tangan kanan: positif bila bebannya berada
    di depan titik itu ke arah stasiun naik.
    """
    case: str
    group: str
    element: int
    position: float               # 0 = node awal, 1 = node akhir
    force: float                  # kN
    moment: float = 0.0           # kNm


#: Arah beban di elemen dek: tegak global positif ke atas, searah elemen positif ke stasiun naik,
#: dan tegak lurus elemen positif ke kiri bila melihat ke stasiun naik.
#: Memanjang dan melintang mengikuti elemen; ``global_y`` tetap searah sumbu Y model walaupun deknya melengkung.
Direction = Literal["vertical", "longitudinal", "transverse", "global_y"]


@dataclass(frozen=True)
class LineLoad:
    """Beban garis di elemen dek dari ``start`` sampai ``end`` (0 = node awal, 1 = node akhir).

    ``arm``: lengan dari garis elemen, positif ke kiri untuk ``y`` dan ke atas untuk ``z``.
    Besar dan lengannya tetap, kecuali nilai di ujung akhirnya (``value_end``, ``arm_end``) diisi.
    """
    case: str
    element: int
    direction: Direction
    value: float                  # kN/m
    axis: Literal["y", "z"] = "z"
    arm: float = 0.0              # m
    start: float = 0.0
    end: float = 1.0
    value_end: float | None = None
    arm_end: float | None = None
    group: str = field(default="", metadata=LATER)      # group beban; kosong = di luar construction stage

    @property
    def values(self) -> tuple[float, float]:
        return self.value, self.value if self.value_end is None else self.value_end

    @property
    def arms(self) -> tuple[float, float]:
        return self.arm, self.arm if self.arm_end is None else self.arm_end


@dataclass(frozen=True)
class PointForce:
    """Gaya terpusat di elemen dek; arah dan lengannya seperti :class:`LineLoad`.

    ``ahead``: jarak gayanya di depan titik itu ke arah stasiun naik, untuk beban di segmen yang belum ada di model.
    Untuk gaya searah Y global: jaraknya menurut sumbu X global."""
    case: str
    element: int
    position: float               # 0 = node awal, 1 = node akhir
    direction: Direction
    value: float                  # kN
    axis: Literal["y", "z"] = "z"
    arm: float = 0.0              # m
    ahead: float = 0.0            # m

    @property
    def moment(self) -> float:
        """kNm menurut kaidah tangan kanan, akibat ``ahead``: terhadap sumbu y lokal untuk gaya tegak, dan sumbu z untuk
        gaya mendatar yang melintang."""
        return self.value * self.ahead * (-1 if self.direction == "vertical" else 1)


@dataclass(frozen=True)
class ElementTemperature:
    """Perubahan temperatur seluruh penampang satu elemen."""
    case: str
    element: int
    change: float                 # derajat C, positif = lebih panas


@dataclass(frozen=True)
class HeatStrip:
    """Lapis datar penampang yang temperaturnya berubah linier. Kedalaman dari muka atas."""
    top: float                    # m
    bottom: float
    at_top: float                 # derajat C
    at_bottom: float
    width: float                  # lebar beton di lapis ini, m


@dataclass(frozen=True)
class TemperatureGradient:
    case: str
    element: int
    strips: tuple[HeatStrip, ...]


@dataclass(frozen=True)
class Settlement:
    """Penurunan tumpuan jepit di satu node."""
    case: str
    node: int
    down: float                   # m


@dataclass(frozen=True)
class NodeForce:
    """Gaya tegak di satu node."""
    case: str
    node: int
    vertical: float               # kN, positif ke atas


@dataclass(frozen=True)
class SpectrumFunction:
    name: str
    points: tuple[tuple[float, float], ...]       # periode (detik) dan percepatan (g)


@dataclass(frozen=True)
class SpectrumCase:
    name: str
    function: str                 # nama fungsi spektrumnya
    angle: float = 0.0            # derajat dari sumbu X, arah gempa mendatar
    vertical: bool = False


@dataclass(frozen=True)
class ResponseSpectrum:
    """Analisis respons spektra. Massa struktur sendiri selalu ikut."""
    functions: tuple[SpectrumFunction, ...]
    damping: float
    modes: int
    cases: tuple[SpectrumCase, ...]
    masses: tuple[tuple[str, float], ...] = ()    # load case tegak yang dijadikan massa, dan faktornya


@dataclass(frozen=True)
class CombinationTerm:
    """``stage``: hasil construction stage, misalnya ``Dead Load``. ``combination``: kombinasi lain di daftar yang sama."""
    source: Literal["static", "stage", "spectrum", "combination"]
    name: str
    factor: float


@dataclass(frozen=True)
class Combination:
    name: str
    description: str
    terms: tuple[CombinationTerm, ...]
    lists: tuple[Literal["general", "concrete"], ...]            # daftar kombinasi tempatnya ditulis


@dataclass(frozen=True)
class TendonProperty:
    """Tendon pascatarik yang digrouting, di dalam beton."""
    name: str
    material: int
    area: float                   # m2
    duct: float                   # diameter, m
    fpu: float                    # MPa
    fpy: float
    relaxation: float             # % pada 1.000 jam
    friction: float               # per rad
    wobble: float                 # per m
    anchor_slip: float            # m, setiap ujung


@dataclass(frozen=True, eq=False)
class Tendon:
    """``points``: x sepanjang garis elemen dari ujung awal, y dan z terhadap garis itu.
    Garisnya di muka atas dek di as box."""
    name: str
    property: str
    elements: tuple[int, ...]
    points: np.ndarray


@dataclass(frozen=True)
class Jacking:
    """Tegangan yang ditarik di satu tendon, di kedua ujungnya atau di salah satunya."""
    case: str
    group: str
    tendon: str
    stress: float                 # MPa
    where: Literal["both", "start", "end"] = field(default="both", metadata=LATER)     # start = ujung pertama lintasannya


# --- construction stage -----------------------------------------------------------------

@dataclass(frozen=True)
class ConstructionStage:
    """Yang diaktifkan dan dilepas di awal satu stage. ``events`` menyebut pekerjaannya."""
    name: str
    duration: float               # hari
    events: tuple[Event, ...] = ()
    elements: tuple[str, ...] = ()                # group struktur
    boundaries_on: tuple[str, ...] = ()
    boundaries_off: tuple[str, ...] = ()
    loads_on: tuple[str, ...] = ()
    loads_off: tuple[str, ...] = ()
    age: float = 0.0              # umur elemen saat diaktifkan, hari


@dataclass
class BridgeModel:
    base: BoxGirderParams | PSCBox1Cell           # menentukan arti setiap titik penampang
    nodes: list[Node] = field(default_factory=list)
    elements: list[Element] = field(default_factory=list)
    sections: list[TaperedSection] = field(default_factory=list)
    prismatic: list[PrismaticSection] = field(default_factory=list)
    materials: list[Material] = field(default_factory=list)
    time_dependent: list[TimeDependent] = field(default_factory=list)
    groups: list[Group] = field(default_factory=list)
    boundary_groups: list[str] = field(default_factory=list)
    supports: list[Support] = field(default_factory=list)
    springs: list[PointSpring] = field(default_factory=list)
    props: list[CompressionSpring] = field(default_factory=list)
    rigid_links: list[RigidLink] = field(default_factory=list)
    bearings: list[BearingLink] = field(default_factory=list)
    fixed_links: list[FixedLink] = field(default_factory=list)
    node_axes: dict[int, float] = field(default_factory=dict)      # derajat dari sumbu X
    load_groups: list[str] = field(default_factory=list)
    load_cases: list[LoadCase] = field(default_factory=list)
    self_weight: list[SelfWeight] = field(default_factory=list)
    element_loads: list[ElementLoad] = field(default_factory=list)
    line_loads: list[LineLoad] = field(default_factory=list)       # yang di luar stage tanpa group beban
    point_forces: list[PointForce] = field(default_factory=list)
    temperatures: list[ElementTemperature] = field(default_factory=list)
    gradients: list[TemperatureGradient] = field(default_factory=list)
    settlements: list[Settlement] = field(default_factory=list)
    node_forces: list[NodeForce] = field(default_factory=list)
    spectrum: ResponseSpectrum | None = None
    combinations: list[Combination] = field(default_factory=list)  # yang dirujuk selalu lebih dulu
    tendon_properties: list[TendonProperty] = field(default_factory=list)
    tendons: list[Tendon] = field(default_factory=list)
    jacking: list[Jacking] = field(default_factory=list)
    stages: list[ConstructionStage] = field(default_factory=list)

    @cached_property
    def _by_id(self) -> tuple[dict[int, Node], dict[int, TaperedSection | PrismaticSection],
                              dict[int, Material]]:
        return ({n.id: n for n in self.nodes}, {s.id: s for s in (*self.sections, *self.prismatic)},
                {m.id: m for m in self.materials})

    def length(self, element: Element) -> float:
        a, b = self._by_id[0][element.start], self._by_id[0][element.end]
        return math.dist((a.x, a.y, a.z), (b.x, b.y, b.z))

    def section(self, element: Element) -> TaperedSection | PrismaticSection:
        return self._by_id[1][element.section]

    def volume(self, element: Element) -> float:
        """Luas rata-rata kedua ujung kali panjang, m3."""
        s = self.section(element)
        area = s.area if isinstance(s, PrismaticSection) else (s.start.area + s.end.area) / 2
        return area * self.length(element)

    def weight(self) -> float:
        return math.fsum(self.volume(e) * self._by_id[2][e.material].gamma for e in self.elements)
