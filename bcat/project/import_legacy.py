"""Impor proyek generator lama: penampang, alinyemen, dan data strand.

Data yang tidak terbaca atau tidak dibawa dilaporkan satu per satu, tidak dibuang
diam-diam. Pembaca lama (:mod:`bcat.project.legacy`) membuang nilai rusak tanpa
memberi tahu, jadi hasilnya dibandingkan lagi dengan isi file aslinya.
"""

from __future__ import annotations

import json

from pydantic import ValidationError

from bcat.box.psc_1cell import WEB_BEHAVIORS, PSCBox1Cell
from bcat.box.section_model import MODEL_LEGACY, MODEL_PSC, psc_to_config
from bcat.project import legacy
from bcat.project.model import (DECK_END, Alignment, CantileverTendon, CrossfallPoint, HorizontalElement,
                                LegacySection, MainPier, Project, PscSection, SpanTendon, VerticalPoint,
                                segment_index, segment_name)

_NOT_CARRIED = {
    "parametric_data": "Variasi per stasiun: diganti profil per pier, isi ulang di Penampang.",
    "manual_input": "Tabel dan parabola variasi: diganti profil per pier, isi ulang di Penampang.",
    "tendon": "Letak tendon: impor file ini lagi di halaman Tendon setelah pier dan segmen diisi.",
    "ids": "Nomor awal node dan elemen: ditentukan saat model dibuat.",
    "groups": "Structure group: dibentuk dari nama segmen.",
    "cad": "Pengaturan CAD: belum bisa diimpor.",
}


def _lost(raw, clean, path: str = "") -> list[str]:
    """Nilai yang ada di file tetapi dibuang pembaca lama."""
    if isinstance(raw, dict) and isinstance(clean, dict):
        return [line for k, v in raw.items() if v is not None
                for line in (_lost(v, clean[str(k)], f"{path}{k}.") if str(k) in clean
                             else [f"{path}{k} = {v!r} tidak terbaca."])]
    if isinstance(raw, dict) or (isinstance(raw, list) and isinstance(clean, list) and len(raw) != len(clean)):
        return [f"{path.rstrip('.')}: sebagian isinya tidak terbaca."]
    return []


def _psc(data: dict, report: list[str]) -> PscSection:
    default = psc_to_config(PSCBox1Cell())
    dims = {}
    for key, value in data.items():
        if key not in default or (key == "web_behavior" and value not in WEB_BEHAVIORS):
            report.append(f"Penampang: {key} = {value!r} tidak dikenal.")
        else:
            dims[key] = value
    missing = [k for k in default if k not in dims and k != "web_behavior"]
    if missing:
        report.append(f"Penampang: {', '.join(missing)} tidak ada, dipakai nilai bawaan.")
    return PscSection(dims={**default, **dims})


def _legacy(data: dict, report: list[str]) -> LegacySection:
    good = {}
    for key, value in data.items():
        if legacy.safe_box_girder_params({key: value})[1]:
            report.append(f"Penampang: {key} = {value!r} tidak terbaca atau tidak dikenal.")
        else:
            good[key] = value
    return LegacySection(params=vars(legacy.safe_box_girder_params(good)[0]))


def _rows(kind, rows, build, report: list[str]) -> list:
    out = []
    for i, row in enumerate(rows, 1):
        try:
            out.append(build(row))
        except ValidationError as exc:
            e = exc.errors()[0]
            field = ".".join(map(str, e["loc"])) or "isi"
            report.append(f"{kind} baris {i} tidak terbaca ({field}: {e['msg']}).")
    return out


