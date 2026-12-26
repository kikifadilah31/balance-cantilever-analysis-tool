"""Mengirim model ke Civil NX: periksa isinya, cadangkan, tulis, lalu baca balik. Atau menambahkan penampangnya saja."""

from __future__ import annotations

import itertools
import math
import time
from collections.abc import Callable, Collection, Sequence
from pathlib import Path
from typing import Any

from bcat.fem.midas.api_tables import UNITS, Table
from bcat.fem.midas.client import Midas, MidasError

#: Tabel yang menandakan model tidak kosong, dengan sebutannya di pesan.
CONTENTS = {"NODE": "node", "ELEM": "elemen", "MATL": "material", "STLD": "kasus beban", "GRUP": "group",
            "STAG": "stage", "SECT": "penampang"}
Report = Callable[[str, int, int], None]


class SendError(MidasError):
    """Pengiriman berhenti di tengah; menyebut yang sudah dan yang belum terkirim."""

    def __init__(self, reason: str, done: Sequence[Table], failed: Table, rest: Sequence[Table]):
        self.done, self.failed, self.rest = list(done), failed, list(rest)

        def names(tables: Sequence[Table]) -> str:
            return ", ".join(t.title.lower() for t in tables) or "belum ada"
        super().__init__(f"Berhenti di {failed.title.lower()}: {reason} Sudah terkirim: {names(done)}. "
                         f"Belum terkirim: {names([failed, *rest])}. Model di Civil NX belum lengkap.")


def model_contents(api: Midas) -> dict[str, int]:
    """Isi model yang terbuka di Civil NX; kosong berarti aman untuk ditulis."""
    out = {}
    for code, name in CONTENTS.items():
        if code == "SECT" and out:                # paling besar; hanya dibaca bila yang lain kosong
            break
        count = len(api.db(code))
        if count:
            out[name] = count
    return out


