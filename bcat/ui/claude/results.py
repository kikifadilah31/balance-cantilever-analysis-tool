"""Alat yang membaca hasil analisis. Angkanya dihitung dengan fungsi yang sama seperti di halaman Hasil Analisis."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Any

import numpy as np

from bcat.analysis.along import WHOLE, LoadForces, envelope, first_stage, forces_along, loads_at, pick_combination, response_loads_at
from bcat.analysis.check import KINDS, Finding
from bcat.analysis.forces import COMPONENTS, ENDS, Loads
from bcat.analysis.foundation import GROUP, PIER_FORCES, Row, along_pier
from bcat.analysis.limits import STATES
from bcat.analysis.response import FORCES, LINK_FORCES, MOVES, Response
from bcat.fem.lookup import ModelMap
from bcat.mcp import catalog as k
from bcat.substructure.articulation import articulation
from bcat.ui.claude.answer import Refused, issue_rows, model_of, pier_index, places, rounded, solved, table
from bcat.ui.pages import pick
from bcat.ui.pages.forces import segment_ends
from bcat.ui.pages.reaction_details import bearing_summary
from bcat.ui.pages.reactions import Range, View, checked, loaded
from bcat.ui.pages.stress import limit_text, rank_of
from bcat.ui.results import CHECKS, Results

_FORCE_UNITS = {"N": "kN", "Vy": "kN", "Vz": "kN", "T": "kNm", "My": "kNm", "Mz": "kNm"}
_VERTICAL, _ALONG, _ACROSS = (LINK_FORCES.index(name) for name in ("vertical", "longitudinal", "transverse"))


# --- keadaan yang diminta ------------------------------------------------------------------------

def _shown(r: Results, key: str, load: str, group: str, early: bool, source: Loads | None = None, quakes: bool = True) -> tuple[pick.Shown, str]:
    """Kombinasi, load case, stage, atau selubung yang disebut, dan cara melihatnya di layar. ``quakes``: gempa boleh dipilih."""
    model, found = r.solved[key].model, pick.combinations(r, key, quakes)
    stages, cases = [s.name for s in model.stages], pick.case_names(r, key, quakes, source)
    state: dict[str, Any] = {"model": key, "kelompok": {}, "kombinasi": {}, "beban": {}, "stage": {}, "bagian": WHOLE, "awal": early}
    if group:
        if group not in found:
            raise Refused(f"Kelompok {group} tidak ada di model ini. Yang ada: {', '.join(found) or 'tidak ada kombinasi'}.")
        mode, state["kelompok"][key], state["kombinasi"][key] = "kombinasi", group, pick.ENVELOPE
    elif owner := next((g for g, names in found.items() if load in names), None):
        mode, state["kelompok"][key], state["kombinasi"][key] = "kombinasi", owner, load
    elif load in cases:
        mode, state["beban"][key] = "beban", load
    elif load in stages:
        mode, state["stage"][key] = "stage", {"stage": stages.index(load)}
    else:
        known = [*(n for names in found.values() for n in names), *cases, *stages]
        near = [n for n in known if load.lower() in n.lower()][:8]
        text = f"Kombinasi, load case, atau stage {load!r} tidak ada di model ini."
        if not quakes and load in pick.case_names(r, key, True, source):
            text = "Tegangan akibat gempa saja tidak dihitung, karena gaya terbesarnya tidak terjadi bersamaan."
        raise Refused(text + (f" Yang mirip: {', '.join(near)}." if near else f" Load case: {', '.join(cases)}. Kombinasi dan stage ada di "
                                                                                "bcat_loads dan bcat_stages."))
    shown = pick.current(r, state, mode, quakes, key, source)
    if isinstance(shown, str):
        raise Refused(shown)
    return shown, mode


def _load_rows(loads: Sequence[LoadForces], heads: Sequence[str], columns: Sequence[int]) -> dict[str, Any]:
    rows = [("construction stage" if x.staged else "load case", x.name, x.factor, *(float(x.forces[c]) for c in columns)) for x in loads]
    total = [sum(float(x.forces[c]) for x in loads) for c in columns]
    return table(["asal", "beban", "faktor", *heads], [*rows, ("", "Jumlah", None, *total)], digits=2)


def _elements(found: ModelMap, a: Any) -> set[int] | None:
    parts = places(found, a)
    if parts is None:
        return None
    if not (elements := {e for p in parts for e in p.elements}):
        raise Refused("Tempat itu tidak punya elemen.")
    return elements if a.element is None else {a.element}


def _segment(found: ModelMap, element: int) -> str:
    part = found.part(element)
    return part.title if part else "-"


# --- tegangan --------------------------------------------------------------------------------------

def _finding(r: Results, f: Finding) -> dict[str, Any]:
    out = {"MPa": round(f.value, 3), "batas_MPa": rounded(f.bound), "ok": f.ok, "sebab": f.cause, "di": _segment(r.model_map(f.model), f.element),
           "sta_m": round(f.station, 2), "elemen": f"{f.element} {f.end}", "titik": f.place}
    return out | ({"model": f.model} if f.model else {})


def _allowed(r: Results, a: k.Stresses, elements: Collection[int] | None) -> list[Finding]:
    """Model kantilever ikut bila modelnya tidak disebut, karena batas saat konstruksinya dicek di sana. Nomor elemen dek di semua
    model sama."""
    return [f for f in r.stresses.checked.findings if a.model in ("", f.model) and (elements is None or f.element in elements)
            and a.state in ("", f.state) and a.kind in ("", f.kind)]


def stresses(r: Results, a: k.Stresses) -> dict[str, Any]:
    found = solved(r, a.model)
    elements, checks = _elements(found, a), r.project.checks
    if a.load:
        shown, _ = _shown(r, a.model, a.load, "", a.before_creep, quakes=False)
        decks = r.deck_stresses(a.model)
        bending = [s for s in decks.bending(shown.picked, checks, a.model) if elements is None or s.finding.element in elements]
        web = [s for s in decks.web(shown.picked, checks, a.model) if elements is None or s.finding.element in elements]
        if not (bending or web):
            raise Refused("Belum ada dek di tempat itu pada keadaan ini, atau tempatnya bukan bagian dek.")
        out = {"keadaan": shown.name, "tentang": shown.about}
        if a.show == "explain":
            spots = web if a.kind == "principal" else bending
            if not spots:
                raise Refused("Bagian itu pejal, jadi principal di web tidak dicek.")
            return out | _explained(r, min((s.finding for s in spots), key=rank_of), shown.picked)
        principal = {(s.finding.element, s.finding.end): s for s in web}
        rows = []
        for s in bending:
            f, w = s.finding, principal.get((s.finding.element, s.finding.end))
            rows.append((_segment(found, f.element), f.element, f.end, f.station, *s.fibres, max(s.corners), min(s.corners), w and w.finding.value,
                         s.limits.tension, None if s.limits.compression is None else -s.limits.compression, w and w.finding.limit))
        if a.show == "summary":
            ends = {"tarik_terbesar": max(rows, key=lambda x: x[6]), "tekan_terbesar": min(rows, key=lambda x: x[7]),
                    "principal_terbesar": max((x for x in rows if x[8] is not None), key=lambda x: x[8], default=None)}
            at = {"tarik_terbesar": (6, 9), "tekan_terbesar": (7, 10), "principal_terbesar": (8, 11)}
            return out | {name: {"MPa": rounded(x[at[name][0]]), "batas_MPa": rounded(x[at[name][1]]), "di": x[0], "elemen": f"{x[1]} {x[2]}",
                                 "sta_m": rounded(x[3], 2)} for name, x in ends.items() if x}
        return out | table(["segmen", "elemen", "ujung", "sta_m", "serat_atas_MPa", "serat_bawah_MPa", "tarik_terbesar_MPa", "tekan_terbesar_MPa",
                            "principal_web_MPa", "batas_tarik_MPa", "batas_tekan_MPa", "batas_principal_MPa"], rows, a.limit)
    if r.stresses.failure:
        raise Refused(r.stresses.failure)
    kept = _allowed(r, a, elements)
    if not kept:
        raise Refused("Tidak ada tegangan yang dicek dengan saringan itu. Principal hanya dicek di web yang berongga, dan setiap keadaan punya "
                      "jenis tegangannya sendiri; lihat summary tanpa saringan.")
    if a.show == "explain":
        return _explained(r, min(kept, key=lambda f: f.reserve), None)
    if a.show == "values":
        rows = sorted(kept, key=lambda f: f.reserve)
        return {"catatan": "Diurutkan dari yang paling dekat dengan batasnya."} | table(
            ["keadaan", "jenis", "segmen", "elemen", "ujung", "sta_m", "MPa", "batas_MPa", "ok", "sebab"],
            [(STATES[f.state][0], KINDS[f.kind], _segment(r.model_map(f.model), f.element), f.element, f.end, f.station, f.value, f.bound, f.ok, f.cause)
             for f in rows], a.limit)
    out = []
    for state, (title, clause) in STATES.items():
        for kind, name in KINDS.items():
            here = [f for f in kept if (f.state, f.kind) == (state, kind)]
            if here:
                over = [f for f in here if not f.ok]
                out.append({"keadaan": title, "state": state, "jenis": name, "kind": kind} | _finding(r, min(here, key=lambda f: f.reserve))
                           | {"ujung_elemen_melewati_batas": f"{len(over)} dari {len(here)}", "pasal": f"AASHTO LRFD 2020 Ps. {clause}"})
    return {"catatan": "Tarik positif. Setiap baris adalah yang paling dekat dengan batasnya.", "tegangan": out}


def _explained(r: Results, f: Finding, picked: Any) -> dict[str, Any]:
    e = r.explain(f, picked)
    heads = [f"{name}_{_FORCE_UNITS[name]}" for name in COMPONENTS]
    rows = [("construction stage" if s.staged else "load case", s.name, s.factor, *map(float, s.forces), s.normal,
             *([s.shear] if e.shear else [])) for s in e.loads]
    total = ("", "Jumlah", None, *map(float, e.total), e.normal, *([sum(s.shear for s in e.loads)] if e.shear else []))
    p = e.section
    out = {"jenis": KINDS[f.kind], **_finding(r, f), "letak": e.place, "titik_xy_m": rounded([e.x, e.y]),
           "beban": table(["asal", "beban", "faktor", *heads, "sigma_MPa", *(["tau_MPa"] if e.shear else [])], [*rows, total]),
           "sumbangan_gaya_MPa": {name: rounded(part.stacked) for name, part in e.parts.items() if abs(part.stacked) > 1e-9},
           "penampang": {"A_m2": rounded(p.area, 4), "Iy_m4": rounded(p.iy, 4), "Iz_m4": rounded(p.iz, 4), "x0_m": rounded(p.x, 4), "y0_m": rounded(p.y, 4)}}
    if e.shear:
        w = e.shear
        out["geser_web"] = {"tebal_web_m": rounded(w.thickness), "diameter_ducting_m": rounded(w.ducts), "bagian_yang_mengurangi": rounded(w.share),
                            "tebal_dipakai_m": rounded(w.net), "tau_MPa": rounded(w.after_ducts), "principal_tanpa_ducting_MPa": rounded(f.without_ducts)}
    if f.limit is not None:
        out["batasnya"] = " ".join(limit_text(e, r.project.checks))
    return out


# --- gaya dalam ----------------------------------------------------------------------------------

def forces(r: Results, a: k.Forces) -> dict[str, Any]:
    if bool(a.load) == bool(a.envelope):
        raise Refused("Isi salah satu: load (satu kombinasi, load case, atau stage) atau envelope (S, K, E, F, atau A).")
    found = solved(r, a.model)
    elements = _elements(found, a)
    shown, _ = _shown(r, a.model, a.load, a.envelope, a.before_creep)
    model, data, combined = r.solved[a.model]
    c, picked = COMPONENTS.index(a.component), shown.picked
    if picked:
        values = forces_along(data, picked, first_stage(model, data))
        size = np.abs(values[..., c])
    else:
        low, high, least, most = envelope(model, data, shown.names, a.before_creep)
        size = np.maximum(np.abs(low[..., c]), np.abs(high[..., c]))
    if elements is None:
        ends = [x.at for x in segment_ends(r, data, size)]
    else:
        ends = [(i, j) for i, e in enumerate(data.elements) if e in elements for j in range(len(ENDS)) if not np.isnan(size[i, j])]
    if not ends:
        raise Refused("Belum ada dek di tempat itu pada keadaan ini, atau tempatnya bukan bagian dek.")

    def place(i: int, j: int) -> tuple[Any, ...]:
        return _segment(found, data.elements[i]), data.elements[i], ENDS[j], float(data.stations[i, j])
    unit = _FORCE_UNITS[a.component]
    out = {"keadaan": shown.name, "tentang": shown.about, "satuan": "kN dan kNm, sumbu dan tanda seperti tabel Beam Force di Civil NX"}
    if elements is None:
        out["catatan"] = f"Satu ujung elemen di setiap segmen, yang {a.component}-nya terbesar."
    if a.by_load:
        at = max(ends, key=lambda x: size[x])
        if picked is None:
            name = shown.names[int((most if abs(high[(*at, c)]) >= abs(low[(*at, c)]) else least)[(*at, c)])]
            basic = {x.nama: x.dasar for x in combined.result.kombinasi}
            picked, out["keadaan"] = pick_combination(model, data, name, basic.get(name, ""), combined.building, a.before_creep), name
        where = dict(zip(("segmen", "elemen", "ujung", "sta_m"), rounded(place(*at), 2)))
        return out | where | _load_rows(loads_at(data, picked.situation, *at), COMPONENTS, range(len(COMPONENTS)))
    if picked:
        return out | table(["segmen", "elemen", "ujung", "sta_m", *COMPONENTS], [(*place(*at), *map(float, values[at])) for at in ends], a.limit, 2)
    rows = [(*place(*at), float(low[(*at, c)]), shown.names[int(least[(*at, c)])], float(high[(*at, c)]), shown.names[int(most[(*at, c)])]) for at in ends]
    return out | table(["segmen", "elemen", "ujung", "sta_m", f"{a.component}_terkecil_{unit}", "kombinasi_terkecil", f"{a.component}_terbesar_{unit}",
                        "kombinasi_terbesar"], rows, a.limit, 2)


# --- reaksi dan gaya bearing -------------------------------------------------------------------------

def _response(r: Results) -> Response:
    solved(r, "")
    if (q := r.response) is None or q.loads is None:
        raise Refused("Hasil ini belum memuat reaksi per beban. Jalankan bcat_run read_results bila modelnya masih ada, atau bcat_run analyse.")
    return q


def _viewed(r: Results, q: Response, kind: str, check: str, load: str, early: bool, tendons: bool) -> tuple[pick.Shown, View]:
    """Seperti yang tampil di tab Reaksi perletakan, Gaya bearing, dan Perpindahan."""
    if load:
        shown, mode = _shown(r, "", load, "", early, q.loads)
        if mode == "stage":
            stage = [s.name for s in r.solved[""].model.stages].index(load)
            values = getattr(q, kind)[stage]
            return shown, View(shown.name, mode, Range(values, values), stage=stage)
        return shown, loaded(r, q, kind, shown, mode, early, tendons)
    if check != "P" and check not in pick.combinations(r, "", True):
        raise Refused(f"Tidak ada kombinasi {CHECKS[check]} di proyek ini.")
    shown = checked(r, q, kind, check, {"model": "", "beban": {}, "stage": {}, "bagian": WHOLE, "awal": early})
    if isinstance(shown, str):
        raise Refused(shown)
    return shown, loaded(r, q, kind, shown, "cek", early, tendons)


def _sides(view: View, i: int, columns: Sequence[int], digits: int = 1) -> list[tuple[str, list[Any]]]:
    """Nilai di satu tempat; untuk selubung terkecil dan terbesarnya, masing-masing dengan kombinasinya."""
    out = []
    for side, here, why in view.found.sides:
        cells = rounded([here[i, c] for c in columns], digits)
        out.append((side.lower(), cells if why is None else [None if v is None else [v, str(why[i, c])] for v, c in zip(cells, columns)]))
    return out


def reactions(r: Results, a: k.Reactions) -> dict[str, Any]:
    q = _response(r)
    if a.pier:
        pier_index(r.project, a.pier)
    if a.by_load and not (a.pier and (a.load or a.check == "P")):
        raise Refused("Uraian per beban perlu pier, dan load atau check P.")
    kind, early = "links" if a.what == "bearings" else "reactions", a.before_creep
    if a.what == "bearings" and not q.bearings:
        raise Refused("Semua pier di proyek ini menyatu dengan dek, jadi tidak ada bearing.")
    if a.what == "bearings" and not (a.check or a.load):
        return _bearing_summary(r, a)
    shown, view = _viewed(r, q, kind, a.check or "S", a.load, early, a.tendons)
    out = {"keadaan": shown.name, "tentang": shown.about}
    if not a.tendons:
        out["tendon"] = "Reaksi akibat tendon tidak diikutkan di bearing dan di pier yang memikulnya."
    if a.by_load:
        if view.mode == "stage":
            raise Refused("Uraian per beban belum ada untuk satu stage. Pakai load case construction stage, misalnya MS, PR, atau SH.")
        return out | {"uraian": _by_load(r, q, kind, shown, a)}
    if a.what == "bearings":
        rows = [(name, articulation(b), *([side] if side else []), *cells) for i, (name, (_, b)) in enumerate(zip(r.bearing_names, r.bearing_places))
                if not a.pier or name.startswith(f"{a.pier} ") for side, cells in _sides(view, i, (_VERTICAL, _ALONG, _ACROSS))]
        return out | {"catatan": "Sumbu bearing, kN. Vertikal: tarik positif, tekan negatif."} | table(
            ["bearing", "tipe", *(["nilai"] if shown.picked is None else []), "vertikal", "memanjang", "melintang"], rows)
    if a.what == "foundation":
        return out | _foundation(r, a, shown, view)
    supports = [(i, name) for i, name in enumerate(r.support_names) if not a.pier or name == f"Dasar {a.pier}"]
    rows = [(name, *([side] if side else []), *cells) for i, name in supports if not np.isnan(view.found.high[i]).all()
            for side, cells in _sides(view, i, range(len(FORCES)))]
    note = "Sumbu global, kN dan kNm. FZ positif ke atas." + (" Setiap angka selubung dicari sendiri, jadi keenamnya tidak terjadi bersamaan; untuk "
                                                             "gaya yang bersamaan pakai what=foundation." if shown.picked is None else "")
    return out | {"catatan": note} | table(["tumpuan", *(["nilai"] if shown.picked is None else []), *FORCES], rows)


def _by_load(r: Results, q: Response, kind: str, shown: pick.Shown, a: k.Reactions) -> dict[str, Any]:
    loose, s = None if a.tendons else r.through_bearings(kind), shown.picked.situation
    if kind == "links":
        spots = [(name, i) for i, name in enumerate(r.bearing_names) if name.startswith(f"{a.pier} ")]
        heads, columns = ("vertikal", "memanjang", "melintang"), (_VERTICAL, _ALONG, _ACROSS)
    else:
        spots = [(f"dasar {b.pier}, sumbu global", b.place) for b in r.pier_bases if b.pier == a.pier]
        heads, columns = FORCES, range(len(FORCES))
    if not spots:
        raise Refused(f"Tidak ada {'bearing' if kind == 'links' else 'tumpuan'} di {a.pier}.")
    return {name: _load_rows(response_loads_at(q.loads, kind, s, i, loose is None or not loose[i]), heads, columns) for name, i in spots}


def _foundation(r: Results, a: k.Reactions, shown: pick.Shown, view: View) -> dict[str, Any]:
    bases = [b for b in r.pier_bases if a.pier in ("", b.pier)]
    if shown.picked:
        rows = [Row(b, "", shown.name, along_pier(view.found.high[b.place], b.angle)) for b in bases]
    else:
        found = r.foundation(a.before_creep, a.tendons, {shown.name: shown.names})
        rows = found.rows(found.checks[-1], a.pier)
    single = shown.picked is not None
    return {"catatan": "Gaya di satu baris bekerja bersamaan. F_LONG searah stasiun naik, F_TRANS ke kiri, F_AXIAL ke atas; reaksi, kN dan kNm. "
            "GROUP = beban di atas tiang, yaitu kebalikan reaksi. Berat pilecap dan tanah di atasnya belum termasuk.",
            "sudut_sumbu_pier_dari_X_global": {b.pier: round(b.angle, 2) for b in bases}} | table(
        ["pier", *([] if single else ["yang_dicari"]), "kombinasi", *PIER_FORCES, *(f"GROUP_{name}" for name, *_ in GROUP)],
        [(x.base.pier, *([] if single else [x.case]), x.name, *map(float, x.forces), *x.group) for x in rows], digits=1)


def _bearing_summary(r: Results, a: k.Reactions) -> dict[str, Any]:
    loose, out = None if a.tendons else r.through_bearings("links"), {}
    for check in CHECKS:
        if (found := bearing_summary(r, check, a.before_creep, loose)) is None:
            continue
        rows = [(name, articulation(b), *(([rounded(v, 1), why] if why else rounded(v, 1)) for v, why in cells), pulled)
                for name, (_, b), (cells, pulled) in zip(r.bearing_names, r.bearing_places, found[1]) if not a.pier or name.startswith(f"{a.pier} ")]
        out[found[0]] = table(["bearing", "tipe", "tarik", "tekan", "memanjang", "melintang", "terangkat"], rows)
    return {"catatan": "kN, dengan kombinasinya. Tarik positif, tekan negatif; memanjang dan melintang nilai mutlak. Setiap angka dicari "
                       "sendiri-sendiri. Ekstrem memuat semua target gempa.", "rekap": out}


# --- perpindahan ----------------------------------------------------------------------------------------

def displacements(r: Results, a: k.Displacements) -> dict[str, Any]:
    q = _response(r)
    if not a.load and a.check in ("", "live"):
        found, issues = r.live_deflections, r.deflection_issues
        if found is None:
            raise Refused(" ".join(i.message for i in issues) or "Beban lalu lintas belum diisi, jadi belum ada lendutan yang bisa dicek.")
        rows = [(s.span, f"satu truk, dari {s.load}" if s.truck else s.load, s.value * 1000, s.station, s.length, s.limit * 1000, s.use * 100, s.ok,
                 s.lane * 1000, s.lane_load) for s in found.spans]
        out = {"catatan": f"Lendutan akibat beban hidup saja, positif ke bawah, terhadap L/{r.project.checks.live_deflection:g} dengan L di antara titik "
                          "belok. Yang dicek satu truk atau BTR saja; BTR + BGT hanya pembanding."}
        return out | table(["bentang", "beban", "lendutan_mm", "sta_m", "L_m", "batas_mm", "terpakai_%", "ok", "BTR+BGT_mm", "pola_BTR+BGT"], rows, digits=2
                           ) | ({"temuan": issue_rows(issues)} if issues else {})
    shown, view = _viewed(r, q, "movements", a.check, a.load, a.before_creep, True)
    station = {n.id: n.station for n in model_of(r, "").model.nodes}
    c, low, high = MOVES.index(a.direction), a.station_from, a.station_to
    rows = []
    for i, node in enumerate(q.nodes):
        at = station[node]
        if np.isnan(view.found.high[i, c]) or low is not None and at < low - 1e-6 or high is not None and at > high + 1e-6:
            continue
        rows.append((node, at, *(x for _, here, why in view.found.sides for x in (here[i, c] * 1000, *([] if why is None else [str(why[i, c])])))))
    if not rows:
        raise Refused("Belum ada dek di stasiun itu pada keadaan ini.")
    single = shown.picked is not None
    heads = [f"{a.direction}_mm"] if single else [f"{a.direction}_terkecil_mm", "kombinasi_terkecil", f"{a.direction}_terbesar_mm", "kombinasi_terbesar"]
    note = "Sumbu global. DZ negatif berarti turun." + ("" if view.mode == "beban" or not view.whole else " Dihitung sejak setiap segmen dipasang; lawan "
                                                      "lendut belum diperhitungkan.")
    ends = {"terkecil": min(rows, key=lambda x: x[2]), "terbesar": max(rows, key=lambda x: x[2 if single else 4])}
    return {"keadaan": shown.name, "tentang": shown.about, "catatan": note,
            "terkecil": rounded(ends["terkecil"][2], 2), "di_sta_terkecil": rounded(ends["terkecil"][1], 2),
            "terbesar": rounded(ends["terbesar"][2 if single else 4], 2), "di_sta_terbesar": rounded(ends["terbesar"][1], 2)} | table(
        ["node", "sta_m", *heads], rows, a.limit, 2)
