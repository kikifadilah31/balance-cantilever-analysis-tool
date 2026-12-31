"""Hitungan lengkap satu potongan box, langkah demi langkah seperti laporan box girder kft-calc."""

from __future__ import annotations

from functools import lru_cache
from importlib import resources
from typing import Any, NamedTuple

import jinja2

from bcat.project.model import Materials, RebarRules
from bcat.rebar.batch import SLABS, Installed, installed_area, lengths, solve
from bcat.rebar.gather import CutData, Force
from bcat.report import box_figures as figures
from bcat.report.svg import SHEET_FACE, printable

#: Titik desimal sementara: di dalam rumus menjadi titik, yang lalu dicetak sebagai koma, dan di luar rumus langsung koma.
_POINT = "\ue000"


class Sheet(NamedTuple):
    source: str                   # kode Typst
    images: dict[str, bytes]      # SVG menurut nama berkasnya


def _number(value: float, digits: int = 1) -> str:
    text = f"{value:.{digits}f}"
    return ("0" if not text.strip("-0.") and digits == 0 else text).replace(".", _POINT)


@lru_cache(maxsize=1)
def _template() -> jinja2.Template:
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True, autoescape=False)
    env.globals["f"] = _number
    return env.from_string(resources.files("bcat.report").joinpath("box.typ.j2").read_text(encoding="utf-8"))


def _decimals(source: str) -> str:
    """Rumus Typst diapit ``$``; di luarnya angka memakai koma."""
    return "$".join(part.replace(_POINT, "." if k % 2 else ",") for k, part in enumerate(source.split("$")))


def _draw(inp: Any, res: Any) -> dict[str, str]:
    """Gambar SVG setiap bagian hitungannya. ``strain`` hanya ada bila kompatibilitas regangannya dihitung."""
    images = {"section": figures.fig_section(inp, res), "flexure": figures.fig_flexure(inp, res)}
    if res.strain_compat is not None:
        images["strain"] = figures.fig_strain(inp, res)
    return images | {"shear": figures.fig_shear(inp, res), "torsion": figures.fig_torsion(inp, res)}


def pictures(cut: CutData, force: Force, bars: Installed, rules: RebarRules, materials: Materials) -> dict[str, str]:
    """Gambar yang sama dengan di lembar hitungnya."""
    return _draw(*solve(cut, force, bars, rules, materials))


def sheet(cut: CutData, force: Force, bars: Installed, rules: RebarRules, materials: Materials, name: str) -> Sheet:
    """``name``: awalan nama berkas gambarnya."""
    inp, res = solve(cut, force, bars, rules, materials)
    images = _draw(inp, res)
    places, up = lengths(cut), force.M < 0
    laid = sum(installed_area(bars.get(z), places[z]) for z in SLABS if (z != "bot") == up)
    given = f" (terpasang {_number(laid, 0)} mm², sisanya dipakai torsi)" if laid - inp.A_s > 1 else ""
    along = inp.V_p == 0 and abs(inp.V_u - abs(force.V)) > 0.05
    sheared = f" ($|V| + |V_p|$ = {_number(abs(force.V))} + {_number(inp.V_u - abs(force.V))}, karena geser tendonnya searah)" if along else ""
    context: dict[str, Any] = {"i": inp.model_dump(mode="json"), "r": res.model_dump(mode="json"), "figs": {k: f"{name}_{k}.svg" for k in images},
                               "given": given, "sheared": sheared}
    source = '#import "sheet.typ": *\n' + _decimals(_template().render(context))
    return Sheet(source, {f"{name}_{k}.svg": printable(svg, SHEET_FACE) for k, svg in images.items()})
