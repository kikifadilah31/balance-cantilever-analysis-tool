"""Membaca hasil analisis dari Civil NX: gaya elemen dek, tegangan di potongan penentu, tendon, reaksi, dan perpindahan."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from itertools import product

import numpy as np

from bcat.analysis.forces import ENDS, PRESTRESS, Control, deck_elements, spectrum_cases, static_cases
from bcat.analysis.check import opened_stage
from bcat.analysis.response import (FORCES, KINDS, MOVES, LoadShares, Response, TendonStress, boundary_stages, deck_nodes, first_stages,
                                    lasting_supports, support_nodes)
from bcat.fem.midas.client import Midas, MidasError
from bcat.fem.model import BridgeModel

#: Gaya di tabel BEAMFORCE menurut urutan ``COMPONENTS``.
_COLUMNS = ("Axial", "Shear-y", "Shear-z", "Torsion", "Moment-y", "Moment-z")
#: Bagian hasil construction stage selain beban pelaksanaan. Jumlah semuanya = "Summation" di Civil NX; rangkak dan susut
#: primer hanya regangan, tanpa gaya.
_PARTS = ("Dead Load", PRESTRESS, "Tendon Secondary", "Creep Secondary", "Shrinkage Secondary")
SUM = "Summation"
#: Baris paling banyak dalam satu permintaan.
CHUNK_ROWS = 15_000
#: Selisih terbesar antara jumlah bagian dan "Summation", kN atau kNm per satuan gaya terbesar.
_TOLERANCE = 1e-4
Report = Callable[[int, int], None]


def stage_parts(model: BridgeModel) -> list[str]:
    """Bagian hasil construction stage yang gayanya dijumlahkan, termasuk traveller, beton basah, dan MA."""
    return [_PARTS[0], *(c.name for c in model.load_cases if c.separate), *_PARTS[1:]]


def _pieces(names: Sequence[str], rows_each: int) -> Iterator[Sequence[str]]:
    size = max(1, CHUNK_ROWS // max(1, rows_each))
    yield from (names[k:k + size] for k in range(0, len(names), size))


def read_forces(api: Midas, model: BridgeModel, report: Report | None = None) -> tuple[np.ndarray, np.ndarray]:
    """``static`` dan ``staged`` seperti di :class:`~bcat.analysis.forces.ModelForces`. Hasil yang tidak lengkap ditolak."""
    elements = [e.id for e in deck_elements(model)]
    cases, parts, stages = static_cases(model), stage_parts(model), [s.name for s in model.stages]
    place = {(e, end): (i, k) for i, e in enumerate(elements) for k, end in enumerate(ENDS)}
    per_case = len(place)
    static = np.full((len(cases), len(elements), len(ENDS), len(_COLUMNS)), np.nan)
    staged = np.full((len(parts) + 1, len(stages), *static.shape[1:]), np.nan)
    asked = [(None, names) for names in _pieces(cases, per_case)]
    asked += [(part, names) for part, names in product((*parts, SUM), _pieces(stages, per_case))] if stages else []
    rank = {name: k for k, name in enumerate(cases)}, {name: k for k, name in enumerate(stages)}

    for k, (part, names) in enumerate(asked):
        if report:
            report(k, len(asked))
        rows = (api.rows("BEAMFORCE", elements, [f"{part}(CS)"], names) if part else
                api.rows("BEAMFORCE", elements, [f"{name}(ST)" for name in names]))
        target = static if part is None else staged[(*parts, SUM).index(part)]
        try:
            for row in rows:
                i, end = place[int(row["Elem"]), str(row["Part"])[0]]
                target[rank[part is not None][row["Stage" if part else "Load"]], i, end] = [float(row[c]) for c in _COLUMNS]
        except (KeyError, ValueError) as exc:
            raise MidasError(f"Tabel gaya dari Civil NX tidak dikenali ({type(exc).__name__}: {exc}).") from None
        chosen = [rank[part is not None][name] for name in names]
        if np.isnan(target[chosen]).any():
            missing = next(name for name, n in zip(names, chosen) if np.isnan(target[n]).any())
            what = f"{part} di stage {missing}" if part else missing
            raise MidasError(f"Hasil analisis di Civil NX tidak lengkap: gaya {what} tidak ada. Jalankan analisis lagi.")
    staged, total = staged[:-1], staged[-1]
    if stages and (gap := np.abs(staged.sum(axis=0) - total).max()) > _TOLERANCE * max(1.0, np.abs(staged).max()):
        raise MidasError(f"Jumlah bagian construction stage berbeda {gap:.1f} kN atau kNm dari {SUM} di Civil NX, jadi hasilnya "
                         "tidak dipakai.")
    return static, staged


def read_spectra(api: Midas, model: BridgeModel) -> np.ndarray:
    """``[gempa, elemen, ujung, gaya]``. Gabungan ragamnya, dengan tanda dari ragam yang dominan di arah itu."""
    elements, cases = [e.id for e in deck_elements(model)], spectrum_cases(model)
    place = {(e, end): (i, k) for i, e in enumerate(elements) for k, end in enumerate(ENDS)}
    out = np.full((len(cases), len(elements), len(ENDS), len(_COLUMNS)), np.nan)
    try:
        for row in api.rows("BEAMFORCE", elements, [f"{name}(RS)" for name in cases]) if cases else ():
            i, end = place[int(row["Elem"]), str(row["Part"])[0]]
            out[cases.index(row["Load"].removesuffix("(RS)")), i, end] = [float(row[c]) for c in _COLUMNS]
    except (KeyError, ValueError) as exc:
        raise MidasError(f"Tabel gaya gempa dari Civil NX tidak dikenali ({type(exc).__name__}: {exc}).") from None
    if np.isnan(out).any():
        raise MidasError("Hasil respons spektranya tidak ada atau tidak lengkap.")
    return out


# --- tabel tegangan ---------------------------------------------------------------------------

_CORNERS, _POINTS = 4, 10         # titik 1-4 di sudut box, 5-10 di web: atas, tengah, bawah, masing-masing kiri lalu kanan


def read_controls(api: Midas, model: BridgeModel, wanted: Sequence[Control], report: Report | None = None) -> tuple[Control, ...]:
    """Isi tegangan ``wanted`` dari tabel Beam Stresses (PSC). Yang tidak ada di tabelnya dilewati."""
    combinations = {c.name for c in model.combinations}
    asked: dict[str, list[Control]] = {}
    for c in wanted:
        asked.setdefault(c.cause, []).append(c)
    out = []
    for k, (cause, controls) in enumerate(asked.items()):
        if report:
            report(k, len(asked))
        elements = sorted({c.element for c in controls})
        rows = (api.rows("BEAMSTRESSPSC", elements, [f"{cause}(CB)"]) if cause in combinations else
                api.rows("BEAMSTRESSPSC", elements, [f"{SUM}(CS)"], [cause]))
        try:
            found = {(int(r["Elem"]), str(r["Part"])[0], str(r["SectionPosition"])): (r["Sig-xx(Summation)"], r["Sig-Ps(Max)"]) for r in rows}
            for c in controls:
                values = [found.get((c.element, c.end, f"Pos-{n}")) for n in range(1, _POINTS + 1)]
                if None not in values[:_CORNERS]:
                    web = values[_CORNERS:]
                    out.append(replace(c, normal=tuple(float(v[0]) / 1000 for v in values[:_CORNERS]),
                                       principal=() if None in web else tuple(float(v[1]) / 1000 for v in web)))
        except (KeyError, ValueError) as exc:
            raise MidasError(f"Tabel tegangan dari Civil NX tidak dikenali ({type(exc).__name__}: {exc}).") from None
    return tuple(out)


# --- tendon, reaksi, dan perpindahan ---------------------------------------------------------------

#: Satu tabel untuk semua tendon. Tabel rugi-rugi per tendon tidak dipakai: tanpa nama tendon Civil NX berhenti menjawab
#: belasan menit, dan satu per satu terlalu lama.
_TENDON_TABLE = "TNDN_STRS_LIMIT_CHECK"
_TENDON_COLUMNS = ("Tendon Stress/f_p1", "Tendon Stress/f_p2", "Tendon Stress/f_pe")
_LINK_COLUMNS = _COLUMNS          # gaya di sumbu lokal link: aksial = tegak, y = melintang, z = memanjang


#: Di tabel perpindahan, Civil NX mencatat prategang, rangkak, dan susut di bagian primernya. Kombinasi Kuat hanya memuat bagian
#: sekundernya, dan tabel kombinasi Civil NX karena itu tidak memuat perpindahan rangkak dan susut.
_MOVED = {"Tendon Secondary": PRESTRESS, "Creep Secondary": "Creep Primary", "Shrinkage Secondary": "Shrinkage Primary"}


def _incomplete(what: str) -> MidasError:
    return MidasError(f"Hasil analisis di Civil NX tidak lengkap: {what} tidak ada. Jalankan analisis lagi.")


def read_tendons(api: Midas, model: BridgeModel) -> tuple[TendonStress, ...]:
    """Tegangan setiap tendon menurut urutan di model."""
    if not model.tendons:
        return ()
    try:
        found = {str(r["Tendon"]): [float(r[c]) / 1000 for c in _TENDON_COLUMNS] for r in api.rows(_TENDON_TABLE)}
    except (KeyError, ValueError) as exc:
        raise MidasError(f"Tabel tendon dari Civil NX tidak dikenali ({type(exc).__name__}: {exc}).") from None
    if missing := [t.name for t in model.tendons if t.name not in found]:
        raise _incomplete(f"tegangan tendon {missing[0]}")
    return tuple(TendonStress(t.name, *found[t.name]) for t in model.tendons)


def _tables(supports: Sequence[int], bearings: Sequence[int], nodes: Sequence[int]
            ) -> list[tuple[str, Sequence[int], Sequence[int], tuple[str, ...]]]:
    """Nama tabel, nomor yang diminta, node di barisnya, dan kolomnya, menurut urutan ``KINDS``. Nomor link bearing mengikuti
    urutannya saat dikirim."""
    return [("REACTIONG", supports, supports, FORCES), ("ELASTICLINK", list(range(1, len(bearings) + 1)), bearings, _LINK_COLUMNS),
            ("DISPLACEMENTG", nodes, nodes, MOVES)]


def read_loads(api: Midas, model: BridgeModel, response: Response, cases: Sequence[str]) -> LoadShares:
    """Reaksi, gaya bearing, dan perpindahan per beban. ``cases``: load case yang gayanya terbaca, termasuk gempa.

    Jumlah bagian construction stage harus sama dengan ``response``."""
    stages, quakes = [s.name for s in model.stages], set(spectrum_cases(model))
    chosen = tuple(sorted({opened_stage(model), len(stages) - 1})) if stages else ()
    names, parts = [stages[k] for k in chosen], stage_parts(model) if stages else []
    called = [f"{c}({'RS' if c in quakes else 'ST'})" for c in cases]
    staged, static = {}, {}
    for kind, (table, keys, places, columns) in zip(KINDS, _tables(response.supports, response.bearings, response.nodes)):
        at, source = {node: i for i, node in enumerate(places)}, {p: p for p in parts}
        a, b = np.full((len(chosen), len(parts), len(places), 6), np.nan), np.full((len(cases), len(places), 6), np.nan)
        if kind == "movements" and parts:
            source = {_MOVED.get(p, p): p for p in parts if p != PRESTRESS}
            a[:, parts.index(PRESTRESS)] = 0.0
        try:
            for piece in _pieces([f"{p}(CS)" for p in source], 2 * len(keys) * len(chosen)) if keys else ():
                for row in api.rows(table, keys, piece, names):
                    if (i := at.get(int(row["Node"]))) is not None:
                        part = source[row["Load"].removesuffix("(CS)")]
                        a[names.index(row["Stage"]), parts.index(part), i] = [float(row[c]) for c in columns]
            for piece in _pieces(called, 2 * len(keys)) if keys else ():
                for row in api.rows(table, keys, piece):
                    if (i := at.get(int(row["Node"]))) is not None:
                        b[cases.index(row["Load"].partition("(")[0]), i] = [float(row[c]) for c in columns]
        except (KeyError, ValueError) as exc:
            raise MidasError(f"Tabel {table} per beban dari Civil NX tidak dikenali ({type(exc).__name__}: {exc}).") from None
        whole = getattr(response, kind)
        for k, stage in enumerate(chosen):
            idle = np.isnan(whole[stage]).any(axis=-1)
            a[k][:, idle] = np.nan
            if np.isnan(a[k][:, ~idle]).any():
                raise _incomplete(f"tabel {table} per beban di stage {names[k]}")
            floor = 1e-3 if kind == "movements" else 1.0
            if (~idle).any() and (np.abs(a[k].sum(axis=0) - whole[stage])[~idle].max()
                                  > _TOLERANCE * max(floor, np.abs(a[k][:, ~idle]).max())):
                raise MidasError(f"Jumlah tabel {table} per beban di stage {names[k]} berbeda dari {SUM} di Civil NX, jadi tidak dipakai.")
        if stages:
            b[:, idle] = np.nan
            if np.isnan(b[:, ~idle]).any():
                raise _incomplete(f"tabel {table} per load case")
        staged[kind], static[kind] = a, b
    return LoadShares(chosen, tuple(parts), tuple(cases), staged, static)


def read_response(api: Midas, model: BridgeModel, report: Report | None = None) -> Response:
    """Tegangan tendon, reaksi, gaya bearing, dan perpindahan di akhir setiap stage."""
    stages = [s.name for s in model.stages]
    rank = {name: k for k, name in enumerate(stages)}
    supports, bearings, nodes = support_nodes(model), [b.bottom for b in model.bearings], deck_nodes(model)
    jobs = _tables(supports, bearings, nodes)
    asked = [(k, part) for k, (_, keys, *_) in enumerate(jobs) if keys for part in _pieces(stages, len(keys))]
    tables = [np.full((len(stages), len(places), 6), np.nan) for _, _, places, _ in jobs]

    tendons = read_tendons(api, model)
    for n, (k, part) in enumerate(asked):
        if report:
            report(n, len(asked))
        name, keys, places, columns = jobs[k]
        at = {node: i for i, node in enumerate(places)}
        try:
            for row in api.rows(name, keys, [f"{SUM}(CS)"], part):
                if (i := at.get(int(row["Node"]))) is not None:          # link punya dua baris, satu per node
                    tables[k][rank[row["Stage"]], i] = [float(row[c]) for c in columns]
        except (KeyError, ValueError) as exc:
            raise MidasError(f"Tabel {name} dari Civil NX tidak dikenali ({type(exc).__name__}: {exc}).") from None

    reactions, links, movements = tables
    if stages:
        if missing := [n for i, n in enumerate(supports) if n in lasting_supports(model) and np.isnan(reactions[-1, i]).any()]:
            raise _incomplete(f"reaksi di node {missing[0]}")
        first, active, never = first_stages(model), boundary_stages(model), np.zeros(len(stages), dtype=bool)
        for i, b in enumerate(model.bearings):
            on = active.get(b.group, never)
            if np.isnan(links[on, i]).any():
                raise _incomplete(f"gaya bearing di node {b.bottom}")
            links[~on, i] = np.nan                # Civil NX menulis nol selama bearingnya belum terpasang
        for i, n in enumerate(nodes):
            if np.isnan(movements[first[n]:, i]).any():
                raise _incomplete(f"perpindahan node {n}")
            movements[:first[n], i] = np.nan      # Civil NX menulis nol sebelum nodenya ada
    return Response(tendons, tuple(supports), tuple(bearings), tuple(nodes), reactions, links, movements)
