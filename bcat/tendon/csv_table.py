"""Tabel tendon sebagai CSV: dibaca dari susunan pengguna sendiri, dan ditulis untuk diubah di Excel.

Satu baris = satu tendon per web, sama dengan tabel di halaman Tendon. File yang ada salahnya
ditolak seluruhnya dengan daftar salahnya, supaya tidak ada tendon yang hilang diam-diam.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from bcat.project.messages import describe
from bcat.project.model import (DECK_END, SGCW, CantileverTendon, MainPier, Project, SpanTendon, Stressing, TransitionPier,
                                segment_name)
from bcat.segmentation.issues import parse_number
from bcat.tendon.propose import rearrange

#: Judul kolom dan artinya. Urutan ini yang ditulis; saat dibaca urutannya bebas.
COLUMNS = {
    "Bagian": "P2 untuk tendon kantilever pier P2, S01 untuk tendon bentang S01.",
    "Pelat": "atas atau bawah. Hanya untuk tendon bentang.",
    "Segmen awal": "SGPT, SG01, dan seterusnya. Tendon kantilever cukup ini saja. Di Side Pier: UJUNG = ujung dek, atau segmen "
                   "SGCW, misalnya SGCW02.",
    "Segmen akhir": "Hanya untuk tendon bentang.",
    "y ducting": "Dari as box ke as ducting, m, positif. Web kanan cerminannya.",
    "z ducting": "Dari muka pelat ke as ducting, m. Bila y dan z kosong di semua baris satu pier, letaknya disusun otomatis.",
    "y angkur": "Kosong = sama dengan ducting.",
    "z angkur": "Kosong = sama dengan ducting.",
    "Radius": "Belokan ke angkur, m. Kosong = 100.",
    "Dari ujung dek": "Jarak angkur dari ujung dek, m. Hanya untuk UJUNG. Kosong = tepat di ujung dek.",
    "Ditarik dari": "awal, akhir, atau keduanya. Awal = ujung di stasiun yang lebih kecil. Kosong = keduanya.",
}
_NUMBERS = {"y ducting": "y", "z ducting": "z", "y angkur": "anchor_y", "z angkur": "anchor_z", "Radius": "radius"}
_FIELDS = {**{field: name for name, field in _NUMBERS.items()}, "segment": "Segmen awal", "start": "Segmen awal",
           "end": "Segmen akhir", "slab": "Pelat", "offset": "Dari ujung dek"}
#: Judul lain yang artinya sama, termasuk judul tabel di layar.
_ALIASES = {"pier": "Bagian", "bentang": "Bagian", "dari": "Segmen awal", "segmen angkur": "Segmen awal", "sampai": "Segmen akhir",
            "kedalaman ducting": "z ducting", "kedalaman angkur": "z angkur"}
_NAMES = {name.lower(): name for name in COLUMNS} | _ALIASES
_ENDS: dict[str, Stressing] = {"": "both", "keduanya": "both", "kedua ujung": "both", "both": "both", "awal": "start", "ujung awal": "start",
                               "start": "start", "begin": "start", "akhir": "end", "ujung akhir": "end", "end": "end"}
_END_NAMES: dict[Stressing, str] = {"both": "", "start": "awal", "end": "akhir"}
_SLABS = {"atas": "top", "bawah": "bottom", "top": "top", "bottom": "bottom"}


#: Kolom angka yang tidak boleh nol.
_POSITIVE = ("y ducting", "z ducting", "y angkur", "z angkur")


class TendonFileError(ValueError):
    """File ditolak. ``problems``: semua salahnya, satu kalimat per butir."""

    def __init__(self, problems: list[str]):
        super().__init__(" ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class TendonFile:
    """Isi file yang sudah diperiksa. Bagian yang tidak disebut di file tidak diubah."""
    piers: dict[int, list[CantileverTendon]]
    spans: dict[int, list[SpanTendon]]
    summary: list[str]

    def apply(self, project: Project) -> None:
        for i, rows in self.piers.items():
            project.piers[i].cantilever = [t.model_copy() for t in rows]
        for i, rows in self.spans.items():
            project.spans[i].tendons = [t.model_copy() for t in rows]


# --- baca ------------------------------------------------------------------------------

def decode(data: bytes) -> str:
    """Teks dari Excel: UTF-8, UTF-16 ("Teks Unicode"), atau Windows-1252."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252")


