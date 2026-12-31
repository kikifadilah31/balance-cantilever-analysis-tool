"""Hubungan alat dengan layar pengguna: pemberitahuan, riwayat, dan halaman tempat pertanyaannya tampil."""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime
from typing import NamedTuple

from nicegui import Client, ui


class Entry(NamedTuple):
    when: datetime
    text: str
    wrote: bool = False           # mengubah sesuatu, bukan hanya membaca


#: Yang terakhir dikerjakan Claude, terbaru di depan. Hanya di memori aplikasi ini.
HISTORY: deque[Entry] = deque(maxlen=50)


def pages() -> list[Client]:
    """Halaman aplikasi yang sedang terbuka."""
    return [c for c in list(Client.instances.values()) if c.has_socket_connection]


def note(text: str, wrote: bool = False) -> None:
    """Catat satu kegiatan. Membaca hal yang sama berturut-turut cukup sekali."""
    if HISTORY and not wrote and HISTORY[0].text == text:
        HISTORY[0] = Entry(datetime.now(), text)
    else:
        HISTORY.appendleft(Entry(datetime.now(), text, wrote))


def tell(text: str) -> None:
    """Pemberitahuan di semua halaman yang terbuka, dan di riwayat: ``Claude mengubah P2 SG05: 4 menjadi 3,5 m``."""
    note(text, True)
    for client in pages():
        with client:
            ui.notify(f"Claude {text}", icon="smart_toy", position="top-right", classes="pesan-claude", multi_line=True, timeout=8000)


async def front() -> Client | None:
    """Halaman yang sedang terlihat, atau yang mana saja bila semuanya di belakang. ``None``: tidak ada halaman terbuka."""
    found = pages()
    if len(found) < 2:
        return found[0] if found else None

    async def seen(client: Client) -> bool:
        try:
            return await client.run_javascript("document.visibilityState", timeout=1.0) == "visible"
        except (TimeoutError, RuntimeError):      # baru ditutup, atau tidak menjawab
            return False
    visible = await asyncio.gather(*map(seen, found))
    return next((c for c, on in zip(found, visible) if on), found[0])
