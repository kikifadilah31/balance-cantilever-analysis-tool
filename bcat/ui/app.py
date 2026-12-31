"""Titik masuk aplikasi: ``bcat [berkas.bcat.json] [--browser] [--port N]``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from nicegui import app, ui

from bcat import __version__
from bcat.project import storage
from bcat.ui import files, shell
from bcat.ui.claude import dialog, door
from bcat.ui.pages import analysis, combinations, deliverables, layout, loads, material, midas, precamber, preview, project, rebar, section, segmentation, stages, tendon
from bcat.ui.state import SESSION

PAGES = {"/": project.build, "/material": material.build, "/tata-letak": layout.build,
         "/penampang": section.build, "/segmentasi": segmentation.build, "/tendon": tendon.build,
         "/stage": stages.build, "/pembebanan": loads.build, "/kombinasi": combinations.build, "/kirim": midas.build,
         "/hasil": analysis.build, "/tulangan": rebar.build, "/precamber": precamber.build, "/pratinjau": preview.build,
         "/gambar-laporan": deliverables.build}

FAVICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" '
           'fill="#1f4e79"/><path d="M3 11h26v3q-6 1-9 6h-8q-3-5-9-6zM13 20h6v7h-6z" fill="#fff"/></svg>')


def root() -> None:
    shell.frame(PAGES, (("Sambungan Claude…", dialog.show),))


#: Hanya komputer ini yang bisa membuka aplikasinya. Proyek dan sambungan Civil NX tidak terbuka ke jaringan.
HOST = "127.0.0.1"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bcat", description=shell.TITLE)
    parser.add_argument("berkas", nargs="?", type=Path, help="berkas proyek .bcat.json (opsional)")
    parser.add_argument("--version", action="version", version=f"bcat {__version__}")
    parser.add_argument("--browser", action="store_true",
                        help="jalankan di peramban, bukan jendela native")
    parser.add_argument("--port", type=int, default=None, help="port server (bawaan: otomatis)")
    parser.add_argument("--tanpa-buka", action="store_true",
                        help="mode peramban tanpa membuka peramban otomatis")
    arg = parser.parse_args(argv)

    if arg.berkas is not None:
        path = arg.berkas.resolve()
        try:
            SESSION.replace(storage.load(path), path)
        except (OSError, storage.ProjectFileError) as exc:
            print(f"Berkas proyek tidak bisa dibuka: {exc}", file=sys.stderr)
            return 1

    files.MODE["native"] = not arg.browser
    door.install()
    if not arg.browser:
        # Jendela native tidak bisa menunggu jawaban halaman, jadi selalu bertanya sebelum ditutup.
        app.native.window_args["confirm_close"] = True
        app.native.start_args["localization"] = {
            "global.quitConfirmation": "Tutup bcat? Perubahan yang belum disimpan akan hilang.",
            "global.ok": "Tutup", "global.cancel": "Batal"}
    ui.run(root, title=shell.TITLE, native=not arg.browser,
           window_size=None if arg.browser else (1440, 920), host=HOST, port=arg.port, reload=False,
           show=arg.browser and not arg.tanpa_buka, language="id", favicon=FAVICON,
           storage_secret="bcat", show_welcome_message=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
elif __name__ == "__mp_main__":
    # Proses anak jendela native mengimpor modul ini sebagai __mp_main__;
    # tanpa sys.exit supaya jendelanya terbuka.
    main()
