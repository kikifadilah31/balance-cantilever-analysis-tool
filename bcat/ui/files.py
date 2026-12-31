"""Membuka, menyimpan, dan mengimpor proyek: dialog berkas OS di jendela native, unggah dan
unduh di peramban."""

from __future__ import annotations

import base64
import inspect
import io
import logging
import os
import re
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, Request
from nicegui import app, run, ui

from bcat.analysis import store
from bcat.loads.import_settings import KEPT, SettingsFileError, read_settings
from bcat.project import storage
from bcat.project.import_legacy import import_legacy, import_tendons
from bcat.project.model import MidasFiles, Project
from bcat.segmentation.issues import num
from bcat.tendon.csv_table import COLUMNS, TendonFile, TendonFileError, decode, read_tendons, write_tendons
from bcat.ui import components as c
from bcat.ui import gallery
from bcat.ui.results import Results
from bcat.ui.state import SESSION

log = logging.getLogger(__name__)

#: Diisi ``app.main``.
MODE = {"native": False}
RECENT = 8
# pywebview hanya menerima huruf, angka, garis bawah, dan spasi di keterangannya.
PROJECT_FILES = ("Proyek bcat (*.bcat.json)", "Semua berkas (*.*)")
SETTINGS_FILES = ("Pengaturan generator kombinasi (*.json)", "Semua berkas (*.*)")
LEGACY_FILES = ("Proyek generator lama (*.json)", "Semua berkas (*.*)")
RESULT_FILES = ("Hasil analisis bcat (*.kft;*.bcat)", "Semua berkas (*.*)")
LOGO_FILES = ("Gambar PNG atau JPEG (*.png;*.jpg;*.jpeg)", "Semua berkas (*.*)")
CSV_FILES = ("Tabel CSV (*.csv;*.txt)", "Semua berkas (*.*)")


def _native() -> bool:
    return MODE["native"] and app.native.main_window is not None


def _tell(text: str, kind: str = "positive") -> None:
    ui.notify(text, type=kind, position="bottom-right", multi_line=kind == "negative")


async def _os_dialog(kind: str, **options: Any) -> Path | None:
    import webview

    try:
        found = await app.native.main_window.create_file_dialog(
            {"open": webview.FileDialog.OPEN, "save": webview.FileDialog.SAVE, "folder": webview.FileDialog.FOLDER}[kind], **options)
    except Exception as exc:
        _tell(f"Dialog berkas gagal dibuka: {exc}", "negative")
        return None
    if not found:
        return None
    return Path(found if isinstance(found, str) else found[0])


async def choose(title: str, text: str, *options: str) -> str | None:
    """Pertanyaan dengan beberapa jawaban, yang terakhir sebagai tombol utama. ``None`` bila dibatalkan."""
    with ui.dialog() as dialog, ui.card().classes("kartu p-6 gap-4 max-w-md"):
        ui.label(title).classes("text-lg font-semibold")
        ui.label(text).classes("teks-sub whitespace-pre-line break-words w-full")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Batal", on_click=lambda: dialog.submit(None)).props("flat no-caps").mark("batal")
            for option in options:
                main = option == options[-1]
                ui.button(option, on_click=lambda option=option: dialog.submit(option)).props(
                    "no-caps color=primary " + ("unelevated" if main else "outline")).mark("setuju" if main else "pilihan-lain")
    answer = await dialog
    dialog.delete()
    return answer


async def confirm(title: str, text: str, yes: str) -> bool:
    return await choose(title, text, yes) is not None


async def may_discard() -> bool:
    return not SESSION.dirty or await confirm(
        "Perubahan belum disimpan",
        "Proyek yang terbuka punya perubahan yang belum disimpan. Perubahan itu akan hilang.",
        "Buang perubahan")


def _in_client(action: Callable[..., Awaitable[None]]) -> Callable[..., Awaitable[None]]:
    """Tombolnya bisa terhapus saat halaman digambar ulang; pesan dikirim lewat jendelanya."""
    async def run(*args: Any) -> None:
        with ui.context.client:
            await action(*args)
    return run


# --- proyek baru ----------------------------------------------------------------------

@_in_client
async def new_example() -> None:
    if await may_discard() and (chosen := await gallery.pick()):
        SESSION.replace(gallery.project(chosen))
        _tell(f"Contoh dibuka: {chosen.title}")


