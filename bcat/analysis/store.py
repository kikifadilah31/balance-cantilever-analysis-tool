"""Hasil analisis di folder model MIDAS: satu file ``<nama>_hasil.bcat`` di sebelah model yang dianalisis.

Selain gayanya, file ini mencatat ukuran dan waktu setiap model yang ditulis aplikasi. Dengan catatan itu model yang
sudah diubah di luar aplikasi dikenali sebelum ditimpa. Isinya arsip NumPy tanpa objek Python, jadi aman dibuka.
"""

from __future__ import annotations

import io
import json
import os
import re
import zipfile
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from bcat.analysis.forces import Control, ModelForces
from bcat.analysis.response import Response, TendonStress

FORMAT, VERSION = "bcat-hasil", 1
SUFFIX = "_hasil.bcat"
MODEL_SUFFIX = ".mcb"
BACKUP = "cadangan"               # subfolder untuk model lain yang diganti saat pengiriman
_ARRAYS = ("stations", "static", "staged")
_RESPONSE = ("reactions", "links", "movements")
_PLACES = ("supports", "bearings", "nodes")
_TEXTS = ("design", "program", "seconds", "elements", "cases", "parts", "stages", "warnings")
_RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\.|$)")


class StoreError(ValueError):
    """Hasil atau foldernya tidak bisa dipakai; pesannya untuk pengguna."""


@dataclass(frozen=True)
class Analysis:
    """Isi satu file hasil."""
    project: str = ""                                               # file proyek pemilik folder ini
    models: dict[str, ModelForces] = field(default_factory=dict)    # menurut akhiran nama modelnya; "" = model lengkap
    files: dict[str, tuple[int, int]] = field(default_factory=dict)     # ukuran dan waktu setiap model yang ditulis

    def written(self, path: Path) -> Analysis:
        """Catat keadaan ``path`` sekarang sebagai tulisan aplikasi ini."""
        mark = _mark(path)
        kept = {name: m for name, m in self.files.items() if name != path.name}
        return replace(self, files=kept | ({path.name: mark} if mark else {}))

    def knows(self, path: Path) -> bool:
        """``path`` belum ada, atau masih persis seperti saat ditulis aplikasi ini."""
        mark = _mark(path)
        return mark is None or self.files.get(path.name) == mark


def _mark(path: Path) -> tuple[int, int] | None:
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_size, found.st_mtime_ns


# --- letak ------------------------------------------------------------------------------------

def result_path(folder: str | Path, name: str) -> Path:
    return Path(folder) / (name + SUFFIX)


def model_path(folder: str | Path, name: str, key: str) -> Path:
    return Path(folder) / (name + key + MODEL_SUFFIX)


def clean_name(text: str) -> str:
    """Nama file model dari nama proyek."""
    return re.sub(r"[^\w-]+", "_", text).strip("_") or "Model"


def name_problem(name: str) -> str | None:
    if not name.strip():
        return "Isi nama modelnya."
    if not re.fullmatch(r"[\w\- .]+", name) or name != name.strip(" .") or _RESERVED.match(name):
        return "Nama model hanya boleh berisi huruf, angka, spasi, titik, tanda hubung, dan garis bawah."
    return None


def folder_problem(folder: str) -> str | None:
    """Sebab ``folder`` tidak bisa dipakai. Folder yang belum ada boleh, asal induknya ada."""
    path = Path(folder)
    if not folder.strip():
        return "Folder model belum dipilih."
    if not path.is_absolute():
        return r"Tulis alamat lengkapnya, misalnya D:\Proyek\Jembatan A\MIDAS."
    try:
        if path.is_dir():
            return None
        if path.exists():
            return "Alamat itu sebuah file, bukan folder."
        return None if path.parent.is_dir() else f"Folder {path.parent} tidak ditemukan di komputer ini."
    except OSError as exc:
        return f"Folder tidak bisa dibuka: {exc.strerror or exc}."


def prepare(folder: str) -> Path:
    """Buat foldernya bila belum ada, dan pastikan bisa ditulis."""
    if problem := folder_problem(folder):
        raise StoreError(problem)
    path = Path(folder)
    probe = path / f".bcat-{os.getpid()}.tmp"
    try:
        path.mkdir(exist_ok=True)
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as exc:
        raise StoreError(f"Folder {path} tidak bisa ditulis: {exc.strerror or exc}. Pilih folder lain.") from None
    return path