def backup(api: Midas, path: Path, otherwise: str, wait: float = 20.0) -> None:
    """Simpan model yang terbuka sebagai MCT dan pastikan isinya utuh. Dokumen yang terbuka tidak berubah.
    ``otherwise``: saran untuk pengguna bila cadangannya gagal.

    Bukan JSON: ekspor JSON dari model yang belum pernah disimpan dengan nama menghasilkan file kosong.
    Penampang bernilai seperti buatan aplikasi ini ditulis Civil NX di blok SECT-PSCVALUE, bukan SECTION.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    api.request("POST", "/doc/EXPORTMXT", str(path))
    until = time.monotonic() + wait
    while True:
        try:
            saved = path.read_bytes()
            if b"*ENDDATA" in saved and any(word in saved for word in (b"*NODE", b"*MATERIAL", b"*SECTION", b"*SECT-PSCVALUE",
                                                                       b"*GROUP", b"*STLDCASE")):
                return
        except OSError:
            pass
        if time.monotonic() > until:
            raise MidasError(f"Cadangan di {path} tidak terbentuk atau kosong, jadi tidak ada yang diganti di Civil NX. {otherwise}")
        time.sleep(0.5)


def start_new(api: Midas) -> None:
    """Buka dokumen baru. Yang belum disimpan di dokumen lama hilang."""
    api.request("POST", "/doc/NEW", {})
    left = model_contents(api)
    if left:
        raise MidasError("Civil NX belum membuka model baru, jadi tidak ada yang ditulis. Periksa apakah ada dialog.")


def send(api: Midas, tables: Sequence[Table], report: Report | None = None) -> None:
    for k, table in enumerate(tables):
        if report:
            report(table.title, k, len(tables))
        try:
            api.put(table.code, table.items)
        except MidasError as exc:
            raise SendError(str(exc), tables[:k], table, tables[k + 1:]) from None


def read_back(api: Midas, tables: Sequence[Table], report: Report | None = None) -> list[str]:
    """Perbedaan antara yang dikirim dan yang sekarang ada di Civil NX, satu kalimat per tabel."""
    out = []
    for k, table in enumerate(tables):
        if report:
            report(table.title, k, len(tables))
        found = api.db(table.code)
        differences = compare(table.items, found)
        if differences:
            more = f" (dan {len(differences) - 1} perbedaan lain)" if len(differences) > 1 else ""
            out.append(f"{table.title}: {differences[0]}{more}")
    return out


# --- penampang saja ----------------------------------------------------------------------------

def section_names(api: Midas) -> dict[int, str]:
    """Nomor dan nama penampang di model yang terbuka."""
    return {int(n): str(item.get("SECT_NAME", "")) for n, item in api.db("SECT").items()}


def free_start(used: Collection[int], first: int, count: int) -> int:
    """Nomor awal ``first``, atau ribuan berikutnya, yang ``count`` nomornya belum dipakai."""
    return next(n for n in itertools.count(first, 1000) if not any(n <= k < n + count for k in used))


def add_sections(api: Midas, table: Table, report: Report | None = None) -> list[str]:
    """Tulis penampang ke model yang terbuka dan kembalikan perbedaannya setelah dibaca balik.

    Nomor yang sudah ada diganti; isi lain tidak disentuh. Nilainya dibaca Civil NX dalam satuan model,
    jadi satuannya diganti ke kN dan m selama penulisan, lalu dikembalikan.
    """
    old = api.db("UNIT").get("1", {})
    wanted = {**UNITS, **old, "FORCE": UNITS["FORCE"], "DIST": UNITS["DIST"]}       # satuan panas dan suhu tetap
    if old != wanted:
        api.put("UNIT", {"1": wanted})
    problem, differences = "", []
    try:
        if report:
            report(table.title, 0, 2)
        api.put(table.code, table.items)
        if report:
            report(table.title, 1, 2)
        now = api.db(table.code)
        differences = compare(table.items, {n: item for n, item in now.items() if n in table.items})
    except MidasError as exc:
        numbers = list(table.items)
        problem = f"Pengiriman penampang berhenti: {exc} Periksa nomor {numbers[0]}–{numbers[-1]} di Civil NX; sebagian mungkin sudah masuk."
    if old and old != wanted:
        try:
            api.put("UNIT", {"1": old})
        except MidasError as exc:
            problem = (f"{problem or exc} Satuan model di Civil NX masih kN dan m; semula {old.get('FORCE')} dan {old.get('DIST')}. "
                       "Kembalikan sendiri di Civil NX.")
    if problem:
        raise MidasError(problem)
    return differences


# --- pembanding ----------------------------------------------------------------------------------

def compare(sent: dict[str, Any], found: dict[str, Any]) -> list[str]:
    """Isian yang dikirim harus ada dengan nilai yang sama. Isian tambahan dari Civil NX tidak dihitung."""
    out = [f"nomor {n} tidak ada" for n in sent if n not in found]
    out += [f"nomor {n} tidak dikirim aplikasi" for n in found if n not in sent]
    for number, item in sent.items():
        if number in found:
            place = _difference(item, found[number])
            if place is not None:
                out.append(f"nomor {number} berbeda di {place}")
    return out


def _difference(a: Any, b: Any, place: str = "") -> str | None:
    """Letak perbedaan pertama, atau None."""
    if isinstance(a, dict):
        if not isinstance(b, dict):
            return place or "isinya"
        for key, value in a.items():
            if key not in b:
                if value in ("", [], False, 0):   # Civil NX boleh menghilangkan isian kosong
                    continue
                return f"{place}{key}"
            found = _difference(value, b[key], f"{place}{key}.")
            if found:
                return found
        return None
    if isinstance(a, (list, tuple)):
        if not isinstance(b, list) or len(b) < len(a) or any(b[len(a):]):    # daftar boleh diisi nol di belakang
            return place.rstrip(".") or "isinya"
        return next((d for i, (x, y) in enumerate(zip(a, b)) if (d := _difference(x, y, f"{place}{i + 1}."))), None)
    if isinstance(a, (int, float)) and not isinstance(a, bool):
        same = isinstance(b, (int, float)) and math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-6)
    else:
        same = a == b
    return None if same else place.rstrip(".") or "isinya"