@_in_client
async def new_empty() -> None:
    if await may_discard():
        SESSION.replace(Project())
        _tell("Proyek kosong dibuat")


# --- buka dan impor -------------------------------------------------------------------

async def _open(project: Project, path: Path | None, saved: bool = True) -> bool:
    """Ganti proyek yang terbuka sesudah hitungannya selesai di latar. ``False`` bila dibatalkan."""
    before = SESSION.project
    busy = ui.notification("Menghitung proyek", spinner=True, timeout=None, position="bottom-right")
    try:
        ready = await run.io_bound(Results(project).prepared)
    finally:
        busy.dismiss()
    if SESSION.project is not before and not await may_discard():         # diubah selama menunggu
        return False
    SESSION.replace(project, path, saved, results=ready)
    return True


def recent() -> list[Path]:
    return [Path(p) for p in app.storage.general.get("terakhir", []) if Path(p).is_file()]


def remember(path: Path) -> None:
    old = [p for p in app.storage.general.get("terakhir", []) if p != str(path)]
    app.storage.general["terakhir"] = [str(path), *old][:RECENT]


async def open_text(text: str, path: Path | None, name: str) -> bool:
    try:
        project = storage.loads(text)
    except storage.ProjectFileError as exc:
        _tell(str(exc), "negative")
        return False
    if not await _open(project, path):
        return False
    _tell(f"Dibuka: {name}")
    if moved := storage.moved_spans(text, project):
        ui.notify("File ini dari versi sebelumnya. Bentang sekarang diukur antar as pier: " + ", ".join(
            f"{span} dari {num(old)} menjadi {num(new)} m" for span, old, new in moved)
            + ". Letak box dan modelnya tidak berubah.", type="info", position="top", multi_line=True, timeout=0,
            close_button="Tutup")
    return True


def _utf8(data: bytes) -> str:
    return data.decode("utf-8")


def _read(path: Path, text: Callable[[bytes], str] = _utf8) -> str | None:
    try:
        return text(path.read_bytes())
    except (OSError, UnicodeDecodeError) as exc:
        _tell(f"Berkas tidak bisa dibaca: {exc}", "negative")
        return None


@_in_client
async def open_path(path: Path) -> None:
    if await may_discard():
        text = _read(path)
        if text is not None and await open_text(text, path, path.name):
            remember(path)


def import_text(text: str, name: str) -> bool:
    try:
        project, report = import_legacy(text)
    except Exception as exc:                      # file apa pun bisa dipilih di sini
        _tell(f"{name} tidak bisa diimpor: {exc}", "negative")
        return False
    if not project.info.name:
        project.info.name = Path(name).stem
    SESSION.replace(project, saved=False, report=report)
    _tell(f"Diimpor: {name}")
    return True


async def _pick(title: str, types: tuple[str, ...], use: Callable[[str, str, Path | None], Any], *,
                accept: str = ".json", text: Callable[[bytes], str] = _utf8,
                about: Callable[[], None] | None = None) -> None:
    """Minta satu berkas lalu serahkan isinya ke ``use``. ``about``: penjelasan yang tampil sebelum memilih,
    juga di jendela native."""
    async def give(content: str, name: str, path: Path | None) -> None:
        done = use(content, name, path)
        if inspect.isawaitable(done):
            await done

    async def choose() -> None:
        path = await _os_dialog("open", file_types=types)
        content = _read(path, text) if path else None
        if content is not None:
            await give(content, path.name, path)

    if _native() and about is None:
        await choose()
        return

    async def uploaded(e: Any) -> None:
        dialog.close()
        try:
            content = text(await e.file.read())
        except UnicodeDecodeError:
            _tell("Berkas bukan teks UTF-8.", "negative")
            return
        await give(content, e.file.name, None)

    async def pressed() -> None:
        dialog.close()
        await choose()

    with ui.dialog() as dialog, ui.card().classes("kartu p-6 gap-3" + (" w-full max-w-[720px]" if about else "")):
        ui.label(title).classes("text-lg font-semibold")
        if about:
            about()
        if _native():
            c.button("Pilih berkas", "upload_file", pressed, main=True)
        else:
            ui.upload(label="Pilih atau letakkan berkas di sini", on_upload=uploaded, auto_upload=True).props(
                f'accept="{accept}" flat bordered').classes("w-full")
    dialog.open()


