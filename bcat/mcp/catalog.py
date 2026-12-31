"""Daftar alat untuk Claude: nama, keterangan, dan argumennya. Dipakai server MCP untuk menawarkannya, dan aplikasi untuk memeriksanya."""

from __future__ import annotations

from typing import Annotated, Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

Page = Literal["proyek", "material", "tata-letak", "penampang", "segmentasi", "tendon", "stage", "pembebanan", "kombinasi", "kirim", "hasil",
               "tulangan", "precamber", "pratinjau", "gambar-laporan"]
Limit = Annotated[int, Field(ge=1, le=400, description="Paling banyak baris di jawaban")]
Pier = Annotated[str, Field(description="Pier, misalnya P2")]
Span = Annotated[str, Field(description="Bentang, misalnya S02")]
Segment = Annotated[str, Field(description="Segmen, misalnya SG05; SGPT = pier table, SGCL = closure, SGCW atau SGCW02 = cor di perancah")]
Side = Annotated[Literal["", "DS", "US"], Field(description="Sisi lengan: DS = kiri (stasiun kecil), US = kanan")]
Model = Annotated[str, Field(description="Kunci model: kosong = model lengkap; kantilever terpanjang misalnya _kantilever. Daftarnya di "
                             "bcat_status")]
Element = Annotated[int | None, Field(description="Nomor elemen di Civil NX")]
Station = Annotated[float | None, Field(description="Stasiun, m")]
Load = Annotated[str, Field(description="Satu keadaan: nama kombinasi, load case (BTR_2, MA, EWS_P), beban construction stage (MS, PL, WC, PR, "
                            "PR_PRIMER, PR_SEC, SH), atau nama stage")]
Envelope = Annotated[str, Field(description="Selubung semua kombinasi satu kelompok: S = Layan, K = Kuat (ultimate), E = Ekstrem, F = Fatik, A = "
                                "ASD fondasi. Isi ini atau load, tidak keduanya")]
Early = Annotated[bool, Field(description="Hasil construction stage diambil sebelum rangkak jangka panjang; bawaannya sesudahnya")]


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- baca ----------------------------------------------------------------------------------

class Status(Args):
    wait_seconds: float = Field(0, ge=0, le=45, description="Tunggu paling lama sekian detik sampai pekerjaan yang berjalan selesai atau "
                                "menunggu jawaban pengguna")


class Issues(Args):
    page: Page | None = Field(None, description="Hanya halaman ini; kosong = semua")


class Read(Args):
    path: str = Field("", description="Alamat isian, misalnya piers.1.segments, spans.1.tendons.0, atau loads.traffic. Nomor mulai 0. Kosong = "
                      "ringkasan seluruh proyek")


class Segments(Args):
    pier: Pier = ""
    span: Span = ""


class Tendons(Args):
    show: Literal["list", "capacity", "stress"] = Field("list", description="list: letak, angkur, dan stage penarikan; capacity: M_kap/M kantilever "
                                                        "di setiap sambungan; stress: tegangan strand hasil analisis terhadap batasnya")
    pier: Pier = ""
    span: Span = ""
    segment: Segment = ""
    limit: Limit = 80


class Stages(Args):
    stage: str = Field("", description="Nama atau nomor satu stage untuk isinya; kosong = daftar semua stage")
    pier: Pier = ""
    span: Span = ""
    segment: Segment = ""
    model: Model = ""
    limit: Limit = 120


class Loads(Args):
    show: Literal["cases", "combinations"] = "cases"
    name: str = Field("", description="Kombinasi atau load case yang namanya memuat teks ini. Bila hanya satu kombinasi yang cocok, faktornya "
                      "ditulis sampai beban asalnya")
    group: str = Field("", description="Kelompok kombinasi: S, K, E, F, atau A")
    model: Model = ""
    limit: Limit = 60


class Map(Args):
    pier: Pier = ""
    segment: Segment = ""
    side: Side = ""
    span: Span = ""
    station: Station = None
    element: Element = None
    node: int | None = Field(None, description="Nomor node di Civil NX")
    section: int | None = Field(None, description="Nomor penampang di Civil NX")
    group: str = Field("", description="Structure group di Civil NX")
    stage: str = Field("", description="Bagian yang dikerjakan di stage ini")
    tendon: str = Field("", description="Bagian yang dilewati tendon ini, misalnya B1_P02_T07_L_SG05")
    model: Model = ""
    limit: Limit = 60


