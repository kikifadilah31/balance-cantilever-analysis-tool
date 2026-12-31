"""Data proyek: hanya input dan pilihan pengguna, dalam kN, m, dan MPa.

Hasil hitungan tidak disimpan. Yang diperiksa di sini hanya bentuk datanya (jenis,
tanda, rentang), supaya proyek yang belum lengkap tetap bisa disimpan. Hubungan
antardata (bentang menutup, jumlah tendon, dan seterusnya) diperiksa di
:mod:`bcat.segmentation`.
"""

from __future__ import annotations

import math
import re
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from bcat.box.box_girder_logic import BoxGirderParams
from bcat.box.psc_1cell import DEFAULT_SECTION, PSCBox1Cell
from bcat.box.section_model import MODEL_PSC, psc_from_config, psc_to_config
from bcat.project import legacy

G = 9.80665                       # m/s2, 1 ton-gaya = 9,80665 kN

Positive = Annotated[float, Field(gt=0)]
NonNegative = Annotated[float, Field(ge=0)]


class Model(BaseModel):
    """Dasar semua data proyek: kunci tak dikenal dan NaN ditolak, bukan dibuang diam-diam."""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, validate_assignment=True)


# --- penampang ---------------------------------------------------------------------

#: Penampang proyek baru; bawaan ``BoxGirderParams`` tetap milik mesin salinan.
DEFAULT_PARAMS = vars(BoxGirderParams(
    L1=2.45, L2=2.45, S1_TOP=6.3, S1_BOT=6.3, depth=3.0, t1=0.25, t2=0.25, t3=0.45, t4=0.25, t5=0.25,
    f1_ver=0.35, f1_hor=1.95, f2_ver=0.35, f2_hor=1.95, f3_ver=0.35, f3_hor=2.44, f4_ver=0.35, f4_hor=2.44,
    f9_ver=0.0, f9_hor=1.2, f10_ver=0.25, f10_hor=0.5, f11_ver=0.0, f11_hor=1.2, f12_ver=0.25, f12_hor=0.5))


class LegacySection(Model):
    """Penampang di ujung lengan, parameter ``L1/S1/depth`` (:class:`BoxGirderParams`)."""
    kind: Literal["legacy"] = "legacy"
    params: dict[str, float | str] = Field(default_factory=DEFAULT_PARAMS.copy)

    @field_validator("params")
    @classmethod
    def _known(cls, value):
        params, problems = legacy.safe_box_girder_params(value)
        if problems:
            raise ValueError("; ".join(problems))
        return vars(params).copy()

    def base(self) -> BoxGirderParams:
        return BoxGirderParams(**self.params)


class PscSection(Model):
    """Penampang di ujung lengan, dimensi MIDAS PSC-1CELL (:class:`PSCBox1Cell`)."""
    kind: Literal["psc_1cell"] = "psc_1cell"
    dims: dict = Field(default_factory=lambda: psc_to_config(DEFAULT_SECTION))

    @field_validator("dims")
    @classmethod
    def _known(cls, value):
        known = psc_to_config(PSCBox1Cell())
        unknown = sorted(set(value) - set(known))
        if unknown:
            raise ValueError(f"dimensi PSC-1CELL tidak dikenal: {', '.join(unknown)}")
        if psc_from_config({"model": MODEL_PSC, "psc": value}) is None:
            raise ValueError("dimensi PSC-1CELL tidak bisa dibaca")
        return value

    def base(self) -> PSCBox1Cell:
        return psc_from_config({"model": MODEL_PSC, "psc": self.dims})


Section = Annotated[LegacySection | PscSection, Field(discriminator="kind")]


# --- tebal pelat dan web -----------------------------------------------------------

class SegmentThickness(Model):
    """Tebal di segmen ``first`` sampai ``last``. Nomor 0 = pier table, 1 = SG01.

    ``end`` diisi hanya untuk satu segmen: tebal berubah linier dari sisi pier
    (``start``) ke sisi ujung lengan (``end``).
    """
    first: Annotated[int, Field(ge=0)]
    last: Annotated[int, Field(ge=0)]
    start: Positive
    end: Positive | None = None

    @model_validator(mode="after")
    def _range(self):
        if self.last < self.first:
            raise ValueError("segmen akhir lebih kecil dari segmen awal")
        if self.end is not None and self.first != self.last:
            raise ValueError("perubahan linier hanya untuk satu segmen")
        return self


class ThicknessBySegment(Model):
    kind: Literal["segment"] = "segment"
    default: Positive                             # segmen yang tidak disebut
    segments: list[SegmentThickness] = []

    @model_validator(mode="after")
    def _no_overlap(self):
        used = [i for s in self.segments for i in range(s.first, s.last + 1)]
        twice = sorted({i for i in used if used.count(i) > 1})
        if twice:
            raise ValueError(f"tebal segmen nomor {twice[0]} diisi dua kali")
        return self

    def at(self, distance: float, index: int, ratio: float) -> float:
        for s in self.segments:
            if s.first <= index <= s.last:
                return s.start if s.end is None else s.start + (s.end - s.start) * ratio
        return self.default


class ThicknessPoint(Model):
    distance: NonNegative
    thickness: Positive


class ThicknessByDistance(Model):
    """Linier di antara titik, konstan di luarnya. Jarak dari as pier; untuk SGCW dari ujung dek."""
    kind: Literal["distance"] = "distance"
    points: Annotated[list[ThicknessPoint], Field(min_length=1)]

    @model_validator(mode="after")
    def _increasing(self):
        d = [p.distance for p in self.points]
        if any(b <= a for a, b in zip(d, d[1:])):
            raise ValueError("jarak titik tebal harus naik")
        return self

    def at(self, distance: float, index: int = 0, ratio: float = 0.0) -> float:
        pts = self.points
        if distance <= pts[0].distance:
            return pts[0].thickness
        for a, b in zip(pts, pts[1:]):
            if distance <= b.distance:
                r = (distance - a.distance) / (b.distance - a.distance)
                return a.thickness + (b.thickness - a.thickness) * r
        return pts[-1].thickness


Thickness = Annotated[ThicknessBySegment | ThicknessByDistance, Field(discriminator="kind")]


# --- tendon -------------------------------------------------------------------------

DECK_END = "UJUNG"                # angkur di ujung dek, bukan di segmen
SGCW = "SGCW"                     # awalan nama segmen cor SGCW
#: Ujung tempat tendon ditarik. ``start`` = ujung di stasiun yang lebih kecil.
Stressing = Literal["both", "start", "end"]


def segment_index(name: str) -> int:
    """``SGPT`` menjadi 0 dan ``SG05`` menjadi 5."""
    return 0 if name == "SGPT" else int(name[2:])


def segment_name(index: int) -> str:
    return f"SG{index:02d}" if index else "SGPT"


def _segment(value: str) -> str:
    value = value.strip().upper()
    if not re.fullmatch(r"SGPT|SG(0[1-9]|[1-9]\d+)", value):
        raise ValueError("segmen angkur berupa SGPT atau SG dengan nomor dua digit, misalnya SG05")
    return value


