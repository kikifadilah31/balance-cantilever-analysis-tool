"""Tendon strand-property library (replicates the Excel TDN_PROFILE sheet).

Codes are ``"{diameter}-{n_strand}"`` (e.g. ``"6-22"`` = 22 strands of 0.6").
Area per strand: 0.6" -> 140 mm^2, 0.5" -> 98.7 mm^2. APS = n * area.
"""

from __future__ import annotations

# strand diameter code -> area per strand (mm^2)
_STRAND_AREA = {6: 140.0, 5: 98.7}
_MAX_N = 22


def area_per_strand(diameter_code: int) -> float:
    if diameter_code not in _STRAND_AREA:
        raise ValueError(f"Unknown strand diameter code {diameter_code!r}; "
                         f"expected one of {sorted(_STRAND_AREA)}.")
    return _STRAND_AREA[diameter_code]


def resolve_property(code: str) -> tuple[int, float, float]:
    """Return (n_strand, area_per_strand, aps) for a property code like '6-22'.

    APS (total prestressing steel area, mm^2) = n_strand * area_per_strand.
    """
    try:
        d_str, n_str = str(code).split("-")
        diameter, n = int(d_str), int(n_str)
    except (ValueError, AttributeError):
        raise ValueError(f"Invalid tendon property code {code!r}; expected '<dia>-<n>'.")
    if not (1 <= n <= _MAX_N):
        raise ValueError(f"Strand count {n} out of range 1..{_MAX_N} in {code!r}.")
    a = area_per_strand(diameter)
    return n, a, n * a


def aps(code: str) -> float:
    """Total prestressing steel area (mm^2) for a property code."""
    return resolve_property(code)[2]


def all_codes() -> list[str]:
    """Every valid property code (for UI dropdowns)."""
    return [f"{d}-{n}" for d in sorted(_STRAND_AREA, reverse=True)
            for n in range(1, _MAX_N + 1)]
