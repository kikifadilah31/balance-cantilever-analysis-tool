"""Bab pertama dan terakhir: uraian jembatannya, semua pemeriksaan dengan rasio terbesarnya, dan yang belum dihitung."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from itertools import pairwise

import numpy as np

from bcat.analysis.check import KINDS, STATES
from bcat.analysis.tendon import WHEN
from bcat.project.model import ReportPart
from bcat.rebar.detail import scope_note
from bcat.report.paper import Paper, Raw, bad, quoted, see
from bcat.segmentation.issues import Issue, num
from bcat.ui import drawings
from bcat.ui.components import show
from bcat.ui.report.precamber import limits
from bcat.ui.report.rebar import by_check
from bcat.ui.report.stresses import share, worst
from bcat.ui.report.tools import Row, drawing, ok, said
from bcat.ui.results import Results

#: Halaman yang temuannya diringkas, dan namanya.
PAGES = {"/material": "Material", "/tata-letak": "Tata letak", "/penampang": "Penampang", "/segmentasi": "Segmentasi", "/tendon": "Tendon", "/stage": "Construction stage",
         "/pembebanan": "Pembebanan", "/kombinasi": "Kombinasi", "/hasil": "Tegangan, tendon, bearing, dan lendutan", "/tulangan": "Tulangan box", "/precamber": "Precamber"}


def _design(r: Results) -> list[Row]:
    out: list[Row] = []
    loaded = [(p.id, x) for p in r.main_piers for x in r.arm(p.id).rows if x.capacity_ratio is not None]
    if loaded:
        pier, x = max(loaded, key=lambda v: v[1].capacity_ratio)
        out.append(("Berat segmen", f"{show(x.wet_weight, 0)} kN", f"{show(r.project.traveller.capacity_kn, 0)} kN", x.capacity_ratio, f"{pier} {x.name}", x.capacity_ratio <= 1))
    joints = [(p.id, j) for p in r.main_piers for j in r.capacity(p.id).joints]
    if joints:
        pier, j = min(joints, key=lambda v: v[1].reserve)
        ratio = 1 / j.reserve if j.reserve > 0 else np.inf
        out.append(("Momen kapasitas kantilever", f"{show(j.moment, 0)} kNm", f"{show(j.capacity, 0)} kNm", ratio, f"{pier} {j.name}, {j.stage}", j.reserve >= 1 - 1e-9))
    return out


def _stresses(r: Results) -> list[Row]:
    if r.stresses is None or r.stresses.failure:
        return []
    out: list[Row] = []
    for state, (title, _) in STATES.items():
        for kind, name in KINDS.items():
            if f := worst(r, state, kind):
                out.append((f"{title}: {name[0].lower()}{name[1:]}", f"{show(f.value)} MPa", f"{show(f.bound)} MPa", share(f),
                            f"sta {show(f.station)}, {f.cause}", f.ok))
    if r.strands[0] and (found := r.strands[0].findings):
        labels = {t.name: t.label for t in r.tendons.tendons}
        for when, title in WHEN.items():
            f = min((f for f in found if f.when == when), key=lambda f: f.reserve)
            out.append((f"Tendon, {title[0].lower()}{title[1:]}", f"{show(f.value, 0)} MPa", f"{show(f.limit, 0)} MPa", f.value / f.limit,
                        "semua tendon" if when == "jacking" else labels[f.tendon], f.ok))
    return out


def _moves(r: Results) -> list[Row]:
    if (found := r.live_deflections) is None or not found.spans:
        return []
    x = max(found.spans, key=lambda s: s.use)
    return [("Lendutan beban hidup", f"{show(1000 * x.value, 1)} mm", f"{show(1000 * x.limit, 1)} mm", x.use, f"{x.span}, {'satu truk' if x.truck else x.load}", x.ok)]


def _rebar(r: Results) -> list[Row]:
    if r.rebar is None:
        return []
    out = []
    for c, cut, k in sorted(by_check(r.rebar), key=lambda x: -x[0].ratio):
        digits = 0 if max(abs(c.demand), abs(c.capacity)) >= 100 else 3
        out.append((f"Tulangan: {c.name[0].lower()}{c.name[1:]}", f"{show(c.demand, digits)} {c.unit}", f"{show(c.capacity, digits)} {c.unit}", c.ratio,
                    f"{cut.data.segment.replace('_', ' ')}, {k.force.name}", c.ok))
    return out


def checks(r: Results) -> list[Row]:
    """Semua pemeriksaan yang sudah bisa dihitung."""
    return [*_design(r), *_stresses(r), *_moves(r), *_rebar(r), *limits(r)]


def _count(rows: list[Row]) -> str:
    failed = sum(not row[-1] for row in rows)
    return f"{len(rows)} pemeriksaan dihitung. " + (f"{len(rows) - failed} memenuhi dan {failed} tidak memenuhi." if failed else "Semuanya memenuhi.")


def _found(r: Results) -> dict[str, list[Issue]]:
    return {name: r.page_issues(route) for route, name in PAGES.items()}


#: Isi setiap bab dan lampiran, untuk pendahuluan.
_ABOUT: dict[ReportPart, str] = {
    "criteria": "standar, geometri, material, dan batas yang dipakai", "segments": "pembagian segmen, berat, dan momen kantilevernya",
    "tendons": "susunan tendon dan momen kapasitas kantilever", "stages": "urutan dan lama pelaksanaan", "loads": "perhitungan setiap beban dan faktor kombinasinya",
    "stresses": "tegangan beton dan tendon terhadap batasnya", "reactions": "reaksi pier, gaya bearing, dan lendutan beban hidup",
    "rebar": "tulangan setiap segmen dan kapasitasnya", "precamber": "precamber, setting traveller, dan closure"}


def _bridge(r: Results) -> list[str]:
    """Uraian jembatannya dalam dua paragraf."""
    info, piers, layout = r.project.info, r.project.piers, r.layout
    spans = [b.station - a.station for a, b in pairwise(piers)]
    name = info.name.strip() or "jembatan yang didesain di proyek ini"
    place = f" di {info.location.strip()}" if info.location.strip() else ""
    curved = "Alinyemen horizontalnya melengkung." if any(e.kind != "Straight" for e in r.project.alignment.horizontal) else "Alinyemen horizontalnya lurus."
    arms = [len([x for x in r.arm(p.id).rows if x.index]) for p in r.main_piers]
    count = f"{min(arms)}" if arms and min(arms) == max(arms) else f"{min(arms)} sampai {max(arms)}" if arms else "0"
    sides = (" Bagian bentang samping di dekat Side Pier dicor di atas perancah, disebut SGCW." if any(r.sgcw(i) for i, s in enumerate(layout.spans) if s.side_span) else "")
    closures = sum(s.closure is not None and s.closure > 0 for s in layout.spans)
    return [f"Dokumen ini menyajikan perhitungan struktur atas {name}{place}. Jembatannya berupa box girder beton prategang satu sel dengan {len(spans)} bentang, "
            f"{' + '.join(num(v) for v in spans)} m dari as ke as pier. Panjang deknya {show(layout.deck_length)} m dan lebarnya {show(r.deck_width)} m. {curved}",
            f"Box girder dibangun dengan metode balanced cantilever cor di tempat memakai form traveller. Setiap lengan kantilever terdiri dari {count} segmen di luar pier "
            f"table, dan dek dibuat menerus dengan {closures} segmen closure." + sides]


def opening(p: Paper, r: Results, parts: Sequence[tuple[ReportPart, str]]) -> None:
    """Bab 1."""
    p.chapter("Pendahuluan")
    p.section("Uraian jembatan")
    for text in _bridge(r):
        p.text(text)
    drawing(p, drawings.elevation(r.project, r.sections, parts=True, tall=True), "Tampak samping jembatan")
    p.section("Isi laporan")
    chapters = [(key, title) for key, title in parts if key in _ABOUT]
    if chapters:
        p.text("Laporan ini memuat bab berikut:")
    p.bullets([Raw(f"{{ {see(key)}; {quoted(f', {title}: {_ABOUT[key]}.')} }}") for key, title in chapters])
    extras = [key for key, _ in parts if key not in _ABOUT]
    p.text("Hasil semua pemeriksaan dan hal yang belum termasuk dirangkum di ", see("closing"), "." + (" Data lengkapnya ada di lampiran." if extras else ""))
    p.section("Metode dan perjanjian tanda")
    p.text("Dimensi, berat, dan momen kapasitas kantilever dihitung langsung dari bentuk penampang di setiap potongan. " + (
        "Gaya dalam, reaksi, dan perpindahan berasal dari model tiga dimensi di MIDAS Civil NX yang dianalisis menurut tahap pelaksanaannya, termasuk rangkak, susut, "
        "dan kehilangan prategang." if r.solved else
        "Struktur ini belum dianalisis di MIDAS Civil NX, atau hasil analisisnya berasal dari desain lama, jadi laporan ini belum memuat gaya hasil analisis."))
    p.bullets(["Satuan yang dipakai kN, m, dan MPa, kecuali disebut lain.", "Tegangan tarik positif dan tegangan tekan negatif, sama dengan Civil NX.",
               "Stasiun diukur dari ujung awal jembatan. Di nama segmen, DS adalah lengan ke arah stasiun turun dan US ke arah stasiun naik dari piernya.",
               "Rasio adalah nilai yang terjadi dibagi batasnya. Rasio di atas 1 berarti tidak memenuhi."])
    p.section("Ringkasan hasil")
    rows, count = checks(r), sum(map(len, _found(r).values()))
    p.text(_count(rows) + (f" Ada juga {count} temuan yang perlu ditindaklanjuti." if count else ""))
    failed = sorted((row for row in rows if not row[-1]), key=lambda x: -x[3])
    if failed:
        p.box("important", "Belum memenuhi", [said(name, f"{value}, batasnya {limit}, di {where}.") for name, value, limit, _, where, _ in failed])
    elif rows and not count:
        p.box("tip", "Memenuhi", ["Semua pemeriksaan yang sudah dihitung memenuhi batasnya."])


def closing(p: Paper, r: Results, missing: Mapping[ReportPart, str], titles: Mapping[ReportPart, str], skipped: set[ReportPart]) -> None:
    """Bab terakhir: semua pemeriksaan dengan rasio terbesarnya."""
    p.chapter("Kesimpulan", "closing")
    rows, found = checks(r), _found(r)
    count = sum(map(len, found.values()))
    p.text(_count(rows) + (f" Selain itu ada {count} temuan yang perlu ditindaklanjuti." if count else " Tidak ada temuan lain."))
    p.section("Hasil pemeriksaan")
    if rows:
        p.text(see("checks"), " memuat setiap pemeriksaan di tempat yang rasionya terbesar.")
        p.table(["Pemeriksaan", "Terbesar", "Batas", "Rasio", "Tempat", "Status"],
                [(name, value, limit, show(ratio, 3) if fine else bad(show(ratio, 3) if np.isfinite(ratio) else "tidak ada"), where, ok(fine))
                 for name, value, limit, ratio, where, fine in rows],
                "Hasil semua pemeriksaan", left=(0, 4), widths=("1.15fr", "auto", "auto", "auto", "1fr", "auto"), size=8, key="checks")
    p.section("Temuan")
    if not count:
        p.text("Tidak ada temuan.")
    for name, some in found.items():
        if some:
            p.part(name)
            p.bullets([said(i.where, i.message) for i in some])
    p.section("Yang belum termasuk")
    lines: list[str | Raw] = [said(titles[part], text) for part, text in missing.items() if part[:2] != "x_"]
    left_out = [titles[part] for part in titles if part in skipped and part not in missing and part[:2] != "x_"]
    if left_out:
        lines.append(said("Tidak dipilih saat laporan dibuat", ", ".join(left_out) + "."))
    if r.stresses and not r.stresses.failure:
        lines += [said(title, "belum dihitung, karena hasil analisisnya belum ada atau dari desain lama.") for state, (title, _) in STATES.items() if r.stresses.checked.worst(state) is None]
    lines.append(said("Tulangan", scope_note()))
    p.bullets(lines)