def _span_end(value: str) -> str:
    text = value.strip().upper()
    if text == DECK_END or re.fullmatch(SGCW + r"(0[1-9]|[1-9]\d+)", text):
        return text
    return _segment(value)


class _TendonPair(Model):
    """Sepasang tendon: kiri, dan cerminannya di kanan. ``y`` dari as box, ``z`` dari muka beton
    ke as ducting. Ducting lurus, lalu berbelok ke angkurnya di dalam segmen angkur."""
    y: Positive
    z: Positive
    anchor_y: Positive | None = None              # kosong = sama dengan ducting
    anchor_z: Positive | None = None
    radius: NonNegative = 100.0                   # belokan ke angkur; 0 = patah
    stressing: Stressing = "both"

    @property
    def anchor(self) -> tuple[float, float]:
        return self.y if self.anchor_y is None else self.anchor_y, self.z if self.anchor_z is None else self.anchor_z


class CantileverTendon(_TendonPair):
    """Dari ujung satu segmen di lengan DS ke ujung segmen yang sama di US; ``z`` dari muka atas."""
    segment: str

    _known = field_validator("segment")(_segment)


class SpanTendon(_TendonPair):
    """Dari segmen ``start`` di lengan kiri ke ``end`` di lengan kanan, termasuk kedua segmen itu.

    Di bentang samping, ujung di sisi pier transisi adalah :data:`DECK_END`, dan di sana tendon tetap lurus, atau segmen SGCW,
    dan tendon berbelok ke angkurnya di dalam segmen itu. ``offset`` menggeser angkur di ujung dek ke dalam SGCW.
    ``z`` dari muka pelatnya: sisi bawah box untuk ``bottom``, muka atas dek untuk ``top``.
    """
    slab: Literal["bottom", "top"] = "bottom"
    start: str
    end: str
    offset: NonNegative = 0.0                     # angkur dari ujung dek, m; hanya bila salah satu ujungnya DECK_END

    _known = field_validator("start", "end")(_span_end)

    @model_validator(mode="after")
    def _from_the_deck_end(self):
        if self.offset and DECK_END not in (self.start, self.end):
            raise ValueError("jarak dari ujung dek hanya untuk tendon yang berujung di ujung dek")
        return self


class DuctRules(Model):
    """Batas untuk cek ducting."""
    cover: NonNegative = 0.05                     # tepi ducting ke muka beton, m
    spacing: NonNegative = 0.04                   # bersih antara dua ducting, m


# --- pier dan bentang --------------------------------------------------------------

class PierProfile(Model):
    """Profil satu lengan; kedua sisi pier sama (K-03)."""
    depth_pier: Positive
    depth_tip: Positive
    depth_order: Positive = 2.0
    bottom_pier: Positive
    bottom_tip: Positive
    bottom_order: Positive = 2.0
    constant_length: NonNegative | None = None    # dari as pier; kosong = setengah inti
    web: Thickness
    top: Thickness


class PointLoad(Model):
    """Beban terpusat yang ikut dicor dengan segmen (diafragma, blister)."""
    name: str = ""
    segment: Annotated[int, Field(ge=0)]          # 0 = SGPT, 1 = SG01
    offset: NonNegative                           # dari awal segmen (sisi pier)
    weight: Positive


class Column(Model):
    """Kolom persegi panjang, pejal atau berongga."""
    length: Positive                              # searah jembatan
    width: Positive
    height: Positive
    wall: Positive | None = None                  # tebal dinding kolom berongga; kosong = pejal

    @model_validator(mode="after")
    def _hollow(self):
        if self.wall is not None and 2 * self.wall >= min(self.length, self.width):
            raise ValueError("dinding kolom terlalu tebal, tidak ada rongga yang tersisa")
        return self


class Pierhead(Model):
    """Balok kepala Side Pier. ``y`` seperti di :class:`Bearing`."""
    depth: Positive
    length: Positive                              # searah jembatan
    y_min: float
    y_max: float
    nodes: list[float] = []                       # y node tambahan di model

    @model_validator(mode="after")
    def _range(self):
        if self.y_max <= self.y_min:
            raise ValueError("ujung pierhead y_max harus lebih besar dari y_min")
        return self


class Bearing(Model):
    """Bearing di garis bearing. ``y`` dari as dek, positif ke kiri bila melihat ke stasiun naik.
    Arah tegak selalu ditahan, putarannya selalu bebas."""
    y: float
    fixed_transverse: bool = False
    fixed_longitudinal: bool = False


class BaseSpring(Model):
    """Pegas dasar pier menurut sumbu lokal pier: kN/m, lalu kNm/rad."""
    longitudinal: Positive
    transverse: Positive
    vertical: Positive
    about_longitudinal: Positive                  # guling ke samping
    about_transverse: Positive                    # guling searah jembatan
    about_vertical: Positive                      # puntir


class _Pier(Model):
    id: str
    station: float                                # as pier; semua bentang diukur di antaranya
    start_day: NonNegative = 0.0                  # hari mulai pier ini di jadwal
    column: Column | None = None                  # Double Pier: ukuran satu kaki
    base: BaseSpring | None = None                # kosong = jepit
    bearings: list[Bearing] = []                  # Side Pier, dan pier utama jenis ``bearing``
    bearing_height: NonNegative = 0.0             # sisi bawah box ke atas kolom atau pierhead
    settlement: NonNegative | None = None         # m, dari analisis geoteknik (aksi ES); kosong = tidak ditinjau

    @field_validator("id")
    @classmethod
    def _id(cls, value):
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z]+\d+", value):
            raise ValueError("ID pier berupa huruf lalu nomor, misalnya P2")
        return value

    @property
    def code(self) -> str:
        """Nomor dua digit untuk nama group: ``P2`` menjadi ``P02``."""
        letters, number = re.fullmatch(r"([A-Za-z]+)(\d+)", self.id).groups()
        return f"{letters.upper()}{int(number):02d}"


class MainPier(_Pier):
    role: Literal["main"] = "main"
    kind: Literal["twin_wall", "single_column", "bearing"] = "twin_wall"
    core_length: Positive                         # inti pier table (SGPT)
    end_length: NonNegative                       # SGPT, di setiap sisi inti
    leg_spacing: Positive | None = None           # Double Pier: as ke as kaki
    solid: NonNegative | None = None              # panjang tanpa rongga di as setiap kaki; kosong = setebal kakinya
    # Rencana panjang lengan dari as pier; kosong = dari bentang utama. Tidak dipakai lagi setelah segmen diisi.
    arm: Positive | None = None
    segments: list[Positive] = []                 # SG01, SG02, ... dari pier ke ujung
    profile: PierProfile
    cantilever: list[CantileverTendon] = []
    point_loads: list[PointLoad] = []

    @property
    def root_length(self) -> float:
        """Dari as pier ke awal SG01."""
        return self.core_length / 2 + self.end_length

    @property
    def arm_length(self) -> float:
        """Dari as pier ke ujung segmen terakhir; lengan yang belum dibagi ada di ``Layout.arms``."""
        return self.root_length + math.fsum(self.segments)

    @property
    def tendon_counts(self) -> list[int]:
        """Jumlah tendon yang diangkur di SGPT, SG01, ...; kiri dan kanan."""
        used = [segment_index(t.segment) for t in self.cantilever]
        return [2 * used.count(i) for i in range(len(self.segments) + 1)]


