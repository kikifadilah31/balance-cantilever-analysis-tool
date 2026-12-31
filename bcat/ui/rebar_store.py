"""Hasil desain tulangan box yang terakhir dihitung, selama aplikasi terbuka.

Menghitung kebutuhannya butuh sekitar satu menit untuk jembatan tiga bentang, jadi hanya dikerjakan bila diminta. Isian yang hanya mengubah
tulangan terpasang memakai kebutuhan yang sama, dan cukup dicek lagi (:func:`arrange`).
"""

from __future__ import annotations

from collections.abc import Callable
from threading import Lock
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from bcat.analysis.along import readable
from bcat.project.model import RebarRules
from bcat.rebar import segments
from bcat.rebar.gather import gather, picked_combinations
from bcat.rebar.segments import RebarDesign

if TYPE_CHECKING:
    from bcat.ui.results import Results

#: Isian yang memengaruhi kebutuhan tulangan. Selain ini hanya memilih batangnya.
NEEDED = ("fy", "cover", "steel_depth", "flexure_phi", "shear_phi", "extreme_phi", "procedure", "strength", "extreme", "targets")
Report = Callable[[str, float], None]
#: none = belum dihitung; old = isiannya berubah sesudah dihitung; changed = tulangan terpasangnya belum dicek lagi.
State = Literal["none", "old", "changed", "ready"]


class _Kept(NamedTuple):
    source: tuple[Any, ...]       # hasil analisis dan tata letaknya
    needed: tuple[Any, ...]
    design: RebarDesign
    forces: list[Any]             # dipegang, supaya id di ``source`` tidak dipakai objek lain


_kept: _Kept | None = None
_lock = Lock()


def _source(r: Results) -> tuple[Any, ...]:
    solved = r.solved
    return (tuple((key, id(s.forces)) for key, s in solved.items()), [s.model.combinations for s in solved.values()], tuple(r.layout.blocks),
            r.project.materials.strand)


def _needed(rules: RebarRules) -> tuple[Any, ...]:
    return tuple(getattr(rules, name) for name in NEEDED)


def state(r: Results) -> State:
    kept = _kept
    if kept is None or kept.source != _source(r):
        return "none"
    if kept.needed != _needed(r.project.rebar):
        return "old"
    return "ready" if kept.design.rules == r.project.rebar else "changed"


def latest(r: Results) -> RebarDesign | None:
    """Hasil dari kebutuhan yang masih berlaku; tulangan terpasangnya mungkin belum yang terbaru."""
    kept = _kept
    return kept.design if kept and state(r) in ("ready", "changed") else None


def obstacle(r: Results) -> str:
    """Sebab tulangannya tidak bisa dihitung sekarang; kosong bila bisa."""
    chosen = {key: [name for name, _ in picked_combinations(s.combined, r.project.rebar)] for key, s in r.solved.items()}
    if not any(chosen.values()):
        return ("Belum ada kombinasi yang bisa dipakai. Nyalakan beban layan atau gempa di halaman Pembebanan, atau pilih kombinasinya di "
                "tab Pengaturan.")
    loads = {key: r.combination_loads(key) for key in chosen}
    if not all(readable(loads[key][name], r.solved[key].forces) for key, names in chosen.items() for name in names):
        return ("Gaya gempa belum terbaca di hasil ini. Tekan Baca hasil di halaman Hasil Analisis bila modelnya masih ada di folder model, "
                "jalankan analisis lagi, atau matikan Kombinasi Ekstrem di tab Pengaturan.")
    return ""


def compute(r: Results, report: Report | None = None) -> RebarDesign:
    """Hitung semuanya untuk desain di ``r``."""
    global _kept
    rules, solved, source = r.project.rebar, r.solved, _source(r)
    if report:
        report("Membaca gaya setiap potongan", 0.0)
    cuts = [c for key, s in solved.items() for c in gather(key, s.model, s.forces, s.combined, r.layout.blocks, rules)]
    found = segments.compute(cuts, r.layout.blocks, rules, r.project.materials, report)
    with _lock:
        _kept = _Kept(source, _needed(rules), found, [s.forces for s in solved.values()])
    return found


def arrange(r: Results, report: Report | None = None) -> RebarDesign | None:
    """Cek lagi yang tulangannya berubah. ``None`` bila kebutuhannya sendiri harus dihitung ulang."""
    global _kept
    with _lock:                                   # satu per satu, supaya hasil yang lebih baru tidak tertimpa
        found, rules = latest(r), r.project.rebar
        if found is None or found.rules == rules:
            return found
        done = segments.arrange(found, rules, report)
        _kept = _kept._replace(design=done)
        return done
