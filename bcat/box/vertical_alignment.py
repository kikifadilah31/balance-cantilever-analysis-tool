"""bcat/box/vertical_alignment.py
===========================
Road **vertical alignment** (grade line + parabolic vertical curves) — the
longitudinal elevation profile the deck rides on.

The horizontal alignment (``alignment_logic.py``) maps a station to a plan
position ``(x, y)``; this module maps the same station to an **elevation**
``E(station)``. Together they place the bridge in 3D. Elevation is added as a
rigid lift of each cross-section (deck-top local Y=0 → global Z = E), so the box
shape is unchanged — only its datum moves up/down along the profile.

Model (standard road engineering / Bina Marga): the profile is a list of
**VPIs** (Vertical Points of Intersection), each ``{station, elevation,
curve_length}``, sorted by station. Straight tangent grades join consecutive
VPIs; at every *interior* VPI a symmetric **parabolic vertical curve** of length
``curve_length`` (centred on the VPI) smooths the grade break. The first and last
VPI carry no curve. A parabolic vertical curve does not pass through the VPI —
its middle ordinate is ``A·L/8`` where ``A`` is the grade change.

Elevation in metres, **positive up** in global Z. An empty / single-VPI profile
yields a flat 0.0 everywhere (the default-off, backward-compatible behaviour).

Pure numpy — no UI — so it is unit-testable and usable headless.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


def _n(value: float) -> str:
    return f"{value:g}".replace(".", ",")


@dataclass
class VPI:
    """One Vertical Point of Intersection."""
    station: float
    elevation: float
    curve_length: float = 0.0     # vertical-curve length centred on this VPI


@dataclass
class VerticalAlignment:
    """A grade line defined by VPIs, sampled to elevation at any station.

    Build from raw rows with :meth:`from_rows` (dicts or tuples), or pass a list
    of :class:`VPI` directly.
    """
    vpis: list[VPI] = field(default_factory=list)

    # --- construction -------------------------------------------------------
    @classmethod
    def from_rows(cls, rows) -> "VerticalAlignment":
        """Build from a list of dict/sequence rows (station, elevation, curve_length).

        Rows with a blank/non-numeric station are skipped; missing curve_length
        defaults to 0. Rows are sorted by station.
        """
        vpis: list[VPI] = []
        for r in rows or []:
            if isinstance(r, dict):
                s, e, c = r.get("station"), r.get("elevation"), r.get("curve_length", 0.0)
            else:
                s, e, c = (list(r) + [0.0])[:3]
            try:
                s = float(s)
                e = float(e)
            except (TypeError, ValueError):
                continue                       # blank editor row -> skip
            if s != s or e != e:               # NaN
                continue
            try:
                c = float(c)
            except (TypeError, ValueError):
                c = 0.0
            if c != c or c < 0.0:
                c = 0.0
            vpis.append(VPI(s, e, c))
        vpis.sort(key=lambda v: v.station)
        return cls(vpis)

    # --- validation ---------------------------------------------------------
    def validate(self) -> list[str]:
        """Human-readable warnings (empty == OK). Non-blocking, like validate_params."""
        w: list[str] = []
        n = len(self.vpis)
        if n < 2:
            w.append("Alinyemen vertikal memerlukan paling sedikit 2 titik.")
            return w
        for i in range(n - 1):
            a, b = self.vpis[i], self.vpis[i + 1]
            if b.station <= a.station:
                w.append(f"Stasiun titik vertikal harus makin besar: {_n(b.station)} sesudah {_n(a.station)}.")
        # curve half-lengths must fit within each tangent (no overlap)
        for i in range(1, n - 1):
            prev, cur, nxt = self.vpis[i - 1], self.vpis[i], self.vpis[i + 1]
            back = cur.station - prev.station
            fwd = nxt.station - cur.station
            if cur.curve_length / 2.0 > back + 1e-9:
                w.append(f"Titik vertikal di stasiun {_n(cur.station)}: setengah panjang lengkungnya "
                         f"{_n(cur.curve_length / 2)} m, melebihi jarak {_n(back)} m ke titik sebelumnya.")
            if cur.curve_length / 2.0 > fwd + 1e-9:
                w.append(f"Titik vertikal di stasiun {_n(cur.station)}: setengah panjang lengkungnya "
                         f"{_n(cur.curve_length / 2)} m, melebihi jarak {_n(fwd)} m ke titik berikutnya.")
        # adjacent curves must not overlap on the shared tangent
        for i in range(1, n - 2):
            cur, nxt = self.vpis[i], self.vpis[i + 1]
            gap = nxt.station - cur.station
            if (cur.curve_length + nxt.curve_length) / 2.0 > gap + 1e-9:
                w.append(f"Lengkung vertikal di stasiun {_n(cur.station)} dan {_n(nxt.station)} bertumpuk.")
        return w

    # --- sampling -----------------------------------------------------------
    def _grades(self) -> list[float]:
        """Tangent grade of each segment i (between VPI i and i+1)."""
        g = []
        for i in range(len(self.vpis) - 1):
            a, b = self.vpis[i], self.vpis[i + 1]
            ds = b.station - a.station
            g.append((b.elevation - a.elevation) / ds if ds != 0 else 0.0)
        return g

    def elevation(self, stations) -> np.ndarray:
        """Elevation at each station (metres, positive up).

        Piecewise: a parabolic vertical curve near each interior VPI, a straight
        tangent grade elsewhere. Stations outside the VPI range extrapolate along
        the first / last tangent grade. Fewer than 2 VPIs → all zeros (flat).
        """
        s = np.asarray(stations, dtype=float)
        if len(self.vpis) < 2:
            return np.zeros_like(s)

        grades = self._grades()
        vs = np.array([v.station for v in self.vpis])
        ve = np.array([v.elevation for v in self.vpis])
        n = len(self.vpis)

        def one(x: float) -> float:
            # --- inside an interior VPI's vertical curve? ---
            for i in range(1, n - 1):
                L = self.vpis[i].curve_length
                if L <= 0:
                    continue
                bvc = vs[i] - L / 2.0
                evc = vs[i] + L / 2.0
                if bvc <= x <= evc:
                    g_in, g_out = grades[i - 1], grades[i]
                    z_bvc = ve[i] - g_in * (L / 2.0)     # tangent elev at BVC
                    dx = x - bvc
                    return z_bvc + g_in * dx + (g_out - g_in) / (2.0 * L) * dx * dx
            # --- on a tangent (or extrapolating past an end) ---
            if x <= vs[0]:
                return ve[0] + grades[0] * (x - vs[0])
            if x >= vs[-1]:
                return ve[-1] + grades[-1] * (x - vs[-1])
            for i in range(n - 1):
                if vs[i] <= x <= vs[i + 1]:
                    return ve[i] + grades[i] * (x - vs[i])
            return 0.0                                    # unreachable

        return np.array([one(float(x)) for x in s], dtype=float)

    def elevation_map(self, stations) -> dict[float, float]:
        """``{station: elevation}`` for the given stations (convenience for callers
        that look elevation up by station value, e.g. the MIDAS node builder)."""
        s = list(stations)
        e = self.elevation(s)
        return {float(st): float(el) for st, el in zip(s, e)}

    # --- preview ------------------------------------------------------------
    def to_dataframe(self, n_points: int = 200):
        """Dense (Station, Elevation) sampling across the profile, for plotting."""
        import pandas as pd
        if len(self.vpis) < 2:
            return pd.DataFrame({"Station": [], "Elevation": []})
        s0, s1 = self.vpis[0].station, self.vpis[-1].station
        xs = np.linspace(s0, s1, max(int(n_points), 2))
        return pd.DataFrame({"Station": xs, "Elevation": self.elevation(xs)})