class TransitionPier(_Pier):
    role: Literal["transition"] = "transition"
    box_gap: float = 1.0                          # as pier ke ujung box, positif ke arah dek
    bearing_offset: float = 2.0                   # as pier ke garis bearing, arahnya sama
    solid: NonNegative = 2.0                      # panjang tanpa rongga dari ujung box; 0 = berongga sampai ujung
    column_y: float = 0.0                         # dari as dek, arah seperti Bearing.y
    pierhead: Pierhead | None = None

    @property
    def overhang(self) -> float:
        """Dari garis bearing ke ujung box."""
        return self.bearing_offset - self.box_gap


Pier = Annotated[MainPier | TransitionPier, Field(discriminator="role")]


class Span(Model):
    """Bentang di antara dua pier berurutan.

    Besaran ``balance`` dihitung dari syarat panjang; nilai yang tersimpan untuk
    besaran itu diabaikan. SGCW hanya berlaku di bentang samping, yang boxnya mulai
    ``box_gap`` dari as Side Pier.
    """
    closure: Positive | None = None
    sgcw: NonNegative | None = None
    # Segmen cor SGCW dari ujung dek; yang terakhir, di sisi closure, tidak ditulis karena sisanya. Kosong = tidak dibagi.
    sgcw_segments: list[Positive] = []
    sgcw_whole: bool = False                      # pengguna menyatakan SGCW dicor sekaligus; pembagiannya diabaikan
    balance: Literal["closure", "sgcw"] | None = None
    # Tebal di SGCW, jarak dari ujung dek; kosong = sama dengan ujung lengan.
    sgcw_web: ThicknessByDistance | None = None
    sgcw_top: ThicknessByDistance | None = None
    sgcw_bottom: ThicknessByDistance | None = None
    tendons: list[SpanTendon] = []
    bottom_count: Annotated[int, Field(ge=1, le=60)] | None = None        # untuk generator tendon bawah: jumlah per web; kosong = yang ada
    bottom_first: Annotated[int, Field(ge=1)] | None = None               # nomor segmen angkur tendon terpendek; kosong = satu sebelum ujung lengan
    closure_order: Annotated[int, Field(ge=1)] | None = None    # nomor sama = serempak; kosong = dari ujung ke tengah

    @property
    def sgcw_cast(self) -> list[float]:
        """Segmen cor SGCW yang berlaku, tanpa sisanya."""
        return [] if self.sgcw_whole else self.sgcw_segments


# --- alinyemen ---------------------------------------------------------------------

class HorizontalElement(Model):
    kind: Literal["Straight", "Arc", "Clothoid", "Cubic Parabola"]
    length: Positive
    radius_start: float = 0.0
    radius_end: float = 0.0

    @model_validator(mode="after")
    def _radius(self):
        if self.kind == "Arc" and self.radius_start == 0:
            raise ValueError("busur memerlukan radius")
        return self


class VerticalPoint(Model):
    station: float
    elevation: float
    curve_length: NonNegative = 0.0


class CrossfallPoint(Model):
    """Kemiringan melintang dek dalam %, positif = tepi itu lebih tinggi dari as.

    Kiri dan kanan menurut gambar penampang generator lama. Gambar itu dilihat ke arah
    stasiun turun, jadi ``left`` adalah sisi kanan bila melihat ke stasiun naik.
    """
    station: float
    left: float
    right: float


class Alignment(Model):
    start_station: float | None = None            # awal elemen horizontal; kosong = ujung dek
    start_heading: Annotated[float, Field(ge=-360, le=360)] = 0.0    # derajat dari sumbu X, positif ke kiri
    horizontal: list[HorizontalElement] = []      # kosong = lurus
    vertical: list[VerticalPoint] = []            # kosong = datar
    crossfall: list[CrossfallPoint] = []          # kosong = 0 %


# --- segmentasi --------------------------------------------------------------------

class Traveller(Model):
    capacity: Positive | None = None
    unit: Literal["t", "kN"] = "t"
    weight_ratio: Positive = 0.45                 # W_tr / C_tr
    weight: Positive | None = None                # kN; mengganti weight_ratio

    @property
    def capacity_kn(self) -> float | None:
        if self.capacity is None:
            return None
        return self.capacity * G if self.unit == "t" else self.capacity

    @property
    def weight_kn(self) -> float | None:
        if self.weight is not None:
            return self.weight
        return None if self.capacity_kn is None else self.weight_ratio * self.capacity_kn


class SegmentRules(Model):
    gamma_wet: Positive = 26.0                    # cek kapasitas traveller
    gamma_dry: Positive = 25.0                    # momen kantilever
    length_min: Positive = 3.0
    length_max: Positive = 5.0
    length_step: Positive = 0.5
    volume: Literal["simpson", "trapezoid"] = "simpson"

    @model_validator(mode="after")
    def _range(self):
        if self.length_max < self.length_min:
            raise ValueError("panjang segmen maksimum lebih kecil dari minimum")
        return self


class CantileverPrestress(Model):
    """Taksiran tegangan efektif dan batas tegangan beton untuk M_kap kantilever."""
    fpe_ratio: Annotated[float, Field(gt=0, le=1)] = 0.6
    tension_limit: NonNegative | None = None      # f_t, MPa; 0 = tanpa tarik, kosong = Project.early_tension
    compression_limit: Positive | None = None     # MPa, ditulis positif


class StressChecks(Model):
    """Koefisien batas tegangan beton dan tendon di hasil analisis, AASHTO LRFD 2020 dalam MPa. Tarik beton dan principal
    dikali akar f'c. Batas lendutan beban hidup ikut di sini.

    Batas konstruksi yang lebih longgar, 0,58 dan 0,33, berlaku bila "Other Loads" ikut (Tabel 5.12.5.3.3-1)."""
    early_strength: Annotated[float, Field(gt=0, le=1)] = 0.7      # f'ci / f'c sebelum mature_age
    mature_age: NonNegative = 28.0                # hari
    stressing_compression: Positive = 0.65        # tendon baru ditarik, terhadap f'c saat itu (5.9.2.3.1)
    stressing_tension: NonNegative = 0.25
    stressing_principal: NonNegative = 0.29
    construction_compression: Positive = 0.50     # stage lain dan kombinasi a-f (5.12.5.3.3)
    construction_tension: NonNegative = 0.50
    construction_principal: NonNegative = 0.29
    permanent_compression: Positive = 0.45        # layan (5.9.2.3.2 dan 5.9.2.3.3)
    service_compression: Positive = 0.60          # dikali phi_w
    service_tension: NonNegative = 0.25
    service_tension_max: NonNegative = 2.07       # MPa
    service_principal: NonNegative = 0.29
    strand_jacking: Positive = 0.90               # tendon, terhadap fpy (Tabel 5.9.2.2-1)
    strand_anchor: Positive = 0.70                # terhadap fpu
    strand_along: Positive = 0.74                 # terhadap fpu
    strand_service: Positive = 0.80               # terhadap fpy
    open_duct: Annotated[float, Field(ge=0, le=1)] = 1.0           # bagian diameter ducting yang mengurangi tebal web
    grouted_duct: Annotated[float, Field(ge=0, le=1)] = 0.5
    live_deflection: Positive = 800.0             # batas lendutan beban hidup L / nilai ini; 1000 bila ada trotoar


