"""Pemeriksaan data pier dan tumpuan sebelum menjadi model."""

from __future__ import annotations

from bcat.project.model import MainPier, Project, TransitionPier
from bcat.segmentation.issues import Issue, error, num, warning
from bcat.segmentation.layout import TOL, bearing_station
from bcat.segmentation.profile import DeckSections
from bcat.substructure.geometry import on_bearings

NO_COLUMN = "Kolom belum diisi; pier ini belum ikut di model."


def _legs(pier: MainPier) -> list[Issue]:
    if pier.leg_spacing is None:
        return [error(pier.id, "Jarak as kedua kaki belum diisi.")]
    if pier.leg_spacing <= pier.column.length + TOL:
        return [error(pier.id, f"Kedua kaki bertumpuk: jarak as {num(pier.leg_spacing)} m, tebal kaki "
                               f"{num(pier.column.length)} m.")]
    return []


def _placed_under_core(pier: MainPier) -> list[Issue]:
    spacing = pier.leg_spacing or 0.0 if pier.kind == "twin_wall" else 0.0
    if spacing / 2 > pier.root_length + TOL:
        return [error(pier.id, "As kaki berada di luar pier table.")]
    if (spacing + pier.column.length) / 2 > pier.core_length / 2 + TOL:
        return [warning(pier.id, f"Panjang luar kolom {num(spacing + pier.column.length)} m, lebih panjang dari inti "
                                 f"pier table {num(pier.core_length)} m.")]
    return []


def _bearings(pier: MainPier | TransitionPier, station: float, sections: DeckSections) -> list[Issue]:
    ys = [b.y for b in pier.bearings]
    if not ys:
        return [error(pier.id, "Belum ada bearing.")]
    out: list[Issue] = []
    if len({round(y, 6) for y in ys}) < len(ys):
        out.append(error(pier.id, "Dua bearing berada di y yang sama."))
    if pier.bearing_height <= 0:
        out.append(error(pier.id, "Tinggi bearing harus lebih besar dari 0."))
    if len(ys) == 1:
        out.append(warning(pier.id, "Satu bearing tidak menahan puntir box."))
    if not any(b.fixed_transverse for b in pier.bearings):
        out.append(warning(pier.id, "Tidak ada bearing yang menahan arah melintang."))
    if sections.layout.deck_start <= station <= sections.layout.deck_end:
        outer = sections.at(station).outer
        soffit = outer[outer[:, 1] <= outer[:, 1].min() + TOL, 0]
        if min(ys) < soffit.min() - TOL or max(ys) > soffit.max() + TOL:
            out.append(warning(pier.id, f"Bearing keluar dari pelat bawah box ({num(float(soffit.min()))} sampai "
                                        f"{num(float(soffit.max()))} m dari as)."))
    return out


def _seat(pier: MainPier | TransitionPier) -> list[Issue]:
    """Yang memikul bearing: pierhead, atau kolomnya sendiri."""
    ys = [b.y for b in pier.bearings]
    head = pier.pierhead if isinstance(pier, TransitionPier) else None
    if head is None:
        middle = pier.column_y if isinstance(pier, TransitionPier) else 0.0
        if any(abs(y - middle) > pier.column.width / 2 + TOL for y in ys):
            return [warning(pier.id, "Bearing keluar dari kolom.")]
        return []
    inside = [("Bearing", ys), ("As kolom", [pier.column_y]), ("Node tambahan", head.nodes)]
    return [error(pier.id, f"{name} keluar dari pierhead ({num(head.y_min)} sampai {num(head.y_max)} m).")
            for name, values in inside if any(not head.y_min - TOL <= y <= head.y_max + TOL for y in values)]


def _restraint(project: Project) -> list[Issue]:
    """Dek yang seluruhnya di atas bearing harus ditahan ke arah memanjang dan melintang."""
    piers = project.piers
    if any(p.column is None for p in piers) or not all(map(on_bearings, piers)):
        return []
    out = []
    for name, word in (("fixed_longitudinal", "memanjang"), ("fixed_transverse", "melintang")):
        if not any(getattr(b, name) for p in piers for b in p.bearings):
            out.append(error("Tumpuan", f"Tidak ada bearing yang menahan arah {word}, jadi dek bisa bergeser bebas."))
    return out


def pier_issues(project: Project, sections: DeckSections) -> list[Issue]:
    out: list[Issue] = []
    for i, pier in enumerate(project.piers):
        if pier.column is None:
            out.append(warning(pier.id, NO_COLUMN))
            continue
        if isinstance(pier, MainPier):
            out += _legs(pier) if pier.kind == "twin_wall" else []
            out += _placed_under_core(pier)
        if on_bearings(pier):
            out += _bearings(pier, bearing_station(project, i), sections) + _seat(pier)
    return out + _restraint(project)
