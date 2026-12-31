"""Alat yang mengubah desain. Hitungannya di utas lain, dan hasilnya dipakai sebagai satu langkah Undo."""

from __future__ import annotations

import re
from collections.abc import Callable, Container, Iterable
from typing import Any

from nicegui import run
from pydantic import ValidationError

from bcat.mcp import catalog as k
from bcat.precamber.geometry import code_name
from bcat.project import edit, fields
from bcat.project.messages import describe, first
from bcat.project.model import Bars, MainPier, Project
from bcat.rebar.batch import ZONES
from bcat.rebar.detail import bars_text
from bcat.rebar.gather import short_name
from bcat.rebar.segments import set_bars
from bcat.segmentation.issues import Issue, num
from bcat.tendon.plan import keep_stressing
from bcat.tendon.propose_bottom import use_bottom
from bcat.ui import iterating, rebar_store
from bcat.ui.civil import ACTIVITY, work
from bcat.ui.claude.answer import Refused, issue_rows, pier_index, rounded, short, span_index, table
from bcat.ui.claude.design import ROUTES
from bcat.ui.claude.screen import tell
from bcat.ui.iterating import BENCH
from bcat.ui.pages.iterate import changes as iteration_changes
from bcat.ui.results import Results
from bcat.ui.state import SESSION

#: Berapa kali perubahan dihitung ulang bila proyeknya diubah pengguna saat Claude menghitung.
TRIES = 3
_DEFAULT = "default"
_LOAD_GROUPS = {"wind": "Angin", "thermal": "Suhu", "seismic": "Gempa", "construction": "Beban konstruksi"}
#: Isian yang namanya bebas: satu untuk setiap pengecoran.
_EQUIPMENT = "precamber.equipment"
_USING = f"{iterating.OWNER}-pakai"

Found = dict[str, list[Issue]]
Built = tuple[Project, list[str]]


# --- pemakaian perubahan ---------------------------------------------------------------------------

def _issues(r: Results, skipped: Container[str]) -> Found:
    return {name: r.page_issues(page.route) for name, page in ROUTES.items() if name not in skipped}


def _unchecked(text: str, issues: list[Issue]) -> bool:
    """Halaman itu belum bisa diperiksa karena halaman sebelumnya masih salah, jadi temuannya hilang tanpa diperbaiki."""
    return any(t.startswith("Menunggu") for t in (text, *(i.message for i in issues)))


def _difference(old: Results, new: Results) -> dict[str, Any]:
    # Hasil Analisis memang kosong sesudah desainnya berubah, begitu juga precamber dan tulangan dari hasil itu.
    if rebar_store.state(new) == "changed":
        rebar_store.arrange(new)
    skipped = ["hasil", *(name for name, found in (("precamber", old.precamber and new.precamber), ("tulangan", old.rebar and new.rebar)) if not found)]
    before, after = _issues(old, skipped), _issues(new, skipped)
    now, then = new.status, old.status
    waiting = [name for name, found in after.items() if _unchecked(now[ROUTES[name].route].text, found)]
    fresh = dict.fromkeys(i for name in after if name not in waiting for i in after[name] if i not in before[name])
    gone = dict.fromkeys(i for name in before if name not in waiting for i in before[name] if i not in after[name])
    out: dict[str, Any] = {"temuan_baru": short(issue_rows(fresh)), "temuan_hilang": short(issue_rows(gone))}
    if waiting:
        out["belum_bisa_diperiksa"] = f"{', '.join(waiting)}: menunggu kesalahan di halaman lain diperbaiki"
    if moved := {name: f"{then[p.route].text} menjadi {now[p.route].text}" for name, p in ROUTES.items()
                 if name not in skipped and then[p.route].text != now[p.route].text}:
        out["status_halaman"] = moved
    if left := sum(i.level == "error" for found in after.values() for i in found):
        out["kesalahan_yang_ada"] = f"{left}, lihat bcat_issues"
    if new.reminder:
        out["hasil_analisis"] = new.reminder
    return out


