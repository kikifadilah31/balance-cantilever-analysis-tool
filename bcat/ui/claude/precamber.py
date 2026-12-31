"""Alat yang membaca precamber. Angkanya sama dengan di halaman Precamber."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from bcat.mcp import catalog as k
from bcat.precamber.export.scope import forms_of, precamber_of, scale, table_of
from bcat.precamber.geometry import AXIS, PRECAMBER, SETTING, Precamber
from bcat.segmentation.issues import Issue
from bcat.ui.claude.answer import Refused, issue_rows, pier_index, rounded, solved, table
from bcat.ui.results import Results

_ENDS = ("kiri", "as", "kanan")


def _mm(values: Iterable[float]) -> list[float | None]:
    return rounded([1000 * v for v in values], 1)


def _found(r: Results) -> Precamber:
    """Hasil precamber untuk desain sekarang; sebabnya bila belum ada."""
    solved(r, "")
    if (x := r.precamber) is not None:
        return x
    if r.precamber_issues:
        raise Refused(" ".join(i.message for i in r.precamber_issues))
    if not r.solved[""].model.stages:
        raise Refused("Model ini tidak punya construction stage, jadi precamber-nya tidak bisa dihitung.")
    raise Refused("Hasil ini belum memuat perpindahan. Jalankan bcat_run read_results bila modelnya masih ada, atau bcat_run analyse.")


def _of(segment: str, name: str) -> bool:
    """SGCW memuat semua segmen SGCW."""
    return segment in ("", name) or segment == "SGCW" and name.startswith("SGCW")


def _notes(r: Results, where: Callable[[Issue], bool]) -> dict[str, Any]:
    found = [i for i in r.precamber_issues if where(i)]
    return {"temuan": issue_rows(found)} if found else {}


def _rows(r: Results, x: Precamber, a: k.Precamber) -> list[int]:
    pier = pier_index(r.project, a.pier, True) if a.pier else None
    rows = [i for i, j in enumerate(x.joints) if pier in (None, j.pier) and _of(a.segment, j.segment)]
    if not rows:
        raise Refused(f"Tidak ada joint {' '.join(filter(None, (a.pier, a.segment)))}. Segmen kantilever disebut bersama pier, SGCW tanpa pier. Kedua "
                      "ujung closure adalah joint lengannya; lihat show closure atau setting.")
    return rows


def _place(r: Results, x: Precamber, i: int) -> tuple[Any, ...]:
    j = x.joints[i]
    name = j.segment if j.pier is None else f"{r.project.piers[j.pier].id} {j.segment}"
    return j.node, name, rounded(j.station), rounded(j.local)


_PLACE = ("node", "segmen", "sta_m", "sta_lokal_m")


# --- isi ----------------------------------------------------------------------------------------

def _joints(r: Results, x: Precamber, a: k.Precamber) -> dict[str, Any]:
    rows, (_, unit, digits) = _rows(r, x, a), scale(a.component)
    found = precamber_of(x, a.component)
    out: dict[str, Any] = {"batas_mm": rounded(1000 * r.project.precamber.largest, 1)}
    if a.component != "DZ":
        return {"catatan": "Sumbu global, sama dengan Civil NX. DX hanya informasi."} | table(
            [*_PLACE, f"{a.component}_{unit}"], [(*_place(r, x, i), rounded(found[i], digits)) for i in rows], a.limit)
    out["catatan"] = ("Set-out = elevasi rencana + precamber, yaitu muka dek sesudah segmennya dicor. Precamber positif: dek dibuat lebih tinggi. "
                      "Kiri dan kanan adalah tepi dek bila melihat ke stasiun naik.")
    return out | table([*_PLACE, "precamber_mm", "elevasi_rencana_as_m", *(f"setout_{p}_m" for p in _ENDS)],
                       [(*_place(r, x, i), rounded(found[i], digits), x.deck.plan[i, AXIS], *x.setout[i]) for i in rows], a.limit
                       ) | _notes(r, lambda i: i.where == PRECAMBER)


def _setting(r: Results, x: Precamber, a: k.Precamber) -> dict[str, Any]:
    pier, names = pier_index(r.project, a.pier, True) if a.pier else None, x.tables.stages
    kept = [s for s in x.settings if pier in (None, s.cast.pier) and _of(a.segment, s.cast.key.rpartition("_")[2])]
    if not kept:
        raise Refused("Tidak ada pengecoran di tempat itu. Segmen kantilever dan SGPT disebut bersama pier; closure (SGCL) dan SGCW tanpa pier.")
    rows = [(s.cast.key, s.cast.title, s.where, names[s.cast.placed], names[s.cast.poured], rounded(s.cast.weight, 1), s.station,
             *_mm([(s.setout - s.plan)[AXIS], s.sag[AXIS]]), None if s.equipment is None else rounded(1000 * s.equipment, 1), *_mm(s.above), *s.form)
            for s in kept]
    return {"catatan": "Form sebelum dicor = set-out - DZ kantilever - equipment deflection; turun = negatif. Equipment deflection kosong berarti belum "
                       "diisi dan dihitung 0; isiannya precamber.equipment.<kunci> di bcat_edit, dalam m."} | table(
        ["kunci", "yang_dicor", "tempat", "stage_form_disetel", "stage_dicor", "berat_kN", "sta_m", "precamber_mm", "dz_kantilever_mm",
         "equipment_deflection_mm", *(f"form_di_atas_rencana_{p}_mm" for p in _ENDS), *(f"elevasi_form_{p}_m" for p in _ENDS)], rows, a.limit
        ) | _notes(r, lambda i: i.where == SETTING)


def _tables(r: Results, x: Precamber, a: k.Precamber) -> dict[str, Any]:
    if not (a.stage or a.pier or a.segment):
        raise Refused("Sebut stage untuk semua joint di satu stage, atau pier atau segmen untuk semua stage-nya.")
    rows, names, (_, unit, digits) = _rows(r, x, a), x.tables.stages, scale(a.component)
    values, last = rounded(table_of(x, a.table, a.component), digits), rounded(precamber_of(x, a.component), digits)
    forms = rounded(forms_of(x), 1) if (a.table, a.component) == ("target", "DZ") else None
    out: dict[str, Any] = {"satuan": f"{a.component} dalam {unit}, terhadap elevasi rencana" if a.table == "target" and a.component == "DZ" else
                           f"{a.component} dalam {unit}", "catatan": {
        "current": "Lendutan yang terjadi di stage itu saja.",
        "accumulated": "Jumlah lendutan sejak setiap joint dipasang, dari stage yang ikut precamber.",
        "target": "Precamber + accumulated: letak yang diharapkan di akhir stage itu."}[a.table] + " Kosong berarti jointnya belum dipasang."}
    if gone := [n for n, on in zip(names, x.tables.included) if not on]:
        out["stage_tidak_ikut_precamber"] = gone
    if a.stage:
        at = next((i for i, n in enumerate(names) if a.stage in (n, str(i))), None)
        if at is None:
            raise Refused(f"Stage {a.stage} tidak ada. Daftarnya di bcat_stages.")
        extra = [] if forms is None else ["form_mm"]
        return out | ({"form": "Letak ujung form traveller: sebelum dicor di stage TRV, sesudah dicor di stage WCT."} if extra else {}) | {
            "stage": names[at]} | table([*_PLACE, f"{a.table}_{unit}", *extra, f"precamber_{unit}"], [
                (*_place(r, x, i), values[at][i], *([forms[at][i]] if extra else []), last[i]) for i in rows], a.limit)
    stages = [s for s in range(len(names)) if any(values[s][i] is not None for i in rows)]
    return out | {"joint": table(_PLACE, [_place(r, x, i) for i in rows])} | table(
        ["stage", *(str(x.joints[i].node) for i in rows)], [(names[s], *(values[s][i] for i in rows)) for s in stages], a.limit) | {
            "precamber": [last[i] for i in rows]}


def _closure(r: Results, x: Precamber, a: k.Precamber) -> dict[str, Any]:
    if not x.closures:
        raise Refused("Jembatan ini tidak punya closure.")
    names, limit = x.tables.stages, r.project.precamber.closure_gap
    rows = [(g.cast.title, names[g.cast.poured], *_mm(g.ends[:, AXIS]), *_mm(g.before), *_mm(g.after), g.largest <= limit + 1e-9) for g in x.closures]
    return {"catatan": "Ujung kanan dikurangi ujung kiri, terhadap elevasi rencana. Berat closure ikut menurunkan ujung lengan, jadi yang tertinggal "
                       "saat betonnya mengeras adalah selisih selama beton basah bekerja. ok menurut selisih itu.",
            "batas_mm": rounded(1000 * limit, 1)} | table(
        ["closure", "stage_beton_basah", "ujung_kiri_sebelum_mm", "ujung_kanan_sebelum_mm", *(f"selisih_sebelum_dicor_{p}_mm" for p in _ENDS),
         *(f"selisih_beton_basah_{p}_mm" for p in _ENDS), "ok"], rows) | _notes(r, lambda i: i.where not in (PRECAMBER, SETTING))


def precamber(r: Results, a: k.Precamber) -> dict[str, Any]:
    return {"joints": _joints, "setting": _setting, "table": _tables, "closure": _closure}[a.show](r, _found(r), a)