def cloud(folder: str) -> str | None:
    """Nama layanan awan yang menyalin folder ini ke internet, bila ada."""
    if not folder.strip():
        return None
    parts = [p.lower() for p in Path(folder).parts]
    roots = [Path(os.environ[k]) for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial") if os.environ.get(k)]
    if any(p.startswith("onedrive") for p in parts) or any(Path(folder).is_relative_to(r) for r in roots):
        return "OneDrive"
    return next((name for name in ("Google Drive", "Dropbox") if any(p.startswith(name.lower()) for p in parts)), None)


def free_name(folder: str | Path, name: str, keys: tuple[str, ...]) -> str:
    """``name`` dengan nomor pertama yang belum dipakai model atau hasil lain di folder itu."""
    stem = re.sub(r"_\d+$", "", name)
    k = 2
    while any(p.exists() for n in [f"{stem}_{k}"] for p in (result_path(folder, n), *(model_path(folder, n, key) for key in keys))):
        k += 1
    return f"{stem}_{k}"


# --- file hasil -------------------------------------------------------------------------------

def save(analysis: Analysis, path: Path) -> None:
    """Tulis lewat file sementara, supaya kegagalan di tengah tidak merusak hasil lama."""
    meta: dict[str, Any] = {"format": FORMAT, "version": VERSION, "project": analysis.project, "files": analysis.files, "models": []}
    arrays: dict[str, np.ndarray] = {}
    for k, (key, m) in enumerate(analysis.models.items()):
        meta["models"].append({"key": key, "when": m.when.isoformat(), **{name: getattr(m, name) for name in _TEXTS},
                               "controls": [asdict(c) for c in m.controls], "response": None})
        arrays |= {f"{name}_{k}": getattr(m, name) for name in _ARRAYS}
        if r := m.response:
            meta["models"][-1]["response"] = {name: getattr(r, name) for name in _PLACES} | {"tendons": [asdict(t) for t in r.tendons]}
            arrays |= {f"{name}_{k}": getattr(r, name) for name in _RESPONSE}
    data = io.BytesIO()
    np.savez_compressed(data, meta=np.array(json.dumps(meta)), **arrays)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_bytes(data.getvalue())
        os.replace(tmp, path)
    except OSError as exc:
        raise StoreError(f"Hasil tidak bisa disimpan di {path}: {exc.strerror or exc}.") from None
    finally:
        tmp.unlink(missing_ok=True)


def load(path: Path) -> Analysis:
    try:
        with np.load(path, allow_pickle=False) as data:
            meta = json.loads(str(data["meta"]))
            if meta.get("format") != FORMAT:
                raise StoreError(f"{path.name} bukan file hasil bcat.")
            if meta["version"] > VERSION:
                raise StoreError(f"{path.name} dibuat aplikasi yang lebih baru.")
            models = {}
            for k, raw in enumerate(meta["models"]):
                texts = {name: tuple(v) if isinstance(v := raw[name], list) else v for name in _TEXTS}
                controls = tuple(Control(**{name: tuple(v) if isinstance(v, list) else v for name, v in c.items()})
                                 for c in raw.get("controls", ()))              # belum ada di file yang lebih lama
                response = None
                if (more := raw.get("response")) is not None:                   # juga belum ada di sana
                    response = Response(tuple(TendonStress(**t) for t in more["tendons"]), **{name: tuple(more[name]) for name in _PLACES},
                                        **{name: data[f"{name}_{k}"] for name in _RESPONSE})
                models[raw["key"]] = ModelForces(when=datetime.fromisoformat(raw["when"]), **texts, controls=controls, response=response,
                                                 **{name: data[f"{name}_{k}"] for name in _ARRAYS})
            return Analysis(meta["project"], models, {name: (int(a), int(b)) for name, (a, b) in meta["files"].items()})
    except StoreError:
        raise
    except (OSError, ValueError, KeyError, TypeError, EOFError, zipfile.BadZipFile) as exc:
        raise StoreError(f"{path.name} rusak atau tidak bisa dibaca ({exc}). Jalankan analisis lagi.") from None


_last: tuple[Path, tuple[int, int], Analysis | StoreError] | None = None


def current(folder: str, name: str) -> Analysis | None:
    """Hasil di folder itu; ``None`` bila belum ada. Dibaca ulang hanya bila filenya berubah."""
    global _last
    if not folder or not name:
        return None
    path = result_path(folder, name)
    if (mark := _mark(path)) is None:
        return None
    if _last is None or _last[:2] != (path, mark):
        try:
            _last = path, mark, load(path)
        except StoreError as exc:
            _last = path, mark, exc
    if isinstance(_last[2], StoreError):
        raise _last[2]
    return _last[2]