class _Place(Args):
    pier: Pier = ""
    segment: Segment = ""
    side: Side = ""
    span: Span = ""
    station: Station = None
    element: Element = None
    model: Model = ""


class Stresses(_Place):
    show: Literal["summary", "values", "explain"] = Field(
        "summary", description="summary: yang paling dekat dengan batasnya di setiap keadaan batas; values: setiap ujung elemen; explain: asal satu "
        "angka, dari gaya setiap beban sampai batasnya")
    state: Literal["", "stressing", "construction", "erection", "permanent", "service1", "service3_open", "service3"] = Field(
        "", description="Keadaan batas: stressing = tendon baru ditarik, construction = stage lain, erection = kombinasi a-f kantilever, permanent = "
        "beban tetap, service1, service3_open = Layan III sebelum rangkak, service3 = sesudahnya")
    kind: Literal["", "compression", "tension", "principal"] = Field("", description="principal = principal tarik di web")
    load: Load = Field("", description="Kosong = cek terhadap batas dari semua stage dan kombinasi yang diatur. Diisi = tegangan di satu kombinasi, "
                       "load case, atau stage itu")
    before_creep: Early = False
    limit: Limit = 60


class Forces(_Place):
    load: Load = ""
    envelope: Envelope = ""
    component: Literal["N", "Vy", "Vz", "T", "My", "Mz"] = Field("My", description="Gaya yang menentukan di selubung dan di ringkasan per segmen")
    by_load: bool = Field(False, description="Uraikan gaya setiap beban di ujung elemen yang paling menentukan")
    before_creep: Early = False
    limit: Limit = 60


class Reactions(Args):
    what: Literal["supports", "foundation", "bearings"] = Field(
        "supports", description="supports: reaksi semua tumpuan, sumbu global; foundation: dasar pier di sumbu pier dengan gaya yang bersamaan dan "
        "masukan GROUP; bearings: gaya bearing di sumbu bearing, tarik positif")
    check: Literal["", "P", "S", "K", "E"] = Field("", description="Pengecekan: P = permanen, S = Layan, K = Ultimate, E = Ekstrem. Untuk fondasi, "
                                                   "Ekstrem hanya target gempa fondasi")
    load: Load = ""
    pier: Pier = ""
    by_load: bool = Field(False, description="Uraikan per beban; perlu load atau check P, dan pier")
    tendons: bool = Field(True, description="Reaksi akibat tendon ikut di bearing dan di pier yang memikulnya")
    before_creep: Early = False


class Displacements(Args):
    check: Literal["", "live", "P", "S", "K", "E"] = Field("live", description="live: lendutan beban hidup setiap bentang terhadap batas L/800; lainnya "
                                                           "seperti di bcat_reactions")
    load: Load = Field("", description="Bila diisi, check diabaikan")
    direction: Literal["DX", "DY", "DZ"] = Field("DZ", description="Sumbu global; DZ negatif berarti turun")
    station_from: Station = None
    station_to: Station = None
    before_creep: Early = False
    limit: Limit = 80


class Rebar(Args):
    show: Literal["segments", "needs", "explain"] = Field(
        "segments", description="segments: tulangan terpasang setiap segmen dan pemakaian terbesarnya; needs: kebutuhan setiap potongan; explain: "
        "semua langkah hitungan satu potongan dan satu kombinasi")
    segment: str = Field("", description="Segmen, misalnya P02_DS_SG05 atau P02 untuk semua segmen pier itu; kosong = semua")
    station: Station = Field(None, description="Stasiun potongan, m. Untuk needs dan explain")
    load: str = Field("", description="Kombinasi untuk explain; kosong = yang paling menentukan")
    model: Model = ""
    limit: Limit = 80


