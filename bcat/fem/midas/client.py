"""Klien REST MIDAS Civil NX (pustaka standar saja).

Disalin dari ``core/midas_fpe.py`` generator lama, lalu ditambah metode untuk menulis data dan membaca hasil.
Tegangan tendon dibaca di :mod:`bcat.fem.midas.results`, dengan satu permintaan untuk semua tendon.

MAPI-Key tidak pernah ditulis ke mana pun: datang dari pemanggil, isian pengguna (:func:`use_connection`, hanya di
memori), variabel lingkungan ``MIDAS_MAPI_KEY``, atau registry Civil NX (Apps > Connect).
"""
from __future__ import annotations

import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from typing import Any

REQUEST_UNIT = {"FORCE": "N", "DIST": "mm"}        # tegangan menjadi MPa
#: Batas satu kiriman; tabel yang lebih besar dibagi.
CHUNK_BYTES = 300_000
#: Keadaan akhir satu stage. Stage berdurasi 0 hari hanya punya satu langkah, yang lain dua; yang tidak ada diabaikan Civil NX.
LAST_STEPS = "001(last)", "002(last)"
#: Alamat server MIDAS yang ditulis Civil NX sendiri di registry.
SERVER = "https://moa-engineers.midasit.com:443/civil"
CONNECT = "Buka Civil NX beserta satu model, lalu klik Apps > Connect."


class MidasError(RuntimeError):
    """Masalah sambungan, API, atau pemakaian; pesannya menyebut yang harus dilakukan."""


class NoAnswer(MidasError):
    """Perintahnya sampai, tetapi jawabannya tidak datang. Civil NX mungkin masih mengerjakannya."""


# --- connection ------------------------------------------------------------------

def registry_connection(country: str | None = None) -> tuple[str, str] | None:
    """``(base_url, MAPI-Key)`` as written by Civil NX (Apps > Connect) under
    ``HKCU\\Software\\MIDAS\\CVLwNX_<country>\\CONNECTION``. Windows only."""
    if sys.platform != "win32":
        return None
    import winreg
    for c in ([country.upper()] if country else ["US", "KR", "CH", "JP"]):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                rf"Software\MIDAS\CVLwNX_{c}\CONNECTION") as k:
                uri = winreg.QueryValueEx(k, "URI")[0]
                port = winreg.QueryValueEx(k, "PORT")[0]
                key = str(winreg.QueryValueEx(k, "Key")[0]).strip()
                if uri and key:                   # dikosongkan Civil NX saat ditutup
                    return f"https://{uri}:{port}/civil", key
        except OSError:
            continue
    return None


#: Sambungan isian pengguna, ``(alamat, MAPI-Key)``. Hilang saat aplikasi ditutup.
_typed: tuple[str, str] | None = None


def server_address(text: str) -> str:
    """Alamat yang siap dipakai. Hanya ``https``, supaya MAPI-Key tidak terkirim tanpa sandi."""
    text = text.strip() or SERVER
    parts = urllib.parse.urlsplit(text if "://" in text else f"https://{text}")
    try:
        port = parts.port
    except ValueError:
        raise MidasError("Nomor port di alamat server tidak benar.") from None
    if parts.scheme != "https":
        raise MidasError("Alamat server harus diawali https://, supaya MAPI-Key terkirim dengan sandi.")
    if not parts.hostname or "@" in parts.netloc or parts.query or parts.fragment or re.search(r"\s", text):
        raise MidasError(f"Alamat server tidak benar. Contoh: {SERVER}")
    return f"https://{parts.hostname}{f':{port}' if port else ''}{parts.path.rstrip('/') or '/civil'}"


def use_connection(base_url: str = "", key: str = "") -> None:
    """Pakai sambungan ini di semua permintaan berikutnya. Tanpa ``key``: kembali ke yang terbaca otomatis."""
    global _typed
    _typed = (server_address(base_url), key) if key else None


def typed_server() -> str | None:
    """Alamat sambungan isian pengguna; ``None`` bila memakai yang otomatis."""
    return _typed[0] if _typed else None


