"""Tegangan tendon tepat sesudah ditarik dan dikunci: gesekan, wobble, dan slip angkur (AASHTO LRFD 2020 Ps. 5.9.3.2)."""

from __future__ import annotations

from typing import Literal, NamedTuple

import numpy as np

_POINTS = 801                     # titik di sepanjang tendon saat mencari pengaruh slip


class Seated(NamedTuple):
    """Di setiap titik lintasan, MPa."""
    distance: np.ndarray          # m, sepanjang tendon
    before: np.ndarray            # sesudah gesekan
    after: np.ndarray             # sesudah angkurnya dikunci


def seated(points: np.ndarray, where: Literal["both", "start", "end"], stress: float, friction: float, wobble: float, slip: float,
           modulus: float) -> Seated:
    """``points`` ``[titik, 3]``; ``stress`` ditarik di ujung ``where``; ``slip`` m di setiap ujung yang ditarik; ``modulus`` MPa.

    Slip hanya menurunkan tegangan sampai jarak yang luas penurunannya sama dengan slip kali modulus."""
    steps = np.diff(np.asarray(points, dtype=float), axis=0)
    length = np.linalg.norm(steps, axis=1)
    ray = steps / length[:, None]
    turn = np.concatenate(([0.0], np.arccos(np.clip((ray[1:] * ray[:-1]).sum(axis=1), -1, 1)), [0.0]))
    x = np.concatenate(([0.0], np.cumsum(length)))
    drag = friction * np.cumsum(turn) + wobble * x                # pangkat gesekan dari ujung awal
    left, right = stress * np.exp(-drag), stress * np.exp(drag - drag[-1])
    before = {"start": left, "end": right, "both": np.maximum(left, right)}[where]
    fine = np.linspace(0.0, x[-1], _POINTS)
    now, rise = np.interp(fine, x, before), np.interp(fine, x, np.exp(drag))

    def locked(now: np.ndarray, rise: np.ndarray) -> np.ndarray:
        """Dari angkurnya tegangan naik menurut gesekan yang berbalik arah, sampai bertemu tegangan semula."""
        low, high = 0.0, stress
        for _ in range(40):
            anchor = (low + high) / 2
            lost = np.trapezoid(now - np.minimum(now, anchor * rise), fine)
            low, high = (anchor, high) if lost > slip * modulus else (low, anchor)
        return np.minimum(now, high * rise)

    if where != "end":
        now = locked(now, rise)
    if where != "start":
        now = locked(now, rise[-1] / rise)
    return Seated(x, before, np.interp(x, fine, now))