class IterationRules(Model):
    """Yang dicari di tab Iterasi, dan batas pencariannya (:mod:`bcat.analysis.iterate`)."""
    tendons: bool = True                          # jumlah tendon bawah
    webs: bool = True                             # tebal web
    web_step: Positive = 0.05                     # kelipatan tebal web, m
    web_least: Positive = 0.30                    # web paling tipis, m
    spare: NonNegative = 0.0                      # sisa tegangan sampai batasnya, MPa


class CantileverRules(Model):
    """Aturan generator tendon kantilever; pola letaknya mengikuti model R07.

    Sepasang (``pair``) = satu tendon di setiap web, kiri dan kanan. Di tampilan disebut per web."""
    reserve: Positive = 1.15                      # M_kap / M terkecil di semua tahap
    root_pairs: Annotated[int, Field(ge=0, le=6)] = 2          # diangkur di SGPT, di dalam web
    pairs_min: Annotated[int, Field(ge=0, le=6)] = 1           # diangkur di setiap segmen
    pairs_max: Annotated[int, Field(ge=1, le=6)] = 2
    odd_side: Literal["outer", "inner"] = "outer"  # sisi web untuk nomor tendon ganjil
    anchor_places: Literal[1, 2] = 2              # 2 = angkur 1 di luar web dan 2 di dalam web; 1 = semuanya di ``odd_side``
    pitch: Positive | None = None                 # jarak mendatar as ke as; kosong = serapat yang diperlukan
    row_pitch: Positive | None = None             # jarak antar-baris, as ke as; kosong = serapat yang boleh
    outer_width: Positive | None = 2.0            # lebar flens untuk ducting dari muka luar web, m; kosong = semuanya
    inner_width: Positive | None = 2.0            # sama, dari muka dalam web ke as box
    web_gap: Positive = 0.2                       # muka web ke as ducting terdekat, m
    depth: Positive = 0.15                        # as ducting baris pertama dari muka atas dek, m
    # Letak angkur di setiap sisi web: jarak dari muka web (kosong = di ducting terdekat) dan kedalaman dari muka atas dek, m.
    outer_anchor_gap: Positive | None = None
    outer_anchor_depth: Positive = 0.25
    inner_anchor_gap: Positive | None = None
    inner_anchor_depth: Positive = 0.25

    @model_validator(mode="after")
    def _range(self):
        if self.pairs_max < self.pairs_min:
            raise ValueError("jumlah maksimum per segmen lebih kecil dari minimum")
        return self


class BottomRules(Model):
    """Letak tendon bawah usulan, berlaku di semua bentang. Jumlahnya di :class:`Span`. Yang kosong ditentukan generatornya
    (:mod:`bcat.tendon.propose_bottom`). Tinggi diukur dari sisi bawah box, m."""
    per_segment: Literal[1, 2] | None = None      # paling banyak per web di satu segmen
    pitch: Positive | None = None                 # jarak mendatar as ke as
    height: Positive = 0.15                       # as ducting baris terbawah
    web_gap: Positive = 0.2                       # muka dalam web ke as ducting terdekat
    first_gap: Positive | None = None             # muka dalam web ke Angkur 1
    first_height: Positive | None = None
    second_gap: Positive | None = None            # sama untuk Angkur 2, yang dipakai bila ada dua tendon di satu segmen
    second_height: Positive | None = None


# --- material ----------------------------------------------------------------------

class Concrete(Model):
    name: str = ""
    fc: Positive                                  # f'c, MPa
    modulus: Positive | None = None               # MPa; kosong = 4.700 akar f'c
    gamma: Positive = 25.0                        # berat sendiri di model, kN/m3
    alpha: Positive = 1.1e-5                      # muai, per derajat C
    poisson: Annotated[float, Field(ge=0, lt=0.5)] = 0.2

    @property
    def elastic_modulus(self) -> float:
        return 4700 * math.sqrt(self.fc) if self.modulus is None else self.modulus


class Strand(Model):
    name: str = "ASTM A416-270 (Low)"
    area: Positive = 138.7                        # mm2 per strand
    fpu: Positive = 1860.0
    fpy: Positive = 1677.0
    modulus: Positive = 196501.0                  # MPa
    relaxation: NonNegative = 2.5                 # % pada 1.000 jam
    friction: NonNegative = 0.18                  # per rad
    wobble: NonNegative = 0.0009                  # per m
    anchor_slip: NonNegative = 0.006              # m, setiap ujung yang ditarik
    jacking_ratio: Annotated[float, Field(gt=0, le=1)] = 0.75    # terhadap fpu

    @property
    def jacking_stress(self) -> float:
        return self.jacking_ratio * self.fpu


class TendonType(Model):
    name: str = "6-22"
    strands: Annotated[int, Field(gt=0)] = 22
    duct: Positive = 0.1                          # diameter, m


class CreepShrinkage(Model):
    """Rangkak, susut, dan perkembangan kuat tekan beton box."""
    code: Literal["CEB-FIP 2010"] = "CEB-FIP 2010"
    humidity: Annotated[float, Field(ge=40, le=99)] = 70.0    # %
    drying_age: NonNegative = 3.0                 # hari, awal susut
    cement: Literal["32.5N", "32.5R/42.5N", "42.5R/52.5N/52.5R"] = "32.5R/42.5N"
    aggregate: Literal["basalt", "quartzite", "limestone", "sandstone"] = "basalt"


class Materials(Model):
    box: Concrete = Concrete(name="fc50_box", fc=50.0)
    main_pier: Concrete = Concrete(name="fc40_main_pier", fc=40.0)
    transition_pier: Concrete = Concrete(name="fc35_side_pier", fc=35.0)
    creep: CreepShrinkage = CreepShrinkage()
    strand: Strand = Strand()
    tendon: TendonType = TendonType()


# --- pemodelan ----------------------------------------------------------------------

class Modelling(Model):
    """Pembagian elemen dek. Setiap segmen dan closure selalu satu elemen."""
    longest: Positive = 3.5                       # elemen terpanjang di pier table dan SGCW, m
    end_length: NonNegative = 3.0                 # daerah ujung dek yang dibagi lebih rapat, m
    end_element: Positive = 1.0                   # elemen terpanjang di daerah itu, m
    section_format: Literal["value", "1cell"] = "value"
    shoring_stiffness: Positive = 1e9             # pegas tekan perancah SGCW di setiap node, kN/m