def found_connection() -> bool:
    """Sambungan otomatis tersedia, dari variabel lingkungan atau registry."""
    known = os.environ.get("MIDAS_BASE_URL"), os.environ.get("MIDAS_MAPI_KEY")
    return all(known) or registry_connection(os.environ.get("MIDAS_COUNTRY")) is not None


class Midas:
    """Klien API: baca dan tulis ``/db/<tabel>``, perintah ``/doc``, dan tabel hasil ``/post/TABLE``."""

    def __init__(self, base_url: str | None = None, key: str | None = None,
                 timeout: float = 300.0):
        if not base_url and not key and _typed:
            base_url, key = _typed
        base_url = base_url or os.environ.get("MIDAS_BASE_URL")
        key = key or os.environ.get("MIDAS_MAPI_KEY")
        if not (base_url and key):
            reg = registry_connection(os.environ.get("MIDAS_COUNTRY"))
            if reg:
                base_url, key = base_url or reg[0], key or reg[1]
        if not (base_url and key):
            raise MidasError(f"Civil NX belum tersambung. {CONNECT}")
        if not re.fullmatch(r"[!-~]+", key):      # pustaka HTTP akan menolaknya dengan menuliskan kuncinya
            raise MidasError("MAPI-Key hanya boleh berisi huruf, angka, dan tanda baca biasa, tanpa spasi.")
        self.base_url, self._key, self.timeout = base_url.rstrip("/"), key, timeout

    def _send(self, method: str, url: str, body: bytes | None, timeout: float | None = None) -> tuple[int, str]:
        timeout = timeout or self.timeout
        req = urllib.request.Request(url, data=body, method=method, headers={"Content-Type": "application/json"})
        req.add_unredirected_header("MAPI-Key", self._key)      # tidak ikut bila server mengalihkan ke alamat lain
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except TimeoutError:
            raise NoAnswer(f"{method} {url}: tidak ada jawaban dalam {timeout:g} detik. Periksa apakah "
                           "Civil NX menampilkan dialog.") from None
        except (ConnectionError, http.client.HTTPException) as e:      # terkirim, tetapi putus sebelum dijawab
            raise NoAnswer(f"{method} {url}: sambungannya terputus sebelum dijawab ({e or type(e).__name__}). {CONNECT}") from None
        except OSError as e:                      # termasuk URLError
            raise MidasError(f"{method} {url}: tidak bisa dihubungi ({getattr(e, 'reason', e)}). {CONNECT}") from None

    @property
    def host(self) -> str:
        return urllib.parse.urlsplit(self.base_url).hostname or self.base_url

    def request(self, method: str, endpoint: str, argument: Any = None, *, assign: dict | None = None,
                timeout: float | None = None) -> dict:
        """``argument`` untuk perintah ``/doc`` dan ``/post``, ``assign`` untuk isi tabel ``/db``."""
        content = {"Assign": assign} if assign is not None else {"Argument": argument} if argument is not None else None
        body = json.dumps(content).encode("utf-8") if content is not None else None
        status, text = self._send(method, f"{self.base_url}/{endpoint.lstrip('/')}", body, timeout)
        text = text.replace(self._key, "(MAPI-Key)")
        if status in (502, 503, 504):             # penghubungnya berhenti menunggu Civil NX
            raise NoAnswer(f"{method} {endpoint}: server MIDAS tidak mendapat jawaban dari Civil NX (HTTP {status}). {CONNECT}")
        try:
            out = json.loads(text) if text.strip() else {}
        except ValueError:
            raise MidasError(f"{method} {endpoint}: HTTP {status}, jawabannya bukan JSON: {text[:200]}") from None
        if isinstance(out, dict) and isinstance(out.get("error"), dict):
            msg = str(out["error"].get("message", out["error"]))
            if status == 404 or "client" in msg.lower():
                raise MidasError(f"Civil NX tertutup atau tidak tersambung ({msg}). {CONNECT}")
            raise MidasError(f"{method} {endpoint}: {msg}")
        if status in (401, 403):
            raise MidasError(f"{method} {endpoint}: MAPI-Key ditolak (HTTP {status}). Klik ulang Apps > Connect.")
        if status == 404:
            raise MidasError(f"Civil NX tertutup atau tidak tersambung (HTTP 404). {CONNECT}")
        if status >= 400:
            raise MidasError(f"{method} {endpoint}: HTTP {status} {text[:200]}")
        return out if isinstance(out, dict) else {}

    def db(self, code: str) -> dict:
        """Seluruh isi satu tabel sebagai ``{nomor: isi}``; tabel kosong menjadi ``{}``."""
        out = self.request("GET", f"/db/{code}")
        if out.get("message"):                    # tabel kosong dijawab dengan pesan kosong
            raise MidasError(f"GET /db/{code}: {out['message']}")
        inner = out.get(code)
        if inner is None:
            inner = next((v for k, v in out.items() if k.upper() == code.upper()), {})
        return inner if isinstance(inner, dict) else {}

    def put(self, code: str, items: dict[str, Any]) -> None:
        """Tulis isi satu tabel. Nomor yang sudah ada ditimpa, jadi aman diulang."""
        part: dict[str, Any] = {}
        size = 0
        for number, item in items.items():
            length = len(json.dumps(item))
            if part and size + length > CHUNK_BYTES:
                self.request("PUT", f"/db/{code}", assign=part)
                part, size = {}, 0
            part[number] = item
            size += length
        if part:
            self.request("PUT", f"/db/{code}", assign=part)

    def version(self) -> str:
        """Nama dan versi Civil NX yang tersambung."""
        out = self.request("GET", "/config/ver")
        found = out.get("VER", out)
        return " ".join(str(found[k]) for k in ("NAME", "VERSION") if found.get(k)) if isinstance(found, dict) else ""

    def table(self, table_type: str, additional: dict | None = None):
        """``POST /post/TABLE`` -> ``(head, rows)``, or None when there is no table."""
        arg = {"TABLE_NAME": table_type, "TABLE_TYPE": table_type,
               "UNIT": dict(REQUEST_UNIT), "STYLES": {"FORMAT": "Scientific", "PLACE": 10}}
        if additional:
            arg["ADDITIONAL"] = additional
        out = self.request("POST", "/post/TABLE", arg)
        for v in out.values():
            if isinstance(v, dict) and "HEAD" in v and "DATA" in v:
                return [str(h) for h in v["HEAD"]], [[_val(c) for c in r] for r in v["DATA"]]
        return None

    def rows(self, table_type: str, keys: Sequence[int] = (), cases: Sequence[str] = (),
             stages: Sequence[str] = (), timeout: float | None = None) -> list[dict[str, str]]:
        """Baris satu tabel hasil, dalam kN dan m; kosong bila hasilnya tidak ada.

        ``keys``: nomor elemen, node, atau link menurut tabelnya; untuk elemen, barisnya di ujung I dan J. ``cases``: nama
        beserta jenisnya, misalnya ``MA(ST)``. ``stages``: stage yang diminta, untuk hasil construction stage."""
        arg: dict[str, Any] = {"TABLE_NAME": table_type, "TABLE_TYPE": table_type, "UNIT": {"FORCE": "kN", "DIST": "m"},
                               "STYLES": {"FORMAT": "Scientific", "PLACE": 8}}
        if keys:
            arg["NODE_ELEMS"] = {"KEYS": list(keys)}
        if table_type.startswith("BEAM"):
            arg["PARTS"] = ["PartI", "PartJ"]
        if cases:
            arg["LOAD_CASE_NAMES"] = list(cases)
        if stages:
            arg |= {"OPT_CS": True, "STAGE_STEP": [f"{name}:{step}" for name in stages for step in LAST_STEPS]}
        try:
            found = self.request("POST", "/post/TABLE", arg, timeout=timeout)
        except MidasError as exc:
            if "no analysis result" in str(exc):
                return []
            raise
        for v in found.values():
            if isinstance(v, dict) and "HEAD" in v and "DATA" in v:
                return [dict(zip(v["HEAD"], r)) for r in v["DATA"]]
        return []


# --- helpers ---------------------------------------------------------------------

def _val(x: Any) -> Any:
    if isinstance(x, str) and re.fullmatch(r"\s*[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?\s*", x):
        f = float(x)
        return int(f) if f.is_integer() and "." not in x and "e" not in x.lower() else f
    return x
