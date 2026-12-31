"""Alat yang membuka, menyimpan, menjalankan, dan mengekspor. Pekerjaan lama dimulai di halaman pengguna, lalu dipantau lewat status.

Pertanyaan ke pengguna sama seperti bila tombolnya ditekan sendiri, dan hanya pengguna yang bisa menjawabnya.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from nicegui import Client, background_tasks, run

from bcat import __version__
from bcat.drawing.plates.catalog import GROUPS
from bcat.drawing.reaction_book import reaction_book
from bcat.fem.midas.mct_writer import added_cases, write_loads, write_mct
from bcat.mcp import catalog as k
from bcat.project import storage
from bcat.project.model import Project
from bcat.rebar import excel as rebar_excel
from bcat.ui import files, iterating, plates, rebar_store, report
from bcat.ui.civil import ACTIVITY, FULL, WAITING, Chosen, chosen, work
from bcat.ui.claude.answer import Refused
from bcat.ui.claude.design import ROUTES, model_file
from bcat.ui.claude.screen import front, tell
from bcat.ui.iterating import BENCH
from bcat.ui.pages import analysis, iterate, midas, rebar
from bcat.ui.pages.preview import EXPORTS
from bcat.ui.report import store as printed
from bcat.ui.results import Results
from bcat.ui.state import SESSION

NO_PAGE = ("Tidak ada halaman bcat yang terbuka, jadi pertanyaan ke pengguna tidak bisa tampil. Minta pengguna membuka aplikasinya lagi di "
           "jendela atau perambannya.")
_KINDS = {"positive": "selesai", "warning": "peringatan", "negative": "gagal"}
#: Folder ekspor, di sebelah file proyek.
FOLDER = "Ekspor"


class _Opening:
    """Pembukaan proyek yang sedang berjalan atau yang terakhir."""

    def __init__(self) -> None:
        self.text = ""                            # tahapnya; kosong = tidak ada yang berjalan
        self.result = ""


OPENING = _Opening()


# --- keadaan ------------------------------------------------------------------------------------

def _activity() -> dict[str, Any] | None:
    """Pekerjaan yang berjalan, atau pesan pekerjaan terakhir."""
    if OPENING.text:
        return {"berjalan": True, "pekerjaan": "membuka proyek", "tahap": OPENING.text}
    owner = ACTIVITY.latest
    if not owner and not OPENING.result:
        return None
    out: dict[str, Any] = {"berjalan": bool(ACTIVITY.owner)}
    if ACTIVITY.owner:
        out |= {"pekerjaan": owner, "tahap": ACTIVITY.shown, "kemajuan_%": round(ACTIVITY.share * 100)}
        if ACTIVITY.text == WAITING:
            out["perlu"] = "Pengguna harus menjawab pertanyaan di layar bcat. Beri tahu pengguna; Claude tidak bisa menjawabnya."
    if messages := ACTIVITY.messages(owner):
        out["pesan"] = [f"{_KINDS[m.color]}: {m.text}" if m.color in _KINDS else m.text for m in messages]
    if OPENING.result:
        out["membuka_proyek"] = OPENING.result
    return out


def _busy() -> bool:
    return bool(ACTIVITY.owner or OPENING.text)


def _asking() -> bool:
    return ACTIVITY.owner != "" and ACTIVITY.text == WAITING or OPENING.text == WAITING


async def _wait(seconds: float) -> None:
    """Sampai selesai, atau sampai ada pertanyaan baru untuk pengguna."""
    end, asked = time.monotonic() + seconds, _asking()
    while _busy() and time.monotonic() < end:
        if _asking() and not asked:
            return
        asked = asked and _asking()
        await asyncio.sleep(0.25)


def _models(r: Results) -> list[dict[str, Any]]:
    return [model_file(r, key) for key in r.analysable]


async def status(a: k.Status) -> dict[str, Any]:
    if a.wait_seconds:
        await _wait(a.wait_seconds)
    p, r, here = SESSION.project, SESSION.results, SESSION.path

    def read() -> dict[str, Any]:
        texts = r.status
        return {"status_halaman": {name: texts[page.route].text for name, page in ROUTES.items()}, "model": _models(r),
                "perlu_dianalisis_lagi": r.reminder or None}
    out = {"aplikasi": f"bcat {__version__}", "proyek": p.info.name or "(tanpa nama)", "file": str(here) if here else "belum disimpan ke file",
           "ada_perubahan_belum_disimpan": SESSION.dirty, "bisa_undo": SESSION.can_undo, "bisa_redo": SESSION.can_redo,
           "pier": [x.id for x in p.piers],
           "bentang_m": {f"S{i + 1:02d}": round(b.station - a.station, 3) for i, (a, b) in enumerate(zip(p.piers, p.piers[1:]))}}
    out |= await run.io_bound(read)
    if found := _activity():
        out["pekerjaan"] = found
    return out


# --- buka dan simpan --------------------------------------------------------------------------------

async def open_project(a: k.Open) -> dict[str, Any]:
    if not a.path:
        return {"proyek_terakhir": [str(p) for p in files.recent()], "terbuka": str(SESSION.path) if SESSION.path else None}
    path = Path(a.path.strip().strip('"'))
    if not path.is_absolute() or not path.is_file():
        raise Refused("File itu tidak ada. Isi alamat lengkapnya, atau panggil tanpa path untuk daftar proyek terakhir.")
    if _busy():
        raise Refused(f"Pekerjaan lain masih berjalan: {OPENING.text or ACTIVITY.shown}. Pantau dengan bcat_status.")

    def read() -> tuple[str, Project]:
        text = path.read_text(encoding="utf-8")
        return text, storage.loads(text)
    try:
        text, _ = await run.io_bound(read)
    except (OSError, UnicodeDecodeError, storage.ProjectFileError) as exc:
        raise Refused(f"File itu tidak bisa dibuka: {exc}") from None
    if (client := await front()) is None:
        raise Refused(NO_PAGE)
    OPENING.text, OPENING.result = WAITING if SESSION.dirty else "Menghitung proyek", ""

    async def go() -> None:
        try:
            with client:
                if not await files.may_discard():
                    OPENING.result = "Pengguna membatalkan, jadi proyek yang lama tetap terbuka."
                    return
                OPENING.text = "Menghitung proyek"
                if await files.open_text(text, path, path.name):
                    files.remember(path)
                    OPENING.result = f"{path.name} terbuka."
                    tell(f"membuka {path.name}")
                else:
                    OPENING.result = "Proyek yang lama tetap terbuka."
        except Exception as exc:
            OPENING.result = f"Gagal: {exc}"
            raise
        finally:
            OPENING.text = ""
    background_tasks.create(go(), name="Claude membuka proyek")
    await _wait(3.0)
    return {"dimulai": path.name, "pekerjaan": _activity(), "pantau": "bcat_status dengan wait_seconds"}


async def save(a: k.Save) -> dict[str, Any]:
    path = SESSION.path
    if path is None:
        raise Refused("Proyek ini belum punya file. Minta pengguna menyimpannya dulu dengan Simpan sebagai di aplikasi.")
    if not SESSION.dirty:
        return {"file": str(path), "pesan": "Tidak ada perubahan yang perlu disimpan."}
    try:
        SESSION.save(path)
    except OSError as exc:
        raise Refused(f"Gagal menyimpan: {exc}") from None
    files.remember(path)
    tell(f"menyimpan proyek ke {path.name}")
    return {"file": str(path), "pesan": "Tersimpan."}


# --- pekerjaan dengan Civil NX ------------------------------------------------------------------------

def _wanted(key: str) -> Chosen:
    """Model lengkap atau kantilever menurut kuncinya, bila bisa ditulis."""
    r = SESSION.results
    name = next((x.name for x in r.cantilevers if chosen(r, x.name).key == key), None) if key else FULL
    if name is None:
        raise Refused(f"Model {key!r} tidak ada. Kuncinya ada di bcat_status.")
    found = chosen(r, name)
    if not found.ready:
        stops = [f"{i.where}: {i.message}" for i in found.issues if i.level == "error"]
        raise Refused("Modelnya belum bisa ditulis. " + (" ".join(stops[:3]) or "Lihat bcat_issues."))
    return found


def _search_ready() -> None:
    r, rules = SESSION.results, SESSION.project.iteration
    if "" not in r.solved:
        raise Refused("Pencarian berangkat dari hasil analisis desain sekarang, dan hasil itu belum ada. Jalankan bcat_run analyse dulu.")
    if not (rules.tendons or rules.webs):
        raise Refused("Nyalakan iteration.tendons, iteration.webs, atau keduanya dengan bcat_edit.")


def _job(a: k.Run) -> tuple[str, str, Callable[[], bool], Callable[[], Awaitable[None]]]:
    """Pemilik, sebutan, syarat, dan isi pekerjaannya. Ditolak dengan sebabnya bila syaratnya belum terpenuhi."""
    if a.action in ("estimate", "iterate"):
        _search_ready()
        whole = a.action == "iterate"
        return (iterating.OWNER, "iterasi dengan Civil NX" if whole else "perkiraan jumlah tendon dan tebal web", iterate.searching,
                iterating.iterate if whole else iterating.estimate)
    if a.action == "rebar":
        if not SESSION.results.solved:
            raise Refused("Tulangan dihitung dari hasil analisis desain sekarang, dan hasil itu belum ada. Jalankan bcat_run analyse dulu.")
        if why := rebar_store.obstacle(SESSION.results):
            raise Refused(f"{why} Pengaturannya: rebar.strength, rebar.extreme, dan rebar.targets.")
        return rebar.OWNER, "hitungan tulangan box", rebar.ready, rebar.calculate
    if a.action == "send":
        model, title = _wanted(a.model).model, SESSION.results.analysable[a.model][0]
        return "kirim", f"pengiriman model ke Civil NX ({title[:1].lower()}{title[1:]})", lambda: True, lambda: midas.deliver_model(model)
    _wanted("")
    state = {"model": a.models}
    if a.action == "analyse":
        return analysis.OWNER, "analisis di Civil NX", lambda: not analysis.blocked(), lambda: analysis.analyse(state)
    return analysis.OWNER, "pembacaan hasil dari Civil NX", lambda: not analysis.blocked(), lambda: analysis.reread(state)


async def start(a: k.Run) -> dict[str, Any]:
    if a.action == "stop":
        board = BENCH.board
        if not (board and board.running and ACTIVITY.owner == iterating.OWNER):
            raise Refused("Tidak ada iterasi yang berjalan. Analisis yang sudah dimulai hanya bisa dihentikan pengguna di Civil NX.")
        board.stop = True
        tell("menghentikan iterasi sesudah putaran ini")
        return {"pesan": "Iterasi berhenti sesudah putaran ini.", "pekerjaan": _activity()}
    if _busy():
        raise Refused(f"Pekerjaan lain masih berjalan: {OPENING.text or ACTIVITY.shown}. Pantau dengan bcat_status.")
    owner, title, ready, deliver = _job(a)
    if (client := await front()) is None:
        raise Refused(NO_PAGE)
    if _busy():                                   # tombolnya ditekan pengguna saat halamannya dicari
        raise Refused(f"Pekerjaan lain baru saja dimulai: {OPENING.text or ACTIVITY.shown}.")
    tell(f"memulai {title}")
    first = {"text": rebar.START} if a.action == "rebar" else {}
    background_tasks.create(_within(client, lambda: work(owner, ready, deliver, **first)), name=f"Claude: {title}")
    await asyncio.sleep(0.1)
    await _wait(3.0)
    return {"dimulai": title, "pekerjaan": _activity(), "pantau": "bcat_status dengan wait_seconds"}


async def _within(client: Client, action: Callable[[], Awaitable[None]]) -> None:
    with client:
        await action()


# --- ekspor ----------------------------------------------------------------------------------------------

_FILES = {"excel": "excel", "sections_dxf": "penampang", "elevation_dxf": "memanjang", "plan_dxf": "denah", "model_3d_dxf": "mesh", "model_3d_solid_dxf": "solid"}


def _content(a: k.Export) -> tuple[str, Callable[[], bytes]]:
    """Akhiran nama file dan pembuatnya."""
    r, kind = SESSION.results, SESSION.project.modelling.section_format
    if a.what in _FILES:
        if r.geometry is None:
            raise Refused("Gambarnya belum bisa dibuat. Tata letak, penampang, atau segmennya masih salah; lihat bcat_issues.")
        found = next(e for e in EXPORTS if e.key == _FILES[a.what])
        return found.suffix, lambda: found.make(r)
    if a.what == "foundation_excel":
        if "" not in r.solved or r.response is None or r.response.loads is None:
            raise Refused("Reaksi fondasi perlu hasil analisis model lengkap untuk desain sekarang. Jalankan bcat_run analyse.")
        return "_reaksi_fondasi.xlsx", lambda: reaction_book(r.foundation(False, True), r.project.info.name)
    if a.what == "rebar_excel":
        if rebar_store.latest(r) is None:
            raise Refused("Tulangannya belum dihitung untuk desain dan pengaturan sekarang. Jalankan bcat_run rebar dulu.")
        return "_tulangan.xlsx", lambda: rebar_excel.workbook(rebar_store.arrange(r), rebar.titles(r), r.project.info.name, rebar.origin(r))
    if a.what.startswith("drawings_"):
        return _drawings(a, r)
    if a.what == "report_pdf":
        if text := report.obstacle(r):
            raise Refused(text)
        return "_laporan.pdf", lambda: printed.make(r, SESSION.generation).pdf
    model, _, key = _wanted(a.model)
    if a.what == "loads_mct" and not added_cases(model):
        raise Refused("Tidak ada beban di luar construction stage di model itu.")
    write, suffix = (write_mct, ".mct") if a.what == "mct" else (write_loads, "_beban.mct")
    return key + suffix, lambda: write(model, kind, lambda k, n: None).replace("\n", "\r\n").encode("ascii")


def _drawings(a: k.Export, r: Results) -> tuple[str, Callable[[], bytes]]:
    """Lembar A3. Tanpa ``group``: semua kelompok yang bisa dibuat."""
    kind = a.what.removeprefix("drawings_")
    if not a.group:
        if kind == "dxf":
            raise Refused(f"Setiap DXF berisi satu kelompok gambar. Isi group: {', '.join(GROUPS)}; atau pakai drawings_zip untuk semuanya.")
        keys = plates.ready(r)
        if not keys:
            raise Refused(plates.obstacle(r, "umum"))
        return f"_gambar.{kind}", lambda: plates.write(r, keys, kind, files.file_name(""))
    if text := plates.obstacle(r, a.group):
        raise Refused(text + (" Lewat alat ini: bcat_run rebar." if a.group == "tulangan" and r.solved else ""))
    return f"_gambar_{a.group}.{kind}", lambda: plates.write(r, [a.group], kind, files.file_name(""))


def _left_out(a: k.Export) -> dict[str, Any]:
    """Yang tidak ikut di file gambar atau laporan, dengan sebabnya."""
    r = SESSION.results
    if a.what == "report_pdf":
        found = {report.TITLES[key]: text for key, text in report.missing(r).items() if key in report.CHAPTERS}
    elif a.what.startswith("drawings_") and not a.group:
        found = {g.title: text for key, g in GROUPS.items() if (text := plates.obstacle(r, key))}
    else:
        return {}
    return {"tidak_ikut": found} if found else {}


def _write(folder: Path, name: str, data: bytes) -> Path:
    """File baru; yang sudah ada tidak ditimpa, juga bila dibuat program lain pada saat yang sama."""
    folder.mkdir(exist_ok=True)
    stem, dot, ending = name.rpartition(".")
    for n in range(1, 1000):
        path = folder / (name if n == 1 else f"{stem}_{n}{dot}{ending}")
        try:
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)), "wb") as f:
                f.write(data)
            return path
        except FileExistsError:
            continue
    raise Refused(f"Folder {folder} sudah berisi terlalu banyak file dengan nama itu.")


async def export(a: k.Export) -> dict[str, Any]:
    if SESSION.path is None:
        raise Refused("Proyek ini belum punya file, jadi letak folder Ekspor belum diketahui. Minta pengguna menyimpannya dulu dengan Simpan sebagai.")
    suffix, make = _content(a)
    without = _left_out(a)
    folder, name = SESSION.path.parent / FOLDER, files.file_name(suffix)

    def write() -> Path:
        return _write(folder, name, make())
    try:
        path = await run.io_bound(write)
    except OSError as exc:
        raise Refused(f"File tidak bisa ditulis: {exc}") from None
    tell(f"mengekspor {path.name} ke folder {FOLDER}")
    return {"file": str(path), "ukuran_kB": round(path.stat().st_size / 1024, 1)} | without