# --- construction stage ------------------------------------------------------------

class SegmentDays(Model):
    """Lama siklus satu segmen yang berbeda dari umumnya, di semua pier. Kosong = nilai umum."""
    segment: Annotated[int, Field(ge=1)]          # 1 = SG01
    traveller: NonNegative | None = None
    wet_concrete: NonNegative | None = None
    cast: NonNegative | None = None
    stress: NonNegative | None = None


class StageDurations(Model):
    """Lama setiap tahap dalam hari. Kode di komentar mengikuti PRD F7."""
    pier: NonNegative = 30.0
    pier_table_cast: NonNegative = 40.0
    pier_table_stress: NonNegative = 2.0
    traveller_first: NonNegative = 7.0            # TRV SG01
    traveller: NonNegative = 1.0                  # TRV
    wet_concrete: NonNegative = 1.0               # WCT
    cast: NonNegative = 3.0                       # ACT
    stress: NonNegative = 2.0                     # SRS
    segments: list[SegmentDays] = []
    closure_traveller: NonNegative = 1.0
    sgcw: NonNegative = 0.0                       # SGCW dicor bersamaan dengan kantilever
    sgcw_segment: Positive | None = None          # tiap segmen SGCW menjadi stage sendiri; kosong = sekaligus
    closure_wet: NonNegative = 1.0
    closure_wet_middle: NonNegative | None = None    # bentang tengah; kosong = sama
    closure_cast: NonNegative = 1.0
    closure_stress: NonNegative = 3.0
    shoring: NonNegative = 1.0                    # DSH
    fixity: NonNegative = 1.0                     # DTF
    dismantle: NonNegative = 4.0                  # DTR
    barrier: NonNegative = 14.0                   # SDL barrier dan beban lain, bila bebannya diisi
    asphalt: NonNegative = 14.0                   # SDL aspal
    long_term: NonNegative = 10000.0              # CSH
    concrete_age: Positive = 3.0                  # umur elemen saat diaktifkan

    @model_validator(mode="after")
    def _once(self):
        numbers = [s.segment for s in self.segments]
        if len(set(numbers)) < len(numbers):
            raise ValueError("satu segmen hanya boleh punya satu baris durasi")
        return self


class StageRules(Model):
    """Pilihan urutan dan beban di construction stage."""
    #: Bagian berat closure basah yang dipikul setiap lengan.
    side_share: Annotated[float, Field(ge=0, le=1)] = 1.0
    middle_share: Annotated[float, Field(ge=0, le=1)] = 0.5
    shoring_release: Literal["stressed", "dismantle"] = "stressed"    # sesudah stressing samping, atau bersama DTR
    #: Fiksasi sementara dilepas sesudah closure pertama atau kedua di sebelah pier selesai.
    fixity_release: Literal["first", "last"] = "last"


class PrecamberRules(Model):
    """Isian precamber (:mod:`bcat.precamber`). Lendutan dalam m, turun = negatif seperti DZ."""
    #: Lendutan alat pengecoran sendiri saat memikul beton basah, menurut yang dicor: ``P02_DS_SG05``, ``S02_SGCL``, atau untuk
    #: penurunan perancah ``P02_SGPT`` dan ``S01_SGCW02``. Yang belum ada di sini belum diisi, dan dihitung 0.
    equipment: dict[str, float] = {}
    excluded: list[str] = []                      # nama stage yang lendutannya tidak ikut precamber
    largest: Positive = 0.1                       # batas peringatan precamber
    closure_gap: Positive = 0.01                  # batas selisih elevasi kedua ujung closure selama beton basahnya bekerja
    sheet_scale: Positive = 50.0                  # lembar A3 dan DXF: pembesaran precamber di profil box
    sheet_values: bool = True                     # tulis nilainya di profil itu


#: Bagian tulangan box: pelat atas di kantilever dan di dalam sel, pelat bawah, kedua web, sengkang web, dan torsi melintang kedua pelat.
RebarZone = Literal["top_cant", "top_cell", "bot", "web_left", "web_right", "stirrup", "at_top", "at_bot"]


class Bars(Model):
    """Tulangan terpasang di satu bagian."""
    diameter: Positive                            # mm
    spacing: Positive                             # mm, as ke as
    count: Annotated[int, Field(ge=1, le=12)] = 1              # batang per ikat; untuk sengkang: kaki per web


class RebarRules(Model):
    """Isian desain tulangan box (:mod:`bcat.rebar`). Ukuran dalam mm, mutu dalam MPa."""
    fy: Annotated[float, Field(gt=0, le=420)] = 420.0          # tulangan pokok dan sengkang
    cover: Positive = 50.0                        # selimut ke tepi sengkang
    steel_depth: Positive = 100.0                 # serat tarik ke titik berat tulangan lentur
    flexure_phi: Annotated[float, Field(ge=0.75, le=1)] = 0.90                   # terkontrol tarik
    shear_phi: Annotated[float, Field(gt=0, le=1)] = 0.75                        # geser dan torsi
    extreme_phi: Annotated[float, Field(ge=0.75, le=1)] = 1.0                    # semuanya, di keadaan batas Ekstrem
    procedure: Literal["segmental", "general"] = "segmental"   # AASHTO 5.12.5.3.8 atau 5.7.3
    strength: bool = True                         # kombinasi Kuat, juga KK1 dan KK2 di model kantilever
    extreme: bool = True                          # kombinasi Ekstrem
    targets: list[str] = ["STR"]                  # target gempa yang ikut
    mode: Literal["find_diameter", "find_spacing", "given"] = "find_diameter"                 # given = keduanya dari isian
    slab_diameter: Positive = 32.0                # memanjang pelat
    slab_spacing: Positive = 100.0
    web_diameter: Positive = 22.0                 # memanjang web
    web_spacing: Annotated[float, Field(gt=0, le=450)] = 100.0
    stirrup_diameter: Positive = 19.0
    stirrup_spacing: Positive = 100.0
    legs: Annotated[int, Field(ge=2, le=12)] = 2               # kaki sengkang per web
    legs_max: Annotated[int, Field(ge=2, le=12)] = 6
    torsion_diameter: Positive = 16.0             # melintang pelat akibat torsi
    torsion_spacing: Positive = 100.0
    same_arms: bool = True                        # lengan kiri dan kanan satu pier bertulangan sama
    #: Tulangan yang diisi pengguna, menurut segmennya tanpa nomor jembatan (``P02_DS_SG05``) dan bagiannya. Sisanya usulan aplikasi.
    bars: dict[str, dict[RebarZone, Bars]] = {}


# --- beban -------------------------------------------------------------------------

