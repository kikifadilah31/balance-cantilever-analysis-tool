"""Pemeriksaan bentuk penampang: bentuk dasar, lalu di setiap sambungan sepanjang dek."""

from __future__ import annotations

import numpy as np

from bcat.box.box_girder_logic import validate_params
from bcat.box.psc_1cell import PSCBox1Cell
from bcat.box.section_model import build_rings
from bcat.box.section_properties import check_polygon_validity
from bcat.project.model import MainPier, Project
from bcat.segmentation.issues import Issue, error, warning
from bcat.segmentation.profile import DeckSections
from bcat.segmentation.sgcw import sgcw_name
from bcat.segmentation.solid import solid_issues

BASE = "Penampang dasar"
_WARN = "PERINGATAN "


def base_issues(project: Project) -> list[Issue]:
    base = project.section.base()
    if isinstance(base, PSCBox1Cell):
        out = [warning(BASE, m.removeprefix(_WARN)) if m.startswith(_WARN) else error(BASE, m)
               for m in base.validate()]
    else:
        out = [warning(BASE, m) for m in validate_params(base)]
    try:
        out += [error(BASE, m) for m in check_polygon_validity(*build_rings(base))]
    except (ArithmeticError, ValueError) as exc:
        out.append(error(BASE, f"Bentuk ini tidak bisa digambar ({exc})."))
    return out


def deck_issues(sections: DeckSections) -> list[Issue]:
    """Satu temuan per pier atau bentang, dengan sambungan pertama yang bermasalah."""
    found: dict[str, list[str]] = {}
    layout, project = sections.layout, sections.project
    for block in layout.blocks:
        where = f"S{block.span + 1:02d}" if block.pier is None else project.piers[block.pier].id
        label = {"core": "inti pier table", "end": "SGPT",
                 "arm": f"kantilever {block.side}", "closure": "closure",
                 "sgcw": sgcw_name(block.index)}.get(block.kind) or f"SG{block.index:02d} {block.side}"
        # Kantilever yang belum dibagi belum punya sambungan, jadi diperiksa kira-kira setiap 2 m.
        count = max(2, round(block.length / 2) + 1) if block.kind == "arm" else 2
        for station in np.linspace(block.start, block.end, count):
            if problems := sections.in_block(block, station).problems():
                found.setdefault(where, []).append(f"{label}: {problems[0]}")
                break
    return [error(where, texts[0] + (f" Ada {len(texts) - 1} ruas lain yang bermasalah."
                                     if len(texts) > 1 else ""))
            for where, texts in found.items()]


def section_issues(project: Project, sections: DeckSections) -> list[Issue]:
    out = base_issues(project)
    if not any(i.level == "error" for i in out):
        out += deck_issues(sections)
    out += solid_issues(project, sections.layout)
    for pier in project.piers:
        if isinstance(pier, MainPier) and not pier.segments:
            names = [n for n, rule in (("web", pier.profile.web), ("pelat atas", pier.profile.top))
                     if rule.kind == "segment" and rule.segments]
            if names:
                out.append(warning(pier.id, f"Tebal {' dan '.join(names)} diisi per segmen, padahal segmennya belum "
                                            "ada. Ganti ke per jarak."))
    return out
