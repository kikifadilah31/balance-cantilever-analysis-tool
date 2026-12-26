"""
bcat/fem/midas/psc_native.py
============================
Export the bridge as **native MIDAS PSC-1CELL** tapered sections.

The default export (``bcat.fem.midas.midas_builder``) sends every section as PSC-VALUE: a
polygon, exact in every detail but not editable as dimensions in MIDAS. This
module turns the same coordinate data into the *Section Data -> PSC -> 1-CELL*
dimensions instead (``HO/BO/HI/BI`` + joints), for either section model.

What is exact and what is not
-----------------------------
* The legacy box maps onto PSC-1CELL **exactly**, haunches included, with joints
  JO1, JI1, JI4 and JI5 on. Checked in MIDAS Civil NX: area, inertias and
  centroid agree to six decimals, tapered sections too.
* **Superelevation is dropped.** PSC-1CELL is symmetric about its axis and has no
  cross-slope field, so each section is levelled first
  (:func:`flatten`). :func:`superelevation_effect` measures what that costs.
* A section whose left and right halves differ cannot be represented at all. It
  is reported as a problem -- never approximated silently.

Pure logic: no UI, no MIDAS connection.
"""

from __future__ import annotations

import numpy as np

from bcat.box.box_girder_logic import (
    BoxGirderParams, apply_gradient, compute_inner_polygon, compute_outer_polygon,
)
from bcat.box.psc_1cell import (
    INNER_CHAIN, JOINT_FIELDS, OUTER_CHAIN, PSCBox1Cell, inner_start,
    keep_points_apart, named_points, psc_rings, section_from_points,
)
from bcat.box.section_model import (
    LEGACY_RING_SIZES, LEGACY_ROLES, SectionRoles, psc_from_config,
)

FORMAT_VALUE = "value"
FORMAT_1CELL = "1cell"
SECTION_FORMATS = (FORMAT_VALUE, FORMAT_1CELL)

#: Left/right difference still taken as rounding (m). The two sides are averaged.
SYMMETRY_TOL = 5e-4

# Legacy node numbers of each named contour point: (right, left).
_LEGACY_OUTER = {"TIP": (12, 28), "JO1": (13, 27), "W": (14, 26), "BOT": (16, 24)}
_LEGACY_INNER = {"JI1": (4, 2), "V1": (5, 1), "V3": (6, 12), "JI4": (7, 11), "JI5": (8, 10)}
_LEGACY_BASE = PSCBox1Cell(**{j: j in ("JO1", "JI1", "JI4", "JI5") for j in JOINT_FIELDS},
                           **{k: 0.0 for k in ("BO1_2", "HO2_2", "BO2_1", "HO3_1", "BI4",
                                               "BI1_2", "HI2_2", "BI2_1", "HI3_1")})


class ConversionError(ValueError):
    """The section cannot be written as PSC-1CELL; the message says why."""


# ---------------------------------------------------------------------------
# Rings -> dimensions
# ---------------------------------------------------------------------------
def slopes(outer, roles: SectionRoles = LEGACY_ROLES) -> tuple[float, float]:
    """(left, right) cross-slope in percent, read off the deck line."""
    x0, y0 = outer[roles.outer_top_center - 1]

    def one(node):
        x, y = outer[node - 1]
        return 100.0 * (y - y0) / abs(x - x0) if abs(x - x0) > 1e-9 else 0.0

    return one(roles.outer_top_left), one(roles.outer_top_right)


def flatten(outer, inner, roles: SectionRoles = LEGACY_ROLES
            ) -> tuple[np.ndarray, np.ndarray]:
    """Undo the superelevation: the exact inverse of ``apply_gradient``.

    ``apply_gradient`` shifts each tilted node by ``slope * |x|`` and leaves x
    alone, so applying the opposite slope restores the level section. The deck
    centre is moved to (0, 0).
    """
    outer = np.asarray(outer, dtype=float).copy()
    inner = np.asarray(inner, dtype=float).reshape(-1, 2).copy()
    left, right = slopes(outer, roles)
    centre = outer[roles.outer_top_center - 1].copy()
    outer, inner = apply_gradient(outer, inner, -left, -right, roles=roles)
    return outer - centre, (inner - centre if len(inner) else inner)


def _check_ring(outer, inner, base: PSCBox1Cell | None):
    """Refuse a ring whose nodes cannot be named -- before any of them is read."""
    sizes = (len(outer), len(inner))
    if len(inner) == 0:
        raise ConversionError("the section has no void")
    if sizes == LEGACY_RING_SIZES:
        return
    if base is None:
        raise ConversionError("the section model could not be identified (load the "
                              "project it came from)")
    if sizes != tuple(len(r) for r in psc_rings(base)):
        raise ConversionError("the node count does not match the project's PSC-1CELL "
                              "joints")