class EdgeBarrier(Model):
    """Barrier di tepi dek: sisi luar tegak melewati tepi dek, sisi dalam berkaki tegak, miring, lalu tegak lagi.

    Luas dan titik beratnya dihitung dari bentuk ini, jadi letaknya mengikuti lebar dek.
    """
    sides: Literal["both", "left", "right"] = "both"     # kiri bila melihat ke stasiun naik
    height: Positive = 1.2                        # di atas muka dek
    top_width: Positive = 0.25
    base_width: Positive = 0.5                    # di muka dek, termasuk yang di luar tepi
    foot_height: NonNegative = 0.12               # kaki tegak di sisi dalam
    slope_height: NonNegative = 0.47              # bagian miring di atas kaki
    overhang: NonNegative = 0.21                  # di luar tepi dek
    drop: NonNegative = 0.325                     # turun di sisi dek, di bawah muka dek
    gamma: Positive = 25.0

    @model_validator(mode="after")
    def _closed(self):
        if self.foot_height + self.slope_height > self.height + 1e-9:
            raise ValueError("tinggi kaki dan bagian miring melebihi tinggi barrier")
        if self.top_width > self.base_width:
            raise ValueError("lebar atas barrier melebihi lebar bawahnya")
        if self.overhang >= self.base_width:
            raise ValueError("barrier harus bertumpu di dek: bagian di luar tepi lebih kecil dari lebar bawah")
        return self

    @property
    def outline(self) -> list[tuple[float, float]]:
        """Titik sudut: jarak ke dalam dari tepi dek, dan tinggi dari muka dek."""
        out, knee = -self.overhang, self.foot_height + self.slope_height
        return [(out, -self.drop), (out, self.height), (out + self.top_width, self.height), (out + self.top_width, knee),
                (out + self.base_width, self.foot_height), (out + self.base_width, 0.0), (0.0, 0.0), (0.0, -self.drop)]

    @property
    def _properties(self) -> tuple[float, float, float]:
        ring = self.outline
        pairs = [(a, b, a[0] * b[1] - b[0] * a[1]) for a, b in zip(ring, [*ring[1:], ring[0]])]
        twice = sum(w for *_, w in pairs)
        return abs(twice) / 2, *(sum((a[k] + b[k]) * w for a, b, w in pairs) / (3 * twice) for k in (0, 1))

    @property
    def area(self) -> float:
        """m2."""
        return self._properties[0]

    @property
    def inward(self) -> float:
        """Titik berat dari tepi dek, positif ke dalam."""
        return self._properties[1]

    @property
    def centroid_height(self) -> float:
        """Titik berat dari muka dek."""
        return self._properties[2]

    @property
    def weight(self) -> float:
        """kN/m di satu tepi."""
        return self.area * self.gamma

    @property
    def signs(self) -> tuple[int, ...]:
        """Tanda y setiap tepi yang punya barrier."""
        return {"both": (1, -1), "left": (1,), "right": (-1,)}[self.sides]


class Barrier(Model):
    """Kerb, median, utilitas, atau barrier lain dengan luas sendiri. ``y`` seperti di :class:`Bearing`."""
    name: str = "Barrier"
    y: float                                      # as dek ke titik beratnya
    area: Positive                                # luas penampang, m2
    gamma: Positive = 25.0
    height: Positive = 1.2                        # di atas muka dek

    @property
    def weight(self) -> float:
        """kN/m."""
        return self.area * self.gamma


#: Pekerjaan sesudah traveller dibongkar. Beban lain dipasang bersama barrier.
DeadWork = Literal["barrier", "asphalt"]


class DeadLoads(Model):
    """Beban mati tambahan (MA)."""
    asphalt_thickness: NonNegative = 0.1          # termasuk pelapisan ulang
    asphalt_width: Positive
    asphalt_gamma: Positive = 22.0
    edge: EdgeBarrier | None = None
    barriers: list[Barrier] = []                  # di luar barrier tepi

    @property
    def asphalt(self) -> float:
        """kN/m."""
        return self.asphalt_thickness * self.asphalt_width * self.asphalt_gamma

    @property
    def works(self) -> tuple[DeadWork, ...]:
        """Pekerjaan yang memasang beban ini, menurut urutannya. Kosong: MA tidak ada."""
        return tuple(name for name, on in (("barrier", self.edge or self.barriers), ("asphalt", self.asphalt)) if on)


class TrafficLoads(Model):
    """Lajur "D", gaya rem, dan gaya sentrifugal (SNI 1725:2016 Pasal 8)."""
    roadway_width: Positive                       # lebar bersih antar-kerb, menentukan jumlah lajur
    loaded_width: Positive                        # lebar yang dibebani BTR dan BGT
    lanes: Annotated[int, Field(ge=1)] | None = None            # kosong = Tabel 11
    braking_lanes: Annotated[int, Field(ge=1)] | None = None    # lajur searah; kosong = setengahnya, dibulatkan ke atas
    braking: Literal["point", "uniform"] = "point"
    speed: Positive = 80.0                        # km/jam
    force_height: NonNegative = 1.8               # gaya rem dan sentrifugal di atas garis elemen, muka dek di as


class WindLoads(Model):
    """Angin melintang pada struktur (EWS) dan pada kendaraan (EWL), SNI 1725:2016 Pasal 9.6."""
    speed: Positive                               # kecepatan angin rencana dasar V_B, km/jam
    speed_10: Positive | None = None              # pada elevasi 10 m; kosong = sama dengan V_B
    exposure: Literal["open", "suburban", "city"] = "open"      # permukaan di hulu jembatan
    elevation: Positive                           # struktur atas dari muka tanah atau air
    barrier: NonNegative | None = None            # tinggi di atas muka dek yang kena angin; kosong = barrier tertinggi


class ThermalLoads(Model):
    """Temperatur seragam (EUN) dan gradien positif (TG), SNI 1725:2016 Pasal 9.3. Derajat C."""
    highest: float                                # temperatur jembatan rata-rata
    lowest: float
    closure: float                                # saat closure dicor, yaitu saat struktur mulai menerus
    closure_high: float | None = None             # batas atas rentangnya; kosong = tepat ``closure``
    gradient_top: Positive                        # T1, di muka atas dek
    gradient_second: Positive                     # T2, 100 mm di bawahnya

    @property
    def closure_range(self) -> tuple[float, float]:
        return self.closure, self.closure if self.closure_high is None else self.closure_high

    @property
    def rise(self) -> float:
        """Kenaikan terbesar sejak closure dicor."""
        return round(self.highest - self.closure_range[0], 9)

    @property
    def drop(self) -> float:
        """Penurunan terbesar sejak closure dicor."""
        return round(self.closure_range[1] - self.lowest, 9)

    @model_validator(mode="after")
    def _ordered(self):
        low, high = self.closure_range
        if not self.lowest <= low <= high <= self.highest:
            raise ValueError("suhu saat closure dicor harus berada di antara suhu minimum dan maksimum")
        if self.gradient_second > self.gradient_top:
            raise ValueError("T2 tidak boleh lebih besar dari T1")
        return self


class SeismicLoads(Model):
    """Respons spektra rencana SNI 2833:2016 Pasal 5. Percepatan dalam g, dari peta gempa 7% dalam 75 tahun."""
    pga: Positive
    ss: Positive
    s1: Positive
    site: Literal["SA", "SB", "SC", "SD", "SE"]   # SF memerlukan analisis khusus lokasi
    modes: Annotated[int, Field(ge=1, le=500)] = 20