@_in_client
async def open_project() -> None:
    async def use(text: str, name: str, path: Path | None) -> None:
        if await open_text(text, path, name) and path:
            remember(path)

    if await may_discard():
        await _pick("Buka proyek", PROJECT_FILES, use)


@_in_client
async def import_project() -> None:
    if await may_discard():
        await _pick("Impor proyek generator lama", LEGACY_FILES, lambda text, name, _: import_text(text, name))


def tendons_from_text(text: str, name: str) -> list[str] | None:
    """Ganti tendon proyek yang terbuka; mengembalikan laporannya, ``None`` bila ditolak."""
    report: list[str] = []
    try:
        SESSION.edit(lambda p: report.extend(import_tendons(p, text)))
    except Exception as exc:                      # file apa pun bisa dipilih di sini
        _tell(f"{name} tidak bisa diimpor: {exc}", "negative")
        return None
    return report


@_in_client
async def import_tendon_file() -> None:
    client = ui.context.client                    # halamannya digambar ulang begitu tendonnya masuk

    def use(text: str, name: str, _: Path | None) -> None:
        with client:
            report = tendons_from_text(text, name)
            if report is None:
                return
            _tell(f"Tendon diimpor: {name}")
            if report:
                with ui.dialog() as dialog, ui.card().classes("kartu p-6 gap-3"):
                    ui.label("Laporan impor tendon").classes("text-lg font-semibold")
                    for line in report:
                        ui.label(line).classes("text-sm")
                    ui.button("Tutup", on_click=dialog.close).props("flat no-caps").classes("self-end")
                dialog.open()

    await _pick("Impor tendon dari generator lama", LEGACY_FILES, use)


@_in_client
async def import_combination_settings() -> None:
    client = ui.context.client                    # halamannya digambar ulang begitu pengaturannya masuk

    async def use(text: str, name: str, _: Path | None) -> None:
        with client:
            try:
                found = read_settings(text)
            except SettingsFileError as exc:
                _tell(f"{name} tidak bisa diimpor: {exc}", "negative")
                return
            parts = ["Yang diganti:", *(f"• {line}" for line in found.taken)]
            if found.skipped:
                parts += ["", "Tidak diambil:", *(f"• {line}" for line in found.skipped)]
            if await confirm(f"Pakai pengaturan kombinasi dari {name}?", "\n".join([*parts, "", KEPT]), "Ganti"):
                c.attempt(found.apply, f"Pengaturan kombinasi diimpor: {name}")

    await _pick("Impor pengaturan kombinasi", SETTINGS_FILES, use)


# --- tendon dari CSV ------------------------------------------------------------------

def _list_marks() -> tuple[str, str]:
    """Pemisah kolom dan tanda desimal yang dipakai Excel di komputer ini."""
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\International") as key:
                mark, decimal = (winreg.QueryValueEx(key, name)[0] for name in ("sList", "sDecimal"))
        except OSError:
            return ",", "."
        if len(mark) == len(decimal) == 1 and mark != decimal and decimal in ".,":
            return mark, decimal
    return ",", "."


def tendon_file(text: str, name: str) -> TendonFile | None:
    """Isi CSV yang sudah diperiksa; ``None`` bila ditolak, dan semua salahnya ditampilkan."""
    try:
        return read_tendons(SESSION.project, text)
    except TendonFileError as exc:
        problems = exc.problems
    except Exception as exc:                      # file apa pun bisa dipilih di sini
        problems = [f"Berkas tidak bisa dibaca: {exc}"]
    with ui.dialog() as dialog, ui.card().classes("kartu p-6 gap-3 max-w-[720px]"):
        ui.label(f"{name} belum bisa dipakai").classes("text-lg font-semibold")
        ui.label("Tendon di proyek tidak berubah. Perbaiki berkasnya, lalu impor lagi.").classes("teks-sub")
        with ui.column().classes("w-full gap-1 max-h-[50vh] overflow-auto no-wrap"):
            for line in problems:
                ui.label(line).classes("text-sm")
        ui.button("Tutup", on_click=dialog.close).props("flat no-caps").classes("self-end")
    dialog.open()
    return None


