"""Label dan teks tetap yang tampil di layar.

Dikumpulkan di satu tempat supaya antarmuka (``ui_nicegui``), laporan, dan
pesan validasi memakai istilah yang sama untuk nilai yang sama. Modul ini
sengaja tidak meng-import apa pun, persis seperti :mod:`bcat.sni.rumus`.

Penerjemahan ke bahasa Inggris pada fase publik cukup menyentuh berkas ini.
"""

from __future__ import annotations

TEKS = {
    "judul_app": "SNI-MCT Generator",
    "sub_app": "Beban dan kombinasi jembatan SNI 1725:2016, dengan MCT MIDAS Civil NX",
    "disclaimer_judul": "Disclaimer",
    "belum_generate": "Belum ada hasil generate. Buka halaman **8. Generate** lebih dulu.",
    "input_berubah": (
        "Input berubah setelah generate terakhir. Buka **8. Generate** dan jalankan ulang "
        "agar keluaran cocok dengan konfigurasi saat ini."
    ),
    "generate_eksplisit": (
        "Generate bersifat eksplisit: hasil dan validasi tidak berubah diam-diam saat "
        "Anda mengubah input."
    ),
}

LABEL_MATERIAL = {
    "baja": "Baja",
    "aluminium": "Aluminium",
    "beton_pracetak": "Beton pracetak",
    "beton_cor_di_tempat": "Beton dicor di tempat",
    "kayu": "Kayu",
}
LABEL_KONDISI_MA = {
    "umum": "Umum",
    "umum_utilitas": "Umum - termasuk utilitas (layan 1,30)",
    "khusus_terawasi": "Khusus (terawasi)",
}
LABEL_KEPENTINGAN = {
    "sangat_penting": "Sangat penting (gamma_EQ = 0,50)",
    "penting": "Penting (gamma_EQ = 0,30)",
    "standar": "Standar (gamma_EQ = 0)",
}
LABEL_TIPE = {"sederhana": "Bentang sederhana", "menerus": "Bentang menerus"}
LABEL_MODE_POLA = {
    "auto": "Otomatis (penuh untuk n <= 3, tereduksi untuk n > 3)",
    "penuh": "Penuh - 2^n - 1 pola",
    "tereduksi": "Tereduksi",
    "kustom": "Kustom",
}
LABEL_MODE_REFERENSI = {
    "dua_tingkat": "Dua tingkat - TD dipecah BTR+BGT lalu dibungkus combo TD_n (default)",
    "dua_tingkat_penuh": "Dua tingkat penuh - setiap load case dibungkus combo (gaya Excel V0.5)",
    "flat": "Flat - seluruh baris merujuk load case statik langsung",
}
LABEL_MODE_GEMPA = {
    "response_spectrum": "Response spectrum",
    "static_equivalent": "Static equivalent",
}
LABEL_LAYAN_II = {
    "auto": "Otomatis - aktif hanya bila material baja",
    "aktif": "Selalu aktif",
    "nonaktif": "Selalu nonaktif",
}
#: Penjelasan pilihan komponen bangunan atas (SNI 1725 Tabel 29), kedua antarmuka.
CATATAN_KOMPONEN_ANGIN = (
    "Tabel 29 menentukan tekanan angin dasar P_B, kolom Tabel 30 untuk sudut serang, dan "
    "gaya minimum Ps.9.6.1.1: rangka/pelengkung 4,4 tekan + 2,2 hisap kN/m (total 6,6), "
    "balok 4,4 kN/m. Permukaan datar: kolom gelagar diskalakan 0,0019/0,0024, minimum 4,4."
)
LABEL_FAKTOR_SH = {
    "sni": "SNI Tabel 21: 0,50 (non-segmental, inersia bruto)",
    "inersia_efektif": "1,00: inersia efektif / retak atau pilar baja (SNI Ps.6.1)",
    "segmental": "Segmental: ikut faktor MS (AASHTO 2020 Tabel 3.4.1-3)",
}
LABEL_MODE_PRATEGANG = {
    "terpisah": "Terpisah - PR primer + PR_SEC sekunder (model dengan construction stage)",
    "total": "Total - satu load case PR berisi primer + sekunder (model tanpa CS)",
}
CATATAN_PRATEGANG = (
    "Model tanpa construction stage: load case tendon statik di MIDAS sudah memberi efek "
    "total, jadi pilih <b>Total</b>; combo perantaranya <code>C_PR_TOTAL</code> dan PR_SEC "
    "tidak dipakai (target gempa yang memakai PR_SEC otomatis memakai PR total). Model "
    "dengan construction stage: hasil Tendon Primary dan Tendon Secondary terpisah, pilih "
    "<b>Terpisah</b>; kombinasi menjumlahkan <code>C_PR</code> + <code>C_PR_SEC</code>."
)
LABEL_EDISI_AASHTO = {
    "2020": "AASHTO LRFD 9th Ed. 2020 (Tabel 5.12.5.3.3-1, Ps.5.12.5.3.4)",
    "2007": "AASHTO LRFD 4th Ed. SI 2007 (Tabel 5.14.2.3.3-1, Ps.5.14.2.3.4)",
}
#: Catatan kombinasi masa konstruksi, dipakai kedua antarmuka.
CATATAN_KONSTRUKSI = (
    "Kombinasi masa konstruksi AASHTO LRFD: layan a - f (Tabel 5.12.5.3.3-1; WS = EWK), "
    "kekuatan kondisi kecelakaan KK1/KK2 (Ps.5.12.5.3.4a), dan khusus edisi 2020 Kuat I/III/V "
    "bangunan bawah (Ps.5.12.5.3.4b; SNI 1725 Ps.6.2.1). MA belum terpasang, lalu lintas tidak "
    "ditinjau. Beban DIFF, U, CLL, CEQ, CLE, WUP, WE, A, AI diaktifkan di halaman Load Case dan "
    "besarannya dimodelkan sendiri di MIDAS."
)
KETERANGAN_EDISI = {
    "2007": (
        "Kuat I/III/V konstruksi (K1_K, K3_K, K5_K) hanya ada di edisi 2020; edisi 2007 hanya "
        "punya kombinasi kekuatan Ps.5.14.2.3.4 (KK1/KK2). WS baris c, d = 0,7; e, f = 0,3."
    ),
    "2020": (
        "Edisi 2020: WS (EWK) = 1,0 pada baris c - f; Kuat I/III/V konstruksi berlaku untuk "
        "bangunan bawah dengan DIFF/CEQ ikut faktor MS."
    ),
}
LABEL_SUMBER_BEBAN = {
    "statik": "Load case statik - dimodelkan langsung di MIDAS",
    "construction_stage": "Construction stage - diambil dari hasil tahapan pelaksanaan",
}
LABEL_MODE_PROYEK = {
    "hitung": "Hitung beban saja",
    "midas": "Hitung beban + MIDAS",
}
KETERANGAN_MODE_PROYEK = {
    "hitung": (
        "Besaran beban dan kombinasi sebagai CSV dan PDF. Isian khusus MIDAS disembunyikan, "
        "nilainya tetap tersimpan."
    ),
    "midas": "Besaran beban, kombinasi, dan berkas MCT untuk diimpor ke MIDAS Civil NX.",
}
LABEL_ITYPE = {0: "Add", 1: "Envelope", 2: "ABS", 3: "SRSS"}
LABEL_MODE_ELEMEN = {"group": "Nama Structure Group", "id": "Daftar ID elemen / node"}
LABEL_BENTUK_TB = {
    "merata": "Merata - beban garis pada seluruh elemen bentang terbeban",
    "terpusat": "Terpusat - satu gaya per bentang terbeban, di titik BGT",
}
LABEL_RADIUS_PENENTU = {
    "terkecil": "Jari-jari terkecil di seluruh lengkung (konservatif)",
    "titik_bgt": "Jari-jari di titik BGT",
}
LABEL_SISI = {"kiri": "Kiri arah STA bertambah", "kanan": "Kanan arah STA bertambah"}
LABEL_KONDISI_HULU = {
    "lahan_terbuka": "Lahan terbuka",
    "sub_urban": "Sub urban",
    "kota": "Kota",
}
LABEL_MODE_SUDUT_ANGIN = {
    "transversal": "Transversal saja - sudut serang 0, varian P / N",
    "transversal_longitudinal": (
        "Transversal + longitudinal - sudut serang Tabel 30, memanjang + dan -"
    ),
}
LABEL_SUMBER_TINGGI = {
    "manual": "Manual - satu H konstan untuk seluruh jembatan",
    "penampang": "Dari penampang MCT model + tinggi tambahan - beban trapezoidal per elemen",
}