def _split(text: str) -> list[tuple[int, list[str]]]:
    """(nomor baris, sel) setiap baris yang berisi. Pemisahnya dikenali dari baris judul."""
    lines = text.splitlines()
    named = re.fullmatch(r'"?sep=(.)"?', lines[0].strip(), re.IGNORECASE) if lines else None      # petunjuk untuk Excel
    head = next((line for line in lines[1 if named else 0:] if line.strip(' \t;,"')), "")
    mark = named.group(1) if named else max(";\t,", key=head.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=mark)
    rows = [(reader.line_num, [cell.strip() for cell in row]) for row in reader]
    return [(n, row) for n, row in rows if any(row) and not (named and n == 1)]


def _heads(cells: list[str]) -> tuple[dict[str, int], list[str]]:
    """Letak setiap kolom, dan judul yang tidak dikenal."""
    places: dict[str, int] = {}
    unknown = []
    for i, cell in enumerate(cells):
        plain = re.sub(r"\(.*?\)|\[.*?\]", " ", cell).replace("_", " ").lower()
        name = _NAMES.get(" ".join(plain.split()))
        if name is None or name in places:
            unknown += [cell] if cell else []
        else:
            places[name] = i
    if missing := [name for name in ("Bagian", "Segmen awal") if name not in places]:
        raise TendonFileError([f"Kolom {' dan '.join(missing)} tidak ada di baris judul. "
                               f"Judul yang terbaca: {', '.join(filter(None, cells)) or 'kosong'}."])
    return places, unknown


class _Row:
    """Satu baris file. Salahnya dikumpulkan di ``problems``, bersama nomor barisnya."""

    def __init__(self, project: Project, line: int, cells: dict[str, str], problems: list[tuple[int, str]]):
        self.project, self.line, self.cells, self.problems = project, line, cells, problems
        self.wrong = False

    def fail(self, column: str, text: str) -> None:
        self.wrong = True
        self.problems.append((self.line, f"Baris {self.line}, {column}: {text}"))

    def part(self) -> tuple[str, int] | None:
        """``("pier", 1)`` atau ``("span", 0)``."""
        name, piers = self.cells["Bagian"].upper(), self.project.piers
        for i, pier in enumerate(piers):
            if pier.id.upper() == name:
                if isinstance(pier, MainPier):
                    return "pier", i
                self.fail("Bagian", f"{pier.id} Side Pier, tidak punya tendon kantilever.")
                return None
        found = re.fullmatch(r"S(\d+)", name)
        if found and 1 <= int(found.group(1)) <= len(self.project.spans):
            return "span", int(found.group(1)) - 1
        known = [p.id for p in piers if isinstance(p, MainPier)] + [f"S{i + 1:02d}" for i in range(len(self.project.spans))]
        self.fail("Bagian", f"{self.cells['Bagian']} tidak ada di proyek. Yang ada: {', '.join(known)}."
                  if name else "wajib diisi.")
        return None

    def number(self, column: str) -> float | None:
        text = self.cells[column]
        try:
            value = parse_number(text) if text else None
        except ValueError:
            self.fail(column, f"“{text}” bukan angka.")
            return None
        if value is None:
            return None
        if value < 0 and column.startswith("y "):
            self.fail(column, "isi jaraknya dari as box, positif. Satu baris sudah berarti web kiri dan kanan.")
        elif value < 0 or value == 0 and column in _POSITIVE:
            self.fail(column, "harus lebih besar dari 0." if column in _POSITIVE else "paling kecil 0.")
        return value

    def segment(self, column: str, pier: MainPier | TransitionPier) -> str:
        """Nama segmen angkur yang ada di ``pier``; di Side Pier ujung dek atau segmen SGCW."""
        text = self.cells[column].upper()
        if isinstance(pier, TransitionPier):
            if cast := re.fullmatch(SGCW + r"(\d+)", text):
                parts = len(self.project.spans[0 if pier is self.project.piers[0] else -1].sgcw_cast)
                if parts and 1 <= int(cast.group(1)) <= parts + 1:
                    return f"{SGCW}{int(cast.group(1)):02d}"
                self.fail(column, f"{text} tidak ada" + (f" (sampai {SGCW}{parts + 1:02d})." if parts else
                                                         f", karena SGCW-nya tidak dibagi. Tulis {DECK_END}, dan jaraknya di Dari ujung dek."))
            elif text not in (DECK_END, "UJUNG DEK"):
                self.fail(column, f"di {pier.id} tendon berakhir di ujung dek atau di segmen SGCW. Tulis {DECK_END}, atau misalnya SGCW02.")
            return DECK_END
        found = re.fullmatch(r"SG(\d+)", text)
        index = 0 if text == "SGPT" else int(found.group(1)) if found else -1
        if index < 0 or found and index == 0:
            self.fail(column, f"“{self.cells[column]}” bukan segmen. Contoh: SGPT atau SG05." if text else "wajib diisi.")
        elif index > len(pier.segments):
            self.fail(column, f"{segment_name(index)} tidak ada di {pier.id} (sampai {segment_name(len(pier.segments))}).")
        return segment_name(max(index, 0))

    def stressing(self) -> Stressing:
        text = self.cells["Ditarik dari"].lower()
        if text not in _ENDS:
            self.fail("Ditarik dari", "tulis awal, akhir, atau keduanya.")
        return _ENDS.get(text, "both")

    def build(self, kind: Callable[..., Any], **data: Any) -> Any:
        """Tendonnya, atau ``None`` bila barisnya salah."""
        if self.wrong:
            return None
        try:
            return kind(**{k: v for k, v in data.items() if v is not None})
        except ValidationError as exc:
            for one in exc.errors():
                text = describe(one)
                self.fail(_FIELDS.get(str(one["loc"][0]), "isi") if one["loc"] else "isi", text[:1].lower() + text[1:])
            return None


