# Balance Cantilever Analysis Tool

Aplikasi desktop untuk mendesain jembatan **box girder balance cantilever** cor di tempat dalam satu file proyek: segmentasi, tendon, construction stage, beban, cek tegangan, tulangan box, precamber, sampai gambar dan laporan. Model dan analisisnya dijalankan di **MIDAS Civil NX**.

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
| Tulangan Box | Tulangan lentur, geser, dan torsi memanjang setiap segmen menurut AASHTO LRFD 2020, dicek terhadap semua kombinasi; ekspor Excel dan lembar hitung PDF. Lentur melintang belum termasuk |
| Precamber | Elevasi set-out, elevasi form traveller, tabel setiap stage, dan cek closure dari hasil analisis; lembar A3, plot, DXF, Excel, dan CSV |
| Pratinjau & Ekspor | Model 3D, DXF, dan tabel Excel |
| Gambar & Laporan | Gambar A3 siap cetak untuk segmentasi, tahapan, tendon, tulangan box, dan pier (DXF dan PDF), serta laporan perhitungan PDF dengan sampul, daftar isi, bab, dan lampiran |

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
| [3] Versi tertentu | pasang versi bertag, misalnya `v0.5.1` | perlu |
| [4] Sekali jalan | jalankan tanpa memasang permanen | perlu |
| [5] Di peramban | bila jendela aplikasi tidak muncul | tidak perlu |
| [6] Hapus | lepas dari PC; berkas proyek tidak ikut terhapus | tidak perlu |

### Lewat terminal

| Cara | Perintah |
|---|---|
| Pasang permanen | `uv tool install --python 3.11 "bcat @ https://github.com/kikifadilah31/balance-cantilever-analysis-tool/archive/refs/heads/main.zip"` |
| Versi tertentu | ganti `refs/heads/main.zip` dengan `refs/tags/v0.5.1.zip` |
| Perbarui | ulangi perintah pasang dengan tambahan `--force --reinstall-package bcat` |
| Sekali jalan | `uvx --python 3.11 --from "bcat @ https://github.com/kikifadilah31/balance-cantilever-analysis-tool/archive/refs/heads/main.zip" bcat` |
| Hapus | `uv tool uninstall bcat` |

### Masalah umum

| Gejala | Penyelesaian |
|---|---|
| `bcat` tidak dikenali di terminal | jalankan `uv tool update-shell`, lalu buka terminal baru |
| Pemasangan gagal saat memperbarui | tutup bcat yang sedang terbuka, dan Claude Desktop bila bcat didaftarkan di sana, lalu ulangi |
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

Halaman **Tulangan Box** memakai hasil analisis itu. Klik **Hitung tulangan**, lalu periksa usulan setiap segmen; tulangannya bisa diganti dan langsung dicek ulang. Lentur melintang pelat dan web belum dihitung, jadi sengkang dan tulangan pelatnya belum final. **Unduh lembar hitung** menyimpan hitungan lengkapnya sebagai PDF, untuk potongan yang menentukan atau untuk satu potongan dan kombinasi yang dipilih di Rincian potongan.

Halaman **Precamber** memakai hasil analisis itu. Isi *equipment deflection*, yaitu lendutan traveller saat memikul beton basah, di tab Setting traveller; yang kosong dihitung 0.

Halaman **Gambar & Laporan** membuat lembar A3 berkop dan laporan perhitungan. Isi kop, riwayat revisi, logo, dan gambar sampulnya di tab Kop. Bab yang memerlukan hasil analisis atau **Hitung tulangan** menyebutkannya bila belum tersedia.

## Menjalankan dari kode sumber

```powershell
uv run bcat
```

## Dipakai bersama Claude

Lewat MCP bcat, Claude Desktop bisa membaca desain dan hasil analisis di bcat, mengubah isiannya, dan menjalankan analisisnya. Ini pilihan; semua fitur bcat bisa dipakai tanpa Claude.

1. Tutup Claude Desktop sepenuhnya: klik kanan ikonnya di system tray, lalu **Quit**. Claude menulis ulang file pengaturannya saat ditutup.
2. Daftarkan bcat di Claude. File pengaturan yang lama dicadangkan di sebelahnya, dan isi lainnya tidak diubah.

   ```powershell
   bcat-mcp pasang
   ```

3. Buka bcat dengan proyeknya, buka Claude, lalu mulai percakapan baru.

Claude bekerja di bcat yang sedang terbuka, jadi setiap perubahannya langsung terlihat dan bisa dibatalkan dengan Undo. Yang boleh dilakukannya diatur di menu **Sambungan Claude**: membaca dan mengubah, membaca saja, atau tidak sama sekali. Isi proyek yang dibaca Claude masuk ke percakapannya, jadi datanya keluar dari komputer ini. MAPI-Key tidak pernah ikut.

Untuk melepasnya, jalankan `bcat-mcp lepas`. Tutup Claude dulu sebelum memperbarui bcat, karena selama terbuka Claude memakai berkasnya.
