"""Sambungan ke Civil NX yang dipakai beberapa halaman: model yang bisa dikirim, kemajuan, folder model, dan cadangan."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from nicegui import run, ui

from bcat.analysis import store
from bcat.fem.midas import client, sender
from bcat.fem.midas.client import Midas, MidasError
from bcat.fem.midas.mct_writer import mct_issues
from bcat.fem.model import BridgeModel
from bcat.segmentation.issues import Issue
from bcat.tendon.plan import unanchored
from bcat.ui import components as c
from bcat.ui import files
from bcat.ui.results import Results, model_key
from bcat.ui.state import SESSION

log = logging.getLogger(__name__)
FULL = "lengkap"
WAITING = "Menunggu jawaban Anda"


class Chosen(NamedTuple):
    model: BridgeModel | None
    issues: list[Issue]
    key: str                      # akhiran nama filenya; kosong = model lengkap

    @property
    def ready(self) -> bool:
        return self.model is not None and not any(i.level == "error" for i in self.issues)


def chosen(r: Results, name: str) -> Chosen:
    """Model lengkap, atau kantilever terpanjang bernama ``name``."""
    found = next((k for k in r.cantilevers if k.name == name), None)
    if found is None:                             # termasuk bila kantilever yang dipilih sudah tidak ada
        return Chosen(r.model, r.model_issues, "")
    stops = [i for i in r.model_issues if i.level == "error"]
    notes = [*mct_issues(found.model, r.project.modelling.section_format),
             *(i for k in found.case.piers for i in unanchored(r.project.piers[k]))]
    return Chosen(found.model, stops or notes, model_key(r, found))


# --- kemajuan ----------------------------------------------------------------------------

class Message(NamedTuple):
    text: str
    icon: str = ""                # kosong = keterangan di bawah pesan sebelumnya
    color: str = ""


class Activity:
    """Satu pekerjaan dengan Civil NX pada satu waktu.

    Diisi dari thread pengirim dan disimpan di luar halaman, supaya kemajuan dan pesannya masih ada bila halamannya
    ditinggalkan lalu dibuka lagi.
    """

    def __init__(self) -> None:
        self.owner = ""                           # bagian yang memulainya; kosong = tidak ada yang berjalan
        self.text, self.share, self._since = "", 0.0, 0.0
        self._messages: dict[str, tuple[int, list[Message]]] = {}       # milik proyek yang terbuka saat dimulai

    def start(self, owner: str) -> None:
        self.owner = owner
        self._messages[owner] = SESSION.generation, []
        self.say("Menghubungi Civil NX", 0.0)

    def stop(self) -> None:
        self.owner = ""

    def say(self, text: str, share: float | None = None) -> None:
        """Tahap yang sedang berjalan."""
        if text != self.text:
            self.text, self._since = text, time.monotonic()
        if share is not None:
            self.share = round(share, 3)

    def step(self, verb: str, start: float, width: float) -> Callable[[str, int, int], None]:
        """Laporan satu tahap yang mengisi ``width`` bagian batang mulai ``start``."""
        return lambda title, k, n: self.say(f"{verb} {title.lower()}", start + width * k / n)

    def tell(self, text: str, icon: str = "", color: str = "") -> None:
        """Pesan yang tetap tampil sesudah pekerjaannya selesai."""
        self._messages[self.owner][1].append(Message(text, icon, color))

    def messages(self, owner: str) -> tuple[Message, ...]:
        generation, found = self._messages.get(owner, (0, []))
        return tuple(found) if generation == SESSION.generation else ()

    @property
    def shown(self) -> str:
        """Tahap yang berjalan, dengan lamanya bila sudah lebih dari sepuluh detik."""
        spent = int(time.monotonic() - self._since)
        return self.text if spent < 10 else f"{self.text}, sudah {duration(spent)}"


ACTIVITY = Activity()


def duration(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    return f"{rest} detik" if not minutes else f"{minutes} menit" + (f" {rest} detik" if rest else "")


def report_area(owner: str, button: ui.button, ready: Callable[[], bool]) -> None:
    """Kemajuan dan pesan pekerjaan ``owner``, dan aktif tidaknya ``button`` yang memulainya."""
    bar = ui.linear_progress(0, show_value=False).props("rounded instant-feedback").classes("w-full")
    label = ui.label().classes("teks-bantu")
    box = ui.column().classes("w-full gap-1").mark(f"hasil-{owner}")
    drawn: dict[str, Any] = {"messages": (), "busy": None}

    def enable() -> None:
        button.set_enabled(not ACTIVITY.owner and ready())

    def draw() -> None:
        on = ACTIVITY.owner == owner
        bar.set_visibility(on)
        label.set_visibility(on)
        if on:
            bar.set_value(ACTIVITY.share)
            label.set_text(ACTIVITY.shown)
        if (now := ACTIVITY.messages(owner)) != drawn["messages"]:
            drawn["messages"] = now
            box.clear()
            with box:
                for m in now:
                    if not m.icon:
                        ui.label(m.text).classes("teks-bantu ml-6 break-words")
                        continue
                    with ui.row().classes("items-start gap-2 no-wrap"):
                        ui.icon(m.icon, color=m.color, size="xs").classes("mt-0.5")
                        ui.label(m.text).classes("text-sm break-words min-w-0")
        if bool(ACTIVITY.owner) != drawn["busy"]:
            drawn["busy"] = bool(ACTIVITY.owner)
            enable()

    draw()
    ui.timer(0.2, draw)
    SESSION.listen(button, enable)


async def work(owner: str, ready: Callable[[], bool], deliver: Callable[[], Awaitable[None]]) -> None:
    """Jalankan ``deliver``; sebab gagalnya menjadi pesan di :func:`report_area`."""
    if ACTIVITY.owner:
        ui.notify("Pekerjaan lain dengan Civil NX masih berjalan.", type="warning", position="bottom-right")
        return
    if not ready():
        return
    ACTIVITY.start(owner)
    try:
        await deliver()
    except Exception as exc:
        if not isinstance(exc, (MidasError, store.StoreError)):
            log.exception("pekerjaan dengan Civil NX gagal")
        ACTIVITY.tell(str(exc), "cancel", "negative")
    finally:
        ACTIVITY.stop()


# --- sambungan dan cadangan ---------------------------------------------------------------

#: Detik menunggu jawaban saat MAPI-Key diperiksa.
CHECK_WAIT = 20.0


def connection() -> None:
    """Sambungan yang dipakai, dan isiannya bila yang otomatis tidak terbaca. MAPI-Key hanya di memori aplikasi ini."""
    own = client.typed_server()
    found = own is not None or client.found_connection()

    async def use() -> None:
        key.error = server.error = None
        if ACTIVITY.owner:
            key.error = "Tunggu sampai pekerjaan dengan Civil NX selesai."
            return
        typed = "".join((key.value or "").split())
        try:
            address = client.server_address(server.value or "")
        except MidasError as exc:
            server.error = str(exc)
            return
        if not typed:
            key.error = "Wajib diisi."
            return
        button.disable()
        note.set_text("Memeriksa sambungannya")
        try:
            version = await run.io_bound(lambda: Midas(address, typed, CHECK_WAIT).version())
        except MidasError as exc:
            note.set_text("")
            key.error = f"Belum bisa dipakai. {exc} Periksa juga MAPI-Key dan alamat servernya."
            return
        finally:
            button.enable()
        client.use_connection(address, typed)
        ui.notify(f"Tersambung ke {version or 'Civil NX'}", type="positive", position="bottom-right")
        body.refresh()

    def forget() -> None:
        client.use_connection()
        body.refresh()

    @ui.refreshable
    def body() -> None:
        nonlocal key, server, button, note
        now = client.typed_server()
        box.set_text("Sambungan: MAPI-Key yang Anda isi" if now else "Sambungan: otomatis dari Civil NX di komputer ini"
                     if client.found_connection() else "Sambungan: Civil NX di komputer ini belum terbaca")
        if now:
            ui.label(f"Dipakai untuk semua pengiriman dan analisis, lewat {now}, sampai aplikasi ini ditutup. "
                     "MAPI-Key tidak disimpan di file mana pun.").classes("text-sm")
            c.button("Kembali ke otomatis", "undo", forget).mark("lupakan-kunci")
            return
        ui.label("Biasanya terbaca sendiri sesudah Apps > Connect. Bila tidak, misalnya karena Civil NX berjalan di komputer "
                 "lain, salin MAPI-Key dan alamat server dari jendela API Settings di Civil NX.").classes("text-sm")
        with ui.element("div").classes("grid w-full gap-x-4 gap-y-1").style(
                "grid-template-columns: repeat(auto-fit, minmax(min(100%, 260px), 1fr))"):
            # Bukan jenis password, supaya peramban tidak menawarkan menyimpannya.
            key = ui.input("MAPI-Key").props('autocomplete=off spellcheck=false input-style="-webkit-text-security:disc"').mark("mapi-key")
            server = ui.input("Alamat server").props(
                f'stack-label placeholder="{client.SERVER}" autocomplete=off spellcheck=false').mark("alamat-server")
        with ui.row().classes("items-center gap-3"):
            button = c.button("Pakai", "link", use).mark("pakai-kunci")
            note = ui.label().classes("teks-bantu")
        ui.label("MAPI-Key hanya diingat selama aplikasi ini terbuka, dan tidak ditulis ke file proyek.").classes("teks-bantu")

    key = server = button = note = None
    with ui.expansion(value=not found).props("dense").classes("w-full text-sm").mark("sambungan") as box:
        with ui.column().classes("w-full gap-2 pt-1"):
            body()


def connect() -> tuple[Midas, str, dict[str, int]]:
    api = Midas()
    return api, api.version(), sender.model_contents(api)


async def ask(title: str, text: str, *options: str) -> str | None:
    """Pertanyaan di tengah pekerjaan; lihat :func:`bcat.ui.files.choose`."""
    ACTIVITY.say(WAITING)
    return await files.choose(title, text, *options)


def inside(contents: dict[str, int]) -> str:
    return ", ".join(f"{count} {name}" for name, count in contents.items())


async def model_folder() -> Path | None:
    """Folder model yang siap ditulis. Ditanyakan bila belum dipilih atau tidak bisa dipakai lagi; ``None`` bila dibatalkan."""
    here = SESSION.project.midas
    folder: str | None = here.folder
    if store.folder_problem(here.folder):
        ACTIVITY.say(WAITING)
        folder = await files.ask_folder(here.folder)
    if folder is None:
        return None
    SESSION.set_midas(folder, here.name)
    return await run.io_bound(store.prepare, folder)


async def backup_path() -> Path | None:
    """File baru untuk cadangan model lain; ``None`` bila foldernya tidak jadi dipilih."""
    folder = await model_folder()
    return folder and folder / store.BACKUP / f"civilnx_{datetime.now():%Y%m%d_%H%M%S}.mct"