def _cantilever(row: _Row, pier: MainPier, values: dict[str, float | None]) -> CantileverTendon | None:
    segment = row.segment("Segmen awal", pier)
    if (end := row.cells["Segmen akhir"]) and row.segment("Segmen akhir", pier) != segment and not row.wrong:
        row.fail("Segmen akhir", f"tendon kantilever simetris, jadi berakhir di segmen yang sama. Kosongkan atau ganti {end}.")
    if (slab := row.cells["Pelat"].lower()) and _SLABS.get(slab) != "top":
        row.fail("Pelat", "tendon kantilever selalu di pelat atas.")
    if row.cells["Dari ujung dek"]:
        row.fail("Dari ujung dek", "hanya untuk tendon bentang samping. Kosongkan.")
    return row.build(CantileverTendon, segment=segment, stressing=row.stressing(), **values)


def _span(row: _Row, span: int, values: dict[str, float | None]) -> SpanTendon | None:
    slab = _SLABS.get(row.cells["Pelat"].lower())
    if slab is None:
        row.fail("Pelat", "tulis atas atau bawah.")
    start, end = (row.segment(column, row.project.piers[span + k]) for k, column in enumerate(("Segmen awal", "Segmen akhir")))
    text = row.cells["Dari ujung dek"]
    offset = row.number("Dari ujung dek") if text not in ("", "0") else None
    if offset and not row.wrong and DECK_END not in (start, end):
        row.fail("Dari ujung dek", f"hanya untuk tendon yang berujung di {DECK_END}. Kosongkan.")
    return row.build(SpanTendon, slab=slab, start=start, end=end, offset=offset, stressing=row.stressing(), **values)


