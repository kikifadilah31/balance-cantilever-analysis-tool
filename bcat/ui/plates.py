"""Gambar siap cetak dari hitungan aplikasi: sumber datanya, dan sebab satu kelompok belum bisa dibuat."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from bcat.drawing.plates import catalog
from bcat.drawing.plates.board import PlateSet, pdf
from bcat.drawing.plates.catalog import GROUPS
from bcat.drawing.plates.parts import Source
from bcat.ui import rebar_store
from bcat.ui.results import Results

Report = Callable[[str, float], None]


def source(r: Results) -> Source:
    sides = [i for i, s in enumerate(r.layout.spans) if s.side_span]
    return Source(r.geometry, {p.id: r.arm(p.id) for p in r.main_piers}, {i: r.sgcw(i) for i in sides}, r.schedule, r.stage_states, r.rebar)


_kept: dict[str, tuple[tuple[Any, ...], PlateSet]] = {}


def plate_set(r: Results, key: str) -> PlateSet:
    """Disimpan sampai desain, tulangan, atau kopnya berubah."""
    needed = r.geometry, r.schedule, r.rebar, r.project.info, r.project.report
    old = _kept.get(key)
    if old is None or any(a is not b for a, b in zip(old[0], needed)):
        old = _kept[key] = needed, catalog.plate_set(source(r), key, r.project.report)
    return old[1]


def obstacle(r: Results, key: str) -> str:
    """Sebab satu kelompok belum bisa digambar; kosong bila bisa."""
    if r.geometry is None:
        return "Menunggu data yang benar. Kesalahannya ada di halaman Kirim ke MIDAS."
    if key == "tendon" and not r.tendons.tendons:
        return "Belum ada tendon."
    if key == "tahapan" and not r.stage_states:
        return "Belum ada construction stage."
    if key == "tulangan":
        if not r.solved:
            return "Menunggu hasil analisis yang sesuai desain ini, lalu Hitung tulangan di halaman Tulangan Box."
        match rebar_store.state(r):
            case "none":
                return "Tekan Hitung tulangan di halaman Tulangan Box."
            case "old":
                return "Pengaturan tulangan berubah. Tekan Hitung tulangan lagi di halaman Tulangan Box."
            case "changed":
                return "Tulangan yang baru diisi sedang dicek."
    return ""


def ready(r: Results) -> list[str]:
    return [key for key in GROUPS if not obstacle(r, key)]


def write(r: Results, keys: Sequence[str], kind: str, stem: str = "", say: Report | None = None) -> bytes:
    """Satu file: ``dxf`` untuk satu kelompok, ``pdf`` untuk satu kelompok atau lebih, atau ``zip`` berisi keduanya."""
    sets = [plate_set(r, key) for key in keys]
    if kind == "dxf":
        return sets[0].dxf()
    step = say and (lambda share: say("Menggambar lembar", share))
    return catalog.archive(sets, stem, step) if kind == "zip" else pdf(sets, step)
