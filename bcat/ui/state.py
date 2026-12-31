"""Sesi: satu proyek yang sedang dibuka, berkasnya, dan riwayat perubahannya.

Aplikasi ini untuk satu pengguna, jadi sesinya satu objek global. Tab peramban lain
melihat proyek yang sama. Proyek tidak pernah diubah di tempat: setiap perubahan
dikerjakan pada salinan, divalidasi, lalu menggantikan yang lama.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from bcat.project import fields, storage
from bcat.project.example import example_project
from bcat.project.messages import first
from bcat.project.model import MidasFiles, Project
from bcat.ui.results import Results

log = logging.getLogger(__name__)
HISTORY = 100
get_path = fields.get


class Rejected(ValueError):
    """Perubahan ditolak; proyek tetap seperti semula. Pesannya untuk pengguna."""


def set_path(project: Project, path: str, value: Any) -> None:
    *parents, last = path.split(".")
    target: Any = project
    for key in parents:
        target = fields.step(target, key)
    if isinstance(target, dict):
        target[last] = value
    elif isinstance(target, list):
        target[int(last)] = value
    else:
        setattr(target, last, value)


#: Pilihan yang mengubah isian mana yang tampil, bukan sekadar nilainya.
_SHAPING = ("kind", "role", "balance", "sgcw_whole")
#: Daftar yang isinya bertambah saat diisi, tetapi isiannya selalu tampil. Halamannya tidak digambar ulang, supaya kursornya tidak hilang.
_FILLING = ("equipment", "excluded")


def shape(value: Any, key: str = "") -> Any:
    """Kerangka data tanpa nilainya. Halaman digambar ulang hanya bila kerangka ini berubah."""
    if key in _FILLING:
        return None
    if isinstance(value, dict):
        return tuple((k, shape(v, k)) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return tuple(shape(v) for v in value)
    return value if key in _SHAPING else None


def _alive(element: Any) -> bool:
    try:
        return not (element.is_deleted or element.client.is_deleted)
    except RuntimeError:                          # kliennya sudah dibuang
        return False


class Session:
    def __init__(self, project: Project | None = None):
        self.generation = 0                       # naik setiap proyek lain dibuka
        self._listeners: list[tuple[Any, Callable[[], None]]] = []
        self.replace(project or example_project())

    # -- proyek ----------------------------------------------------------------------

    def replace(self, project: Project, path: Path | None = None, saved: bool = True,
                report: list[str] | None = None, results: Results | None = None) -> None:
        """Buka proyek lain. ``saved=False`` dan ``report`` untuk hasil impor; ``results``: hitungannya bila sudah selesai."""
        self.project, self.path, self.import_report = project, path, report
        self.generation += 1
        self.results = results or Results(project)
        self._undo: list[Project] = []
        self._redo: list[Project] = []
        self._saved = project if saved else None
        self.announce()

    @property
    def dirty(self) -> bool:
        return self.project is not self._saved and self.project != self._saved

    def edit(self, change: Callable[[Project], None]) -> None:
        """Terapkan ``change`` pada salinan. Bila hasilnya tidak sah: :class:`Rejected`."""
        copy = self.project.model_copy(deep=True)
        try:
            change(copy)
            new = Project.model_validate(copy.model_dump())
        except ValidationError as exc:
            raise Rejected(first(exc)) from None
        except ValueError as exc:
            raise Rejected(str(exc)[:1].upper() + str(exc)[1:].rstrip(".") + ".") from None
        except (LookupError, AttributeError):
            raise Rejected("Data ini sudah tidak ada. Muat ulang halaman.") from None
        if new != self.project:
            self.adopt(new)

    def adopt(self, project: Project, results: Results | None = None) -> None:
        """Ganti proyeknya dengan ``project`` sebagai satu perubahan. ``results``: hitungannya bila sudah selesai."""
        self._undo = [*self._undo, self.project][-HISTORY:]
        self._redo = []
        self._show(project, results)

    def set(self, path: str, value: Any) -> None:
        self.edit(lambda p: set_path(p, path, value))

    def set_midas(self, folder: str, name: str) -> None:
        """Letak model MIDAS. Bukan bagian desain: Undo tidak mengubahnya, dan hitungan yang ada tetap dipakai."""
        files = MidasFiles(folder=folder, name=name)
        if files == self.project.midas:
            return

        def moved(p: Project) -> Project:
            return p.model_copy(update={"midas": files})
        self._undo, self._redo = [moved(p) for p in self._undo], [moved(p) for p in self._redo]
        self.project = self.results.project = moved(self.project)
        self.announce()

    def _show(self, project: Project, results: Results | None = None) -> None:
        if results is None and project.model_copy(update={
                "iteration": self.project.iteration, "precamber": self.project.precamber, "rebar": self.project.rebar,
                "report": self.project.report}) == self.project:
            self.results.project = project        # keempatnya tidak mengubah hitungan lain
            results = self.results
        self.project, self.results = project, results or Results(project)
        self.announce()

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> None:
        if self._undo:
            self._redo.append(self.project)
            self._show(self._undo.pop())

    def redo(self) -> None:
        if self._redo:
            self._undo.append(self.project)
            self._show(self._redo.pop())

    # -- berkas ----------------------------------------------------------------------

    def save(self, path: Path) -> None:
        storage.save(self.project, path)
        self.path = path
        self.mark_saved()

    def mark_saved(self) -> None:
        self._saved = self.project
        self.announce()

    # -- siaran ----------------------------------------------------------------------

    def listen(self, element: Any, update: Callable[[], None]) -> None:
        """Panggil ``update`` setiap proyek berubah, selama ``element`` masih ada.

        Urutannya sesuai pendaftaran. Wadah yang menggambar ulang isinya harus mendaftar
        sebelum isinya, supaya isian untuk data yang sudah hilang terhapus lebih dulu.
        """
        self._listeners.append((element, update))

    def announce(self) -> None:
        self._listeners = [(e, f) for e, f in self._listeners if _alive(e)]
        for element, update in list(self._listeners):
            if _alive(element):                   # bisa terhapus oleh pendengar sebelumnya
                try:
                    update()
                except Exception:                 # satu bagian gagal, bagian lain tetap diperbarui
                    log.exception("bagian halaman gagal diperbarui")


SESSION = Session()
