"""Warna, kartu, tabel, dan bawaan isian di satu tempat, untuk tema terang dan gelap."""

from __future__ import annotations

import json
import re

from nicegui import ui

from bcat.ui.save_script import SAVE_SCRIPT

CSS = """
:root {
  --latar: #f5f7fb; --permukaan: #ffffff; --garis: #e2e6ed; --sorot: rgba(37,99,235,.10);
  --tinta: #1b2330; --redup: #586174; --radius: 14px; --header: 58px;
  --bayang: 0 1px 2px rgba(15,23,42,.05);
  /* gambar dan grafik */
  --seri-1: #257de0; --seri-2: #f47230; --seri-3: #1baf7a; --bahaya: #dc3c3d; --awas: #a16207; --baik: #0a7d1b;
  --beton: #d5d9e0; --beton-tepi: #374151; --beton-gelap: #aeb6c3; --sambung: #6aabf1; --perancah: #b9e6dc;
  --netral: #eef0f4; --tarik: #d22f2f; --tekan: #1c56b0;
}
body.body--dark {
  --latar: #121620; --permukaan: #1e2430; --garis: #2d3545; --sorot: rgba(96,165,250,.16);
  --tinta: #e8ecf3; --redup: #a4aec0; --bayang: none;
  --seri-1: #338ced; --seri-2: #e76624; --seri-3: #199e70; --bahaya: #ff7b7b; --awas: #f2c037; --baik: #4cc764;
  --beton: #3b4557; --beton-tepi: #cbd3e0; --beton-gelap: #56627a; --sambung: #2370cd; --perancah: #1f6b5c;
  --netral: #333c4c; --tarik: #ff7a70; --tekan: #6fb0ff;
}
body { font-family: Inter, Roboto, 'Segoe UI', sans-serif; color: var(--tinta); }
html, body.body--light, body.body--dark { background: var(--latar) !important; }
.latar { background: var(--latar); }
/* !important Quasar tidak bisa ditimpa langsung, jadi lewat variabelnya. */
.body--light .text-warning { --q-warning: #a16207; }
.body--dark .q-page-container .text-primary, .body--dark .q-drawer .text-primary,
.body--dark .q-dialog .text-primary, .body--dark .q-footer .text-primary { --q-primary: #7db0fb; }
.body--dark .text-negative { --q-negative: #ff7b7b; }

.kartu { background: var(--permukaan); border: 1px solid var(--garis);
  border-radius: var(--radius); box-shadow: var(--bayang); }
.judul-kartu { font-size: 1rem; line-height: 1.5; font-weight: 600; }
.judul-bagian { font-size: .875rem; line-height: 1.4; font-weight: 600; }
.teks-sub { font-size: .875rem; line-height: 1.5; color: var(--redup); }
.teks-bantu { font-size: .75rem; line-height: 1.5; color: var(--redup); }
.pesan-claude { margin-top: 64px; }                        /* di bawah bilah atas; di kaki halaman ada pengingat analisis */
.angka { font-variant-numeric: tabular-nums; }

/* Isian di kiri, hasil di kanan; mengikuti lebar wadah, bukan jendela. */
.tata-wadah { width: 100%; container-type: inline-size; }
.tata { display: grid; grid-template-columns: minmax(0, 1fr); gap: 20px; align-items: start; }
.tata > * { min-width: 0; }
@container (min-width: 900px) {
  .tata { grid-template-columns: minmax(0, 420px) minmax(0, 1fr); }
}
.isian { display: grid; width: 100%; gap: 10px 12px; align-items: start;
  grid-template-columns: repeat(auto-fill, minmax(var(--lebar, 150px), 1fr)); }

.daftar-contoh { display: grid; width: 100%; gap: 14px; grid-template-columns: repeat(auto-fill, minmax(310px, 1fr)); }
.contoh { display: flex; flex-direction: column; gap: 2px; padding: 14px; text-align: left; font: inherit; color: inherit;
  background: var(--permukaan); border: 1px solid var(--garis); border-radius: 12px; cursor: pointer; }
.contoh:hover, .contoh:focus-visible { border-color: var(--seri-1); background: var(--sorot); outline: none; }
.gambar-contoh { width: 100%; aspect-ratio: 400 / 100; margin-bottom: 8px; }
.gambar-contoh svg { display: block; width: 100%; height: 100%; }

.nav-item { border-radius: 10px; margin: 1px 8px; padding: 5px 12px; }
.nav-item .q-item__section--avatar { min-width: 36px; padding-right: 8px; }
.nav-aktif { background: var(--sorot); }
/* Peringatan di bawah layar, supaya isian di atasnya tidak bergeser saat muncul. */
.pengingat { background: color-mix(in srgb, var(--awas) 14%, var(--permukaan)) !important; color: var(--tinta) !important;
  border-top: 1px solid var(--awas); }
.nomor-temuan { width: 22px; height: 22px; border: 2px solid; border-radius: 50%; font-size: .72rem; font-weight: 600;
  display: flex; align-items: center; justify-content: center; }

/* Tabel: angka rata kanan, kepala menempel saat digulir ke samping. */
.tabel-wadah { width: 100%; overflow-x: auto; }
.tabel { border-collapse: collapse; width: 100%; font-size: .8125rem; font-variant-numeric: tabular-nums; }
.tabel th { font-weight: 600; color: var(--redup); text-align: right; vertical-align: bottom;
  padding: 6px 10px; border-bottom: 1px solid var(--garis); line-height: 1.3; }
.tabel th small { font-weight: 400; display: block; }
.tabel td { text-align: right; padding: 5px 10px; border-bottom: 1px solid var(--garis); white-space: nowrap; }
.tabel tr:last-child td { border-bottom: 0; }
.tabel .kiri { text-align: left; }
.tabel td.kalimat { white-space: normal; min-width: 180px; }
.tabel td small { display: block; color: var(--redup); }
.tabel .kelompok td { font-weight: 600; padding-top: 12px; }
.tabel .subjumlah td { font-weight: 600; }
.tabel .terpilih td { background: var(--sorot); font-weight: 600; }
.tabel .salah { color: var(--bahaya); font-weight: 600; }
.tabel .utama { font-weight: 700; }
.tabel th.induk { text-align: center; }
.tabel .q-field { min-width: 84px; margin-left: auto; }
.tabel .kiri .q-field { margin-left: 0; }
.tabel .q-field--dense .q-field__control, .tabel .q-field--dense .q-field__marginal { height: 32px; min-height: 32px; }
.tabel .q-field--dense .q-field__native { min-height: 32px; padding: 0; }
.tabel .q-field input { text-align: right; }
.tabel .kiri .q-field input { text-align: left; }
.tabel .q-field--error .q-field__bottom { white-space: normal; text-align: left; max-width: 190px; }

.tabel-tinggi { max-height: 380px; overflow-y: auto; }
.tabel-stage { max-height: 560px; overflow: auto; }
.tabel-stage .tabel { border-collapse: separate; border-spacing: 0; }
.tabel-stage thead, .tabel-stage tfoot { position: sticky; z-index: 2; background: var(--permukaan); }
.tabel-stage thead { top: 0; } .tabel-stage tfoot { bottom: 0; }
.tabel-stage th { padding: 3px 8px; font-weight: 500; vertical-align: middle; white-space: nowrap; }
.tabel-stage td { padding: 3px 8px; }
.tabel-stage thead tr:not(:last-child) th { border-bottom: 0; }
.tabel-stage th.kiri { position: sticky; left: 0; z-index: 1; background: var(--permukaan); border-right: 1px solid var(--garis); }
.tabel-stage tbody th.kiri { color: var(--tinta); }
.tabel-stage tfoot th, .tabel-stage tfoot td { border-top: 1px solid var(--redup); font-weight: 700; color: var(--tinta); }
.tabel-stage .aktif, .kotak-warna.aktif { background: color-mix(in srgb, var(--seri-2) 16%, var(--permukaan)); }
.tabel-stage .form, .kotak-warna.form { background: color-mix(in srgb, var(--seri-3) 24%, var(--permukaan)); }
.tabel-stage .terpilih th.kiri { box-shadow: inset 3px 0 0 var(--seri-1); font-weight: 700; }
.tabel-stage .terpilih td { background-image: linear-gradient(var(--sorot), var(--sorot)); }
.kotak-warna { width: 14px; height: 14px; border-radius: 3px; border: 1px solid var(--garis); }
.rincian-tegangan { scroll-margin-top: 76px; }
.tabel-tinggi thead th { position: sticky; top: 0; background: var(--permukaan); z-index: 1; }
.pilihan tbody tr { cursor: pointer; }
.pilihan tbody tr:hover td { background: var(--sorot); }
.pilihan button { font: inherit; color: inherit; background: none; border: 0; padding: 0; cursor: pointer; text-align: left; }
.pilihan button:focus-visible { outline: 2px solid var(--seri-1); outline-offset: 2px; }

.matriks td { padding: 2px; text-align: center; }
.matriks th { text-align: center; padding: 6px 2px; }
.matriks .kiri { text-align: left; padding-left: 4px; }
.matriks .kiri small { display: block; color: var(--redup); }
.matriks button { width: 100%; min-width: 44px; min-height: 40px; padding: 2px; border-radius: 6px; line-height: 1.3; cursor: pointer;
  border: 1px solid transparent; font: inherit; color: inherit; background: none; }
.matriks button:hover { border-color: var(--garis); }
.matriks button:focus-visible { outline: 2px solid var(--seri-1); }
.matriks .nol { color: var(--redup); }
.matriks .diganti { background: color-mix(in srgb, var(--seri-2) 20%, transparent); font-weight: 600; color: inherit; }
.matriks .dipilih { border-color: var(--seri-1); }

.rapat .tabel td, .rapat .tabel th { padding-left: 5px; padding-right: 5px; }
.rapat .tabel .q-field--outlined .q-field__control { padding: 0 8px; }
.tabel-tendon .tabel .q-field { min-width: 52px; }
.tabel-tendon .tabel .q-field--outlined .q-field__control { padding: 0 6px; }
.tabel-tendon .tabel .q-select__dropdown-icon { font-size: 16px; }
.tabel-tendon .tabel .q-field__append { padding-left: 2px; }
.tabel-tendon .tabel td, .tabel-tendon .tabel th { padding-left: 2px; padding-right: 2px; }

.simbol sub { font-size: .72em; line-height: 0; }

.pratinjau { min-height: 200px; }
.lembar { display: block; width: 100%; height: auto; border: 1px solid var(--garis); background: #fff; cursor: zoom-in; }
.daftar-ekspor { display: grid; grid-template-columns: max-content 1fr; gap: 8px 16px; align-items: center; }
.isi-logo img { max-width: 260px; max-height: 150px; padding: 8px; border: 1px solid var(--garis); background: #fff; object-fit: contain; }
.gambar { width: 100%; }
.gambar svg { width: 100%; height: auto; display: block; }
.gambar-lebar { width: 100%; min-width: 0; overflow-x: auto; }
.gambar-lebar .gambar { min-width: 780px; }
.gambar text { font-family: inherit; fill: var(--tinta); }
.gambar .redup { fill: var(--redup); }
.wadah-gambar { position: relative; width: 100%; }
.simpan-gambar { position: absolute; top: 4px; right: 4px; width: 32px; height: 32px; padding: 0; opacity: 0; cursor: pointer; z-index: 2;
  border: 1px solid var(--garis); border-radius: 8px; background: var(--permukaan); color: var(--tinta); transition: opacity .12s; }
.simpan-gambar::before { content: ''; display: block; width: 18px; height: 18px; margin: 6px; background: currentColor;
  mask: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath d='M5 20h14v-2H5v2zM19 9h-4V3H9v6H5l7 7 7-7z'/%3E%3C/svg%3E") center / contain no-repeat; }
.wadah-gambar:hover > .simpan-gambar, .simpan-gambar:focus-visible, .simpan-gambar[aria-expanded=true] { opacity: 1; }
.simpan-gambar:hover { background: color-mix(in srgb, var(--seri-1) 14%, var(--permukaan)); }
.simpan-gambar:focus-visible, .menu-gambar button:focus-visible { outline: 2px solid var(--seri-1); }
@media (hover: none) { .simpan-gambar { opacity: .75; } }
.menu-gambar { position: fixed; z-index: 7000; display: flex; flex-direction: column; min-width: 190px; padding: 4px; border-radius: 10px;
  background: var(--permukaan); color: var(--tinta); border: 1px solid var(--garis); box-shadow: 0 6px 20px rgba(15,23,42,.18); }
.menu-gambar button { display: flex; align-items: baseline; gap: 10px; padding: 7px 10px; border: 0; border-radius: 7px; background: none;
  color: inherit; font: inherit; font-size: .875rem; text-align: left; cursor: pointer; }
.menu-gambar button:hover, .menu-gambar button:focus-visible { background: var(--sorot); }
.menu-gambar b { min-width: 38px; font-weight: 600; }
.menu-gambar span { font-size: .75rem; color: var(--redup); }
.notasi { background: #fff; border-radius: 10px; padding: 10px; width: 100%; }
"""