def import_legacy(src) -> tuple[Project, list[str]]:
    """``(proyek, laporan)`` dari isi file, objek file, atau dict proyek lama."""
    if hasattr(src, "read"):
        src = src.read()
    original = json.loads(src) if isinstance(src, (str, bytes, bytearray)) else src
    raw = legacy.loads(original)
    report = _lost(original, raw)
    project = Project()

    # --- penampang ---
    model = raw["section"].get("model", MODEL_LEGACY)
    if model == MODEL_PSC:
        project.section = _psc(raw["section"].get("psc") or {}, report)
    else:
        if model != MODEL_LEGACY:
            report.append(f"Penampang: model {model!r} tidak dikenal, dibaca sebagai parameter L1/S1/depth.")
        if isinstance(raw.get("base_params"), dict):
            project.section = _legacy(raw["base_params"], report)
        else:
            report.append("Penampang: tidak ada di file, dipakai nilai bawaan.")

    # --- alinyemen ---
    align = Alignment(start_station=0.0)
    segments, vpis = raw["alignment"].get("segments") or [], raw["vertical"].get("vpis") or []
    if raw["alignment"].get("enabled"):
        align.horizontal = _rows("Alinyemen horizontal", segments, lambda s: HorizontalElement(
            kind=s.get("linetype"), length=s.get("linelength"),
            radius_start=s.get("linerads") or 0.0, radius_end=s.get("linerade") or 0.0), report)
    elif segments:
        report.append("Alinyemen horizontal: tidak aktif di file lama, tidak diimpor.")
    if raw["vertical"].get("enabled"):
        align.vertical = _rows("Alinyemen vertikal", vpis, lambda v: VerticalPoint(
            station=v.get("station"), elevation=v.get("elevation"),
            curve_length=v.get("curve_length") or 0.0), report)
    elif vpis:
        report.append("Alinyemen vertikal: tidak aktif di file lama, tidak diimpor.")
    left, right = raw.get("gradient_left", 0.0), raw.get("gradient_right", 0.0)
    if left or right:
        align.crossfall = [CrossfallPoint(station=0.0, left=left, right=right)]
    project.alignment = align

    tendon, m = raw["tendon"], project.materials
    for path, value, target, name in (
            ("prestress.fpu", tendon["prestress"].get("fpu"), m.strand, "fpu"),
            ("prestress.jf", tendon["prestress"].get("jf"), m.strand, "jacking_ratio"),
            ("duct_diameter", tendon.get("duct_diameter"), m.tendon, "duct")):
        if value is not None:
            try:
                setattr(target, name, value)
            except ValidationError:
                report.append(f"tendon.{path} = {value!r} tidak terbaca.")

    for key, text in _NOT_CARRIED.items():
        value = raw.get(key)
        if key == "tendon":
            value = {k: v for k, v in value.items() if k not in ("prestress", "duct_diameter", "generator")} or value["generator"]
        if any(value.values()) if isinstance(value, dict) else value:
            report.append(text)
    return project, report


# --- letak tendon --------------------------------------------------------------------

def _shape(row: dict) -> dict:
    """Ducting dan angkur satu baris. Generator lama mengabaikan ``z`` angkur bila ``y``-nya sama."""
    y, anchor = abs(float(row["y_ducting"])), abs(float(row["y_blister"]))
    ends = {} if y == anchor else dict(anchor_y=anchor, anchor_z=abs(float(row["z_blister"])))
    return dict(y=y, z=abs(float(row["z_ducting"])), radius=float(row["radius"]), **ends)


def _span_rows(rows: list, slab: str, first_node: int, last_node: int, centers: list[int], offset: int,
               report: list[str]) -> list[tuple[int, SpanTendon]]:
    """Node ujung menjadi segmen, lewat jaraknya ke node as pier terdekat.

    ``offset`` = banyak elemen dari as pier ke ujung pier table; sesudah itu satu elemen satu segmen.
    """
    out = []
    for i, row in enumerate(rows, 1):
        try:
            kind, reach = row["kind"], int(row["reach"])
            nodes = (int(row["base_lo"]) - (0 if kind == "start" else reach),
                     int(row["base_hi"]) + (0 if kind == "end" else reach))
            ends = []
            for node, deck_end, pinned in ((nodes[0], first_node, kind == "start"), (nodes[1], last_node, kind == "end")):
                joint = min(abs(node - c) for c in centers) - offset
                if pinned and node == deck_end:
                    ends.append(DECK_END)
                elif joint >= 0:
                    ends.append(segment_name(joint + 1))
                else:
                    raise ValueError(f"node {node} tidak di ujung segmen")
            span = int(str(row["span"]).strip().upper().removeprefix("ST").removeprefix("S")) - 1
            out.append((span, SpanTendon(slab=slab, start=ends[0], end=ends[1], **_shape(row))))
        except (KeyError, TypeError, ValueError) as exc:
            report.append(f"Tendon bentang {'bawah' if slab == 'bottom' else 'atas'} baris {i} tidak terbaca "
                          f"({_reason(exc)}).")
    return out


