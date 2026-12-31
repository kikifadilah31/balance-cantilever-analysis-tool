"""``bcat-mcp``: dijalankan Claude tanpa argumen sebagai server MCP, atau pengguna dengan ``pasang`` dan ``lepas``."""

from __future__ import annotations

import argparse
import sys

from bcat import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bcat-mcp", description="Menyambungkan Claude ke aplikasi bcat yang terbuka di komputer ini.")
    parser.add_argument("perintah", nargs="?", choices=["pasang", "lepas"],
                        help="pasang: daftarkan di Claude Desktop; lepas: hapus dari sana. Tanpa perintah: server MCP untuk Claude")
    parser.add_argument("--coba", action="store_true", help="hanya tampilkan yang akan diubah")
    parser.add_argument("--version", action="version", version=f"bcat {__version__}")
    arg = parser.parse_args(argv)
    if arg.perintah:
        from bcat.mcp.install import install

        return install(remove=arg.perintah == "lepas", write=not arg.coba)
    if sys.stdin is None or sys.stdin.isatty():   # dijalankan pengguna, bukan Claude
        parser.print_help()
        return 1
    from bcat.mcp.server import serve

    serve()
    return 0


if __name__ == "__main__":
    sys.exit(main())
