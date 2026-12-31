"""Taksiran gaya desain baru dari hasil analisis desain lama, tanpa program analisis.

Gaya baru = hasil analisis desain lama + beda hitungan rangka elastis (:mod:`bcat.fem.frame`) antara kedua desain. Yang ikut
berubah: berat sendiri, beton basah, gaya tendon, dan gaya sekundernya. Rangkak, susut, dan beban layan memakai hasil desain lama. Kedua
desain harus memakai node, elemen, dan stage yang sama; yang boleh berbeda tebal box dan tendonnya.
"""

from __future__ import annotations

from dataclasses import replace
from functools import cached_property

import numpy as np

from bcat.analysis.check import opened_stage
from bcat.analysis.deck import pulled_at, tendon_ends
from bcat.analysis.forces import PRESTRESS, ModelForces, deck_elements
from bcat.fem.construction import WET
from bcat.fem.frame import MY, MZ, VY, VZ, N, StagedFrame, T
from bcat.fem.model import BridgeModel, TaperedSection
from bcat.tendon.friction import seated

WEIGHT, SECONDARY = "Dead Load", "Tendon Secondary"
#: Kehilangan prategang akibat perubahan tegangan beton di tendonnya, dibagi (modulus baja / modulus beton). Yang pertama
#: perpendekan elastis tendon yang ditarik bergantian (AASHTO Pers. 5.9.3.2.3b-1), yang kedua rangkak beton yang sudah tua.
SHORTENING, CREEP = 0.5, 0.7
_STEP = 1e-4                      # m; jarak ke dalam elemen untuk membaca kemiringan tendon
_LEAST = 100.0                    # kN; gaya tendon terkecil yang dipakai membandingkan


class NotAlike(ValueError):
    """Kedua desain tidak bisa dibandingkan."""