def _reason(exc: Exception) -> str:
    if isinstance(exc, KeyError):
        return f"{exc.args[0]} tidak ada"
    return exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)


def import_tendons(project: Project, src) -> list[str]:
    """Ganti tendon ``project`` dengan yang ada di file generator lama; mengembalikan laporannya.

    Pier dan segmen harus sudah ada. Baris yang tidak terbaca dilewati dan dilaporkan.
    """
    raw = legacy.loads(json.loads(src) if isinstance(src, (str, bytes, bytearray)) else src)
    data, report = raw["tendon"]["generator"], []
    top = [r for r in data.get("top_rows") or [] if isinstance(r, dict)]
    centers = data.get("pier_centers") or []
    if not top or not centers:
        raise ValueError("file ini tidak berisi tendon balance cantilever")
    mains = [p for p in project.piers if isinstance(p, MainPier)]
    if len(mains) != len(centers):
        raise ValueError(f"file ini untuk {len(centers)} pier utama, proyek punya {len(mains)}")

    rows, offsets = [], []
    for i, row in enumerate(top, 1):
        try:
            tendon = CantileverTendon(segment=str(row["segment"]), **_shape(row))
            rows.append(tendon)
            offsets.append(int(row["half_width"]) - segment_index(tendon.segment))
        except (KeyError, TypeError, ValueError) as exc:
            report.append(f"Tendon kantilever baris {i} tidak terbaca ({_reason(exc)}).")
    if not rows:
        raise ValueError("tidak ada baris tendon kantilever yang terbaca")
    if len(set(offsets)) > 1:
        report.append("Jumlah elemen per segmen di file tidak seragam; periksa segmen angkur tendon bentang.")
    below, above = data.get("bottom_rows") or [], data.get("top_span_rows") or []
    lows = [int(r["base_lo"]) for r in (*below, *above) if isinstance(r, dict) and r.get("kind") == "start"]
    highs = [int(r["base_hi"]) for r in (*below, *above) if isinstance(r, dict) and r.get("kind") == "end"]
    ends = min(lows, default=0), max(highs, default=0)
    offset = max(set(offsets), key=offsets.count)
    spans = [pair for slab, part in (("bottom", below), ("top", above))
             for pair in _span_rows(part, slab, *ends, centers, offset, report)]

    for pier in mains:
        pier.cantilever = [r.model_copy() for r in rows]
    for i, span in enumerate(project.spans):
        span.tendons = [t for n, t in spans if n == i]
    lost = sorted({n + 1 for n, _ in spans if not 0 <= n < len(project.spans)})
    if lost:
        report.append(f"Bentang {', '.join(f'S{n:02d}' for n in lost)} tidak ada di proyek; tendonnya dilewati.")
    flat = sum(1 for r in (*top, *below, *above) if isinstance(r, dict) and "y_blister" in r
               and r.get("y_ducting") == r["y_blister"] and r.get("z_ducting") != r.get("z_blister"))
    if flat:
        report.append(f"{flat} baris punya kedalaman angkur yang tidak dipakai generator lama karena y-nya sama "
                      "dengan ducting. Tendonnya dibuat lurus, sama seperti hasil generator.")
    return report