class Precamber(Args):
    show: Literal["joints", "setting", "table", "closure"] = Field(
        "joints", description="joints: precamber dan elevasi set-out setiap joint; setting: elevasi form traveller sebelum dicor setiap pengecoran; "
        "table: lendutan per stage; closure: selisih kedua ujung closure")
    pier: Pier = ""
    segment: Segment = ""
    component: Literal["DZ", "DX", "DY", "RX", "RY"] = Field("DZ", description="Untuk joints dan table. Sumbu global; DZ positif ke atas")
    table: Literal["current", "accumulated", "target"] = Field(
        "target", description="Untuk table: current = lendutan di stage itu saja; accumulated = jumlahnya sejak joint dipasang; target = letak yang "
        "diharapkan di akhir stage, terhadap elevasi rencana")
    stage: str = Field("", description="Untuk table: nama atau nomor satu stage; kosong = semua stage, dan pier atau segment harus disebut")
    limit: Limit = 120

    @model_validator(mode="after")
    def _only_what_applies(self) -> Precamber:
        """Saringan yang tidak dipakai disebut, supaya jawabannya tidak dikira sudah disaring."""
        for name, shows in (("pier", ("joints", "setting", "table")), ("segment", ("joints", "setting", "table")), ("component", ("joints", "table")),
                            ("table", ("table",)), ("stage", ("table",))):
            if name in self.model_fields_set and getattr(self, name) and self.show not in shows:
                raise ValueError(f"{name} tidak berlaku untuk {self.show}, hanya untuk {' dan '.join(shows)}")
        return self


# --- ubah ----------------------------------------------------------------------------------

class Change(Args):
    path: str = Field(description="Alamat isian seperti di bcat_read, misalnya piers.1.segments.4")
    value: Any = Field(None, description="Nilai barunya, dalam satuan yang disimpan (m, kN, MPa, bukan mm atau %). null mengosongkan")
    op: Literal["set", "add", "remove"] = Field("set", description="set: ganti; add: tambahkan value ke daftar di path, atau sisipkan sebelum "
                                                "baris bila path menunjuk satu baris; remove: hapus baris di path")


class Edit(Args):
    changes: list[Change] = Field(min_length=1, max_length=200, description="Diterapkan berurutan sebagai satu perubahan: semuanya masuk, atau "
                                  "tidak ada yang berubah")


class Propose(Args):
    what: Literal["segments", "cantilever", "bottom", "iteration"] = Field(
        description="segments: panjang segmen satu pier dengan berat seragam; cantilever: tendon kantilever satu pier; bottom: tendon bawah satu "
        "bentang menurut spans.N.bottom_count; iteration: jumlah tendon bawah dan tebal web dari bcat_run estimate atau iterate")
    pier: Pier = ""
    span: Span = ""
    option: int = Field(0, ge=0, description="Nomor usulan di jawabannya; 0 = yang disarankan")
    use: bool = Field(False, description="Pakai usulan itu di desain. Tanpa ini hanya ditampilkan")


class Undo(Args):
    steps: int = Field(1, ge=1, le=100)
    redo: bool = Field(False, description="Ulangi perubahan yang tadi dibatalkan")


# --- jalankan ------------------------------------------------------------------------------

class Open(Args):
    path: str = Field("", description="Alamat lengkap file .bcat.json; kosong = daftar proyek terakhir")


class Save(Args):
    pass


class Run(Args):
    action: Literal["analyse", "read_results", "send", "estimate", "iterate", "rebar", "stop"] = Field(
        description="analyse: kirim model ke Civil NX, simpan, analisis, dan baca hasilnya; read_results: baca lagi hasil model yang sudah dianalisis; "
        "send: kirim model saja; estimate: perkiraan jumlah tendon bawah dan tebal web tanpa Civil NX; iterate: buktikan dan perbaiki perkiraan itu "
        "dengan Civil NX; rebar: hitung tulangan box dari hasil analisis, sekitar satu menit tanpa Civil NX; stop: hentikan iterasi sesudah putaran ini")
    models: Literal["all", "full"] = Field("all", description="Untuk analyse dan read_results: semua model, atau hanya model lengkap")
    model: Model = Field("", description="Untuk send: model yang dikirim")

    @model_validator(mode="after")
    def _only_what_applies(self) -> Run:
        """Pekerjaan di Civil NX tidak dimulai dengan permintaan yang setengahnya diabaikan."""
        for name, actions in (("model", ("send",)), ("models", ("analyse", "read_results"))):
            if name in self.model_fields_set and self.action not in actions:
                raise ValueError(f"{name} tidak berlaku untuk {self.action}, hanya untuk {' dan '.join(actions)}; tidak ada yang dijalankan")
        return self