LABEL_SUMBER_PANJANG = {
    "model": "Dari tabel panjang elemen (jumlah L per bentang)",
    "geometri": "Dari angka bentang di halaman Geometri & Material",
}


#: Arti token pada nama kombinasi (PRD §5.3 + token tambahan tools).
GLOSARIUM_TOKEN = {
    "K1..K5": "Kuat I sampai Kuat V",
    "E1 / E2": "Ekstrem I (gempa) / Ekstrem II (tumbukan atau banjir)",
    "S1..S4": "Daya layan I sampai IV",
    "FT": "Fatik",
    "ASD_NG / ASD_EQ": (
        "Kombinasi tegangan izin cek daya dukung fondasi: tanpa gempa (= Layan I) "
        "dan dengan gempa (= Ekstrem I dengan gempa x 0,70)"
    ),
    "FT_INF": "Fatik infinit (faktor beban hidup 1,50)",
    "EK": "Ekstrem I saat konstruksi (kombinasi E1_K)",
    "KA..KF / KK1, KK2": "Kombinasi masa konstruksi AASHTO baris a - f / kekuatan kecelakaan",
    "K1_K / K3_K / K5_K": "Kuat I / III / V saat konstruksi (bangunan bawah, AASHTO 2020)",
    "_TC / _TV / _EU": "Sub-varian Ekstrem II: tumbukan kendaraan / kapal / banjir",
    "_STR / _PIER / _PDS": "Target desain gempa (nilai R berbeda)",
    "_L<n>": "Indeks pola papan catur ke-n",
    "_MX / _MN": "Varian gamma_p maksimum / minimum (Pasal 6.1)",
    "_TP / _TN": "Temperatur naik / turun - seragam (EUN) dan gradien (TG) sekaligus",
    "_UG / _UD": "gamma_EUn untuk gaya / deformasi",
    "_WP / _WN": "Angin arah positif / negatif - pada struktur (EWS) dan kendaraan (EWL)",
    "_S<n>": "Skenario penurunan ke-n",
    "_VP / _VN": "Gempa vertikal ekivalen ke bawah / ke atas (+/-25 % DL)",
    "_X000 / _Y015": "Sumbu gempa dominan + sudut serang 3 digit derajat",
    "_X000PP": "Idem, ditambah tanda komponen dominan & ortogonal (static equivalent)",
}
