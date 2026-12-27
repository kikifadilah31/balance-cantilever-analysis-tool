# Balance Cantilever Analysis Tool

Aplikasi desktop untuk mendesain jembatan **box girder balance cantilever** cor di tempat dalam satu file proyek: segmentasi, tendon, construction stage, beban, sampai cek tegangan. Model dan analisisnya dijalankan di **MIDAS Civil NX**.

Aplikasi berjalan lokal di PC Anda, dibangun dengan Python dan NiceGUI.

> Hasil aplikasi adalah alat bantu dan wajib diperiksa insinyur yang berwenang.

## Yang bisa dikerjakan

| Halaman | Isi |
|---|---|
| Tata Letak | 2 bentang atau lebih, empat jenis pier, alinyemen lurus, busur, dan spiral, lengkung vertikal, superelevasi |
| Penampang | Box satu sel, tinggi dan tebal berubah per pier, bagian solid |
| Segmentasi | Usulan pembagian segmen menurut kapasitas traveller, momen kantilever |
| Tendon | Usulan tendon kantilever, tendon bentang, M<sub>kap</sub>, cek tabrakan ducting |
| Construction Stage | Jadwal, urutan aktivasi, dan gambar setiap stage |
| Pembebanan dan Kombinasi | SNI 1725:2016 dan SNI 2833:2016, serta kombinasi masa konstruksi AASHTO LRFD 2020 |
| Kirim ke MIDAS | Lewat API Civil NX atau file MCT |
| Hasil Analisis | Satu tombol untuk kirim, analisis, dan baca hasil; tegangan lentur, principal stress web, dan tegangan tendon terhadap batasnya, reaksi, dan perpindahan per stage |
| Pratinjau & Ekspor | Model 3D, DXF, dan tabel Excel |

## Memasang

Aplikasi dipasang sekali (butuh internet), lalu berjalan lokal. Python dan git tidak perlu dipasang sendiri. Untuk Windows 10 atau 11.

### Cara termudah: `run_bcat.bat`

1. Unduh [`run_bcat.bat`](https://github.com/kikifadilah31/balance-cantilever-analysis-tool/raw/main/run_bcat.bat) (klik kanan > **Save link as**), simpan di mana saja, lalu klik dua kali. Bila Windows menampilkan *Windows protected your PC*, klik **More info** > **Run anyway**.
2. Bila [uv](https://docs.astral.sh/uv/) belum ada di PC itu, setujui pemasangannya.
3. Pilih **[2] Pasang / perbarui**. uv mengunduh Python 3.11 dan semua paket yang dibutuhkan, lalu aplikasinya terbuka.
4. Berikutnya cukup pilih **[1] Jalankan**.

| Menu | Fungsi | Internet |
|---|---|---|
| [1] Jalankan | buka versi terpasang | tidak perlu |
| [2] Pasang / perbarui | pasang atau ganti ke versi terbaru | perlu |
| [3] Versi tertentu | pasang versi bertag, misalnya `v0.4.0` | perlu |
| [4] Sekali jalan | jalankan tanpa memasang permanen | perlu |
| [5] Di peramban | bila jendela aplikasi tidak muncul | tidak perlu |
| [6] Hapus | lepas dari PC; berkas proyek tidak ikut terhapus | tidak perlu |

### Lewat terminal

| Cara | Perintah |
|---|---|
| Pasang permanen | `uv tool install --python 3.11 "bcat @ https://github.com/kikifadilah31/balance-cantilever-analysis-tool/archive/refs/heads/main.zip"` |
| Versi tertentu | ganti `refs/heads/main.zip` dengan `refs/tags/v0.4.0.zip` |
| Perbarui | ulangi perintah pasang dengan tambahan `--force --reinstall-package bcat` |
| Sekali jalan | `uvx --python 3.11 --from "bcat @ https://github.com/kikifadilah31/balance-cantilever-analysis-tool/archive/refs/heads/main.zip" bcat` |
| Hapus | `uv tool uninstall bcat` |

### Masalah umum

| Gejala | Penyelesaian |
|---|---|
| `bcat` tidak dikenali di terminal | jalankan `uv tool update-shell`, lalu buka terminal baru |
| Pemasangan gagal saat memperbarui | tutup bcat yang sedang terbuka, lalu ulangi |
| Jendela aplikasi tidak muncul | pilih **[5] Di peramban**, atau jalankan `bcat --browser` |

## Mulai memakai

Aplikasi dibuka dengan proyek contoh. Tujuh contoh lain, dari 2 sampai 5 bentang, ada di menu **Buka proyek contoh**. Semuanya untuk mencoba dan melihat cara mengisinya, bukan desain jadi.

Kerjakan halamannya dari atas ke bawah. Setiap halaman menandai bagian yang kurang atau salah, dan semua perubahan bisa dibatalkan.

```powershell
bcat                          # jendela aplikasi
bcat Jembatan.bcat.json       # langsung membuka proyek
bcat --browser                # di peramban
```

## Menyambungkan ke MIDAS Civil NX

Diuji dengan Civil NX 2027 v1.1.

1. Buka Civil NX, lalu klik **Apps > Connect**.
2. Di halaman **Hasil Analisis**, pilih folder model dan klik **Jalankan analisis**. Aplikasi mengirim model, menjalankan analisisnya, lalu membaca hasilnya.

Data model dikirim lewat server MIDAS di internet. MAPI-Key dibaca dari Civil NX dan tidak pernah disimpan aplikasi ini. Bila tidak terbaca, isi sendiri di bagian **Sambungan**; isian itu hilang saat aplikasi ditutup. Tanpa sambungan API, model bisa disimpan sebagai file MCT.

## Menjalankan dari kode sumber

```powershell
uv run bcat
```
