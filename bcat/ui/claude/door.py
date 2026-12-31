"""Pintu untuk server MCP bcat: alamat setiap alat di aplikasi ini, kuncinya, izin pengguna, dan riwayatnya.

Yang diterima hanya permintaan dari program di komputer ini yang membawa kunci dari file pintunya. Halaman web tidak bisa memakainya:
kuncinya tidak pernah dikirim ke peramban, dan permintaan yang membawa ``Origin`` selalu ditolak.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import secrets
from collections.abc import Awaitable, Callable
from typing import Any

import numpy as np
from fastapi import Request, Response
from nicegui import app, run
from pydantic import ValidationError

from bcat import __version__
from bcat.analysis.store import StoreError
from bcat.mcp.catalog import BY_NAME, Args, Tool
from bcat.mcp.door import CLIENT, HEADER, HOST, ROUTE, Door, doors
from bcat.project.messages import describe
from bcat.ui.claude import change, design, jobs, precamber, rebar, results
from bcat.ui.claude.answer import Refused
from bcat.ui.claude.screen import note
from bcat.ui.results import Results
from bcat.ui.state import SESSION, Rejected

log = logging.getLogger(__name__)

#: Yang boleh dilakukan Claude; dipilih pengguna dan diingat di komputer ini.
ALLOWED = {"edit": "Membaca dan mengubah", "read": "Membaca saja", "off": "Tidak"}
_STORED = "claude"
#: Jawaban baca yang lebih panjang dari ini hanya memenuhi percakapan Claude.
LONGEST = 80_000

Read = Callable[[Results, Any], dict[str, Any]]
Act = Callable[[Any], Awaitable[dict[str, Any]]]
#: Pelaksana setiap alat: pembaca menerima hitungan proyek dan jalan di utas lain, yang lain jalan di rangkaian tampilan.
RUN: dict[str, Read | Act] = {
    "bcat_status": jobs.status, "bcat_issues": design.issues, "bcat_read": design.read, "bcat_segments": design.segments,
    "bcat_tendons": design.tendons, "bcat_stages": design.stages, "bcat_loads": design.loads, "bcat_model_map": design.model_map,
    "bcat_stresses": results.stresses, "bcat_forces": results.forces, "bcat_reactions": results.reactions,
    "bcat_displacements": results.displacements, "bcat_rebar": rebar.rebar, "bcat_precamber": precamber.precamber,
    "bcat_edit": change.change, "bcat_propose": change.propose, "bcat_undo": change.undo,
    "bcat_open": jobs.open_project, "bcat_save": jobs.save, "bcat_run": jobs.start, "bcat_export": jobs.export}

_key = ""
_door: Door | None = None
_seen: dict[str, int] = {}        # proyek yang terakhir dibaca setiap program MCP


def allowed() -> str:
    found = app.storage.general.get(_STORED, "edit")
    return found if found in ALLOWED else "off"


def allow(choice: str) -> None:
    app.storage.general[_STORED] = choice


# --- pintu ----------------------------------------------------------------------------------------

def open_door() -> None:
    """Tulis letak pintunya, dan buang milik aplikasi yang sudah tertutup."""
    global _key, _door
    for old in doors():
        if old.pid == os.getpid() or not old.alive:
            old.remove()
    _key = secrets.token_urlsafe(32)
    _door = Door(os.getpid(), int(os.environ["NICEGUI_PORT"]), _key, __version__)
    try:
        _door.write()
    except OSError:                               # aplikasinya tetap jalan, hanya Claude yang tidak menemukannya
        log.exception("letak pintu Claude tidak bisa ditulis")


def close_door() -> None:
    global _key
    _key = ""
    if _door:
        _door.remove()


def add_route() -> None:
    app.add_api_route(f"{ROUTE}/{{name}}", _answer, methods=["POST"], include_in_schema=False)


def install() -> None:
    """Pasang pintunya; dibuka saat server aplikasinya siap."""
    add_route()
    app.on_startup(open_door)
    app.on_shutdown(close_door)


# --- permintaan --------------------------------------------------------------------------------------

def _number(value: Any) -> Any:
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"{type(value).__name__} tidak bisa ditulis sebagai JSON")


def _reply(status: int, **content: Any) -> Response:
    return Response(json.dumps(content, ensure_ascii=False, default=_number), status, media_type="application/json")


def _refused(text: str, status: int = 200) -> Response:
    return _reply(status, ok=False, pesan=text)


def _trusted(request: Request) -> bool:
    host = (request.headers.get("host") or "").rpartition(":")[0]
    return (bool(_key) and host in (HOST, "localhost") and "origin" not in request.headers
            and secrets.compare_digest(request.headers.get(HEADER, "").encode(), _key.encode()))


def _wrong(error: Any) -> str:
    """``models: Pilihan tidak dikenal. Pilihannya 'all' atau 'full'.``"""
    choices = str(error.get("ctx", {}).get("expected", "")).replace(" or ", " atau ") if error["type"] == "literal_error" else ""
    return f"{'.'.join(map(str, error['loc'])) or 'argumen'}: {describe(error)}" + (f" Pilihannya {choices}." if choices else "")


#: Argumen yang menyebut tempat atau keadaan, untuk riwayat.
_TOLD = ("page", "path", "pier", "span", "segment", "side", "station", "element", "stage", "tendon", "load", "envelope", "check", "name")


def _activity(tool: Tool, args: Args) -> str:
    """``membaca tegangan beton P2 SG05``."""
    given = args.model_dump(exclude_defaults=True)
    parts = [str(given[key]) for key in _TOLD if key in given and isinstance(given[key], (str, int, float))]
    return " ".join([f"membaca {tool.title[0].lower()}{tool.title[1:]}", *parts])[:160]


async def _answer(name: str, request: Request) -> Response:
    if not _trusted(request):
        return _refused("Permintaan ini tidak dikenal.", 403)
    may = allowed()
    if name == "siapa":                           # dipakai program MCP untuk memilih di antara beberapa aplikasi
        return _reply(200, ok=True, hasil={"proyek": SESSION.project.info.name if may != "off" else None,
                                           "file": SESSION.path.name if SESSION.path and may != "off" else None, "versi": __version__})
    if (tool := BY_NAME.get(name)) is None:
        return _refused(f"Alat {name} tidak ada di bcat {__version__}. Perbarui bcat, lalu buka lagi aplikasi dan Claude.", 404)
    if may == "off":
        return _refused("Pengguna tidak mengizinkan Claude membaca aplikasi ini. Izinnya di menu Sambungan Claude di bcat.")
    try:
        args = tool.args.model_validate(await request.json() or {})
    except ValidationError as exc:
        return _refused("Argumen salah. " + " ".join(map(_wrong, exc.errors()[:5])))
    except ValueError:
        return _refused("Isi permintaannya bukan JSON.", 400)
    changing = tool.changes(args)
    if changing and may != "edit":
        return _refused("Pengguna hanya mengizinkan Claude membaca. Izinnya di menu Sambungan Claude di bcat.")
    asker, now = request.headers.get(CLIENT, ""), SESSION.generation
    switched = _seen.setdefault(asker, now) != now
    title = SESSION.project.info.name or "proyek tanpa nama"
    if switched and changing:
        return _refused(f"Proyek yang terbuka sudah berganti menjadi {title}, jadi tidak ada yang diubah. Baca bcat_status dulu, lalu ulangi bila memang "
                        "untuk proyek ini.")
    if tool.name == "bcat_status":
        _seen[asker] = now
    if not changing:
        note(_activity(tool, args))
    try:
        act = RUN[name]
        found = await act(args) if inspect.iscoroutinefunction(act) else await run.io_bound(act, SESSION.results, args)
        if switched and not changing and name != "bcat_status":
            found = {"peringatan": f"Proyek yang terbuka sudah berganti menjadi {title}. Baca bcat_status."} | found
        reply = _reply(200, ok=True, hasil=found)
        if not changing and len(reply.body) > LONGEST:
            return _refused("Jawabannya terlalu panjang. Saring menurut pier, bentang, segmen, atau nama, atau turunkan limit.")
        return reply
    except (Refused, Rejected, StoreError) as exc:
        return _refused(str(exc))
    except Exception as exc:
        log.exception("alat %s gagal", name)
        return _refused(f"Alat ini gagal di aplikasi: {type(exc).__name__}: {exc}", 500)