def _pairs(outer, inner, base: PSCBox1Cell | None):
    """``{name: ((x, y) right, (x, y) left)}`` for the named contour points."""
    if (len(outer), len(inner)) == LEGACY_RING_SIZES:
        pick = {n: (outer[r - 1], outer[l - 1]) for n, (r, l) in _LEGACY_OUTER.items()}
        pick |= {n: (inner[r - 1], inner[l - 1]) for n, (r, l) in _LEGACY_INNER.items()}
        pick["C"], pick["F"] = (inner[2], inner[2]), (inner[8], inner[8])
        return pick, _LEGACY_BASE
    base = keep_points_apart(base)
    active = named_points(base)
    o_names = [n for n in OUTER_CHAIN if n in active]
    i_names = [n for n in INNER_CHAIN if n in active and n not in ("C", "F")]
    k = len(i_names)
    # Outer: left tip, deck centre, right tip, right chain, soffit centre, left
    # chain back up. Inner (from the ceiling centre): right chain, floor, left.
    o, i = outer[:-1], np.roll(inner[:-1], -inner_start(base), axis=0)
    pick = {name: (o[3 + a], o[len(o) - 1 - a]) for a, name in enumerate(o_names)}
    pick |= {name: (i[1 + a], i[len(i) - 1 - a]) for a, name in enumerate(i_names)}
    pick["C"], pick["F"] = (i[0], i[0]), (i[k + 1], i[k + 1])
    return pick, base


def rings_to_psc(outer, inner, base: PSCBox1Cell | None = None) -> PSCBox1Cell:
    """PSC-1CELL dimensions of one LEVEL section (see :func:`flatten`).

    ``base``: the project's PSC section, needed to name the points of a PSC ring;
    ignored for a legacy ring. Raises :class:`ConversionError` when the section
    has no void, is not symmetric, or does not come back as the same shape.
    """
    outer = np.asarray(outer, dtype=float)
    inner = np.asarray(inner, dtype=float).reshape(-1, 2)
    _check_ring(outer, inner, base)
    pick, base = _pairs(outer, inner, base)

    points, worst = {}, 0.0
    for name, (r, l) in pick.items():
        worst = max(worst, abs(r[0] + l[0]), abs(r[1] - l[1]))
        points[name] = (0.5 * (r[0] - l[0]), 0.5 * (r[1] + l[1]))
    if worst > SYMMETRY_TOL:
        raise ConversionError(f"left and right differ by up to {worst * 1000:.0f} mm; "
                              "PSC-1CELL is always symmetric")

    sec = keep_points_apart(section_from_points(points, base))
    # Prove it: the dimensions must draw the section they were read from.
    from bcat.box.section_properties import build_polygon
    new_out, new_in = psc_rings(sec)
    want = build_polygon(outer[:-1], inner[:-1])
    got = build_polygon(new_out[:-1], new_in[:-1])
    diff = want.symmetric_difference(got).area
    if diff > SYMMETRY_TOL * want.length:
        raise ConversionError(f"the shape cannot be drawn with PSC-1CELL dimensions "
                              f"({diff:.4f} m² would differ)")
    return sec


def convert_sections(sections: dict, *, roles: SectionRoles = LEGACY_ROLES,
                     section_cfg: dict | None = None
                     ) -> tuple[dict[str, PSCBox1Cell], list[dict]]:
    """Convert every section of a processed model.

    ``sections``: ``{no: {"Outer": [(x, y), ...], "Inner": [...]}}`` as built by
    ``process_coordinate_data``. Returns ``({no: PSCBox1Cell}, problems)`` with
    ``problems = [{"no": ..., "problem": ...}]`` for the ones left out.
    """
    base = psc_from_config(section_cfg)
    done, problems = {}, []
    for no, rings in sections.items():
        try:
            _check_ring(rings["Outer"], rings["Inner"], base)
            done[no] = rings_to_psc(*flatten(rings["Outer"], rings["Inner"], roles), base)
        except ConversionError as exc:
            problems.append({"no": no, "problem": str(exc)})
        except Exception as exc:                 # noqa: BLE001 - e.g. an invalid polygon
            problems.append({"no": no, "problem": f"invalid geometry ({exc})"})
    return done, problems


def legacy_to_psc(p: BoxGirderParams) -> PSCBox1Cell:
    """The PSC-1CELL twin of a legacy section, including its web behaviour."""
    sec = rings_to_psc(compute_outer_polygon(p), compute_inner_polygon(p))
    sec.web_behavior = p.web_behavior
    return sec


def superelevation_effect(sections: dict, roles: SectionRoles = LEGACY_ROLES) -> dict:
    """What dropping the superelevation changes, worst case over all sections.

    Keys: ``count`` (sections with a cross-slope), ``max_slope`` (%), ``d_iyy``
    (largest relative change of Iyy, %), ``d_y`` (largest sideways shift of the
    centroid, m) and ``d_z`` (vertical shift, m). The area does not change.
    """
    from bcat.box.section_properties import polygon_geometric_properties as props
    res = dict(count=0, max_slope=0.0, d_iyy=0.0, d_y=0.0, d_z=0.0)
    for rings in sections.values():
        if not rings["Outer"] or not rings["Inner"]:
            continue
        outer, inner = np.asarray(rings["Outer"], float), np.asarray(rings["Inner"], float)
        steepest = max(abs(g) for g in slopes(outer, roles))
        if steepest < 1e-3:
            continue
        flat_o, flat_i = flatten(outer, inner, roles)
        c = outer[roles.outer_top_center - 1]
        a = props(outer[:-1] - c, inner[:-1] - c)
        b = props(flat_o[:-1], flat_i[:-1])
        res["count"] += 1
        res["max_slope"] = max(res["max_slope"], steepest)
        res["d_iyy"] = max(res["d_iyy"], 100.0 * abs(b["ixx_c"] / a["ixx_c"] - 1.0))
        res["d_y"] = max(res["d_y"], abs(a["cx"] - b["cx"]))
        res["d_z"] = max(res["d_z"], abs(a["cy"] - b["cy"]))
    return res


