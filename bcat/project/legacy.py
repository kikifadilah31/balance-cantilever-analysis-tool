"""Pembaca file proyek JSON dari generator lama (``box_girder_section_generator``).

Hanya membaca, untuk impor. Proyek aplikasi ini disimpan dalam formatnya sendiri.
Skema v1 (``box_girder_config.json``) dan v2 sama-sama diterima: kunci v1 tetap di
tingkat atas, dan bagian yang tidak ada di file menjadi dict kosong.
"""

from __future__ import annotations

import dataclasses
import json
import math

from bcat.box.box_girder_logic import BoxGirderParams

# Sections added by v2. Every one is guaranteed to exist (possibly empty) after
# :func:`normalize`, so call sites can read them without existence checks.
V2_SECTIONS = ("section", "cad", "ids", "alignment", "vertical", "tendon", "groups")

# The parabolic-profile parameters are stored under Indonesian names while the
# old widget keys are English. Renaming would break every existing file,
# so the mapping lives here instead of being repeated inline at each call site.
PARABOLIC_KEY_MAP = {"cw_left": "cw_kiri", "cw_right": "cw_kanan"}

# Valid values of BoxGirderParams.web_behavior (see box_girder_logic:
# apply_parametric_variation branches on "Constant Web Angle").
WEB_BEHAVIORS = ("Constant Bottom Width", "Constant Web Angle")


def loads(src) -> dict:
    """Parse a project from a file object, str/bytes, or an already-parsed dict."""
    if hasattr(src, "read"):
        raw = json.load(src)
    elif isinstance(src, (str, bytes, bytearray)):
        raw = json.loads(src)
    else:
        raw = src
    if not isinstance(raw, dict):
        raise ValueError("Project file must contain a JSON object at the top level.")
    return normalize(raw)


# ---------------------------------------------------------------------------
# NORMALISATION
# ---------------------------------------------------------------------------

_DROP = object()   # coercion failed -> remove the key so the call site's default wins


def _as_int(v):
    if isinstance(v, bool):
        return _DROP
    try:
        return int(v)
    except (TypeError, ValueError):
        return _DROP


def _as_float(v):
    if isinstance(v, bool):
        return _DROP
    try:
        f = float(v)
    except (TypeError, ValueError):
        return _DROP
    return _DROP if (math.isnan(f) or math.isinf(f)) else f


