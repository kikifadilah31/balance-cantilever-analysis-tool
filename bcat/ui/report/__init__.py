"""Laporan perhitungan: daftar bab dan lampiran, sebab yang belum tersedia, dan penyusunannya."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from bcat.drawing.plates.board import today
from bcat.project.model import ReportPart
from bcat.report.paper import Kop, Paper, Printed, compile_pdf
from bcat.ui import plates
from bcat.ui.report import basis, loads, precamber, reactions, rebar, stresses
from bcat.ui.report.cover import cover
from bcat.ui.report.summary import closing, opening
from bcat.ui.results import Results

Say = Callable[[str, float], None]
Writer = Callable[[Paper, Results], None]

CHAPTERS: dict[ReportPart, tuple[str, Writer]] = {
    "criteria": ("Data dan kriteria", basis.criteria), "segments": ("Segmentasi", basis.segments), "tendons": ("Tendon", basis.tendons),
    "stages": ("Construction stage", basis.stages), "loads": ("Beban dan kombinasi", loads.loads), "stresses": ("Tegangan", stresses.stresses),
    "reactions": ("Reaksi dan perpindahan", reactions.reactions), "rebar": ("Tulangan box", rebar.rebar), "precamber": ("Precamber", precamber.precamber)}
APPENDICES: dict[ReportPart, tuple[str, Writer]] = {
    "x_segments": ("Segmen", basis.segment_tables), "x_tendons": ("Tendon", basis.tendon_tables), "x_stages": ("Construction stage", basis.stage_table),
    "x_loads": ("Kombinasi", loads.combination_tables), "x_stresses": ("Tegangan setiap segmen", stresses.stress_tables),
    "x_rebar": ("Kebutuhan dan cek tulangan", rebar.rebar_tables), "x_sheets": ("Lembar hitung tulangan box", rebar.rebar_sheets), "x_reactions": ("Reaksi dasar pier", reactions.reaction_tables),
    "x_precamber": ("Precamber", precamber.precamber_tables)}
TITLES: dict[ReportPart, str] = {key: title for key, (title, _) in (*CHAPTERS.items(), *APPENDICES.items())}


def obstacle(r: Results) -> str:
    """Sebab laporannya belum bisa dibuat sama sekali; kosong bila bisa."""
    return "" if r.geometry is not None else "Menunggu data yang benar. Kesalahannya ada di halaman Kirim ke MIDAS."


def missing(r: Results) -> dict[ReportPart, str]:
    """Bab dan lampiran yang belum bisa dibuat, dengan sebabnya."""
    found: dict[ReportPart, str] = {}
    if r.combined is None:
        found["loads"] = "Beban layan belum diisi." if r.project.loads is None else "Pembebanannya masih punya kesalahan."
    if not r.tendons.tendons:
        found["tendons"] = "Belum ada tendon."
    if not r.stage_states:
        found["stages"] = "Belum ada construction stage."
    behind = r.status["/hasil"].text
    analysis = {"Belum dianalisis": "Belum dianalisis di Civil NX.", "Hasil dari desain lama": "Hasil analisisnya dari desain lama. Jalankan analisis lagi."}.get(behind, f"{behind}.")
    if not r.solved:
        found["stresses"] = analysis
    if "" not in r.solved:
        found |= {"reactions": analysis, "rebar": analysis, "precamber": analysis}
    else:
        if r.precamber is None:
            found["precamber"] = " ".join(i.message for i in r.precamber_issues) or "Butuh construction stage dan perpindahan setiap stage di hasil analisis."
        if text := plates.obstacle(r, "tulangan"):
            found["rebar"] = text
    if "rebar" in found:
        found["x_sheets"] = found["rebar"]
    return found | {f"x_{key}": text for key, text in found.items() if f"x_{key}" in APPENDICES}


def build(r: Results, say: Say | None = None, dpi: int = 100) -> Printed:
    """Susun dan cetak. Bab yang tidak dipilih atau belum tersedia dilewati dan disebut di Kesimpulan."""
    gone, skipped = missing(r), set(r.project.report.skipped)
    p = Paper(Kop.of(r.project.info, r.project.report, today(), bool(r.solved)), cover(r))
    chapters = [(key, *CHAPTERS[key]) for key in CHAPTERS if key not in gone and key not in skipped]
    extras = [(key, *APPENDICES[key]) for key in APPENDICES if key not in gone and key not in skipped]
    count = len(chapters) + len(extras) + 2

    def tell(text: str, done: int) -> None:
        if say:
            say(text, 0.6 * done / count)
    tell("Menulis Pendahuluan", 0)
    opening(p, r, [(key, title) for key, title, _ in (*chapters, *extras)])
    for k, (p.key, title, write) in enumerate(chapters, 1):
        tell(f"Menulis {title}", k)
        write(p, r)
    tell("Menulis Kesimpulan", len(chapters) + 1)
    closing(p, r, gone, TITLES, skipped)
    if extras:
        p.appendices()
        for k, (p.key, title, write) in enumerate(extras, len(chapters) + 2):
            tell(f"Menulis lampiran {title}", k)
            write(p, r)
    return compile_pdf(p, dpi, say and (lambda text, share: say(text, 0.6 + 0.4 * share)))


def calculation(r: Results, chosen: Sequence[rebar.Case] = ()) -> bytes:
    """PDF yang hanya berisi lembar hitung tulangan box. ``chosen`` kosong: potongan yang menentukan untuk setiap gaya."""
    p = Paper(Kop.of(r.project.info, r.project.report, today(), True), alone=True)
    rebar.write_sheets(p, r, chosen or rebar.cases(r.rebar))
    return compile_pdf(p, 0).pdf
