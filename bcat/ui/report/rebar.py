"""Bab 9: tulangan box setiap segmen, dan hitungan lengkap di potongan yang menentukan."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import NamedTuple

from bcat.rebar import detail
from bcat.rebar.batch import ZONES, Check, Checked
from bcat.rebar.segments import CutResult, RebarDesign, Segment, tightest, wrong_zones
from bcat.report import charts
from bcat.report.box import sheet
from bcat.report.paper import NOT_OK, Paper, Raw, bad, quoted, see
from bcat.segmentation.issues import num
from bcat.ui.components import show
from bcat.ui.report.tools import issues, ok, piers
from bcat.ui.results import Results

#: Urutannya sama dengan ``ZONES``.
_HEADS = ("Atas, kantilever", "Atas, dalam sel", "Bawah", "Web kiri", "Web kanan", "Sengkang tiap web", "Torsi atas", "Torsi bawah")
Pair = tuple[float, float]


def _positive(k: Checked) -> Pair | None:
    return k.moment if k.force.M > 0 else None


def _negative(k: Checked) -> Pair | None:
    return k.moment if k.force.M < 0 else None


def _torsion(k: Checked) -> Pair | None:
    """Kosong bila torsinya boleh diabaikan."""
    return k.torsion[:2] if abs(k.torsion[0]) > k.torsion[2] else None


#: Judul, pasangan gaya dan kapasitas, dan satuannya.
WHAT: dict[str, tuple[str, Callable[[Checked], Pair | None], str]] = {
    "positive": ("Lentur positif", _positive, "kNm"), "negative": ("Lentur negatif", _negative, "kNm"),
    "shear": ("Geser", lambda k: k.shear, "kN"), "torsion": ("Torsi", _torsion, "kNm")}


def share(pair: Pair) -> float:
    return abs(pair[0]) / abs(pair[1]) if pair[1] else math.inf


def governing(design: RebarDesign, what: str) -> tuple[CutResult, Checked, Pair] | None:
    """Potongan dan kombinasi yang gayanya paling dekat dengan kapasitasnya."""
    value = WHAT[what][1]
    return max(((cut, k, pair) for cut in design.cuts for k in cut.checked if (pair := value(k))), key=lambda x: share(x[2]), default=None)


def by_check(design: RebarDesign) -> list[tuple[Check, CutResult, Checked]]:
    """Setiap syarat dengan rasio terbesarnya."""
    out: dict[str, tuple[Check, CutResult, Checked]] = {}
    for cut in design.cuts:
        for k in cut.checked:
            for c in k.checks:
                if c.name not in out or c.ratio > out[c.name][0].ratio:
                    out[c.name] = c, cut, k
    return list(out.values())


def _line(cuts: Sequence[CutResult], pick: Callable[[CutResult], float | None]) -> tuple[list[float], list[float]]:
    """Garisnya putus di bagian solid."""
    x, y, last = [], [], None
    for cut in cuts:
        d, value = cut.data, pick(cut)
        if last is not None and d.station - last.station > 1e-6 and d.element != last.element:
            x.append(last.station)
            y.append(math.nan)
        x.append(d.station)
        y.append(math.nan if value is None else value)
        last = d
    return x, y


def _along(p: Paper, r: Results, design: RebarDesign) -> None:
    main = "" if any(cut.data.model == "" for cut in design.cuts) else design.cuts[0].data.model
    cuts = sorted((cut for cut in design.cuts if cut.data.model == main), key=lambda k: (k.data.station, k.data.end == "I"))

    def lines(what: str, name: str, color: str, factor: float) -> list[charts.Line]:
        value = WHAT[what][1]

        def part(k: int) -> Callable[[CutResult], float | None]:
            def pick(cut: CutResult) -> float | None:
                pair = max((x for one in cut.checked if (x := value(one))), key=share, default=None)
                return pair and pair[k] / factor
            return pick
        return [charts.Line(f"Terfaktor{name}", *_line(cuts, part(0)), color), charts.Line(f"Kapasitas{name}", *_line(cuts, part(1)), color, True)]
    p.section("Gaya terfaktor dan kapasitasnya")
    p.text("Di setiap potongan digambar kombinasi yang paling dekat dengan kapasitasnya. Garisnya putus di bagian solid.")
    p.figure(charts.along([*lines("positive", ", positif", charts.BLUE, 1000), *lines("negative", ", negatif", charts.ORANGE, 1000)], piers(r), "Momen (MNm)", 2.4, True),
             "svg", "Momen dan kapasitasnya")
    p.figure(charts.along(lines("shear", "", charts.BLUE, 1000), piers(r), "Geser (MN)", 2.1), "svg", "Geser seluruh box dan kapasitasnya")
    if any(_torsion(k) for cut in cuts for k in cut.checked):
        p.figure(charts.along(lines("torsion", "", charts.BLUE, 1000), piers(r), "Torsi (MNm)", 2.1), "svg", "Torsi yang harus dihitung dan kapasitasnya")


def _installed(p: Paper, design: RebarDesign) -> None:
    p.section("Tulangan terpasang")
    rows = []
    for s in design.segments:
        name = s.name.replace("_", " ")
        if s.solid:
            rows.append([name, Raw(f"table.cell(colspan: {len(ZONES) + 1}, {quoted('Solid, tidak dihitung')})")])
            continue
        wrong = wrong_zones(s)
        texts = [detail.bars_text(z, s.bars.get(z)).replace(" kaki ", "k ") for z in ZONES]
        used = f"{show(100 * s.worst.worst[0].ratio, 0)}%"
        rows.append([name, *(bad(t) if z in wrong else t for z, t in zip(ZONES, texts)), used if s.ok else bad(used)])
    p.text("Tulangan setiap segmen ditulis menurut letaknya di penampang. Terpakai adalah rasio terbesar gaya terhadap kapasitas di segmen itu.")
    p.table(["Segmen", *_HEADS, "Terpakai"], rows, "Tulangan terpasang setiap segmen", left=tuple(range(9)), widths=("auto", *["1fr"] * 5, "auto", "1fr", "1fr", "auto"), size=7.5,
            note="D25-100 = satu batang D25 setiap 100 mm; 2D25 = dua batang diikat; 2k = dua kaki sengkang di satu web. Yang merah tidak memenuhi.")


def rebar(p: Paper, r: Results) -> None:
    design = r.rebar
    p.chapter("Tulangan box")
    p.text("Tulangan memanjang dan sengkang box dihitung menurut AASHTO LRFD untuk semua kombinasi Kuat dan Ekstrem yang dipilih, di setiap ujung elemen. Tegangan tendon diambil "
           "dari hasil analisis.")
    p.box("note", "Batasan", [detail.scope_note()])
    p.section("Hasil pemeriksaan")
    issues(p, r.rebar_issues, "Tulangan semua segmen memenuhi semua kombinasi.")
    _installed(p, design)
    _along(p, r, design)
    rows = []
    for key, (title, _, unit) in WHAT.items():
        if (best := governing(design, key)) is None:
            rows.append([title, "Tidak ada yang perlu dihitung", *[None] * 5, None])
            continue
        cut, k, pair = best
        rows.append([title, cut.data.segment.partition("_")[2].replace("_", " ") if cut.data.segment[:1] == "B" else cut.data.segment.replace("_", " "),
                     show(cut.data.station), k.force.name, f"{show(pair[0], 0)} {unit}", f"{show(pair[1], 0)} {unit}", show(share(pair), 3), ok(share(pair) <= 1 + 1e-9)])
    p.section("Potongan yang menentukan")
    p.text("Untuk setiap jenis gaya, tabel berikut memuat potongan dan kombinasi yang paling dekat dengan kapasitasnya.")
    p.table(["Gaya", "Segmen", "Sta (m)", "Kombinasi", "Terfaktor", "Kapasitas", "Rasio", "Status"], rows, "Potongan dengan rasio terbesar untuk setiap gaya", left=(0, 1, 3), widths=("1fr", *["auto"] * 7), size=8)
    if "x_sheets" not in r.project.report.skipped:
        p.text("Hitungan lengkap setiap potongan itu, langkah demi langkah, ada di ", see("x_sheets"), ".")


# --- lampiran --------------------------------------------------------------------------------------------

class Case(NamedTuple):
    """Satu potongan dan satu kombinasi untuk satu lembar hitung."""
    title: str                    # gaya yang menentukan; kosong bila dipilih sendiri
    cut: CutResult
    one: Checked

    @property
    def place(self) -> str:
        return f"{self.cut.data.segment.replace('_', ' ')}, sta {num(self.cut.data.station, 2)}, {self.one.force.name}"


def cases(design: RebarDesign) -> list[Case]:
    """Potongan yang menentukan untuk setiap gaya. Yang sama digabung."""
    found: dict[tuple, tuple[list[str], CutResult, Checked]] = {}
    for key, (title, *_) in WHAT.items():
        if best := governing(design, key):
            cut, k, _ = best
            found.setdefault((cut.data.key, k.force.name), ([], cut, k))[0].append(title.lower())
    return [Case(" dan ".join(titles).capitalize(), cut, k) for titles, cut, k in found.values()]


def write_sheets(p: Paper, r: Results, chosen: Sequence[Case]) -> None:
    """Hitungan lengkap setiap potongan, dengan bentuk lembar hitung kft-calc."""
    with p.sheets():
        for n, case in enumerate(chosen, 1):
            if n > 1:
                p.add("#pagebreak()")
            p.section(f"{case.title}: {case.place}" if case.title else case.place)
            one = sheet(case.cut.data, case.one.force, case.cut.bars, r.project.rebar, r.project.materials, f"box{n}")
            p.files |= one.images
            p.template(f"box{n}.typ", one.source)


def rebar_sheets(p: Paper, r: Results) -> None:
    found = cases(r.rebar)
    p.chapter("Lembar hitung tulangan box")
    p.text("Halaman berikut memuat hitungan lengkap potongan yang menentukan: rumus, angka, hasil, dan pasalnya, dengan OK atau NOT OK di kolom samping.")
    rows = [(x.title, x.cut.data.segment.replace("_", " "), show(x.cut.data.station), x.one.force.name) for x in found]
    p.table(["Gaya yang menentukan", "Segmen", "Stasiun (m)", "Kombinasi"], rows, "Potongan yang dihitung lengkap", left=(0, 1, 3), widths=("1.4fr", "1fr", "auto", "1fr"))
    write_sheets(p, r, found)


def _needs(s: Segment) -> list[tuple[str, tuple]]:
    return [(ZONES[z], (need, have)) for z in ZONES if (got := tightest(s, z)) for need, have in [got]]


def rebar_tables(p: Paper, r: Results) -> None:
    design = r.rebar
    p.chapter("Kebutuhan dan cek tulangan")
    p.section("Kebutuhan dan tulangan terpasang")
    rows = []
    for s in design.segments:
        for k, (zone, (need, have)) in enumerate(_needs(s)):
            digits = 3 if have < 100 and need.amount < 100 else 0
            text = detail.bars_text(z, s.bars.get(z)) if (z := next(key for key, title in ZONES.items() if title == zone)) else ""
            rows.append((s.name.replace("_", " ") if not k else "", zone, show(need.amount, digits), show(have, digits), text, show(need.cut.station), need.cause))
    p.table(["Segmen", "Bagian", "Perlu", "Terpasang", "Batang", "Sta (m)", "Kombinasi"], rows, "Kebutuhan dan tulangan terpasang setiap segmen", left=(0, 1, 4, 6),
            widths=("auto", "1fr", "auto", "auto", "auto", "auto", "auto"), size=7.5,
            note="Tulangan memanjang dalam mm². Sengkang dan torsi melintang dalam mm² per mm, satu kaki luar atau satu lapis.")
    p.section("Cek setiap segmen")
    rows = []
    for s in design.segments:
        if s.solid:
            continue
        first = True
        for title, value, unit in WHAT.values():
            best = max(((cut, k, pair) for cut in s.cuts for k in cut.checked if (pair := value(k))), key=lambda x: share(x[2]), default=None)
            if best:
                cut, k, pair = best
                rows.append((s.name.replace("_", " ") if first else "", title, show(cut.data.station), k.force.name, f"{show(pair[0], 0)} {unit}", f"{show(pair[1], 0)} {unit}",
                             show(share(pair), 3), None if share(pair) <= 1 + 1e-9 else NOT_OK))
                first = False
    p.table(["Segmen", "Gaya", "Sta (m)", "Kombinasi", "Terfaktor", "Kapasitas", "Rasio", "Status"], rows, "Gaya terfaktor terhadap kapasitas setiap segmen", left=(0, 1, 3), widths=("auto", "auto", "auto", "1fr", "auto", "auto", "auto", "auto"),
            size=7.5)