@_in_client
async def import_tendon_csv() -> None:
    client = ui.context.client

    async def use(text: str, name: str, _: Path | None) -> None:
        with client:
            found = tendon_file(text, name)
            if found and await confirm(f"Pakai tendon dari {name}?", "\n".join(found.summary), "Ganti"):
                c.attempt(found.apply, f"Tendon diimpor: {name}")

    def about() -> None:
        ui.label("Satu baris = satu tendon per web, jadi dua tendon: kiri dan kanan. Tendon di bagian yang tidak disebut "
                 "di berkas tidak berubah.").classes("text-sm")
        c.plain_table(["Kolom", "Isi"], COLUMNS.items(), align_last=True)
        with ui.row().classes("items-center gap-3"):
            c.button("Unduh CSV", "download", save_tendon_csv).props("dense")
            ui.label("Tendon yang sekarang dalam format ini, untuk contoh.").classes("teks-bantu")

    await _pick("Impor tendon dari CSV", CSV_FILES, use, accept=".csv,.txt", text=decode, about=about)


@_in_client
async def save_tendon_csv() -> None:
    await save_bytes(write_tendons(SESSION.project, *_list_marks()).encode("utf-8"), "_tendon.csv", "Tabel CSV")


# --- logo dan gambar sampul ----------------------------------------------------------------

_LOGO_WIDTH = 1200                # titik; lebih dari cukup untuk logo selebar 44 mm
_COVER_WIDTH = 2000               # titik; setara 170 dpi di A4