def _brief(texts: list[str]) -> str:
    """Untuk pemberitahuan: tiga perubahan pertama, dan jumlah sisanya."""
    return "; ".join(map(fields.lower, texts[:3])) + (f"; dan {len(texts) - 3} lainnya" if len(texts) > 3 else "")


async def _apply(build: Callable[[Project, Results], Built]) -> dict[str, Any]:
    """Pakai desain dari ``build``. Bila pengguna mengubah proyeknya di tengah jalan, dihitung ulang dari yang terbaru."""
    generation = SESSION.generation
    for _ in range(TRIES):
        before, old = SESSION.project, SESSION.results

        def compute() -> tuple[Project, list[str], Results | None, dict[str, Any]]:
            new, texts = build(before, old)
            if new == before:
                return new, [], None, {}
            results = Results(new).prepared()
            return new, texts, results, _difference(old, results)
        new, texts, results, found = await run.io_bound(compute)
        if SESSION.generation != generation:
            raise Refused("Proyek lain baru saja dibuka di aplikasi, jadi tidak ada yang diubah. Baca bcat_status lagi.")
        if SESSION.project is not before:
            continue
        if results is None:
            return {"berubah": [], "pesan": "Isinya sudah seperti itu, jadi tidak ada yang berubah."}
        SESSION.adopt(new, results)
        tell(f"mengubah {_brief(texts)}")
        return {"berubah": texts} | found | {"undo": "bcat_undo membatalkan semua perubahan ini sekaligus"}
    raise Refused("Proyeknya terus berubah di layar pengguna, jadi tidak ada yang diubah. Coba lagi sebentar.")


# --- mengisi nilai ------------------------------------------------------------------------------------

def _place(data: Any, keys: Iterable[Any]) -> str:
    """Alamat isian yang salah, tanpa nama jenis yang disisipkan Pydantic di antaranya."""
    out = []
    for key in keys:
        try:
            data = data[key]
        except (KeyError, IndexError, TypeError):
            if isinstance(data, dict) and key in (data.get("kind"), data.get("role")):
                continue
        out.append(str(key))
    return ".".join(out)


def _refusal(exc: ValidationError, path: str, data: Any) -> Refused:
    """Penolakan dengan alamat isian yang salah, bukan hanya alamat yang diubah."""
    problem = exc.errors()[0]
    where = _place(data, problem["loc"])
    known = (more := problem.get("ctx", {})).get("expected") or more.get("expected_tags") or ""
    return Refused(" ".join(filter(None, (f"{path}: {describe(problem)}", known and f"Yang boleh: {known.replace(' or ', ', ')}.",
                                          where and not path.endswith(where) and f"Yang salah: {where}.", "Tidak ada yang diubah."))))


def _whole(value: Any) -> list[float] | None:
    ok = isinstance(value, list) and value and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)
    return [float(v) for v in value] if ok else None