def read_tendons(project: Project, text: str) -> TendonFile:
    """Periksa isi CSV terhadap pier, bentang, dan segmen ``project``; proyeknya tidak diubah."""
    rows = _split(text)
    if len(rows) < 2:
        raise TendonFileError(["Berkas ini tidak berisi tendon."])
    places, unknown = _heads(rows[0][1])
    problems: list[tuple[int, str]] = []
    parts: dict[tuple[str, int], list[tuple[_Row, bool, Any]]] = {}
    for line, cells in rows[1:]:
        if len(cells) > len(rows[0][1]):
            problems.append((line, f"Baris {line}: ada {len(cells)} sel, padahal judulnya {len(rows[0][1])}. Bila desimalnya "
                                   "koma, pakai pemisah titik koma."))
            continue
        named = {name: cells[places[name]] if name in places and places[name] < len(cells) else "" for name in COLUMNS}
        row = _Row(project, line, named, problems)
        if (part := row.part()) is None:
            continue
        values = {field: row.number(column) for column, field in _NUMBERS.items()}
        empty = part[0] == "pier" and all(not named[k] for k in _NUMBERS if k != "Radius")
        if not empty:
            for column in ("y ducting", "z ducting"):
                if not named[column]:
                    row.fail(column, "wajib diisi.")
        else:                                     # letaknya disusun nanti; ini hanya supaya sah
            values |= dict(y=1.0, z=1.0)
        made = _cantilever(row, project.piers[part[1]], values) if part[0] == "pier" else _span(row, part[1], values)
        parts.setdefault(part, []).append((row, empty, made))

    arranged = []
    for (kind, i), found in parts.items():
        empty = [row for row, blank, _ in found if blank]
        if len(empty) == len(found):
            arranged.append(i)
        for row in empty if len(empty) < len(found) else ():
            row.fail("y ducting", f"kosong, padahal baris {project.piers[i].id} yang lain terisi. Isi semuanya, atau kosongkan "
                                  "semuanya supaya disusun otomatis.")
    if problems:
        raise TendonFileError([text for _, text in sorted(problems, key=lambda p: p[0])])

    out = TendonFile({i: [t for *_, t in found] for (kind, i), found in parts.items() if kind == "pier"},
                     {i: [t for *_, t in found] for (kind, i), found in parts.items() if kind == "span"}, [])
    if arranged:
        draft = project.model_copy(deep=True)
        out.apply(draft)                          # letaknya juga menghindari tendon bentang di file yang sama
        crowded = []
        for i in sorted(arranged):
            try:
                out.piers[i] = draft.piers[i].cantilever = rearrange(draft, draft.piers[i].id)
            except ValueError as exc:
                crowded.append(f"Letak ducting {draft.piers[i].id} tidak bisa disusun: {exc}.")
        if crowded:
            raise TendonFileError(crowded)
    out.summary.extend(_summary(project, out, sorted(arranged), unknown))
    return out


def _summary(project: Project, file: TendonFile, arranged: list[int], unknown: list[str]) -> list[str]:
    out, kept = [], []
    everything = [(p.id, p.cantilever, file.piers.get(i)) for i, p in enumerate(project.piers) if isinstance(p, MainPier)]
    everything += [(f"S{i + 1:02d}", s.tendons, file.spans.get(i)) for i, s in enumerate(project.spans)]
    for name, old, new in everything:
        if new is None:
            kept.append(name)
        else:
            out.append(f"{name}: {len(new)} tendon per web" + (f", menggantikan {len(old)}." if old else "."))
    if arranged:
        out.append(f"Letak ducting {', '.join(project.piers[i].id for i in arranged)} disusun otomatis.")
    if kept:
        out.append(f"{', '.join(kept)} tidak ada di berkas, jadi tetap.")
    if unknown:
        out.append(f"Kolom yang tidak dipakai: {', '.join(unknown)}.")
    return out


# --- tulis -----------------------------------------------------------------------------

def write_tendons(project: Project, mark: str = ",", decimal: str = ".") -> str:
    """Semua tendon proyek. Belum ada tendon: satu baris per segmen setiap pier, untuk diisi."""
    def show(value: float | None) -> str:
        return "" if value is None else repr(float(value)).removesuffix(".0").replace(".", decimal)

    def shape(t: CantileverTendon | SpanTendon) -> list[str]:
        return [show(getattr(t, field)) for field in _NUMBERS.values()]

    mains = [p for p in project.piers if isinstance(p, MainPier)]
    rows = [[p.id, "", t.segment, "", *shape(t), "", _END_NAMES[t.stressing]] for p in mains for t in p.cantilever]
    slabs = {"top": "atas", "bottom": "bawah"}
    rows += [[f"S{i + 1:02d}", slabs[t.slab], t.start, t.end, *shape(t), show(t.offset or None), _END_NAMES[t.stressing]] for i, s in enumerate(project.spans) for t in s.tendons]
    if not rows:
        rows = [[p.id, "", segment_name(k)] + [""] * (len(COLUMNS) - 3) for p in mains for k in range(len(p.segments) + 1)]
    out = io.StringIO()
    writer = csv.writer(out, delimiter=mark, lineterminator="\r\n")
    writer.writerows([list(COLUMNS), *rows])
    return out.getvalue()
