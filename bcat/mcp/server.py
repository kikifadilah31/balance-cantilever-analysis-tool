"""Server MCP bcat lewat stdio: daftar alat dari :mod:`bcat.mcp.catalog`, isinya dikerjakan aplikasi yang terbuka."""

from __future__ import annotations

import json
from typing import Any

import anyio
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolRequestParams, CallToolResult, ListToolsResult, TextContent, Tool, ToolAnnotations

from bcat import __version__
from bcat.mcp import catalog
from bcat.mcp.bridge import Unavailable, ask

#: Argumen yang ditambahkan ke setiap alat.
APP = "aplikasi"
_APP = {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": None,
        "description": "Nomor aplikasi bcat, hanya bila ada lebih dari satu yang terbuka. Nomornya disebut di pesan galatnya."}

ABOUT = """\
bcat: desain jembatan box girder balance cantilever (segmentasi, tendon, construction stage, beban, kombinasi, cek tegangan, tulangan box, dan precamber). \
Claude bekerja di aplikasi yang sedang dibuka pengguna, jadi setiap perubahan langsung terlihat di layarnya dan bisa dibatalkan.

Cara memakai:
1. Mulai dengan bcat_status: proyek yang terbuka, status setiap halaman, dan apakah hasil analisisnya masih sesuai desain.
2. Satuan kN, m, MPa. Tegangan tarik positif, seperti di MIDAS Civil NX. Momen dan gaya memakai tanda Civil NX.
3. Pier P1, P2, ...; bentang S01, S02, ...; segmen SGPT (di atas pier), SG01 dan seterusnya ke tengah bentang, SGCL (closure), SGCW \
(di atas perancah). Sisi DS = kiri, ke arah stasiun kecil; US = kanan, ke arah stasiun besar.
4. Bersama server midas-civil: cari nomor elemen, node, group, stage, tendon, dan nama filenya dengan bcat_model_map, lalu baca model di \
Civil NX dengan nomor itu. Pastikan file yang terbuka di Civil NX sama dengan yang disebut bcat, dan bcat menyebutnya masih sama dengan \
desain sekarang. Mengubah model langsung di Civil NX tidak mengubah desain di bcat; ubah di bcat, lalu analisis lagi.
5. Pekerjaan lama (bcat_run, bcat_open) dimulai lalu dipantau dengan bcat_status dan wait_seconds. Bila statusnya menunggu jawaban \
pengguna, beri tahu pengguna; pertanyaannya ada di layar bcat dan hanya pengguna yang bisa menjawab.
6. Ubah desain hanya bila pengguna memintanya, dan sebutkan yang diubah. Sesudah desain berubah, hasil analisis lama tidak berlaku.
"""


def tools() -> list[Tool]:
    out = []
    for t in catalog.TOOLS:
        schema = t.args.model_json_schema()
        schema["properties"] = schema.get("properties", {}) | {APP: _APP}
        out.append(Tool(name=t.name, title=t.title, description=t.about, input_schema=schema, annotations=ToolAnnotations(
            title=t.title, read_only_hint=not t.writes, destructive_hint=False, open_world_hint=False)))
    return out


def _text(text: str, wrong: bool = False) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=wrong)


async def _list(ctx: Any, params: Any) -> ListToolsResult:
    return ListToolsResult(tools=tools())


async def _call(ctx: Any, params: CallToolRequestParams) -> CallToolResult:
    given = dict(params.arguments or {})
    app = given.pop(APP, None)
    if params.name not in catalog.BY_NAME:
        return _text(f"Alat {params.name} tidak ada.", True)
    if app is not None and not str(app).isdigit():
        return _text(f"{APP} harus nomor aplikasi yang disebut di pesan galatnya.", True)
    try:
        found = await anyio.to_thread.run_sync(ask, params.name, given, None if app is None else int(app), abandon_on_cancel=True)
    except Unavailable as exc:
        return _text(str(exc), True)
    if not found["ok"]:
        return _text(found["pesan"], True)
    return _text(json.dumps(found["hasil"], ensure_ascii=False, separators=(",", ":")))


def make() -> Server:
    return Server("bcat", version=__version__, title="bcat, desain balance cantilever", instructions=ABOUT, on_list_tools=_list, on_call_tool=_call)


async def _serve() -> None:
    server = make()
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def serve() -> None:
    anyio.run(_serve)