def _special(p: Project, ch: k.Change) -> tuple[Callable[[Project], Any], Callable[[Project], str]] | None:
    """Perubahan yang di layar punya tombol sendiri karena isian lain harus ikut: yang dikerjakan, dan kalimatnya."""
    path, value = ch.path, ch.value
    if path == "midas" or path.startswith("midas."):
        raise Refused("Folder dan nama model Civil NX hanya diatur pengguna, di halaman Hasil Analisis.")
    if path == "spans" and ch.op == "set" and (lengths := _whole(value)):
        return lambda q: edit.build_from_spans(q, lengths), lambda q: f"Susunan bentang: menjadi {'; '.join(map(num, lengths))} m"
    if ch.op == "set" and (m := re.fullmatch(r"spans\.(\d+)\.length", path)):
        i = int(m[1])
        if i >= len(p.spans) or not isinstance(value, (int, float)) or isinstance(value, bool):
            raise Refused(f"{path} perlu nomor bentang yang ada dan panjang dalam m.")
        old = p.piers[i + 1].station - p.piers[i].station
        return lambda q: edit.set_span_length(q, i, float(value)), lambda q: f"Panjang S{i + 1:02d}: {num(old)} menjadi {num(value)} m"
    if ch.op == "set" and value == _DEFAULT:
        if path == "loads":
            return edit.start_loads, lambda q: "Beban layan: diisi nilai awal"
        if (group := path.removeprefix("loads.")) in _LOAD_GROUPS:
            return lambda q: edit.start_load_group(q, group), lambda q: f"{_LOAD_GROUPS[group]}: diisi nilai awal"
    if ch.op == "set" and (m := re.fullmatch(r"piers\.(\d+)\.kind", path)) and int(m[1]) < len(p.piers) and isinstance(p.piers[int(m[1])], MainPier):
        return lambda q: edit.set_pier_kind(q, int(m[1]), value), lambda q: fields.changed(p, q, path)
    if m := re.fullmatch(r"rebar\.bars\.(\w+)\.(\w+)", path):
        return _bars(p, m[1], m[2], None if ch.op == "remove" else value)
    if ch.op == "add" and path == "piers":
        return edit.add_main_pier, lambda q: f"Jumlah pier: {len(p.piers)} menjadi {len(q.piers)}, dan bentangnya ikut"
    if ch.op == "remove" and (m := re.fullmatch(r"piers\.(\d+)", path)):
        if int(m[1]) >= len(p.piers) or not isinstance(p.piers[int(m[1])], MainPier):
            raise Refused("Hanya pier utama yang bisa dihapus.")
        return lambda q: edit.remove_pier(q, int(m[1])), lambda q: f"{p.piers[int(m[1])].id}: dihapus, dan kedua bentangnya menjadi satu"
    return None


def _bars(p: Project, name: str, zone: str, value: Any) -> tuple[Callable[[Project], Any], Callable[[Project], str]]:
    """Tulangan terpasang satu bagian, juga di lengan pasangannya."""
    blocks = Results(p).layout.blocks
    if zone not in ZONES or name not in {short_name(b.name) for b in blocks}:
        raise Refused(f"rebar.bars.{name}.{zone} tidak ada. Bagiannya {', '.join(ZONES)}; nama segmennya ada di bcat_rebar, misalnya P02_DS_SG05.")
    try:
        bars = None if value is None else Bars.model_validate(value)
    except ValidationError as exc:
        raise _refusal(exc, f"rebar.bars.{name}.{zone}", value) from None
    return (lambda q: set_bars(q, blocks, name, zone, bars),
            lambda q: f"Tulangan {name.replace('_', ' ')}, {fields.lower(ZONES[zone])}: "
                      + (bars_text(zone, bars) if bars else "kembali ke usulan"))


def _put(data: dict[str, Any], ch: k.Change) -> None:
    """Perubahan di data mentah, supaya beberapa isian yang saling bergantung bisa diganti bersama."""
    keys = [key for key in ch.path.split(".") if key]
    if not keys:
        raise Refused("path tidak boleh kosong.")
    missing = Refused(f"Isian {ch.path} tidak ada. Baca {'.'.join(keys[:-1]) or 'path kosong'} dengan bcat_read untuk melihat isinya.")
    target: Any = data
    try:
        for key in keys[:-1]:
            target = target[int(key)] if isinstance(target, list) else target[key]
        if isinstance(target, list):
            last: Any = int(keys[-1])
            if last < 0 or last >= len(target) + (ch.op == "add"):
                raise missing
        elif isinstance(target, dict):
            last = keys[-1]
            free = ".".join(keys[:-1]) == _EQUIPMENT
            if last not in target and not (free and ch.op == "set"):
                raise missing
            if free and (ch.op == "remove" or ch.value is None):       # kosong = belum diisi
                target.pop(last, None)
                return
        else:
            raise missing
    except (KeyError, IndexError, ValueError, TypeError):
        raise missing from None
    if ch.op == "set":
        target[last] = ch.value
    elif ch.op == "remove":
        if not isinstance(target, list):
            raise Refused(f"{ch.path} bukan baris di dalam daftar. Untuk mengosongkannya pakai op set dengan value null.")
        target.pop(last)
    elif isinstance(target, list):
        target.insert(last, ch.value)
    elif isinstance(target[last], list):
        target[last] = [*target[last], ch.value]
    else:
        raise Refused(f"{ch.path} bukan daftar, jadi tidak bisa ditambah baris.")