#: Tip untuk bagian gambar SVG yang punya ``data-tip``.
TIP_SCRIPT = """<script>
(function () {
  if (window.__bcatTip) return;
  window.__bcatTip = true;
  let tip = null;
  document.addEventListener('mousemove', (ev) => {
    const el = ev.target && ev.target.closest ? ev.target.closest('[data-tip]') : null;
    if (!tip) {
      tip = document.createElement('div');
      tip.style.cssText = 'position:fixed;z-index:9999;pointer-events:none;display:none;' +
        'background:rgba(33,37,41,.95);color:#fff;font:12px Inter,Segoe UI,sans-serif;' +
        'padding:6px 9px;border-radius:6px;max-width:320px;line-height:1.5;white-space:pre-line';
      document.body.appendChild(tip);
    }
    if (!el) { tip.style.display = 'none'; return; }
    tip.textContent = el.dataset.tip;
    tip.style.display = 'block';
    const left = ev.clientX + 16 + tip.offsetWidth > window.innerWidth;
    tip.style.left = (left ? ev.clientX - 16 - tip.offsetWidth : ev.clientX + 16) + 'px';
    tip.style.top = Math.min(ev.clientY + 16, window.innerHeight - tip.offsetHeight - 8) + 'px';
  });
})();
</script>"""

