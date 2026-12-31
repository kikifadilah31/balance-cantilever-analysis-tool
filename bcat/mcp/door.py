"""Pintu aplikasi yang terbuka: port dan kuncinya, ditulis ke satu file per aplikasi di folder pengguna.

Kuncinya acak dan berganti setiap kali aplikasi dibuka. Yang bisa membacanya hanya program milik pengguna yang sama di komputer ini.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

#: Kepala permintaan yang memuat kuncinya.
HEADER = "X-Bcat-Key"
#: Pengenal program MCP, supaya aplikasi tahu proyek mana yang terakhir dibaca di sana.
CLIENT = "X-Bcat-Client"
#: Awal alamat setiap alat di aplikasi.
ROUTE = "/claude"
HOST = "127.0.0.1"


def folder() -> Path:
    """Tempat file pintunya. ``BCAT_APLIKASI`` menggantinya, untuk pengujian."""
    return Path(os.environ.get("BCAT_APLIKASI") or Path.home() / ".bcat" / "aplikasi")


def _alive(pid: int) -> bool:
    """Proses itu masih ada. Bila tidak bisa dipastikan, dianggap masih ada."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            return True
        return True
    import ctypes

    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)              # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.windll.kernel32.GetLastError() == 5                         # ditolak: ada, tetapi milik pengguna lain
    code = ctypes.c_ulong()
    ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(handle)
    return code.value == 259                                                      # STILL_ACTIVE


@dataclass(frozen=True)
class Door:
    pid: int
    port: int
    key: str
    version: str

    @property
    def path(self) -> Path:
        return folder() / f"{self.pid}.json"

    @property
    def alive(self) -> bool:
        """Aplikasinya masih terbuka. File pintu tertinggal bila aplikasinya dihentikan paksa."""
        return _alive(self.pid)

    def write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.unlink(missing_ok=True)
        with os.fdopen(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            json.dump(asdict(self), f)

    def remove(self) -> None:
        self.path.unlink(missing_ok=True)


def doors() -> list[Door]:
    """Semua file pintu yang terbaca. Aplikasinya belum tentu masih terbuka."""
    out = []
    for file in sorted(folder().glob("*.json")):
        try:
            out.append(Door(**json.loads(file.read_text(encoding="utf-8"))))
        except (OSError, ValueError, TypeError):   # sedang ditulis, atau bukan file pintu
            continue
    return out
