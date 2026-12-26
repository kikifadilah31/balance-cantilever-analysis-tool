"""Antarmuka NiceGUI. Hanya paket ini yang boleh mengimpor ``nicegui``."""

import os
from pathlib import Path

# NiceGUI membaca letak ini saat diimpor. Tanpa ini, ``.nicegui`` dibuat di folder mana pun
# tempat bcat dijalankan. Isinya hanya tema dan daftar file terakhir.
os.environ.setdefault("NICEGUI_STORAGE_PATH", str(Path.home() / ".bcat"))