#: Pintasan dan letak gulir. Isian yang sedang diketik dilepas dulu, supaya nilainya ikut tersimpan.
KEY_SCRIPT = """<script>
(function () {
  if (window.__bcatKeys) return;
  window.__bcatKeys = true;
  document.addEventListener('keydown', (ev) => {
    if (!(ev.ctrlKey || ev.metaKey) || ev.altKey) return;
    const name = {s: 'bcat-simpan', o: 'bcat-buka'}[ev.key.toLowerCase()];
    if (!name) return;
    ev.preventDefault();
    if (document.activeElement) document.activeElement.blur();
    setTimeout(() => emitEvent(name), 60);
  }, true);
  // Menambah baris menggambar ulang halaman. Penahan gulir peramban lalu kehilangan
  // pegangannya dan meloncat ke atas, jadi dimatikan sesaat setelah klik. Saat mengetik
  // penahan itu tetap perlu: temuan yang muncul di atas tabel tidak menggeser tabelnya.
  let timer = 0;
  const release = () => {
    const style = document.documentElement.style;
    style.overflowAnchor = document.body.style.overflowAnchor = 'none';
    clearTimeout(timer);
    timer = setTimeout(() => { style.overflowAnchor = document.body.style.overflowAnchor = ''; }, 1000);
  };
  document.addEventListener('click', release, true);
  // Halaman yang lama dihitung bisa selesai sesudah sedetik itu. Jadi begitu isinya diganti,
  // letak gulir terakhir dipasang kembali; kejadian gulir baru datang sesudah pemeriksaan ini.
  let place = 0;
  document.addEventListener('scroll', () => { place = window.scrollY; }, {passive: true});
  new MutationObserver((changes) => {
    if (!changes.some((m) => m.removedNodes.length && m.target.classList && m.target.classList.contains('halaman'))) return;
    release();
    if (Math.abs(window.scrollY - place) > 1) window.scrollTo(0, place);
  }).observe(document.documentElement, {childList: true, subtree: true});
})();
</script>"""


#: Warna yang berbeda di tema gelap; gambar teknik yang disimpan memakai nilai terangnya.
COLORS = sorted(set(re.findall(r"(--[a-z0-9-]+):", CSS.partition("body {")[0])))


def install() -> None:
    """Pasang tema pada halaman yang sedang dibangun."""
    for kind in (ui.input, ui.select, ui.textarea):
        kind.default_props("outlined dense hide-bottom-space")
    ui.add_css(CSS)
    ui.add_head_html(TIP_SCRIPT)
    ui.add_head_html(KEY_SCRIPT)
    ui.add_head_html(SAVE_SCRIPT.replace("/*WARNA*/[]", json.dumps(COLORS)))
    ui.colors(primary="#2563eb", secondary="#1f4e79")
