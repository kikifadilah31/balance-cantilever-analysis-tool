"""Penulis laporan: potongan isi menjadi sumber Typst, lalu PDF.

Tulisan biasa selalu dikirim sebagai string Typst, jadi nama proyek atau segmen dengan huruf apa pun tidak pernah dibaca sebagai perintah.
Yang sengaja berupa kode Typst dibungkus :class:`Raw`.
"""

from __future__ import annotations

import base64
import re
import tempfile
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from importlib import resources
from pathlib import Path
from typing import NamedTuple

from bcat import __version__
from bcat.project.model import Info, ReportSettings

_CONTROL = re.compile(r"[\x00-\x1f]+")
#: Lambang dengan indeks bawah, seperti ``f_pe`` dan ``M_kap``. Nama beban seperti ``EUN_P`` dan ``C_DIFF`` tidak termasuk.
_SYMBOL = re.compile(r"(?<!\w)(?!C_[A-Z])([^\W\d_])_(\w{1,6})(?!\w)")


class Raw(str):
    """Kode Typst, bukan tulisan."""


OK, NOT_OK = Raw("ok"), Raw("not-ok")
Text = str                        # biasa atau Raw


def quoted(text: str) -> str:
    """String Typst."""
    return '"' + _CONTROL.sub(" ", str(text)).replace("\\", "\\\\").replace('"', '\\"') + '"'


def tex(code: str) -> Raw:
    """Rumus Typst di dalam baris. Angkanya memakai titik; dicetak dengan koma."""
    return Raw(f"[${code}$]")


def bold(text: str) -> Raw:
    return Raw(f"strong({quoted(text)})")


def bad(text: str) -> Raw:
    return Raw(f"bad({quoted(text)})")


def see(key: str) -> Raw:
    """Rujukan ke tabel, gambar, bab, atau lampiran yang diberi ``key``."""
    return Raw(f"ref(label({quoted(key)}))")


def code(value: Text | None) -> str:
    """Nilai Typst untuk satu potong isi."""
    if value is None or isinstance(value, Raw):
        return value or "[]"
    parts = _SYMBOL.split(value)                  # tulisan, huruf, indeks, tulisan, ...
    if len(parts) == 1:
        return quoted(value)
    out = [quoted(parts[0])]
    for letter, index, rest in zip(parts[1::3], parts[2::3], parts[3::3]):
        out += [f"emph({quoted(letter)})", f"sub({quoted(index)})", quoted(rest)]
    return "{ " + "; ".join(out) + " }"


def status(ok: bool) -> Raw:
    return OK if ok else NOT_OK


class Kop(NamedTuple):
    """Keterangan dokumen: di halaman depan, kaki halaman, dan kop lembar hitung."""
    project: str
    location: str
    settings: ReportSettings
    date: str
    software: str

    @classmethod
    def of(cls, info: Info, settings: ReportSettings, today: str, analysed: bool = False) -> Kop:
        software = f"bcat {__version__}" + (" dan MIDAS Civil NX" if analysed else "")
        return cls(info.name.strip() or "Tanpa nama", info.location.strip(), settings, settings.date.strip() or today, software)

    @property
    def title(self) -> str:
        return self.settings.title.strip() or "Laporan Perhitungan"

    @property
    def revisions(self) -> list[tuple[str, str, str]]:
        """Baris riwayat revisi; versi sekarang bila belum diisi."""
        s = self.settings
        return [(x.name, x.date, x.description) for x in s.revisions] or [(s.version.strip() or "-", self.date, "-")]


#: Tabel sependek ini tidak dipotong di antara dua halaman.
_WHOLE = 18
#: Pemisah ruas kiri rumus; di sini baris-baris rumusnya diratakan.
_RELATION = re.compile(r" (<=|>=|=|<|>) ")


