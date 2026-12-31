"""Alat yang membaca tulangan box. Angkanya sama dengan di halaman Tulangan Box."""

from __future__ import annotations

from typing import Any

from bcat.mcp import catalog as k
from bcat.rebar.batch import ACROSS, ZONES
from bcat.rebar.detail import bars_text, explain, scope_note
from bcat.rebar.segments import CutResult, RebarDesign, Segment, top_need
from bcat.segmentation.issues import joined
from bcat.ui import rebar_store
from bcat.ui.claude.answer import Refused, issue_rows, rounded, short, solved, table
from bcat.ui.results import Results

_NOTATION = "D25-100 = satu batang D25 setiap 100 mm; 2D25-100 = dua batang diikat; 2 kaki D19-100 = sengkang, kaki per web."


def _found(r: Results) -> RebarDesign:
    """Hasil untuk desain dan pengaturan sekarang; sebabnya bila belum ada."""
    solved(r, "")
    state = rebar_store.state(r)
    if state in ("none", "old") and (why := rebar_store.obstacle(r)):
        raise Refused(f"{why} Pengaturannya: rebar.strength, rebar.extreme, dan rebar.targets.")
    found = rebar_store.arrange(r) if state in ("changed", "ready") else None
    if found is None:
        why = "Pengaturannya berubah sesudah tulangannya dihitung." if state == "old" else "Tulangannya belum dihitung."
        raise Refused(f"{why} Jalankan bcat_run rebar; biasanya sekitar satu menit, tanpa Civil NX.")
    if not found.cuts:
        raise Refused("Tidak ada potongan berongga yang dihitung.")
    return found


def _matching(found: RebarDesign, name: str) -> list[Segment]:
    wanted = name.strip().replace(" ", "_")
    rows = [s for s in found.segments if wanted in ("", s.name) or s.name.startswith(f"{wanted}_") or s.name.endswith(f"_{wanted}")]
    if not rows:
        raise Refused(f"Segmen {name} tidak ada. Yang ada: {', '.join(map(str, short([s.name for s in found.segments], 16)))}.")
    return rows


def _segments(r: Results, found: RebarDesign, a: k.Rebar) -> dict[str, Any]:
    rows = []
    for s in _matching(found, a.segment):
        if s.solid:
            rows.append((s.name, *["solid"] * len(ZONES), None, "", "", None))
            continue
        check, one = s.worst.worst
        rows.append((s.name, *(bars_text(z, s.bars.get(z)) for z in ZONES), check.ratio, check.name, one.force.name, s.worst.data.station))
    out: dict[str, Any] = {"cakupan": scope_note(), "penulisan": _NOTATION + " Solid berarti tidak dihitung."}
    names = {s.name.replace("_", " ") for s in _matching(found, a.segment)}
    if issues := [i for i in r.rebar_issues if i.where in names]:
        out["temuan"] = issue_rows(issues)
    if typed := {s.name: sorted(s.typed) for s in _matching(found, a.segment) if s.typed}:
        out["diisi_sendiri"] = typed
    return out | table(["segmen", *ZONES, "terpakai", "syarat", "kombinasi", "sta_m"], rows, a.limit)


def _cut(found: RebarDesign, a: k.Rebar) -> CutResult:
    cuts = [c for c in found.cuts if c.data.model == a.model]
    if a.segment:
        inside = {s.name for s in _matching(found, a.segment)}
        cuts = [c for c in cuts if c.data.segment in inside]
    if a.station is not None:
        cuts = [c for c in cuts if abs(c.data.station - a.station) < 0.005]
    if not cuts:
        known = sorted({c.data.station for c in found.cuts if c.data.model == a.model and (a.station is None or abs(c.data.station - a.station) < 8)})
        near = f" Stasiun yang ada di dekatnya: {', '.join(map(str, short(rounded(known))))}." if known else ""
        raise Refused(f"Tidak ada potongan berongga di tempat itu.{near}")
    return max(cuts, key=lambda c: c.worst[0].ratio)


def _explain(r: Results, found: RebarDesign, a: k.Rebar) -> dict[str, Any]:
    if a.station is None and not a.segment:
        raise Refused("Sebut segment, station, atau keduanya.")
    cut = _cut(found, a)
    d = cut.data
    one = cut.worst[1] if not a.load else next((c for c in cut.checked if c.force.name == a.load), None)
    if one is None:
        raise Refused(f"Kombinasi {a.load} tidak dipakai di sini. Yang terberat: "
                      f"{joined([c.force.name for c in sorted(cut.checked, key=lambda c: -c.worst.ratio)[:4]])}.")
    checks = sorted(one.checks, key=lambda c: -c.ratio)
    return {"cakupan": scope_note(), "potongan": {"segmen": d.segment, "sta_m": rounded(d.station), "elemen": d.element, "ujung": d.end, "model": d.model},
            "kombinasi": one.force.name, "gaya": {n: rounded(getattr(one.force, n), 1) for n in ("N", "V", "T", "M")},
            "tulangan": {z: bars_text(z, cut.bars.get(z)) for z in ZONES},
            "syarat": table(["nama", "pasal", "satuan", "perlu", "tersedia", "terpakai"],
                            [(c.name, c.clause, c.unit, c.demand, c.capacity, c.ratio) for c in checks]),
            "langkah": {title: [" ".join(filter(None, (s.name, "=", s.value, s.unit, f"[{s.formula}]" if s.formula else "", s.clause))) for s in steps]
                        for title, steps in explain(d, one.force, cut.bars, r.project.rebar, r.project.materials)}}


def _needs(r: Results, found: RebarDesign, a: k.Rebar) -> dict[str, Any]:
    names = {s.name for s in _matching(found, a.segment)}
    rows = []
    for cut in found.cuts:
        if cut.data.segment in names and cut.data.model == a.model and (a.station is None or abs(cut.data.station - a.station) < 0.005):
            needs = [top_need(cut, z) for z in ZONES]
            rows.append((cut.data.segment, cut.data.element, cut.data.end, cut.data.station,
                         *(rounded(n.amount * (1000 if z in ACROSS else 1), 0) if n else 0 for z, n in zip(ZONES, needs))))
    if not rows:
        raise Refused("Tidak ada potongan berongga di tempat itu.")
    return {"cakupan": scope_note(), "satuan": f"mm2; {', '.join(ACROSS)} dalam mm2 per m panjang jembatan, sengkang untuk satu kaki luar"} | table(
        ["segmen", "elemen", "ujung", "sta_m", *ZONES], rows, a.limit)


def rebar(r: Results, a: k.Rebar) -> dict[str, Any]:
    return {"segments": _segments, "needs": _needs, "explain": _explain}[a.show](r, _found(r), a)