def _as_bool(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("true", "1", "yes"):
            return True
        if s in ("false", "0", "no"):
            return False
    return _DROP


def _as_str(v):
    return _DROP if v is None else str(v)


# Per-section scalar coercions, applied ONLY where the key is present — absent
# keys stay absent so each page keeps its own default (e.g. base_node_id
# defaults to 1 on the MIDAS page but 1001 on the Tendon page).
_COERCE = {
    # "model" picks the section definition: "legacy" (the historic
    # L1/S1/depth + fillets model) or "psc_1cell" (raw MIDAS PSC-1CELL
    # dimensions). Absent -> legacy, so every pre-existing file is unchanged.
    # The PSC dimensions themselves live in the nested "psc" dict, normalised
    # below because their MIDAS names carry hyphens ("HO2-1").
    "section": {"auto_clamp": _as_bool, "model": _as_str},
    "cad": {
        "section_spacing": _as_float, "decimal_places": _as_int,
        "close_polylines": _as_bool, "use_layers": _as_bool,
        "outer_layer": _as_str, "inner_layer": _as_str,
    },
    "ids": {"base_node_id": _as_int, "base_element_id": _as_int},
    "alignment": {"enabled": _as_bool},
    "vertical": {"enabled": _as_bool},
    "tendon": {
        "node_source": _as_str, "gradient_mode": _as_str, "gradient_const": _as_float,
        "input_method": _as_str, "vertical_curve": _as_bool,
        "duct_diameter": _as_float, "min_cover": _as_float,
    },
    # MIDAS structure groups: {"assignments": {"<element id>": "<group name>"}}.
    # Nothing to coerce — the map's keys/values are already strings.
    "groups": {},
}


def _coerce_in_place(d: dict, spec: dict) -> None:
    for key, fn in spec.items():
        if key not in d:
            continue
        out = fn(d[key])
        if out is _DROP:
            d.pop(key)
        else:
            d[key] = out


def normalize(raw: dict) -> dict:
    """Return a project dict that is safe to read: every v2 section present as a
    dict, known scalars coerced to their expected type, unknown keys preserved.

    A v1 config (no ``schema_version``) normalises to ``schema_version == 1``
    with all v2 sections empty. A file from a *newer* schema keeps its unknown
    sections so it degrades rather than losing data.
    """
    p = dict(raw)
    ver = _as_int(p.get("schema_version"))
    p["schema_version"] = 1 if ver is _DROP else ver

    for name in V2_SECTIONS:
        v = p.get(name)
        p[name] = dict(v) if isinstance(v, dict) else {}
        _coerce_in_place(p[name], _COERCE[name])

    for key in ("gradient_left", "gradient_right"):
        if key in p:
            out = _as_float(p[key])
            if out is _DROP:
                p.pop(key)
            else:
                p[key] = out

    # nested: tendon.prestress + tendon.generator.pier_centers
    tendon = p["tendon"]
    pres = tendon.get("prestress")
    tendon["prestress"] = dict(pres) if isinstance(pres, dict) else {}
    _coerce_in_place(tendon["prestress"], {"jf": _as_float, "fpu": _as_float})

    gen_cfg = tendon.get("generator")
    tendon["generator"] = dict(gen_cfg) if isinstance(gen_cfg, dict) else {}
    centers = tendon["generator"].get("pier_centers")
    if centers is not None:
        ints = [_as_int(c) for c in centers] if isinstance(centers, (list, tuple)) else []
        ints = [c for c in ints if c is not _DROP]
        if ints:
            tendon["generator"]["pier_centers"] = ints
        else:
            tendon["generator"].pop("pier_centers", None)

    # nested: section.custom_stations = [float, ...] -- the chainages the
    # "Generate Coordinates by Stationing" table drives. Normalised like
    # alignment["segments"]: coerce each entry, drop what will not convert.
    sec = p["section"]
    stations = sec.get("custom_stations")
    if stations is not None:
        vals = [_as_float(v) for v in stations] if isinstance(stations, (list, tuple)) else []
        sec["custom_stations"] = [v for v in vals if v is not _DROP]

    # nested: section.psc = {28 dimensions in MIDAS spelling} + {"joints": {...}}
    # + {"web_behavior": "..."}
    psc = sec.get("psc")
    if psc is not None:
        clean = {}
        for k, v in (psc.items() if isinstance(psc, dict) else []):
            if k == "joints":
                continue
            if k == "web_behavior":
                # Teks, bukan dimensi. Pembaca aslinya membuangnya karena bukan
                # angka, sehingga "Constant Web Angle" hilang saat file dibuka.
                clean[k] = str(v)
                continue
            out = _as_float(v)
            if out is not _DROP:
                clean[str(k)] = out
        joints = psc.get("joints") if isinstance(psc, dict) else None
        if isinstance(joints, dict):
            clean["joints"] = {str(k): bool(v) for k, v in joints.items()}
        sec["psc"] = clean

    align = p["alignment"]
    segs = align.get("segments")
    if segs is not None:
        align["segments"] = [dict(s) for s in segs if isinstance(s, dict)]

    vert = p["vertical"]
    vpis = vert.get("vpis")
    if vpis is not None:
        vert["vpis"] = [dict(v) for v in vpis if isinstance(v, dict)]

    return p


def section(project, name: str) -> dict:
    """The named section of a project, always a dict (never None).

    Tolerant of a raw, un-normalised project (or ``None``) so pages can call it
    straight off session state.
    """
    if not isinstance(project, dict):
        return {}
    v = project.get(name)
    return v if isinstance(v, dict) else {}


def parabolic_json_key(widget_key: str, prefix: str = "") -> str:
    """Map a parabolic widget key to its name in the JSON.

    ``parabolic_json_key("cw_left") -> "cw_kiri"``;
    ``parabolic_json_key("t2_cw_right", prefix="t2_") -> "cw_kanan"``.
    """
    bare = widget_key[len(prefix):] if prefix and widget_key.startswith(prefix) else widget_key
    return PARABOLIC_KEY_MAP.get(bare, bare)


# ---------------------------------------------------------------------------
# SAFE PARAMETER RECONSTRUCTION
# ---------------------------------------------------------------------------

def safe_box_girder_params(d) -> tuple[BoxGirderParams, list[str]]:
    """Rebuild :class:`BoxGirderParams` from saved data without ever raising.

    The previous ``BoxGirderParams(**loaded)`` splat raised ``TypeError`` on any
    unknown key and blanked the whole page. Here unknown keys are dropped and
    bad values fall back to the field default; both are reported so the caller
    can surface them.

    Returns ``(params, warnings)``.
    """
    warnings: list[str] = []
    if not isinstance(d, dict):
        return BoxGirderParams(), ["'base_params' was not an object — using defaults."]

    fields = {f.name for f in dataclasses.fields(BoxGirderParams)}
    for key in sorted(set(d) - fields):
        warnings.append(f"Ignored unknown 'base_params' key {key!r}.")

    kwargs: dict = {}
    for name in fields:
        if name not in d:
            continue
        value = d[name]
        if name == "web_behavior":
            text = str(value)
            if text in WEB_BEHAVIORS:
                kwargs[name] = text
            else:
                warnings.append(
                    f"'web_behavior' value {value!r} is not one of {WEB_BEHAVIORS} "
                    "— using the default."
                )
            continue
        out = _as_float(value)
        if out is _DROP:
            warnings.append(f"'base_params.{name}' value {value!r} is not a number "
                            "— using the default.")
        else:
            kwargs[name] = out

    return BoxGirderParams(**kwargs), warnings