class Paper:
    """Isi laporan yang ditulis berurutan. ``cover``: gambar sampul SVG bila pengguna tidak mengunggah gambarnya sendiri. ``alone``: berkasnya hanya lembar hitung,
    tanpa sampul, daftar isi, dan bab."""

    def __init__(self, kop: Kop, cover: bytes | None = None, alone: bool = False) -> None:
        self.kop, self.cover, self.alone = kop, cover, alone
        self.files: dict[str, bytes] = {}
        self.key = ""                             # nama bab berikutnya untuk :func:`see`
        self._out: list[str] = []

    def add(self, line: str) -> None:
        self._out.append(line)

    # -- tulisan --------------------------------------------------------------------------------

    def appendices(self) -> None:
        """Bab sesudah ini menjadi Lampiran A, B, dan seterusnya."""
        self.add("#show: appendix")

    def _heading(self, level: int, title: str, key: str = "") -> None:
        self.add(f"#[#heading(level: {level}, {code(title)}) {f'#label({quoted(key)})' if key else ''}]")

    def chapter(self, title: str, key: str = "") -> None:
        """Mulai di halaman baru."""
        self._heading(1, title, key or self.key)
        self.key = ""

    def section(self, title: str, key: str = "") -> None:
        self._heading(2, title, key)

    def part(self, title: str) -> None:
        self._heading(3, title)

    def text(self, *pieces: Text) -> None:
        """Satu paragraf."""
        self.add("#par({" + "; ".join(map(code, pieces)) + "})")

    def note(self, text: str) -> None:
        """Catatan kecil di bawah gambar. Untuk tabel pakai ``note`` di :meth:`table`."""
        self.add(f"#under({code(text)})")

    def bullets(self, items: Iterable[Text]) -> None:
        if found := [code(x) for x in items]:
            self.add(f"#list({', '.join(found)})")

    def box(self, kind: str, title: str, items: Sequence[Text]) -> None:
        """Kotak keterangan: ``note``, ``tip``, ``warning``, atau ``important``."""
        body = code(items[0]) if len(items) == 1 else f"list({', '.join(map(code, items))})"
        self.add(f"#info({quoted(kind)}, {code(title)}, {body})")

    # -- hitungan -------------------------------------------------------------------------------

    def step(self, name: str, *lines: Raw, clause: str = "", ok: bool | None = None) -> None:
        """Satu langkah: nama besarannya, lalu rumus, angka, dan hasilnya sebagai satu persamaan bernomor."""
        rows = [_RELATION.sub(r" &\1 ", line.removeprefix("[$").removesuffix("$]").replace("\\/", "/"), count=1) for line in lines]
        if ok is not None:
            rows[-1] += f" quad #{status(ok)}"
        intro = name + (f" ({clause})" if clause else "") + ":"
        self.add(f"#block(sticky: true, {code(intro)})\n$ " + " \\\n  ".join(rows) + " $")

    # -- tabel dan gambar -----------------------------------------------------------------------

    def _figure(self, body: str, kind: str, caption: str, key: str, whole: bool = False) -> None:
        mark = f" #label({quoted(key)})" if key else ""
        self.add(f"#[#figure({body}, kind: {kind}, supplement: {quoted({'table': 'Tabel', 'image': 'Gambar'}[kind])}, caption: {code(caption)}){mark}]")
        if whole:
            self._out[-1] = f"#block(breakable: false, width: 100%)[{self._out[-1]}]"

    def table(self, heads: Sequence[Text], rows: Iterable[Sequence[Text | None]], caption: str, left: Sequence[int] = (0,), widths: Sequence[str] = (),
              size: float = 8.5, total: bool = False, note: str = "", key: str = "") -> None:
        """``left``: kolom yang rata kiri; ``widths``: ukuran Typst per kolom, kosong berarti kolom pertama selebar isinya dan yang lain sama lebar. ``total``: baris
        terakhir ditebalkan. Kepalanya diulang di setiap halaman. ``key``: nama untuk :func:`see`."""
        rows = [list(r) for r in rows]
        columns = ", ".join(widths or ("auto", *["1fr"] * (len(heads) - 1))) + ","
        align = ", ".join(("left" if k in left else "right") + " + horizon" for k in range(len(heads))) + ","
        body = []
        for k, row in enumerate(rows):
            cells = [code(v) for v in row]
            if total and k == len(rows) - 1:
                cells = [f"strong({v})" for v in cells]
            body.append(", ".join(cells))
        inside = (f"grid-table(({columns}), ({align}), {size}pt, ({', '.join(map(code, heads))},), (\n  " + ",\n  ".join(body) + ",\n))")
        self._figure(f"{{ {inside}; {f'under({code(note)})' if note else ''} }}", "table", caption, key, len(rows) <= _WHOLE)

    def values(self, rows: Iterable[tuple[Text, Text, str]], caption: str, key: str = "") -> None:
        """Tabel besaran, nilai, dan satuannya."""
        self.table(["Parameter", "Nilai", "Satuan"], [(name, value, unit or "-") for name, value, unit in rows], caption, left=(0, 1, 2),
                   widths=("1.2fr", "1fr", "0.4fr"), key=key)

    def figure(self, data: bytes, kind: str, caption: str, width: str = "100%", key: str = "") -> None:
        name = f"g{len(self.files) + 1}.{kind}"
        self.files[name] = data
        self._figure(f"image({quoted(name)}, width: {width})", "image", caption, key)

    def template(self, name: str, source: str) -> None:
        """Potongan Typst yang sudah jadi."""
        self.files[name] = source.encode("utf-8")
        self.add(f"#include {quoted(name)}")

    @contextmanager
    def sheets(self) -> Iterator[None]:
        """Halaman lembar hitung: kop di atas, pasal dan OK / NOT OK di kolom samping."""
        self.add("#sheet(kop)[")
        yield
        self.add("]")

    # -- hasil ------------------------------------------------------------------------------------

    def _picture(self, name: str, data: str) -> str:
        """Gambar unggahan pengguna, sebagai nama berkas Typst."""
        if not data:
            return "none"
        file = f"{name}.{'png' if data.startswith('data:image/png') else 'jpg'}"
        self.files[file] = base64.b64decode(data.partition(",")[2])
        return quoted(file)

    def source(self) -> str:
        k, s = self.kop, self.kop.settings
        texts = {"title": k.title, "client": s.client, "project": k.project, "location": k.location, "number": s.project_number, "document": s.document_number, "job": s.job,
                 "date": k.date, "version": s.version, "engineer": s.engineer, "checked": s.checked_by, "reviewer": s.reviewer, "software": k.software}
        cover = "none" if self.alone else self._picture("cover", s.cover)
        if cover == "none" and self.cover:
            self.files["cover.svg"], cover = self.cover, quoted("cover.svg")
        revisions = " ".join(f"({', '.join(code(x) for x in row)})," for row in k.revisions)
        head = ", ".join(f"{name}: {quoted(v)}" for name, v in texts.items())
        return "\n".join(['#import "report.typ": *', '#import "sheet.typ": alone, sheet',
                          f"#let kop = ({head}, logo: {self._picture('logo', s.logo)}, cover: {cover}, revisions: ({revisions}))", f"#show: {'alone' if self.alone else 'report'}.with(kop)", *self._out])