class Export(Args):
    what: Literal["excel", "sections_dxf", "elevation_dxf", "plan_dxf", "model_3d_dxf", "model_3d_solid_dxf", "mct", "loads_mct",
                  "foundation_excel", "rebar_excel", "drawings_dxf", "drawings_pdf", "drawings_zip", "report_pdf"] = Field(
        description="excel: tabel segmen, tendon, dan stage; mct: seluruh model; loads_mct: beban layan dan kombinasi saja; foundation_excel: reaksi "
        "fondasi dan masukan GROUP; rebar_excel: tulangan box setiap segmen; drawings_*: lembar A3 siap cetak (drawings_dxf perlu group, "
        "drawings_zip berisi DXF dan PDF); report_pdf: laporan perhitungan, bab dan kopnya dari halaman Gambar & Laporan")
    model: Model = ""
    group: Literal["", "umum", "segmentasi", "tahapan", "tendon", "tulangan", "pier"] = Field(
        "", description="Kelompok gambar untuk drawings_*; kosong = semua yang bisa dibuat")


# --- daftar --------------------------------------------------------------------------------

class Tool(NamedTuple):
    name: str
    title: str
    args: type[Args]
    writes: bool                  # mengubah desain, file, atau Civil NX
    about: str

    def changes(self, args: Args) -> bool:
        """Permintaan ini mengubah sesuatu. Melihat usulan dan daftar proyek terakhir tidak."""
        return self.writes and bool(getattr(args, "use", True)) and not (isinstance(args, Open) and not args.path)