def _small(data: bytes, width: int, kept: tuple[str, ...]) -> str:
    """Gambar PNG atau JPEG sebagai alamat data, diperkecil bila besar. Yang formatnya tidak ada di ``kept`` disimpan sebagai JPEG. Kosong bila bukan gambar."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as picture:
            kind = picture.format
            if kind not in ("PNG", "JPEG"):
                return ""
            picture.load()
            picture.thumbnail((width, 2 * width))
            kind = kind if kind in kept else "JPEG"
            small = picture.convert("RGBA")
            if kind == "JPEG":
                sheet = Image.new("RGB", small.size, "white")           # bagian yang tembus pandang menjadi putih
                sheet.paste(small, mask=small.getchannel("A"))
                small = sheet
    except (OSError, ValueError, Image.DecompressionBombError):
        return ""
    out = io.BytesIO()
    small.save(out, format=kind, **({"quality": 88} if kind == "JPEG" else {}))      # keterangan di dalam fotonya, misalnya tempat pengambilan, tidak ikut
    return f"data:image/{kind.lower()};base64,{base64.b64encode(out.getvalue()).decode('ascii')}"


def logo_data(data: bytes) -> str:
    return _small(data, _LOGO_WIDTH, ("PNG", "JPEG"))


def cover_data(data: bytes) -> str:
    """Selalu JPEG, supaya file proyeknya tetap kecil."""
    return _small(data, _COVER_WIDTH, ("JPEG",))


@_in_client
async def _pick_picture(name: str, title: str, what: str, read: Callable[[bytes], str]) -> None:
    client = ui.context.client

    def use(picture: str, file: str, _: Path | None) -> None:
        with client:
            if not picture:
                _tell(f"{file} bukan gambar PNG atau JPEG yang bisa dibaca.", "negative")
                return
            c.attempt(lambda p: setattr(p.report, name, picture), f"{what} dipakai: {file}")

    await _pick(title, LOGO_FILES, use, accept=".png,.jpg,.jpeg", text=read)


async def pick_logo() -> None:
    await _pick_picture("logo", "Logo di kop", "Logo", logo_data)


async def pick_cover() -> None:
    await _pick_picture("cover", "Gambar sampul laporan", "Gambar sampul", cover_data)


# --- folder model MIDAS -------------------------------------------------------------------

def suggested_folder() -> str:
    """Subfolder MIDAS di sebelah file proyek; kosong bila letak file proyeknya tidak diketahui."""
    return str(SESSION.path.parent / "MIDAS") if SESSION.path else ""


async def pick_folder(start: str = "") -> str | None:
    """Dialog folder Windows; hanya di jendela aplikasi."""
    base = next((p for p in (Path(start), Path(start).parent) if start and p.is_dir()), None)
    path = await _os_dialog("folder", directory=str(base or (SESSION.path.parent if SESSION.path else "")))
    return str(path) if path else None


def can_pick_folder() -> bool:
    return _native()


async def ask_folder(old: str = "") -> str | None:
    """Minta folder model. ``old``: folder di file proyek yang tidak bisa dipakai lagi."""
    problem = store.folder_problem(old) if old else None
    with ui.dialog().props("persistent") as dialog, ui.card().classes("kartu p-6 gap-3 w-full max-w-[640px]"):
        ui.label("Folder model MIDAS").classes("text-lg font-semibold")
        if problem:
            ui.label(f"{problem} Pilih folder lain.").classes("text-sm")
        ui.label("Tempat model MIDAS, file analisisnya, hasil yang dibaca aplikasi, dan cadangan model lain. Diingat di file "
                 "proyek, jadi hanya ditanyakan sekali.").classes("teks-sub")

        def accept() -> None:
            field.error = store.folder_problem(text := field.value.strip().strip('"'))
            if field.error is None:
                dialog.submit(str(Path(text)))

        async def browse() -> None:
            if found := await pick_folder(field.value):
                field.set_value(found)

        with ui.row().classes("w-full items-start gap-2 no-wrap"):
            field = ui.input("Alamat folder", value=suggested_folder(), placeholder=r"D:\Proyek\Jembatan A\MIDAS").props(
                "autocomplete=off spellcheck=false").classes("grow").mark("tanya-folder").without_auto_validation()
            if can_pick_folder():
                c.button("Pilih", "folder_open", browse).classes("mt-2")
        if not can_pick_folder():
            ui.label("Di peramban, tempel alamat foldernya dari File Explorer.").classes("teks-bantu")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Batal", on_click=lambda: dialog.submit(None)).props("flat no-caps").mark("batal")
            ui.button("Pakai folder ini", on_click=accept).props("unelevated no-caps color=primary").mark("pakai-folder")
    answer = await dialog
    dialog.delete()
    return answer


def open_folder(folder: str) -> None:
    """Buka folder di File Explorer komputer ini."""
    try:
        os.startfile(folder)                      # type: ignore[attr-defined]
    except (OSError, AttributeError) as exc:
        _tell(f"Folder tidak bisa dibuka: {exc}", "negative")


# --- file hasil ---------------------------------------------------------------------------

#: File proyek di sekitar file hasil yang dicoba, bila hasilnya belum memuat desain.
_TRIED = 6


async def _ask_result() -> Path | None:
    """File hasil yang dipilih. Peramban tidak memberi tahu letak berkas, jadi di sana alamatnya ditempel."""
    if _native():
        return await _os_dialog("open", file_types=RESULT_FILES, directory=SESSION.project.midas.folder)
    with ui.dialog() as dialog, ui.card().classes("kartu p-6 gap-3 w-full max-w-[640px]"):
        ui.label("Buka file hasil").classes("text-lg font-semibold")
        ui.label(f"File berakhiran {store.SUFFIX} di folder model. Desainnya ikut terbuka, dan Civil NX tidak diperlukan.").classes("teks-sub")

        def accept() -> None:
            text = (field.value or "").strip().strip('"')
            field.error = None if text and Path(text).is_file() else "File itu tidak ada di komputer ini."
            if field.error is None:
                dialog.submit(Path(text))

        field = ui.input("Alamat file", placeholder=rf"D:\Proyek\Jembatan A\MIDAS\Jembatan_A{store.SUFFIX}").props(
            "autocomplete=off spellcheck=false").classes("w-full").mark("alamat-hasil").without_auto_validation()
        ui.label("Di File Explorer, klik kanan filenya, pilih Copy as path, lalu tempel di sini.").classes("teks-bantu")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Batal", on_click=lambda: dialog.submit(None)).props("flat no-caps").mark("batal")
            ui.button("Buka", on_click=accept).props("unelevated no-caps color=primary").mark("pakai-hasil")
    answer = await dialog
    dialog.delete()
    return answer


def _fits(r: Results, found: store.Analysis) -> bool:
    """Ada model di hasil itu yang sama dengan desain ``r``."""
    return any(r.up_to_date(key, forces) for key, forces in found.models.items())


def _owner(found: store.Analysis, path: Path) -> tuple[Project, Path | None] | None:
    """Desain untuk satu hasil: file proyek yang cocok, atau desain yang tersimpan di dalamnya."""
    def design(p: Project) -> dict[str, Any]:
        return p.model_dump(exclude={"midas", "info"})

    kept = storage.loads(found.content) if found.content else None
    listed = Path(found.project) if found.project else None
    near = [file for folder in (path.parent, path.parent.parent) for file in sorted(folder.glob("*" + storage.SUFFIX))]
    name, changed = store.result_name(path), None
    for file in dict.fromkeys([*([listed] if listed else []), *near[:_TRIED]]):
        try:
            project = storage.load(file)
        except (OSError, storage.ProjectFileError):
            continue
        if design(project) == design(kept) if kept else _fits(Results(project), found):
            return project, file
        if file == listed or project.midas.name == name:        # proyeknya benar, tetapi desainnya sudah berubah
            changed = changed or (project, file)
    return (kept, None) if kept else changed


@_in_client
async def open_results() -> None:
    """Buka file hasil di folder mana pun, beserta desainnya."""
    if (path := await _ask_result()) is None:
        return
    name = store.result_name(path)
    if name is None or store.name_problem(name):
        _tell(f"Nama file hasil harus berakhiran {store.SUFFIX}, atau {store.OLD_SUFFIX} dari versi lama.", "negative")
        return
    files, asked = MidasFiles(folder=str(path.parent), name=name), path
    path = store.found_path(path.parent, name)                      # halaman juga membaca yang ini
    busy = ui.notification("Membuka hasil", spinner=True, timeout=None, position="bottom-right")
    try:
        found = await run.io_bound(store.load, path)
        if not found.models:
            raise store.StoreError(f"{path.name} belum memuat hasil analisis.")
        here = await run.io_bound(_fits, SESSION.results, found)
        owner = None if here else await run.io_bound(_owner, found, path)
    except (store.StoreError, storage.ProjectFileError) as exc:
        _tell(str(exc), "negative")
        return
    finally:
        busy.dismiss()
    if not here:
        if owner is None:
            _tell(f"{path.name} dibuat versi lama yang belum menyimpan desainnya, dan tidak cocok dengan proyek yang terbuka. "
                  + (f"File proyeknya, {found.project}, tidak ditemukan. " if found.project else "")
                  + "Buka proyeknya dulu, lalu buka file hasil ini lagi.", "negative")
            return
        if not await may_discard():
            return
        project, file = owner
        moved = project.model_copy(update={"midas": files})
        if not await _open(moved, file, saved=file is not None and moved == project):
            return
        if file:
            remember(file)
        else:
            ui.notify("File proyeknya tidak ditemukan atau sudah berubah, jadi yang dibuka desain saat dianalisis. Simpan proyeknya bila "
                      "ingin dipakai lagi.", type="info", position="top", multi_line=True, timeout=0, close_button="Tutup")
    else:
        await run.io_bound(SESSION.results.prepared, files)
        SESSION.set_midas(files.folder, files.name)
    _tell(f"Hasil dibuka: {path.name}" + ("" if path == asked else f", karena lebih baru dari {asked.name} di folder yang sama"))


# --- simpan ---------------------------------------------------------------------------

def file_name(suffix: str = storage.SUFFIX) -> str:
    if SESSION.path:
        return SESSION.path.name.removesuffix(storage.SUFFIX) + suffix
    stem = "".join(c if c.isalnum() else "_" for c in SESSION.project.info.name).strip("_")
    return (stem or "proyek") + suffix


def _with_suffix(path: Path, suffix: str = storage.SUFFIX) -> Path:
    """Nama berkas selalu berakhir ``suffix``, misalnya ``.bcat.json``."""
    if path.name.lower().endswith(suffix):
        return path
    name = path.stem if path.suffix.lower() == "." + suffix.rpartition(".")[2] else path.name
    return path.with_name(name + suffix)


async def _ask_path(suffix: str, types: tuple[str, ...], ending: str = storage.SUFFIX) -> Path | None:
    """``suffix`` untuk nama yang disarankan; ``ending`` yang wajib ada di nama pilihan pengguna."""
    chosen = await _os_dialog("save", save_filename=file_name(suffix), file_types=types)
    if chosen is None:
        return None
    path = _with_suffix(chosen, ending)
    # Windows hanya bertanya tentang nama yang dipilih, bukan nama sesudah diberi akhiran.
    if path != chosen and path.exists() and not await confirm(
            "Berkas sudah ada", f"{path.name} sudah ada di folder itu. Isinya akan diganti.", "Ganti"):
        return None
    return path


@_in_client
async def save_project(ask: bool = False) -> None:
    if not _native():
        ui.download.content(storage.dumps(SESSION.project).encode("utf-8"), file_name())
        SESSION.mark_saved()
        return
    path = SESSION.path
    if ask or path is None:
        path = await _ask_path(storage.SUFFIX, PROJECT_FILES)
        if path is None:
            return
    try:
        SESSION.save(path)
    except OSError as exc:
        _tell(f"Gagal menyimpan: {exc}", "negative")
        return
    remember(path)
    _tell(f"Disimpan: {path.name}")


@_in_client
async def save_bytes(data: bytes, suffix: str, kind: str) -> None:
    """Simpan hasil ekspor. ``suffix`` di belakang nama proyek; ``kind`` nama jenis berkasnya di dialog."""
    if not _native():
        ui.download.content(data, file_name(suffix))
        return
    ending = "." + suffix.rpartition(".")[2]
    path = await _ask_path(suffix, (f"{kind} (*{ending})", "Semua berkas (*.*)"), ending)
    if path is None:
        return
    try:
        path.write_bytes(data)
    except OSError as exc:
        _tell(f"Gagal menyimpan: {exc}", "negative")
        return
    _tell(f"Disimpan: {path.name}")


async def export(button: ui.button, suffix: str, kind: str, make: Callable[[Results], bytes]) -> None:
    """Buat satu berkas di luar rangkaian tampilan supaya halaman tidak macet, lalu simpan."""
    client, results = ui.context.client, SESSION.results
    button.props("loading")
    try:
        data = await run.io_bound(make, results)
    except Exception as exc:
        log.exception("ekspor gagal")
        with client:
            ui.notify(f"Berkas gagal dibuat: {exc}", type="negative", position="bottom-right", multi_line=True)
        return
    finally:
        button.props(remove="loading")
    if data is not None:                          # None: aplikasi sedang ditutup
        await save_bytes(data, suffix, kind)


# --- gambar di layar ----------------------------------------------------------------------

#: Gambar yang sudah dibuat peramban dan menunggu disimpan. Dikirim lewat alamat ini karena terlalu besar untuk websocket.
PICTURES: dict[str, bytes] = {}
PICTURE_KIND = {"png": "Gambar PNG", "svg": "Gambar SVG"}
_WAITING, _LARGEST = 4, 60_000_000


@app.post("/gambar")
async def receive_picture(request: Request) -> str:
    """Simpan sementara, dan kembalikan kuncinya. Hanya dari halaman aplikasi ini sendiri."""
    origin = request.headers.get("origin")
    if origin and origin.partition("://")[2] != request.headers.get("host"):
        raise HTTPException(403)
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > _LARGEST:
            raise HTTPException(413)
    while len(PICTURES) >= _WAITING:
        PICTURES.pop(next(iter(PICTURES)))
    key = uuid4().hex
    PICTURES[key] = bytes(data)
    return key


async def save_picture(event: Any) -> None:
    """Jawaban :mod:`bcat.ui.save_script`: gambar yang siap disimpan, atau pesan."""
    found = event.args
    if text := found.get("gagal") or found.get("pesan"):
        _tell(str(text)[:300], "negative" if found.get("gagal") else "positive")
        return
    data, name = PICTURES.pop(found.get("kunci"), None), str(found.get("nama"))
    kind = PICTURE_KIND.get(name.rpartition(".")[2])
    if data and kind and re.fullmatch(r"[\w.]+", name):
        await save_bytes(data, f"_{name}", kind)


async def save_mct(text: str, suffix: str = ".mct") -> None:
    await save_bytes(text.replace("\n", "\r\n").encode("ascii"), suffix, "MIDAS Command Text")
