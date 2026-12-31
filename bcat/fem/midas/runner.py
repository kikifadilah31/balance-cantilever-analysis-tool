"""Satu analisis di Civil NX: tulis model baru, simpan dengan nama, jalankan, lalu baca gayanya. Atau baca lagi gaya dari model
yang sudah dianalisis."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread

import numpy as np

from bcat.analysis.forces import (ModelForces, combination_mark, deck_elements, deck_stations, fingerprint, spectrum_cases,
                                  static_cases)
from bcat.fem.midas import reopen, sender
from bcat.fem.midas.api_tables import api_tables
from bcat.fem.midas.client import CONNECT, Midas, MidasError, NoAnswer
from bcat.fem.midas.mct_writer import SectionFormat
from bcat.fem.midas.results import read_forces, read_spectra, stage_parts
from bcat.fem.model import BridgeModel

#: Lama tunggu analisis dan penyimpanan, detik.
ANALYSIS_TIMEOUT, SAVE_WAIT = 4 * 3600.0, 20.0
#: Jeda antara pertanyaan ke Civil NX bila jawabannya terputus saat analisis, detik.
RETRY = 10.0
#: Jeda membaca log selama analisis berjalan, detik.
WATCH = 2.0
#: Log yang diam selama ini berarti hitungannya mungkin sudah selesai, detik. Untuk analisis yang lebih dari 4 menit, server
#: MIDAS menghilangkan jawabannya tanpa memutus sambungan, jadi hasilnya ditanyakan sendiri.
QUIET, ASK_WAIT = 20.0, 30.0
#: Jawaban tanpa hasil berturut-turut yang berarti analisisnya gagal.
EMPTY = 3
#: Bagian batang kemajuan setiap langkah, menurut lamanya di proyek contoh.
_SHARE = {"count": (0.0, 0.05), "send": (0.05, 0.22), "check": (0.27, 0.14), "run": (0.42, 0.40), "read": (0.82, 0.18)}
_MARK = "PJCF"                    # keterangan proyek di Civil NX
_FAILED = re.compile(r"(?i)\b(fail|error|abort|cancel)")
_ERROR = re.compile(r"(?i)\b(error|fatal|singular)")
#: Peringatan di log Civil NX; model yang benar tidak punya satu pun.
_WARNING = re.compile(r"WARNING \[(\d+)\] : (.+)")
_SINGULAR, _DIVERGED = "4005", "4024"
_STAGE = re.compile(r"LABEL=\[(.+?)\(Step-")          # stage yang sedang dihitung
Report = Callable[[str, float], None]


def marked(api: Midas) -> str:
    """Tanda aplikasi ini di model yang terbuka; kosong bila bukan buatan :func:`analyse`."""
    text = str(api.db(_MARK).get("1", {}).get("COMMENT", ""))
    return text if text.startswith("bcat ") else ""


def analyse(api: Midas, model: BridgeModel, kind: SectionFormat, path: Path, mark: str, prepare: Callable[[], None],
            report: Report, written: Callable[[], None]) -> ModelForces:
    """Kirim ``model`` ke dokumen baru, simpan di ``path``, analisis, dan baca hasilnya.

    ``prepare`` mengosongkan Civil NX; dipanggil sesudah tabelnya dihitung. ``written`` dipanggil setiap kali ``path``
    mungkin berubah. ``mark`` ditulis di keterangan proyek, supaya model ini dikenali saat analisis berikutnya.
    """
    begin = time.monotonic()

    def step(name: str, verb: str) -> Callable[[str, int, int], None]:
        start, width = _SHARE[name]
        return lambda title, k, n: report(f"{verb} {title.lower()}", start + width * k / max(1, n))

    counted = step("count", "Menghitung")
    tables = api_tables(model, kind, lambda k, n: counted("penampang", k, n))
    prepare()
    sender.send(api, tables, step("send", "Mengirim"))
    if differences := sender.read_back(api, tables, step("check", "Membaca balik")):
        raise MidasError(f"Isi model yang dibaca balik tidak sama, jadi tidak dianalisis: {'; '.join(differences[:3])}.")
    api.put(_MARK, {"1": {"COMMENT": mark}})
    report("Menyimpan model", _SHARE["run"][0])
    try:
        _save_as(api, path)
        written()                                 # sudah tercatat bila programnya terhenti saat analisis berjalan
        report("Menganalisis di Civil NX", _SHARE["run"][0])
        warnings = _solve(api, model, path, step("run", "Menganalisis"))
    finally:
        written()
    found = _collect(api, model, kind, step("read", "Membaca"), warnings)
    return replace(found, seconds=round(time.monotonic() - begin, 1))


def _collect(api: Midas, model: BridgeModel, kind: SectionFormat, report: Callable[[str, int, int], None],
             warnings: tuple[str, ...] = ()) -> ModelForces:
    """Semua gaya dari model yang terbuka."""
    static, staged = read_forces(api, model, lambda k, n: report("gaya", k, n))
    cases = static_cases(model)
    try:
        static = np.concatenate((static, read_spectra(api, model)))
        cases += spectrum_cases(model)
    except NoAnswer:
        raise
    except MidasError as exc:                     # gempa hanya untuk digambar; gaya lain tetap dipakai
        warnings = (*warnings, f"Gaya gempa tidak terbaca, jadi kombinasi gempa belum bisa digambar. {exc}")
    deck = deck_elements(model)
    return ModelForces(design=fingerprint(model, kind), when=datetime.now().replace(microsecond=0), program=api.version(),
                       seconds=0.0, elements=tuple(e.id for e in deck), stations=deck_stations(model, deck), cases=tuple(cases),
                       static=static, parts=tuple(stage_parts(model)), stages=tuple(s.name for s in model.stages), staged=staged,
                       warnings=warnings, combinations=combination_mark(model))


# --- membaca lagi --------------------------------------------------------------------------------

def analysed(path: Path) -> datetime | None:
    """Kapan model di ``path`` dianalisis; kosong bila file analisisnya tidak ada lagi."""
    times = []
    for kind in ("Construction Stage", "Static Load"):
        try:
            times.append(path.with_name(f"{path.stem}_{kind}.nfxp").stat().st_mtime)
        except OSError:
            continue
    return datetime.fromtimestamp(max(times)).replace(microsecond=0) if times else None


def open_model(api: Midas, path: Path) -> None:
    """Buka satu model beserta hasilnya. Model yang tadi terbuka ditutup tanpa disimpan."""
    api.request("POST", "/doc/OPEN", str(path))
    if not sender.model_contents(api):
        raise MidasError(f"Civil NX tidak membuka {path}. Periksa apakah ada dialog yang menunggu jawaban di sana.")


def alike(contents: dict[str, int], model: BridgeModel) -> bool:
    """Model yang terbuka mungkin model ini; isinya masih perlu dicocokkan."""
    return bool(contents) and (contents.get("node"), contents.get("elemen"), contents.get("stage", 0)) == (
        len(model.nodes), len(model.elements), len(model.stages))


def reread(api: Midas, model: BridgeModel, kind: SectionFormat, copy: Path, report: Report,
           path: Path | None = None) -> tuple[ModelForces, bool]:
    """Gaya dari model yang terbuka tanpa menghitung ulang, dan apakah kombinasinya juga sama.

    Isi yang berbeda ditolak, karena tegangannya dihitung dari penampang dan tendon di desain. Kombinasi boleh berbeda: gaya
    setiap beban tidak berubah, dan faktornya dari desain. ``copy``: file sementara di komputer yang sama. ``path``: file model
    itu, bila diketahui; log analisisnya ikut diperiksa."""
    def step(verb: str, start: float, width: float) -> Callable[[str, int, int], None]:
        return lambda title, k, n: report(f"{verb} {title.lower()}", start + width * k / max(1, n))

    counted = step("Menghitung", 0.0, 0.1)
    tables = api_tables(model, kind, lambda k, n: counted("penampang", k, n))
    combinations = [t for t in tables if t.code.startswith("LCOM")]
    if found := reopen.differences(api, model, [t for t in tables if t not in combinations], copy, step("Mencocokkan", 0.1, 0.4)):
        raise MidasError(f"Isinya berbeda dari desain sekarang, jadi hasilnya tidak dibaca. {'; '.join(found[:3])}.")
    if not _has_results(api, model):
        raise MidasError("Model itu sama dengan desain, tetapi belum punya hasil analisis.")
    log = _log(path, 0.0) if path else []
    if why := _unusable(log):
        raise MidasError(f"Hasilnya tidak dipakai: {why}. Periksa tumpuan dan urutan stage.")
    same = not sender.read_back(api, combinations)
    found = _collect(api, model, kind, step("Membaca", 0.5, 0.5), _noted(log))
    return found if same else replace(found, combinations=""), same


def _save_as(api: Midas, path: Path) -> None:
    """Civil NX menimpa file lama tanpa bertanya, jadi izinnya diminta sebelum sampai di sini."""
    def stamp() -> tuple[int, int] | None:
        try:
            return path.stat().st_size, path.stat().st_mtime_ns
        except OSError:
            return None

    before = stamp()
    answer = api.request("POST", "/doc/SAVEAS", str(path))
    until = time.monotonic() + SAVE_WAIT
    while (now := stamp()) is None or now == before or now[0] == 0:
        if time.monotonic() > until:
            raise MidasError(f"Civil NX tidak menyimpan model di {path}{_reason(answer)}. Periksa apakah file itu sedang dibuka di "
                             "Civil NX lain, atau ada dialog yang menunggu jawaban.")
        time.sleep(0.2)


def _solve(api: Midas, model: BridgeModel, path: Path, report: Callable[[str, int, int], None]) -> tuple[str, ...]:
    """Jalankan analisis; mengembalikan peringatan di lognya.

    Kegagalan bisa dijawab dengan status sukses, dan struktur yang tidak stabil tetap dihitung. Karena itu pesan dan
    lognya ikut dibaca.
    """
    started = time.time()
    try:
        answer = _watched(lambda: api.request("POST", "/doc/ANAL", {}, timeout=ANALYSIS_TIMEOUT), api, model, path, started, report)
    except NoAnswer:
        _wait_for_results(api, model)
        answer = {}
    except MidasError as exc:
        _, refused, reason = str(exc).partition("/doc/ANAL: ")
        if not refused:
            raise
        answer = {"message": "failed", "warning": reason.removeprefix("[Error] ")}
    log = _log(path, started)
    if _FAILED.search(str(answer.get("message", ""))):
        lines = [line.rstrip(".") + "." for line in log if _ERROR.search(line) and "NORM" not in line.upper()][:3]
        raise MidasError(f"Analisis {path.stem} gagal di Civil NX{_reason(answer)}. "
                         + (f"Dari log analisisnya: {' '.join(lines)} " if lines else "")
                         + "Modelnya tersimpan dan masih terbuka; pesan lengkapnya ada di Message Window Civil NX.")
    if why := _unusable(log):
        raise MidasError(f"Analisis {path.stem} selesai, tetapi hasilnya tidak dipakai: {why}. Periksa tumpuan dan urutan stage. "
                         "Modelnya tersimpan dan masih terbuka.")
    return _noted(log)


def _noted(log: list[str]) -> tuple[str, ...]:
    """Peringatan lain di log analisisnya."""
    return tuple(dict.fromkeys(m[2].strip() for line in log if (m := _WARNING.match(line))))


def _watched(ask: Callable[[], dict], api: Midas, model: BridgeModel, path: Path, since: float,
             report: Callable[[str, int, int], None]) -> dict:
    """Jawaban ``ask``, sambil mengikuti log analisisnya. Bila jawabannya hilang, disimpulkan dari ada tidaknya hasil.

    Struktur yang tidak stabil membuat Civil NX menghitung jauh lebih lama, padahal hasilnya tidak bisa dipakai. Karena
    itu tidak ditunggu.
    """
    answers: SimpleQueue[dict | Exception] = SimpleQueue()

    def work() -> None:
        try:
            answers.put(ask())
        except Exception as exc:
            answers.put(exc)

    Thread(target=work, daemon=True).start()
    order = {s.name: k for k, s in enumerate(model.stages)}
    asked, empty = since, 0
    while True:
        try:
            answer = answers.get(timeout=WATCH)
        except Empty:
            log = _log(path, since)
            if why := _unusable(log):
                raise MidasError(f"Analisis {path.stem} tidak ditunggu sampai selesai: {why}. Periksa tumpuan dan urutan stage. Civil "
                                 "NX masih menghitung; hentikan dulu di sana sebelum menjalankan analisis lagi.") from None
            now = [order[m[1]] for line in log if (m := _STAGE.search(line)) and m[1] in order]
            if now:
                report(f"stage {max(now) + 1} dari {len(order)}", max(now), len(order))
            if time.time() - max(asked, _touched(path)) > QUIET:
                try:
                    if _has_results(api, model, ASK_WAIT):
                        return {}
                    empty += 1
                except NoAnswer:                  # masih menghitung
                    empty = 0
                if empty == EMPTY:
                    return {"message": "failed"}
                asked = time.time()
            continue
        if isinstance(answer, Exception):
            raise answer
        return answer


def _unusable(log: list[str]) -> str:
    """Sebab hasil analisis dengan log ini tidak bisa dipakai; kosong bila bisa."""
    found = [m.groups() for line in log if (m := _WARNING.match(line))]
    loose = list(dict.fromkeys(m[1] for number, text in found if number == _SINGULAR and (m := re.search(r"NODE (\d+)", text))))
    why = []
    if loose:
        more = f" dan {len(loose) - 3} node lain" if len(loose) > 3 else ""
        why.append(f"struktur tidak stabil di node {', '.join(loose[:3])}{more}, lalu ditahan sendiri oleh Civil NX")
    if any(number == _DIVERGED for number, _ in found):
        why.append("hitungannya tidak konvergen")
    return ", dan ".join(why)


def _reason(answer: dict) -> str:
    """Keterangan tambahan di jawaban Civil NX."""
    more = answer.get("warning") or answer.get("notice") or ""
    text = str(more.get("message", "") if isinstance(more, dict) else more).strip().rstrip(".")
    return f" ({text})" if text else ""


def _touched(path: Path) -> float:
    """Saat terakhir log analisis model ini bertambah."""
    times = [0.0]
    for file in path.parent.glob(f"{path.stem}_*.log"):
        try:
            times.append(file.stat().st_mtime)
        except OSError:
            continue
    return max(times)


def _log(path: Path, since: float) -> list[str]:
    """Baris log analisis model ini yang ditulis sejak ``since``, tanpa yang berulang."""
    out: list[str] = []
    for file in sorted(path.parent.glob(f"{path.stem}_*.log")):
        try:
            if file.stat().st_mtime >= since - 2:
                out += file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
    return list(dict.fromkeys(line.strip() for line in out))


def _has_results(api: Midas, model: BridgeModel, timeout: float | None = None) -> bool:
    """Hasilnya bisa dibaca. Selama menghitung, Civil NX tidak menjawab: :class:`NoAnswer`."""
    first = deck_elements(model)[0].id
    if model.stages:
        return bool(api.rows("BEAMFORCE", [first], ["Dead Load(CS)"], [model.stages[-1].name], timeout=timeout))
    return bool(api.rows("BEAMFORCE", [first], [f"{static_cases(model)[0]}(ST)"], timeout=timeout))


def _wait_for_results(api: Midas, model: BridgeModel) -> None:
    """Jawabannya terputus, tetapi Civil NX mungkin masih menganalisis. Tunggu sampai hasilnya bisa dibaca."""
    until = time.monotonic() + ANALYSIS_TIMEOUT
    while time.monotonic() < until:
        time.sleep(RETRY)
        try:
            found = _has_results(api, model)
        except NoAnswer:
            continue
        if found:
            return
        break                                     # sudah bisa menjawab, tetapi tanpa hasil
    raise MidasError(f"Sambungan ke Civil NX terputus saat analisis, dan hasilnya tidak ada. {CONNECT}")
