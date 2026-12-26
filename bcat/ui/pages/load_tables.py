"""Tabel dan tombol yang dipakai semua tab di halaman Pembebanan."""

from __future__ import annotations

from collections.abc import Sequence

from nicegui import ui

from bcat.loads.explain import Step, applied
from bcat.loads.sni_input import DeckElement
from bcat.project import edit
from bcat.ui import components as c

WAITING = "Menunggu tata letak yang benar."
FIRST = "Isi awalnya sama dengan proyek contoh; ganti dengan nilai untuk lokasi jembatan ini."


def start_group(name: str, words: str) -> None:
    ui.label(f"{words} belum diisi, jadi tidak ditulis ke model. {FIRST}").classes("teks-sub")
    c.button(f"Isi {words.lower()}", "add", lambda: c.attempt(lambda p: edit.start_load_group(p, name)), main=True).mark(f"isi-{name}")


def clear_group(name: str, words: str) -> None:
    c.button(f"Kosongkan {words.lower()}", "clear",
             lambda: c.attempt(lambda p: setattr(p.loads, name, None), f"{words} dikosongkan")).props("dense").mark(f"kosongkan-{name}")


def steps_table(steps: Sequence[Step]) -> None:
    c.plain_table(["Besaran", "Hitungan", "Hasil", "Pasal"], steps, left=2)


def loads_table(loads: list, elements: Sequence[DeckElement]) -> None:
    """Tabel beban persis seperti yang ditulis ke model."""
    rows = applied(loads, {e.id: (e.start, e.end) for e in elements})
    with ui.element("div").classes("w-full max-h-96 overflow-y-auto"):
        c.plain_table(["Load case", "Elemen", "Jenis", "Arah", "Besar", "Lengan"], rows, left=4)
