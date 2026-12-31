"""Mendaftarkan server MCP bcat di Claude Desktop, tanpa mengubah isi lain pengaturannya."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

NAME = "bcat"
FILE = "claude_desktop_config.json"
_SERVERS = "mcpServers"

RUNNING = ("Claude Desktop masih berjalan. Tutup sepenuhnya: klik kanan ikonnya di system tray, pilih Quit, lalu jalankan perintah ini lagi. "
           "Claude menulis ulang file pengaturannya saat ditutup, jadi perubahan sekarang akan hilang.")


class InstallError(Exception):
    pass


def configs() -> list[Path]:
    """File pengaturan Claude Desktop di komputer ini, termasuk yang belum ada bila Claude belum pernah dibuka."""
    if os.name != "nt":
        base = Path.home() / ("Library/Application Support/Claude" if sys.platform == "darwin" else ".config/Claude")
        return [base / FILE]
    folders = sorted((Path(os.environ.get("LOCALAPPDATA", "")) / "Claude-Data").glob("claude_*"))
    classic = Path(os.environ.get("APPDATA", "")) / "Claude" / FILE
    found = [f / FILE for f in folders if (f / FILE).exists()] + [classic] * classic.exists()
    return found or [folders[0] / FILE if folders else classic]


def running() -> bool:
    """Claude Desktop sedang berjalan; jendelanya bisa saja sudah ditutup."""
    if os.name != "nt":
        return False
    look = ("Get-Process claude -ErrorAction SilentlyContinue | Where-Object { $_.Path -like '*WindowsApps*Claude*' "
            "-or $_.Path -like '*AnthropicClaude*' } | Select-Object -First 1 -ExpandProperty Path")
    try:
        found = subprocess.run(["powershell", "-NoProfile", "-Command", look], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(found.stdout.strip())


def entry() -> dict[str, Any]:
    """Cara Claude menjalankan server ini: Python yang sama dengan yang menjalankan perintah pemasangannya."""
    return {"command": sys.executable, "args": ["-m", "bcat.mcp"]}


def _read(file: Path) -> dict[str, Any]:
    if not file.exists():
        return {}
    try:
        found = json.loads(file.read_text(encoding="utf-8-sig") or "{}")
    except (OSError, ValueError) as exc:
        raise InstallError(f"{file} tidak bisa dibaca, jadi tidak diubah: {exc}") from None
    if not isinstance(found, dict) or not isinstance(found.get(_SERVERS), (dict, type(None))):
        raise InstallError(f"Isi {file} bukan bentuk yang dikenal, jadi tidak diubah.")
    return found


def register(file: Path, remove: bool = False, write: bool = True) -> list[str]:
    """Tambahkan, perbarui, atau lepas bcat di satu file pengaturan. File lamanya dicadangkan di sebelahnya."""
    config = _read(file)
    servers = dict(config.get(_SERVERS) or {})
    before = servers.get(NAME)
    if remove:
        servers.pop(NAME, None)
    else:
        servers[NAME] = entry()
    if servers.get(NAME) == before:
        return [f"{file}", f"  {'bcat memang tidak terdaftar' if remove else 'bcat sudah terdaftar dengan perintah yang sama'}; tidak ada yang diubah"]
    said = [f"{file}", f"  bcat {'dilepas' if remove else 'diperbarui' if before else 'ditambahkan'}" + ("" if write else " (percobaan, tidak ditulis)")]
    if not remove:
        said.append(f"  perintahnya: {' '.join([entry()['command'], *entry()['args']])}")
    if others := [name for name in servers if name != NAME]:
        said.append(f"  server lain tidak berubah: {', '.join(others)}")
    if not write:
        return said
    if file.exists():
        kept = file.with_name(f"{file.stem}.cadangan-{datetime.now():%Y%m%d-%H%M%S}.json")
        shutil.copy2(file, kept)
        said.append(f"  cadangan: {kept}")
    file.parent.mkdir(parents=True, exist_ok=True)
    fresh = file.with_name(file.name + ".baru")
    fresh.write_text(json.dumps(config | {_SERVERS: servers}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(fresh, file)
    return said


def install(remove: bool = False, write: bool = True) -> int:
    if write and running():
        print(RUNNING, file=sys.stderr)
        return 2
    failed = False
    for file in configs():
        try:
            print("\n".join(register(file, remove, write)))
        except (InstallError, OSError) as exc:
            print(exc, file=sys.stderr)
            failed = True
    if not failed and write and not remove:
        print("Buka lagi Claude, lalu mulai percakapan baru dengan aplikasi bcat terbuka.")
    return int(failed)