def _sentence(before: Project, after: Project, ch: k.Change) -> str:
    if ch.op == "set":
        return fields.changed(before, after, ch.path)
    owner, path = (after, ch.path) if ch.op == "add" else (before, ch.path)
    if ch.op == "add" and isinstance(rows := fields.get(after, path), list):
        path = f"{path}.{len(rows) - 1}"
    return f"{fields.place(owner, path)[0]}: {'ditambah' if ch.op == 'add' else 'dihapus'}"


def edited(project: Project, changes: Iterable[k.Change]) -> Built:
    """Proyek sesudah semua perubahan, dan kalimat setiap perubahannya. Ditolak bila hasil akhirnya tidak sah."""
    now, data, texts = project, None, []
    waiting: list[tuple[int, k.Change]] = []      # belum sah sendiri, menunggu pasangannya
    problem: tuple[ValidationError, str, Any] | None = None
    for ch in changes:
        if special := _special(now, ch):
            if problem:
                raise _refusal(*problem)
            act, words = special
            copy, before = now.model_copy(deep=True), now
            try:
                act(copy)
                now = Project.model_validate(copy.model_dump())
            except ValidationError as exc:
                raise _refusal(exc, ch.path, copy.model_dump()) from None
            except ValueError as exc:
                raise Refused(f"{ch.path}: {exc}. Tidak ada yang diubah.") from None
            data = None
            if now != before:
                texts.append(words(now))
            continue
        data = now.model_dump() if data is None else data
        _put(data, ch)
        before = now
        try:
            now = Project.model_validate(data)
        except ValidationError as exc:
            problem = exc, ch.path, data
            waiting.append((len(texts), ch))
            texts.append("")
            continue
        problem = None
        for at, late in waiting:
            texts[at] = _sentence(before, now, late)
        waiting.clear()
        if now != before:
            texts.append(_sentence(before, now, ch))
        data = now.model_dump()
    if problem:
        raise _refusal(*problem)
    return now, texts


def _known_casts(project: Project, changes: Iterable[k.Change]) -> None:
    """Equipment deflection dengan kunci yang salah tidak akan dipakai, jadi ditolak."""
    given = {key for ch in changes if ch.path == _EQUIPMENT or ch.path.startswith(f"{_EQUIPMENT}.")
             for key in (ch.value if ch.path == _EQUIPMENT and isinstance(ch.value, dict) else [ch.path.rpartition(".")[2]])}
    if not (given := given & set(project.precamber.equipment)):
        return
    known = {code_name(b) for b in Results(project).layout.blocks if b.kind != "end"}              # tepi SGPT dicor bersama intinya
    if known and (wrong := sorted(given - known)):
        raise Refused(f"Tidak ada pengecoran {', '.join(wrong)}. Kuncinya ada di bcat_precamber setting, misalnya {min(known)}. Tidak ada yang diubah.")


def _edit(project: Project, changes: list[k.Change]) -> Built:
    out = edited(project, changes)
    _known_casts(out[0], changes)
    return out


async def change(a: k.Edit) -> dict[str, Any]:
    return await _apply(lambda p, _: _edit(p, a.changes))


# --- undo -----------------------------------------------------------------------------------------------

async def undo(a: k.Undo) -> dict[str, Any]:
    old, done = SESSION.results, 0
    before = SESSION.project
    while done < a.steps and (SESSION.can_redo if a.redo else SESSION.can_undo):
        (SESSION.redo if a.redo else SESSION.undo)()
        done += 1
    word = "mengulangi" if a.redo else "membatalkan"
    if not done:
        raise Refused(f"Tidak ada perubahan yang bisa di{'ulangi' if a.redo else 'batalkan'}.")
    now, results = SESSION.project, SESSION.results
    texts = await run.io_bound(_changed_fields, before, now)
    tell(f"{word} {done} perubahan" + (f": {_brief(texts)}" if texts else ""))
    return {"langkah": done, "berubah": short(texts)} | await run.io_bound(_difference, old, results)