TOOLS = (
    Tool("bcat_status", "Keadaan bcat", Status, False,
         "Proyek yang terbuka di aplikasi bcat, status setiap halaman, model yang dianalisis dan apakah masih sesuai desain, serta pekerjaan yang "
         "berjalan. Mulai dari sini. Dengan wait_seconds alat ini juga memantau pekerjaan dari bcat_run dan bcat_open."),
    Tool("bcat_issues", "Temuan", Issues, False, "Kesalahan dan peringatan di setiap halaman, sama dengan yang tampil di layar pengguna."),
    Tool("bcat_read", "Baca isian", Read, False,
         "Isi satu bagian proyek, dengan nama, satuan, batas, dan artinya. Pakai ini untuk mengetahui alamat isian sebelum bcat_edit."),
    Tool("bcat_segments", "Segmen dan beratnya", Segments, False,
         "Panjang, stasiun, volume, berat basah, dan pemakaian kapasitas traveller setiap segmen, juga closure dan SGCW."),
    Tool("bcat_tendons", "Tendon", Tendons, False, "Letak dan angkur tendon, kapasitas momen kantilever, atau tegangan strand hasil analisis."),
    Tool("bcat_stages", "Construction stage", Stages, False,
         "Daftar construction stage dengan hari dan lamanya, atau group, boundary, dan beban yang berubah di satu stage. Namanya sama dengan di Civil NX."),
    Tool("bcat_loads", "Load case dan kombinasi", Loads, False,
         "Load case dengan artinya, atau kombinasi dengan faktornya sampai beban asalnya. Namanya sama dengan di Civil NX."),
    Tool("bcat_model_map", "Peta model", Map, False,
         "Penghubung desain dengan model di Civil NX, dari kedua arah: nomor elemen, node, penampang, group, stage, dan tendon untuk satu segmen atau "
         "pier, atau segmen mana yang memuat satu elemen. Jawabannya menyebut nama file modelnya dan apakah masih sama dengan desain sekarang. "
         "Sebelum mencocokkan dengan alat MIDAS, pastikan model itu yang terbuka di Civil NX."),
    Tool("bcat_stresses", "Tegangan beton", Stresses, False,
         "Tegangan lentur dan principal di web terhadap batas AASHTO, MPa, tarik positif: ringkasan, per ujung elemen, atau asal satu angka."),
    Tool("bcat_forces", "Gaya dalam", Forces, False,
         "N, Vy, Vz, T, My, Mz di ujung elemen dek (kN, kNm, sumbu dan tanda seperti Beam Force di Civil NX) untuk satu kombinasi, load case, stage, atau "
         "selubung. Tanpa letak: satu ujung elemen paling menentukan di setiap segmen."),
    Tool("bcat_reactions", "Reaksi dan gaya bearing", Reactions, False,
         "Reaksi perletakan, gaya di dasar pier untuk fondasi, atau gaya bearing, untuk satu pengecekan, kombinasi, load case, atau stage."),
    Tool("bcat_displacements", "Perpindahan dek", Displacements, False,
         "Lendutan beban hidup terhadap batasnya, atau perpindahan dek (mm) untuk satu pengecekan, kombinasi, load case, atau stage."),
    Tool("bcat_rebar", "Tulangan box", Rebar, False,
         "Tulangan lentur, geser, dan torsi memanjang setiap segmen, kebutuhannya di setiap potongan, atau hitungan satu potongan langkah demi langkah. "
         "Lentur melintang belum termasuk. Perlu dihitung dulu dengan bcat_run rebar."),
    Tool("bcat_precamber", "Precamber", Precamber, False,
         "Precamber dan elevasi set-out setiap joint, elevasi form traveller sebelum dicor, tabel lendutan per construction stage (Current, "
         "Accumulative, Target), atau selisih kedua ujung closure. Dihitung dari hasil analisis model lengkap yang sesuai desain sekarang."),
    Tool("bcat_edit", "Ubah isian", Edit, True,
         "Ubah satu atau beberapa isian di proyek yang terbuka. Langsung berlaku di layar pengguna sebagai satu langkah Undo, dengan pemeriksaan yang sama "
         "seperti bila diketik. Jawabannya menyebut yang berubah serta temuan baru dan yang hilang. Isian khusus: spans.N.length = panjang bentang dari "
         "as ke as; spans = [75, 120, 75] menyusun ulang semua pier dan bentang; loads atau loads.wind, loads.thermal, loads.seismic, dan "
         "loads.construction = \"default\" mengisinya dengan nilai awal; precamber.equipment.<kunci> = equipment deflection satu pengecoran, dengan "
         "kunci dari bcat_precamber setting; rebar.bars.<segmen>.<bagian> = {\"diameter\": 25, \"spacing\": 100, \"count\": 1} mengganti tulangan "
         "usulan, atau null untuk kembali ke usulan."),
    Tool("bcat_propose", "Usulan", Propose, True,
         "Lihat usulan bcat untuk segmen, tendon kantilever, tendon bawah, atau hasil iterasi, lalu pakai dengan use=true."),
    Tool("bcat_undo", "Undo dan Redo", Undo, True, "Batalkan perubahan terakhir di proyek, termasuk yang dibuat pengguna, atau ulangi."),
    Tool("bcat_open", "Buka proyek", Open, True,
         "Buka file proyek di aplikasi. Bila ada perubahan yang belum disimpan, pengguna ditanya dulu di layarnya."),
    Tool("bcat_save", "Simpan proyek", Save, True,
         "Simpan proyek ke file yang sudah dibuka. Proyek yang belum punya file harus disimpan pengguna dengan Simpan sebagai."),
    Tool("bcat_run", "Jalankan", Run, True,
         "Mulai pekerjaan dengan Civil NX atau perkiraan iterasi. Langsung kembali; pantau dengan bcat_status wait_seconds. Bila model lain terbuka di Civil "
         "NX atau nama modelnya sudah dipakai, pengguna ditanya dulu di layarnya. Analisis satu model biasanya beberapa menit."),
    Tool("bcat_export", "Ekspor", Export, True,
         "Tulis satu file ke folder Ekspor di sebelah file proyek. File yang sudah ada tidak ditimpa."),
)
BY_NAME = {t.name: t for t in TOOLS}
