"""Hasil analisis selain gaya dek: tegangan tendon, reaksi tumpuan, gaya bearing, dan perpindahan dek, per stage dan per beban."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from bcat.fem.model import BridgeModel, TaperedSection

#: Urutan di dimensi terakhir :attr:`Response.reactions` dan :attr:`Response.movements`, sumbu global.
FORCES = ("FX", "FY", "FZ", "MX", "MY", "MZ")          # kN dan kNm
MOVES = ("DX", "DY", "DZ", "RX", "RY", "RZ")           # m dan rad
#: Urutan di dimensi terakhir :attr:`Response.links`, sumbu bearing. Tegak: tarik positif.
LINK_FORCES = ("vertical", "transverse", "longitudinal", "torsion", "my", "mz")
#: Bagian hasil construction stage akibat tendon. Reaksinya ada di bagian sekunder.
TENDON = ("Tendon Primary", "Tendon Secondary")


@dataclass(frozen=True)
class TendonStress:
    """Tegangan satu tendon, MPa."""
    name: str
    anchor: float                 # terbesar di kedua angkur, sesudah angkurnya dikunci
    along: float                  # terbesar di sepanjang tendon, sesudah angkurnya dikunci
    effective: float              # terbesar di sepanjang tendon, sesudah semua kehilangan


#: Hasil yang juga dibaca per beban, dan bidang di :class:`Response` yang memuat tempatnya.
KINDS = {"reactions": "supports", "links": "bearings", "movements": "nodes"}


@dataclass(frozen=True)
class LoadShares:
    """Reaksi, gaya bearing, dan perpindahan menurut bebannya, untuk load case dan kombinasi.

    ``staged[jenis]`` ``[stage, bagian, tempat, 6]`` di akhir setiap stage di ``stages``; ``static[jenis]``
    ``[load case, tempat, 6]`` di struktur stage terakhir. NaN bila tempat itu tidak bekerja. Perpindahan akibat prategang,
    rangkak, dan susut dicatat di bagian sekundernya, karena kombinasi Kuat hanya memuat bagian itu."""
    stages: tuple[int, ...]
    parts: tuple[str, ...]
    cases: tuple[str, ...]
    staged: dict[str, np.ndarray]
    static: dict[str, np.ndarray]

    def combined(self, kind: str, stage: int, staged: np.ndarray, static: np.ndarray, loose: np.ndarray | None = None) -> np.ndarray:
        """``[kombinasi, tempat, 6]`` dengan hasil construction stage di akhir ``stage``. ``staged`` ``[kombinasi, bagian]`` dan
        ``static`` ``[kombinasi, load case]``: faktornya. ``loose`` ``[tempat]``: yang bagian tendonnya tidak diikutkan."""
        out = np.tensordot(static, self.static[kind], 1)
        if self.stages:
            parts = self.staged[kind][self.stages.index(stage)]
            if loose is not None and loose.any():
                parts = parts.copy()
                parts[np.ix_([p in TENDON for p in self.parts], loose)] = 0.0
            out = out + np.tensordot(staged, parts, 1)
        return out


@dataclass(frozen=True)
class Response:
    """``[stage, tempat, 6]`` di akhir setiap stage; NaN bila tempat itu belum ada atau sudah dilepas."""
    tendons: tuple[TendonStress, ...]
    supports: tuple[int, ...]     # nomor node
    bearings: tuple[int, ...]     # nomor node bawahnya
    nodes: tuple[int, ...]        # node dek menurut stasiunnya
    reactions: np.ndarray
    links: np.ndarray
    movements: np.ndarray         # sejak node itu dipasang
    loads: LoadShares | None = None                       # kosong di hasil yang lebih lama

    def __post_init__(self) -> None:
        stages = len(self.reactions)
        for name, field in KINDS.items():
            places, more = len(getattr(self, field)), self.loads
            wanted = [(getattr(self, name), (stages, places, 6))]
            if more:
                wanted += [(more.staged[name], (len(more.stages), len(more.parts), places, 6)), (more.static[name], (len(more.cases), places, 6))]
            for values, shape in wanted:
                if values.shape != shape:
                    raise ValueError(f"ukuran {name} {values.shape}, seharusnya {shape}")


def support_nodes(model: BridgeModel) -> list[int]:
    """Node yang ditumpu di stage mana pun: dasar pier, perancah, dan penahan sementara."""
    return sorted({s.node for s in (*model.supports, *model.springs, *model.props)})


def deck_nodes(model: BridgeModel) -> list[int]:
    station = {n.id: n.station for n in model.nodes}
    found = {n for e in model.elements if isinstance(model.section(e), TaperedSection) for n in (e.start, e.end)}
    return sorted(found, key=lambda n: (station[n], n))


def first_stages(model: BridgeModel) -> dict[int, int]:
    """Stage saat setiap node pertama kali ada."""
    members, ends = {g.name: g.elements for g in model.groups}, {e.id: (e.start, e.end) for e in model.elements}
    out: dict[int, int] = {}
    for k, s in enumerate(model.stages):
        for group in s.elements:
            for e in members[group]:
                for n in ends[e]:
                    out.setdefault(n, k)
    return out


def boundary_stages(model: BridgeModel) -> dict[str, np.ndarray]:
    """Untuk setiap group boundary: ``[stage]``, benar selama group itu terpasang."""
    out: dict[str, np.ndarray] = {}
    for k, s in enumerate(model.stages):
        for groups, on in ((s.boundaries_on, True), (s.boundaries_off, False)):
            for group in groups:
                out.setdefault(group, np.zeros(len(model.stages), dtype=bool))[k:] = on
    return out


def lasting_supports(model: BridgeModel) -> set[int]:
    """Node yang masih ditumpu tetap di stage terakhir."""
    active = boundary_stages(model)
    return {s.node for s in (*model.supports, *model.springs) if s.group in active and active[s.group][-1]}