def _changed_fields(before: Project, after: Project) -> list[str]:
    """Kalimat setiap isian yang berbeda; daftar yang jumlah barisnya berubah disebut sekali."""
    out: list[str] = []

    def walk(a: Any, b: Any, path: str) -> None:
        if a == b or len(out) > 40:
            return
        inside = f"{path}." if path else ""
        if isinstance(a, dict) and isinstance(b, dict) and a.keys() == b.keys():
            for key in a:
                walk(a[key], b[key], inside + key)
        elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b) and not (path in ("piers", "spans") and len(a) > 40):
            for i, (x, y) in enumerate(zip(a, b)):
                walk(x, y, f"{inside}{i}")
        else:
            out.append(fields.changed(before, after, path))
    walk(before.model_dump(exclude={"midas"}), after.model_dump(exclude={"midas"}), "")
    return out


# --- usulan ------------------------------------------------------------------------------------------------

def _numbered(count: int, option: int) -> int:
    """Urutan usulan yang diminta; 0 = yang pertama."""
    if option > count:
        raise Refused(f"Usulan nomor {option} tidak ada. Yang ada 1 sampai {count}.")
    return max(option - 1, 0)


def _segment_options(r: Results, a: k.Propose) -> tuple[dict[str, Any], Callable[[Project], None], str]:
    i = pier_index(r.project, a.pier, True)
    found, capacity = r.proposal(a.pier), r.project.traveller.capacity_kn
    if found.failure:
        raise Refused(found.failure)
    rows, now = [], tuple(round(v, 9) for v in r.project.piers[i].segments)
    for n, o in enumerate(found.options, 1):
        notes = [text for text, on in (("berat paling seragam", n == 1), ("ukuran panjang paling sedikit", o.simplest), ("dipakai sekarang", o.lengths == now)) if on]
        rows.append((n, list(o.lengths), min(o.weights), max(o.weights), o.spread * 100, f"SG{o.heaviest:02d}", o.max_ratio * 100, ", ".join(notes)))
    pick = found.options[_numbered(len(found.options), a.option)]
    about = {"pier": a.pier, "panjang_kantilever_m": rounded(r.available(a.pier)), "kapasitas_traveller_kN": rounded(capacity, 1)}
    return about | table(["nomor", "panjang_m", "berat_teringan_kN", "berat_terberat_kN", "selisih_%", "terberat", "kapasitas_%", "catatan"], rows, 12, 2), (
        lambda q: edit.set_segments(q.piers[i], pick.lengths)), f"Panjang segmen {a.pier}: usulan {_numbered(len(rows), a.option) + 1}, {len(pick.lengths)} segmen"


def _cantilever_options(r: Results, a: k.Propose) -> tuple[dict[str, Any], Callable[[Project], None], str]:
    i = pier_index(r.project, a.pier, True)
    found = r.tendon_proposal(a.pier)
    if found.chosen is None and not found.trials:
        raise Refused(found.failure)
    rows = []
    for n, t in enumerate(found.trials, 1):
        w = t.weakest
        note = "disarankan" if t is found.chosen else "" if t.fits else f"{', '.join(t.missing)} tidak mendapat tempat"
        rows.append((n, t.total, " ".join(map(str, t.pairs)), w and w.reserve, w and f"{w.name}, {w.stage}", t.weight, t.pitch, t.rows, note))
    pick = found.trials[a.option - 1] if 0 < a.option <= len(rows) else found.chosen
    if a.option > len(rows) or pick is None:
        raise Refused(f"Pilih option 1 sampai {len(rows)}." + (f" {found.failure}" if found.failure else ""))
    if a.use and not pick.fits:
        raise Refused(f"Usulan itu tidak bisa dipakai: {', '.join(pick.missing)} tidak mendapat tempat.")

    def put(q: Project) -> None:
        q.piers[i].cantilever = keep_stressing(q.piers[i].cantilever, pick.tendons)
    out = {"pier": a.pier, "tendon_per_web_sekarang": len(r.project.piers[i].cantilever), "target_M_kap/M": r.project.tendon_rules.reserve}
    if found.failure:
        out["catatan"] = found.failure
    return out | table(["nomor", "tendon_per_web", "per_web_di_SGPT_SG01_dst", "M_kap/M_terkecil", "letaknya", "berat_strand_t", "jarak_ducting_m", "baris",
                        "catatan"], rows, digits=2), put, f"Tendon kantilever {a.pier}: usulan {pick.total} tendon per web"