# ---------------------------------------------------------------------------
# Dimensions -> MIDAS
# ---------------------------------------------------------------------------
# Order of the four size arrays, as MIDAS stores them (API and .mct alike).
_SIZE_ORDER = (
    ("HO1", "HO2", "HO2_1", "HO2_2", "HO3", "HO3_1"),
    ("BO1", "BO1_1", "BO1_2", "BO2", "BO2_1", "BO3"),
    ("HI1", "HI2", "HI2_1", "HI2_2", "HI3", "HI3_1", "HI4", "HI4_1", "HI4_2", "HI5"),
    ("BI1", "BI1_1", "BI1_2", "BI2_1", "BI3", "BI3_1", "BI3_2", "BI4"),
)


def size_arrays(sec: PSCBox1Cell) -> list[list[float]]:
    """``[A, B, C, D]``: outer heights / widths, inner heights / half-widths."""
    return [[round(float(getattr(sec, f)), 9) + 0.0 for f in group]
            for group in _SIZE_ORDER]


def sect_json(name: str, i: PSCBox1Cell, j: PSCBox1Cell) -> dict:
    """One ``/db/SECT`` entry: tapered PSC-1CELL, offset at the deck centre.

    Shear-check positions and web thicknesses are left to MIDAS (all "auto"): it
    knows the shape here, unlike for a PSC-VALUE polygon.
    """
    def end(sec):
        a, b, c, d = size_arrays(sec)
        return {"vSIZE_PSC_A": a, "vSIZE_PSC_B": b, "vSIZE_PSC_C": c, "vSIZE_PSC_D": d,
                "SWIDTH": a[0]}

    joints = i.joints()
    if joints != j.joints():
        raise ConversionError("the two ends of a tapered section need the same joints")
    return {
        "SECTTYPE": "TAPERED",
        "SECT_NAME": name,
        "SECT_BEFORE": {
            "OFFSET_PT": "CT",
            "OFFSET_CENTER": 0,
            "USE_SHEAR_DEFORM": True,
            "USE_WARPING_EFFECT": False,
            "SHAPE": "1CEL",
            "TYPE": 11,
            "Y_VAR": 1,
            "Z_VAR": 1,
            "SECT_I": end(i),
            "SECT_J": end(j),
            "WARPING_CHK_AUTO_I": True,
            "WARPING_CHK_AUTO_J": True,
            "SHEAR_CHK": True,
            "USE_AUTO_SHEAR_CHK_POS": [[True, False, True], [True, False, True]],
            "USE_WEB_THICK": [True, True],
            "USE_WEB_THICK_SHEAR": [[True, True, True], [True, True, True]],
            "PSC_OPT1": "",
            "PSC_OPT2": "",
            "JOINT": [joints[f] for f in JOINT_FIELDS],
        },
    }


def _num(v: float) -> str:
    """Plain decimal, up to 9 places (the .mct parser rejects ``1e-05``)."""
    s = f"{v:.9f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def sect_mct_lines(sec_id: int, name: str, i: PSCBox1Cell, j: PSCBox1Cell) -> list[str]:
    """The same section as a ``*SECTION`` entry of an ``.mct`` file.

    Line for line what MIDAS Civil NX 9.8.5 writes when it exports such a section
    (``tests/golden/psc_1cell_tapered.mct``), blank line between I and J included.
    """
    pad = "       "
    auto4 = "YES, 0, YES, 0, YES, 0, YES, 0"
    a_i, a_j = size_arrays(i), size_arrays(j)
    flags = ", ".join("YES" if on else "NO" for on in i.joints().values())
    lines = [
        f"    {sec_id}, TAPERED   , {name}, CT, 0, 0, 0, 0, 0, 0, 0, 0, YES, NO, NO, "
        "1CEL, 1, 1, PSC",
        f"{pad}, , {flags}",
        f"{pad}YES, {auto4},  {auto4},  {auto4},  "
        f"{_num(a_i[0][0])}, {_num(a_j[0][0])},  NO, NO",
        f"{pad}NO, , NO, , , , , , , , , , , , ",
        f"{pad}NO" + ", 0" * 26,
    ]
    lines += [pad + ", ".join(_num(v) for v in arr) for arr in a_i]
    lines.append("")
    lines += [pad + ", ".join(_num(v) for v in arr) for arr in a_j]
    return lines