class Printed(NamedTuple):
    pdf: bytes
    pages: tuple[bytes, ...]      # PNG setiap halaman, untuk pratinjau


def compile_pdf(paper: Paper, dpi: int = 100, say: Callable[[str, float], None] | None = None) -> Printed:
    """PDF dan gambar setiap halamannya, atau PDF saja bila ``dpi`` 0. Tanpa internet; hurufnya dari ``bcat/report/fonts``, paket ``typst``, dan ``matplotlib``."""
    import matplotlib
    import typst

    own = resources.files("bcat.report")
    fonts = [str(own / "fonts"), str(Path(matplotlib.get_data_path()) / "fonts" / "ttf")]
    with tempfile.TemporaryDirectory(prefix="bcat_laporan_") as folder:
        root = Path(folder)
        source = paper.source()                   # juga menulis logonya ke files
        (root / "main.typ").write_text(source, encoding="utf-8")
        for name in ("report.typ", "sheet.typ"):
            (root / name).write_text(own.joinpath(name).read_text(encoding="utf-8"), encoding="utf-8")
        for name, data in paper.files.items():
            (root / name).write_bytes(data)
        maker = typst.Compiler(str(root / "main.typ"), root=str(root), font_paths=fonts, ignore_system_fonts=True)
        if say:
            say("Menyusun halaman", 0.0)
        pdf = maker.compile(format="pdf", pdf_tags=False)
        if not dpi:
            return Printed(pdf, ())
        if say:
            say("Menyiapkan pratinjau", 0.6)
        pages = maker.compile(format="png", ppi=dpi)
    return Printed(pdf, tuple(pages) if isinstance(pages, list) else (pages,))