def _bottom_options(r: Results, a: k.Propose) -> tuple[dict[str, Any], Callable[[Project], None], str]:
    i = span_index(r.project, a.span)
    found, now = r.bottom_proposal(i), sum(t.slab == "bottom" for t in r.project.spans[i].tendons)
    if found.failure:
        raise Refused(f"{found.failure} Jumlahnya di spans.{i}.bottom_count, dan segmen angkur pertamanya di spans.{i}.bottom_first.")
    if a.option > 1:
        raise Refused("Hanya ada satu usulan tendon bawah untuk jumlah itu.")
    rows = [(f"B{n:02d}", t.start, t.end, t.y, t.z, t.anchor_y, t.anchor_z) for n, t in enumerate(found.tendons, 1)]
    count = len(rows)
    return {"bentang": a.span, "tendon_bawah_per_web_sekarang": now, "usulan_per_web": count, "jarak_ducting_m": rounded(found.pitch), "baris_ducting": found.rows} | table(
        ["tendon", "angkur_awal", "angkur_akhir", "y_m", "z_m", "y_angkur_m", "z_angkur_m"], rows), (
        lambda q: use_bottom(q, i, found.tendons)), f"Tendon bawah {a.span}: usulan {count} per web"


async def _iteration(a: k.Propose) -> dict[str, Any]:
    board = BENCH.board
    if board is None or board.proposal is None:
        raise Refused("Belum ada usulan iterasi. Jalankan bcat_run estimate, atau iterate.")
    if board.state == "old":
        raise Refused("Desainnya berubah sejak pencarian terakhir, jadi usulannya tidak berlaku lagi. Jalankan bcat_run estimate lagi.")
    texts = iteration_changes(board)
    out = {"perubahan": texts or ["tidak ada; nilai yang sekarang sudah yang terkecil"], "asal": "terbukti di Civil NX" if board.settled else
           "perkiraan, belum dibuktikan di Civil NX", "catatan": board.note or None}
    if board.state == "used":
        return out | {"pesan": "Usulan ini sudah dipakai di desain."}
    if not a.use or not texts:
        return out
    if ACTIVITY.owner:
        raise Refused(f"Pekerjaan lain masih berjalan: {ACTIVITY.shown}. Pantau dengan bcat_status.")
    if board.trouble:
        raise Refused(board.trouble)
    old = SESSION.results
    await work(_USING, lambda: True, lambda: iterating.use(board))
    messages = ACTIVITY.messages(_USING)
    if board.state != "used":
        raise Refused(" ".join(m.text for m in messages) or "Usulannya tidak bisa dipakai.")
    tell(f"mengubah {_brief(texts)}")
    return {"berubah": texts, "pesan": [m.text for m in messages]} | await run.io_bound(_difference, old, SESSION.results)


async def propose(a: k.Propose) -> dict[str, Any]:
    if a.what == "iteration":
        return await _iteration(a)
    make = {"segments": _segment_options, "cantilever": _cantilever_options, "bottom": _bottom_options}[a.what]
    if not a.use:
        r = SESSION.results
        out, _, _ = await run.io_bound(make, r, a)
        return out | {"pakai": "Panggil lagi dengan use=true dan option untuk memakainya."}

    def build(p: Project, r: Results) -> Built:
        _, put, text = make(r, a)
        copy = p.model_copy(deep=True)
        put(copy)
        try:
            return Project.model_validate(copy.model_dump()), [text]
        except ValidationError as exc:
            raise Refused(first(exc)) from None
    return await _apply(build)


