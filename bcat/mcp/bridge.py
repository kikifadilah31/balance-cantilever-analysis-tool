"""Menghubungi aplikasi bcat yang terbuka di komputer ini, lewat pintu yang ditulisnya sendiri."""

from __future__ import annotations

import http.client
import json
import uuid
from typing import Any, NamedTuple

from bcat.mcp.door import CLIENT, HEADER, HOST, ROUTE, Door, doors

#: Detik. Mencari aplikasi harus cepat; satu alat boleh menunggu pekerjaan sampai 45 detik di aplikasinya.
LOOKING, WORKING = 3.0, 170.0
#: Pengenal program ini di aplikasi.
ME = uuid.uuid4().hex

CLOSED = ("Tidak ada aplikasi bcat yang terbuka di komputer ini, atau versinya belum punya menu Sambungan Claude. Minta pengguna membuka "
          "bcat dengan proyeknya, atau memperbaruinya. Claude tidak bisa membukanya sendiri.")


class Unavailable(Exception):
    """Permintaan tidak sampai ke aplikasi. Kalimatnya untuk Claude, dengan jalan keluarnya."""


class App(NamedTuple):
    door: Door
    project: str              # nama proyek dan filenya

    def __str__(self) -> str:
        return f"aplikasi={self.door.pid}: {self.project}"


def _post(door: Door, name: str, arguments: dict[str, Any], timeout: float) -> dict[str, Any]:
    connection = http.client.HTTPConnection(HOST, door.port, timeout=timeout)
    try:
        connection.request("POST", f"{ROUTE}/{name}", json.dumps(arguments).encode("utf-8"),
                           {"Content-Type": "application/json", HEADER: door.key, CLIENT: ME})
        found = json.loads(connection.getresponse().read())
    finally:
        connection.close()
    if not isinstance(found, dict) or "ok" not in found:
        raise ValueError("bukan jawaban bcat")
    return found


def apps() -> list[App]:
    """Aplikasi yang benar-benar terbuka. File pintu yang tertinggal dilewati."""
    out = []
    for door in doors():
        if not door.alive:
            continue
        try:
            found = _post(door, "siapa", {}, LOOKING)
        except TimeoutError:
            out.append(App(door, "sedang sibuk, proyeknya belum terbaca"))
            continue
        except (OSError, ValueError, http.client.HTTPException):
            continue
        if found["ok"]:
            about = found["hasil"]
            out.append(App(door, ", ".join(filter(None, (about["proyek"], about["file"]))) or "proyek tanpa nama"))
    return out


def ask(name: str, arguments: dict[str, Any], app: int | None = None) -> dict[str, Any]:
    """Jawaban satu alat: ``{"ok": True, "hasil": ...}`` atau ``{"ok": False, "pesan": ...}``."""
    found = apps()
    if not found:
        raise Unavailable(CLOSED)
    if app is not None:
        chosen = [a for a in found if a.door.pid == app]
        if not chosen:
            raise Unavailable(f"Aplikasi {app} tidak terbuka lagi. Yang terbuka: {'; '.join(map(str, found))}.")
    elif len(found) > 1:
        raise Unavailable("Ada beberapa aplikasi bcat yang terbuka. Isi argumen aplikasi menurut proyek yang dimaksud pengguna; bila belum jelas, "
                          f"tanyakan. {'; '.join(map(str, found))}.")
    else:
        chosen = found
    try:
        return _post(chosen[0].door, name, arguments, WORKING)
    except TimeoutError:
        raise Unavailable("Aplikasi bcat belum menjawab. Pekerjaannya mungkin masih berjalan; periksa dengan bcat_status sebelum mengulang.") from None
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise Unavailable(f"Sambungan ke aplikasi bcat terputus ({type(exc).__name__}). Periksa dengan bcat_status sebelum mengulang.") from None