class Elastic:
    """Berat sendiri dan prategang satu desain, dihitung sendiri. Semuanya ``[stage, elemen dek, ujung, gaya]``."""

    def __init__(self, model: BridgeModel):
        self.model, self.frame = model, StagedFrame(model)
        self.elements = tuple(e.id for e in deck_elements(model))
        self.deck = [self.frame.members.place[e] for e in self.elements]

    @cached_property
    def weight(self) -> np.ndarray:
        return self.frame.weight()[:, self.deck]

    @cached_property
    def wet(self) -> np.ndarray:
        """Beton basah, selama belum mengeras."""
        return self.frame.temporary(WET)[:, self.deck]

    @cached_property
    def tendons(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Gaya tendon di penampang sesudah gesekan dan slip angkur, luas bajanya ``[stage, elemen, ujung]``, dan titik berat
        baja itu ``[stage, elemen, ujung, 2]`` menurut gambar penampang."""
        m, elements = self.model, {e.id: e for e in self.model.elements}
        kinds, jacking = {p.name: p for p in m.tendon_properties}, {j.tendon: j for j in m.jacking}
        strand = {x.id: x.modulus for x in m.materials}
        place, when = {e: i for i, e in enumerate(self.elements)}, pulled_at(m)
        shape = (len(m.stages), len(place), 2)
        forces, steel, first = np.zeros((*shape, 6)), np.zeros(shape), np.zeros((*shape, 2))
        locked: dict[str, np.ndarray] = {}
        for t, number, k, s in tendon_ends(m):
            if t.name not in when:
                continue
            kind, jack, points = kinds[t.property], jacking[t.name], t.points
            if t.name not in locked:
                locked[t.name] = seated(points, jack.where, jack.stress, kind.friction, kind.wobble, kind.anchor_slip,
                                        strand[kind.material]).after
            inside = min(max(s + (_STEP if k == 0 else -_STEP), points[0, 0]), points[-1, 0])
            piece = min(max(int(np.searchsorted(points[:, 0], inside)) - 1, 0), len(points) - 2)
            run = points[piece + 1] - points[piece]
            along, side, up = -float(np.interp(s, points[:, 0], locked[t.name])) * kind.area * 1000 * run / np.linalg.norm(run)
            y, z = (float(np.interp(s, points[:, 0], points[:, j])) for j in (1, 2))
            section = m.section(elements[number])
            g = (section.start, section.end)[k].properties
            dy, dz = y - g["cx"], z - g["cy"]
            row, at = np.zeros(6), np.s_[when[t.name]:, place[number], k]
            row[N], row[VY], row[VZ], row[T] = along, side, up, dy * up - dz * side
            row[MY], row[MZ] = -along * dz, -along * dy
            forces[at] += row
            steel[at] += kind.area
            first[at] += kind.area * np.array([y, z])
        level = self.frame.members.level[self.deck]
        centre = np.divide(first, steel[..., None], out=np.zeros_like(first), where=steel[..., None] > 0)
        return np.einsum("eij,sekj->seki", level, forces), steel, centre

    @property
    def primary(self) -> np.ndarray:
        return self.tendons[0]

    def secondary(self, primary: np.ndarray) -> np.ndarray:
        """Gaya sekunder dari gaya tendon di akhir setiap stage."""
        whole = np.zeros((len(primary), len(self.model.elements), 2, 6))
        whole[:, self.deck] = primary
        change = np.diff(whole, axis=0, prepend=0.0)
        return self.frame.secondary({k: c for k, c in enumerate(change) if np.abs(c).max() > 1e-6})[:, self.deck]

    @cached_property
    def _gross(self) -> np.ndarray:
        """``[5, elemen, ujung]``: luas, titik berat, dan inersia penampang kotornya."""
        rows = [[[float(g.properties[k]) for k in ("area", "cx", "cy", "ixx_c", "iyy_c")] for g in (s.start, s.end)]
                for e in deck_elements(self.model) if isinstance(s := self.model.section(e), TaperedSection)]
        return np.moveaxis(np.array(rows), -1, 0)

    def stress(self, forces: np.ndarray, at: np.ndarray) -> np.ndarray:
        """Tegangan beton di titik ``at`` ``[..., 2]``, kN/m2."""
        area, cx, cy, iy, iz = self._gross
        return forces[..., N] / area - forces[..., MY] * (at[..., 1] - cy) / iy - forces[..., MZ] * (at[..., 0] - cx) / iz


class Estimator:
    """Penaksir yang berangkat dari satu desain yang sudah dianalisis."""

    def __init__(self, model: BridgeModel, forces: ModelForces):
        self.base, self.forces = Elastic(model), forces
        if missing := [p for p in (WEIGHT, PRESTRESS, SECONDARY) if p not in forces.parts]:
            raise NotAlike(f"hasil analisis itu tidak memuat {', '.join(missing)}")

    @cached_property
    def _found(self) -> np.ndarray:
        """Gaya tendon menurut hasil analisis."""
        return self.forces.staged[self.forces.parts.index(PRESTRESS)]

    @cached_property
    def _kept(self) -> np.ndarray:
        """``[stage, elemen, ujung]``: bagian gaya tendon yang tersisa di hasil analisis dari gaya sesudah gesekan dan slip."""
        own, found = self.base.primary[..., N], self._found[..., N]
        known = np.abs(own) > _LEAST
        ratio = np.divide(found, own, out=np.full_like(own, np.nan), where=known)
        ratio[(ratio < 0.5) | (ratio > 1.2)] = np.nan             # ujung tendon yang hanya sebagian terbaca
        usual = np.array([np.nanmedian(r) if np.isfinite(r).any() else 1.0 for r in ratio])
        return np.where(np.isfinite(ratio), ratio, usual[:, None, None])

    @cached_property
    def _secondary(self) -> np.ndarray:
        return self.base.secondary(self._found)

    def __call__(self, model: BridgeModel) -> ModelForces:
        """Gaya ``model``; tanpa reaksi, tegangan tendon, dan tabel pembanding."""
        new = Elastic(model)
        if new.elements != self.forces.elements or [s.name for s in model.stages] != list(self.forces.stages):
            raise NotAlike("susunan elemen atau stage kedua desain berbeda")
        staged = self.forces.staged.copy()
        weight, tendon, extra = (self.forces.parts.index(p) for p in (WEIGHT, PRESTRESS, SECONDARY))
        staged[weight] += new.weight - self.base.weight
        if WET in self.forces.parts:
            staged[self.forces.parts.index(WET)] += new.wet - self.base.wet
        first = self._found + self._kept[..., None] * (new.primary - self.base.primary)
        staged[tendon], staged[extra] = first, self.forces.staged[extra] + new.secondary(first) - self._secondary
        lost = self._lost(new, staged)
        staged[tendon] += lost
        staged[extra] += new.secondary(lost)
        return replace(self.forces, design="", staged=staged, controls=(), response=None, combinations=None)

    def _lost(self, new: Elastic, staged: np.ndarray) -> np.ndarray:
        """Perubahan gaya tendon karena tegangan beton di sekitarnya berubah: makin tertekan, makin banyak yang hilang."""
        _, steel, at = new.tendons
        parts = [self.forces.parts.index(p) for p in (WEIGHT, PRESTRESS, SECONDARY)]
        change = new.stress(staged[parts].sum(axis=0), at) - self.base.stress(self.forces.staged[parts].sum(axis=0), at)
        material = {m.id: m.modulus for m in new.model.materials}
        strand = {material[p.material] for p in new.model.tendon_properties}
        concrete = {material[e.material] for e in deck_elements(new.model)}
        ratio = max(strand, default=0.0) / min(concrete)
        share = np.where(np.arange(len(new.model.stages)) > opened_stage(new.model), SHORTENING + CREEP, SHORTENING)
        force = -ratio * share[:, None, None] * change * steel          # gaya tendon menekan, jadi yang hilang bertanda tarik
        area, cx, cy, _, _ = new._gross
        out = np.zeros_like(new.primary)
        out[..., N], out[..., MY], out[..., MZ] = force, -force * (at[..., 1] - cy), -force * (at[..., 0] - cx)
        return out