class ConstructionLoads(Model):
    """Beban di kantilever terpanjang selama pelaksanaan, AASHTO LRFD 2020 Pasal 5.12.5.3.2.

    Lengan berat: lengan yang menerima DIFF, CLL penuh, dan A. Lengan ringan: lengan di seberangnya."""
    live: NonNegative = 0.48                      # CLL di lengan berat, kPa luas dek
    live_light: NonNegative = 0.24                # CLL di lengan ringan
    uplift: NonNegative = 0.24                    # WUP, angin angkat di lengan ringan, kPa
    differential: Annotated[float, Field(ge=0, le=1)] = 0.02    # DIFF terhadap berat sendiri satu lengan
    impact: NonNegative = 1.0                     # AI terhadap A
    heavy: Literal["main", "side", "both"] = "main"      # main = lengan ke bentang yang lebih panjang; both = dua model
    wind_return: Annotated[float, Field(gt=1)] = 30.0    # periode ulang angin EWK, tahun


# --- kombinasi ---------------------------------------------------------------------

#: Kombinasi dasar SNI 1725:2016 Tabel 1 untuk box beton, lalu turunannya di Pedoman 13/P/BM/2025. Kuncinya sama
#: dengan generator kombinasi. Layan II (baja) dan Ekstrem II (tumbukan, banjir) tidak ada.
BasicCode = Literal["K1", "K2", "K3", "K4", "K5", "E1", "S1", "S3", "S4", "FT", "FT_INF", "ASD_NG", "ASD_EQ"]
BASIC_CODES: tuple[BasicCode, ...] = get_args(BasicCode)
#: Beban yang ditulis aplikasi ke kombinasi, menurut urutannya di sana.
LoadCode = Literal["MS", "MA", "PL", "PR", "PR_SEC", "SH", "TD", "TB", "TR", "EQ", "EUN", "TG", "ES", "EWS", "EWL"]
PermanentCode = Literal["MS", "MA", "PL", "PR", "PR_SEC", "SH"]
#: Kombinasi masa konstruksi di model kantilever terpanjang: a sampai f dan dua kombinasi kekuatan AASHTO, lalu Kuat dan
#: Ekstrem untuk bangunan bawah.
ConstructionCode = Literal["KA", "KB", "KC", "KD", "KE", "KF", "KK1", "KK2", "K1_K", "K3_K", "K5_K", "E1_K"]
CONSTRUCTION_CODES: tuple[ConstructionCode, ...] = get_args(ConstructionCode)
ConstructionLoadCode = Literal["EQK", "EQKZ", "EWK", "DIFF", "U", "CLL", "CEQ", "WUP", "A", "AI"]


class BasicCombination(Model):
    """Dibuat atau tidak, dan di daftar kombinasi mana ditulis: umum, desain beton, atau keduanya."""
    active: bool = True
    general: bool = True
    concrete: bool = True

    @model_validator(mode="after")
    def _listed(self):
        if self.active and not (self.general or self.concrete):
            raise ValueError("kombinasi yang dibuat harus ditulis paling sedikit di satu daftar")
        return self


def _basic() -> dict[BasicCode, BasicCombination]:
    optional = {"FT_INF", "ASD_NG", "ASD_EQ"}     # di luar SNI 1725, jadi hanya bila diminta
    return {code: BasicCombination(active=code not in optional, concrete=not code.startswith("ASD")) for code in BASIC_CODES}


def _construction() -> dict[ConstructionCode, BasicCombination]:
    return {code: BasicCombination() for code in CONSTRUCTION_CODES}


class SeismicTarget(Model):
    """Bagian yang didesain terhadap gempa dengan faktor R sendiri."""
    name: str                                     # menjadi bagian nama kombinasi
    r: Positive = 1.0
    orthogonal: Annotated[float, Field(ge=0, le=1)] | None = None       # kosong = rasio umum
    permanent: list[PermanentCode] = ["MS", "MA", "PL", "PR_SEC", "SH"]
    construction: Positive = 1.0                  # pengali R saat konstruksi
    foundation: bool = False                      # ikut ASD dengan gempa
    active: bool = True

    @field_validator("name")
    @classmethod
    def _short(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9]{1,8}", value):
            raise ValueError("nama target gempa berisi 1 sampai 8 huruf atau angka, tanpa spasi")
        return value.upper()


def _targets() -> list[SeismicTarget]:
    return [SeismicTarget(name="STR"), SeismicTarget(name="PIER", r=3.0),
            SeismicTarget(name="PDS", orthogonal=0.1, permanent=["MS", "MA", "PL", "PR", "PR_SEC", "SH"], foundation=True)]


class FactorOverride(Model):
    """Faktor pengganti untuk satu beban di satu kombinasi dasar, untuk nilai maksimum dan minimumnya."""
    combination: BasicCode | ConstructionCode
    load: LoadCode | ConstructionLoadCode
    factor: float
    reason: str

    @field_validator("reason")
    @classmethod
    def _explained(cls, value: str) -> str:
        if len(value.strip()) < 3:
            raise ValueError("alasan mengganti faktor wajib diisi")
        return value.strip()


class CombinationSettings(Model):
    """Pilihan kombinasi. Faktor SNI tidak disimpan di sini, hanya yang diganti pengguna."""
    basic: dict[BasicCode, BasicCombination] = Field(default_factory=_basic)
    construction: dict[ConstructionCode, BasicCombination] = Field(default_factory=_construction)
    aashto: Literal["2007", "2020"] = "2020"      # edisi untuk kombinasi masa konstruksi
    overrides: list[FactorOverride] = []
    both_limits: bool = True                      # faktor beban permanen maksimum dan minimum
    deformation: bool = False                     # faktor EUN untuk gaya dan deformasi dipisah
    strength4: bool = False                       # Kuat IV = 1,50 (praktik AASHTO)
    shrinkage: Literal["sni", "effective", "segmental"] = "sni"
    prestress: Literal["separate", "total"] = "separate"
    superimposed: Literal["general", "utilities", "supervised"] = "general"        # keadaan khusus MA di Tabel 4
    importance: Literal["critical", "essential", "other"] = "essential"            # beban hidup saat gempa
    ductility: Positive = 1.0                     # faktor pengubah respons, Ps. 5.5 sampai 5.7
    redundancy: Positive = 1.0
    operational: Positive = 1.0
    orthogonal: Annotated[float, Field(ge=0, le=1)] = 0.3
    signs: bool = True                            # arah gempa bolak-balik di kedua sumbu
    targets: list[SeismicTarget] = Field(default_factory=_targets)
    wrapping: Literal["full", "traffic"] = "full"                # load case yang dibungkus combo perantara

    @field_validator("basic")
    @classmethod
    def _complete(cls, value: dict) -> dict:
        start = _basic()
        return {code: value.get(code, start[code]) for code in BASIC_CODES}

    @field_validator("construction")
    @classmethod
    def _complete_construction(cls, value: dict) -> dict:
        return {code: value.get(code) or BasicCombination() for code in CONSTRUCTION_CODES}

    @model_validator(mode="after")
    def _unique(self):
        names = [t.name for t in self.targets]
        if len(set(names)) < len(names):
            raise ValueError("nama target gempa tidak boleh sama")
        cells = [(o.combination, o.load) for o in self.overrides]
        if len(set(cells)) < len(cells):
            raise ValueError("satu faktor hanya boleh diganti sekali")
        return self

    def override(self, combination: str, load: str) -> FactorOverride | None:
        return next((o for o in self.overrides if (o.combination, o.load) == (combination, load)), None)

    def replace_factor(self, combination: str, load: str, factor: float | None, reason: str = "") -> None:
        """``None`` mengembalikan faktornya ke SNI."""
        kept = [o for o in self.overrides if (o.combination, o.load) != (combination, load)]
        if factor is not None:
            kept.append(FactorOverride(combination=combination, load=load, factor=factor, reason=reason))
        order = {(a, b): k for k, (a, b) in enumerate((a, b) for a in (*BASIC_CODES, *CONSTRUCTION_CODES)
                                               for b in (*get_args(LoadCode), *get_args(ConstructionLoadCode)))}
        self.overrides = sorted(kept, key=lambda o: order[o.combination, o.load])


class LoadSettings(Model):
    """Hanya isian yang tidak bisa dihitung dari proyek; bentang, elemen, dan lengkung dibaca dari tata letak."""
    dead: DeadLoads
    traffic: TrafficLoads
    wind: WindLoads | None = None                 # kosong = tidak ditinjau; penurunan ada di setiap pier
    thermal: ThermalLoads | None = None
    seismic: SeismicLoads | None = None
    construction: ConstructionLoads | None = None                # kosong = tanpa model kantilever terpanjang
    combinations: CombinationSettings = Field(default_factory=CombinationSettings)


class Info(Model):
    name: str = ""
    location: str = ""
    notes: str = ""
    bridge_number: Annotated[int, Field(ge=1)] = 1    # B1_...


class MidasFiles(Model):
    """Letak model MIDAS dan hasil analisisnya di komputer ini. Bukan bagian desain."""
    folder: str = ""                              # kosong = belum dipilih
    name: str = ""                                # nama file model tanpa akhiran; kosong = belum pernah dianalisis


#: Bab laporan yang bisa dimatikan, lalu lampirannya. Pendahuluan dan Kesimpulan selalu ada.
ReportPart = Literal["criteria", "segments", "tendons", "stages", "loads", "stresses", "reactions", "rebar", "precamber",
                     "x_segments", "x_tendons", "x_stages", "x_loads", "x_stresses", "x_rebar", "x_sheets", "x_reactions", "x_precamber"]
#: Logo terbesar, huruf base64. Sekitar 1,5 MB gambar.
LOGO_LIMIT = 2_000_000
#: Gambar sampul terbesar, huruf base64. Sekitar 3 MB gambar.
COVER_LIMIT = 4_000_000


class Revision(Model):
    """Satu baris riwayat revisi laporan."""
    name: str = ""
    date: str = ""
    description: str = ""


class ReportSettings(Model):
    """Kop gambar dan laporan. Bukan bagian desain: mengubahnya tidak mengubah hitungan apa pun."""
    client: str = ""
    project_number: str = ""
    job: str = ""
    version: str = ""
    engineer: str = ""
    checked_by: str = ""
    reviewer: str = ""
    date: str = ""                                # kosong = tanggal pembuatannya
    prefix: str = "BC"                            # awalan nomor gambar
    logo: str = ""                                # data:image/png;base64,... atau jpeg
    title: str = "Laporan Perhitungan"            # judul di sampul dan kaki halaman laporan
    document_number: str = ""
    revisions: list[Revision] = []                # kosong = hanya versi sekarang
    cover: str = ""                               # gambar sampul seperti logo; kosong = gambar jembatannya sendiri
    skipped: list[ReportPart] = []                # bab dan lampiran yang tidak ikut dicetak

    @field_validator("logo", "cover")
    @classmethod
    def _picture(cls, value: str, info: ValidationInfo) -> str:
        what, limit, size = ("logo", LOGO_LIMIT, "1,5") if info.field_name == "logo" else ("gambar sampul", COVER_LIMIT, "3")
        if value and not re.fullmatch(r"data:image/(png|jpeg);base64,[A-Za-z0-9+/]+=*", value):
            raise ValueError(f"{what} harus gambar PNG atau JPEG")
        if len(value) > limit:
            raise ValueError(f"{what} terlalu besar, paling besar sekitar {size} MB")
        return value


class Project(Model):
    info: Info = Info()
    section: Section = LegacySection()
    piers: list[Pier] = []
    spans: list[Span] = []
    alignment: Alignment = Alignment()
    traveller: Traveller = Traveller()
    rules: SegmentRules = SegmentRules()
    prestress: CantileverPrestress = CantileverPrestress()
    checks: StressChecks = StressChecks()
    iteration: IterationRules = IterationRules()
    tendon_rules: CantileverRules = CantileverRules()
    bottom_rules: BottomRules = BottomRules()
    materials: Materials = Materials()
    ducts: DuctRules = DuctRules()
    modelling: Modelling = Modelling()
    durations: StageDurations = StageDurations()
    stages: StageRules = StageRules()
    precamber: PrecamberRules = PrecamberRules()
    rebar: RebarRules = RebarRules()
    report: ReportSettings = ReportSettings()
    loads: LoadSettings | None = None             # kosong = model tanpa beban layan
    midas: MidasFiles = MidasFiles()

    @property
    def early_tension(self) -> float:
        """Batas tarik saat tendon baru ditarik, MPa: 0,25 akar f'ci (AASHTO LRFD 2020 Ps. 5.9.2.3.1)."""
        return self.checks.stressing_tension * math.sqrt(self.checks.early_strength * self.materials.box.fc)

    @property
    def limits(self) -> CantileverPrestress:
        """:attr:`prestress` dengan batas tarik yang berlaku."""
        if self.prestress.tension_limit is not None:
            return self.prestress
        return self.prestress.model_copy(update={"tension_limit": self.early_tension})

    @property
    def tendon_force(self) -> float:
        """Taksiran gaya efektif satu tendon, kN."""
        m = self.materials
        return self.prestress.fpe_ratio * m.strand.fpu * m.strand.area * m.tendon.strands / 1000

    def pier(self, pier_id: str) -> MainPier | TransitionPier:
        for p in self.piers:
            if p.id == pier_id:
                return p
        raise KeyError(f"pier {pier_id} tidak ada")

    def main_pier(self, pier_id: str) -> MainPier:
        p = self.pier(pier_id)
        if not isinstance(p, MainPier):
            raise ValueError(f"{pier_id} adalah Side Pier, tidak punya lengan kantilever")
        return p
