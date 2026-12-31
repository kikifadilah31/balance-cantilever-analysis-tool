"""Alat yang membaca desain: isian, segmen, tendon, stage, beban, dan peta modelnya."""

from __future__ import annotations

from typing import Any

from bcat.analysis import store
from bcat.analysis.tendon import WHEN
from bcat.fem.lookup import Part
from bcat.mcp import catalog as k
from bcat.project import fields
from bcat.project.model import MainPier
from bcat.stages.state import describe
from bcat.ui import shell
from bcat.ui.claude.answer import Refused, issue_rows, model_of, pier_index, places, rounded, short, span_index, table
from bcat.ui.pages.pick import load_names
from bcat.ui.results import Results
from bcat.ui.runs import default_name

#: Nama halaman di alat, dan alamatnya di aplikasi.
ROUTES = {page.route.strip("/") or "proyek": page for page in shell.PAGES}


def issues(r: Results, a: k.Issues) -> dict[str, Any]:
    out, status = {}, r.status
    for name, page in ROUTES.items():
        if a.page not in (None, name):
            continue
        found = r.page_issues(page.route)
        if found or a.page:
            out[name] = {"status": status[page.route].text, "temuan": issue_rows(found)}
    return {"halaman": out} if out else {"halaman": {}, "pesan": "Tidak ada temuan di semua halaman."}


def read(r: Results, a: k.Read) -> dict[str, Any]:
    try:
        return fields.read(r.project, a.path)
    except (LookupError, AttributeError, ValueError, TypeError):
        parent = a.path.rpartition(".")[0]
        raise Refused(f"Isian {a.path} tidak ada. Baca {parent or 'path kosong'} untuk melihat isinya.") from None


# --- segmen ----------------------------------------------------------------------------------

def segments(r: Results, a: k.Segments) -> dict[str, Any]:
    p, out = r.project, {}
    piers = [pier_index(p, a.pier, True)] if a.pier else [] if a.span else [i for i, x in enumerate(p.piers) if isinstance(x, MainPier)]
    spans = [span_index(p, a.span)] if a.span else [] if a.pier else range(len(p.spans))
    out["bentang_as_ke_as_m"] = {f"S{i + 1:02d}": round(y.station - x.station, 3) for i, (x, y) in enumerate(zip(p.piers, p.piers[1:]))}
    out["kapasitas_traveller_kN"] = rounded(p.traveller.capacity_kn, 1)
    for i in piers:
        pier = p.piers[i]
        rows = [(x.name, x.length, pier.station - pier.core_length / 2 - x.s1, pier.station - pier.core_length / 2 - x.s0,
                 pier.station + pier.core_length / 2 + x.s0, pier.station + pier.core_length / 2 + x.s1, x.volume, x.wet_weight,
                 None if x.capacity_ratio is None else x.capacity_ratio * 100) for x in r.arm(pier.id).rows]
        out[pier.id] = {"tipe": pier.kind, "as_m": pier.station, "inti_pier_table_m": pier.core_length} | table(
            ["segmen", "panjang_m", "kiri_dari_m", "kiri_sampai_m", "kanan_dari_m", "kanan_sampai_m", "volume_m3", "berat_basah_kN",
             "kapasitas_traveller_%"], rows, digits=2)
    for i in spans:
        rows = [(x.name, x.block.length, x.block.start, x.block.end, x.volume, x.wet_weight) for x in r.sgcw(i)]
        rows += [("SGCL", b.length, b.start, b.end, None, None) for b in r.layout.blocks if b.kind == "closure" and b.span == i]
        if rows:
            out[f"S{i + 1:02d}"] = table(["bagian", "panjang_m", "dari_m", "sampai_m", "volume_m3", "berat_basah_kN"], rows, digits=2)
    found = r.page_issues("/segmentasi")
    return out | ({"temuan": issue_rows(found)} if found else {})


# --- tendon ----------------------------------------------------------------------------------

def _tendon_list(r: Results, a: k.Tendons) -> dict[str, Any]:
    p, plan = r.project, r.tendons.tendons
    pier = p.piers[pier_index(p, a.pier)].id if a.pier else ""
    span = f"S{span_index(p, a.span) + 1:02d}" if a.span else ""
    stage = {t.name: t.stage for t in r.model_map().tendons} if r.analysable else {}
    parts = {t.name: [] for t in plan}
    if r.analysable:
        for x in r.model_map().parts:
            for name in x.tendons:
                parts.setdefault(name, []).append(x)
    rows = []
    for t in plan:
        if t.side != "L" or pier and not t.label.startswith(f"{pier} ") or span and not t.label.startswith(f"{span} "):
            continue
        ends = [x.segment for x in parts[t.name]]
        if a.segment and a.segment not in ends:
            continue
        names = [t.name, *(o.name for o in plan if o.label == t.label and o is not t)]
        rows.append((t.label, names, {"cantilever": "kantilever", "bottom": "bawah", "top": "atas"}[t.kind], ends, t.start, t.end, t.end - t.start,
                     abs(t.y), t.depth, abs(t.anchors[0][0]), t.anchors[0][1], t.radius, t.stressing, stage.get(t.name, "")))
    m = p.materials
    force = m.strand.area * m.tendon.strands * m.strand.fpu * m.strand.jacking_ratio / 1000
    return {"tipe": f"{m.tendon.name}, {m.tendon.strands} strand, gaya jacking {force:.0f} kN per tendon", "catatan":
            "Setiap baris sepasang tendon, kiri dan kanan. Letak dari as box, kedalaman dari muka pelatnya."} | table(
        ["tendon", "nama_di_model", "jenis", "diangkur_di", "angkur_dari_m", "angkur_sampai_m", "panjang_m", "y_ducting_m", "kedalaman_ducting_m",
         "y_angkur_m", "kedalaman_angkur_m", "radius_m", "ditarik_dari", "stage_penarikan"], rows, a.limit)


def _capacity(r: Results, a: k.Tendons) -> dict[str, Any]:
    p = r.project
    piers = [p.piers[pier_index(p, a.pier, True)]] if a.pier else r.main_piers
    out: dict[str, Any] = {"catatan": "M_kap/M di awal setiap segmen, dari tahap yang paling menentukan. Di bawah 1 berarti tidak cukup.",
                           "target": p.tendon_rules.reserve, "f_pe_per_f_pu": p.prestress.fpe_ratio}
    for pier in piers:
        found = r.capacity(pier.id)
        solved = {j.name: j for j in (r.strands[0].joints.get(pier.id, []) if r.strands[0] else [])}
        rows = [(j.name, j.passing, j.anchored, j.depth, j.stage, j.moment, j.capacity, j.reserve, j.top_tension.value, j.bottom_compression.value,
                 solved[j.name].found if j.name in solved else None) for j in found.joints if not a.segment or j.name == a.segment]
        out[pier.id] = table(["potongan", "tendon_lewat", "tendon_diangkur", "d_p_m", "tahap", "M_kNm", "M_kap_kNm", "M_kap/M", "tarik_atas_MPa",
                              "tekan_bawah_MPa", "M_kap/M_dengan_f_pe_analisis"], rows)
        if found.issues:
            out[pier.id]["temuan"] = issue_rows(found.issues)
    return out


def _tendon_stress(r: Results, a: k.Tendons) -> dict[str, Any]:
    found, trouble = r.strands
    if found is None or not found.findings:
        raise Refused(trouble[0].message if trouble else "Tegangan tendon belum ada untuk desain sekarang. Jalankan bcat_run analyse.")
    label = {t.name: t.label for t in r.tendons.tendons}
    start = [f"{x} " for x in (a.pier, a.span) if x]
    kept = [f for f in found.findings if (not start or any(label[f.tendon].startswith(s) for s in start))
            and (not a.segment or a.segment in label[f.tendon])]
    worst = {WHEN[w]: min((f for f in kept if f.when == w), key=lambda f: f.reserve, default=None) for w in WHEN}
    rows = sorted(kept, key=lambda f: f.reserve)
    return {"terdekat_dengan_batas": {title: {"tendon": f.tendon, "MPa": round(f.value, 1), "batas_MPa": round(f.limit, 1), "ok": f.ok}
                                      for title, f in worst.items() if f},
            **table(["tendon", "pasangan", "keadaan", "tegangan_MPa", "batas_MPa", "ok"],
                    [(f.tendon, label[f.tendon], WHEN[f.when], f.value, f.limit, f.ok) for f in rows], a.limit, 1)}


def tendons(r: Results, a: k.Tendons) -> dict[str, Any]:
    return {"list": _tendon_list, "capacity": _capacity, "stress": _tendon_stress}[a.show](r, a)


# --- stage -----------------------------------------------------------------------------------

def stages(r: Results, a: k.Stages) -> dict[str, Any]:
    found = model_of(r, a.model)
    if not found.stages:
        raise Refused("Model ini tidak punya construction stage.")
    if a.stage:
        s = next((x for x in found.stages if a.stage in (x.name, str(x.number))), None)
        if s is None:
            raise Refused(f"Stage {a.stage} tidak ada. Panggil tanpa stage untuk daftarnya.")
        return {"nomor": s.number, "stage": s.name, "mulai_hari": rounded(s.day), "lama_hari": rounded(s.duration),
                "pekerjaan": describe(r.project, found.events(s.number)) or "hanya waktu yang berjalan", "bagian": list(s.parts),
                "element_group_aktif": list(s.elements_on), "boundary_group_aktif": list(s.boundaries_on),
                "boundary_group_lepas": list(s.boundaries_off), "load_group_aktif": list(s.loads_on), "load_group_lepas": list(s.loads_off)}
    parts = places(found, _without_stage(a))
    wanted = None if parts is None else {name for p in parts for name in p.stages}
    rows = [(s.number, s.name, s.day, s.duration, describe(r.project, found.events(s.number)) or "-") for s in found.stages
            if wanted is None or s.name in wanted]
    return {"catatan": "Nomor mulai 0. Hari dihitung dari stage pertama di model."} | table(
        ["nomor", "stage", "mulai_hari", "lama_hari", "pekerjaan"], rows, a.limit)


def _without_stage(a: k.Stages) -> k.Map:
    return k.Map(pier=a.pier, span=a.span, segment=a.segment)


# --- beban -----------------------------------------------------------------------------------

def loads(r: Results, a: k.Loads) -> dict[str, Any]:
    found = model_of(r, a.model)
    names, model, text = load_names(found.model), found.model, a.name.lower()
    if a.show == "cases":
        rows = [(c.name, c.kind, names.get(c.name, "")) for c in model.load_cases]
        rows += [(c.name, "spectrum", names[c.name]) for c in (model.spectrum.cases if model.spectrum else ())]
        return table(["load_case", "jenis", "arti"], [x for x in rows if text in x[0].lower()], a.limit)
    combined = r.combined_in(a.model)
    if combined is None:
        raise Refused("Beban layan belum diisi, jadi belum ada kombinasi.")
    kept = [x for x in combined.listed if text in x.name.lower() and (x.group == a.group if a.group else x.group or text)]
    exact = [x for x in kept if x.name.lower() == text]
    if len(exact or kept) == 1:
        x = (exact or kept)[0]
        return {"kombinasi": x.name, "kelompok": combined.groups.get(x.group, "combo perantara"), "judul": x.title,
                **table(["asal", "beban", "faktor", "arti"], [(source, name, factor, names.get(name, "")) for (source, name), factor in
                                                              found.factors[x.name].items()], digits=4)}
    out = {"kelompok": {g: title for g, title in combined.groups.items()}}
    return out | table(["kombinasi", "kelompok", "judul"], [(x.name, x.group, x.title) for x in kept], a.limit)


# --- peta model --------------------------------------------------------------------------------

def _numbers(values: tuple[int, ...]) -> Any:
    """``1016`` atau ``"1022-1027"`` bila berurutan."""
    if len(values) > 2 and list(values) == list(range(values[0], values[-1] + 1)):
        return f"{values[0]}-{values[-1]}"
    return list(values)


def model_file(r: Results, key: str) -> dict[str, Any]:
    """Nama file satu model, dan hubungannya dengan desain sekarang."""
    here = r.project.midas
    out: dict[str, Any] = {"model": r.analysable[key][0], "kunci": key, "file": store.model_path(here.folder, here.name or default_name(), key).name}
    try:
        analysis = r.analysis
    except store.StoreError as exc:
        return out | {"hasil": str(exc)}
    done = analysis.models.get(key) if analysis else None
    if done is None:
        return out | {"hasil": "belum dianalisis dari bcat"}
    behind = r.behind.get(key)
    out["dianalisis"] = f"{done.when:%Y-%m-%d %H:%M}"
    out["hasil"] = {None: "masih sama dengan desain sekarang", "design": "DARI DESAIN LAMA: nomor dan gayanya bisa berbeda dari desain sekarang. Kirim "
                    "dan analisis lagi sebelum membandingkan", "combinations": "sama dengan desain sekarang, tetapi kombinasi di Civil NX masih yang "
                    "lama"}[behind]
    return out


def _part(p: Part) -> dict[str, Any]:
    out = {"bagian": p.title, "group": p.group, "elemen": _numbers(p.elements), "node": _numbers(p.nodes), "penampang": _numbers(p.sections)}
    if p.start is not None:
        out["sta_m"] = rounded([p.start, p.end])
    if p.stages:
        out["stage"] = list(p.stages)
    if p.tendons:
        out["tendon_diangkur"] = short(p.tendons)
    return out


def model_map(r: Results, a: k.Map) -> dict[str, Any]:
    found = model_of(r, a.model)
    if a.stage and a.stage not in {s.name for s in found.stages}:
        raise Refused(f"Stage {a.stage} tidak ada di model ini. Lihat bcat_stages.")
    if a.tendon and a.tendon not in {t.name for t in found.tendons}:
        raise Refused(f"Tendon {a.tendon} tidak ada di model ini. Lihat nama_di_model di bcat_tendons.")
    parts, out = places(found, a), {"file": model_file(r, a.model)}
    if parts is None:                             # seluruh model, satu baris per bagian
        m = found.model
        out["isi"] = {"node": len(m.nodes), "elemen": len(m.elements), "stage": len(m.stages), "tendon": len(m.tendons),
                      "load_case": len(m.load_cases), "kombinasi": len(m.combinations)}
        return out | table(["bagian", "group", "elemen", "node", "sta_m"], [
            (p.title, p.group, _numbers(p.elements), _numbers(p.nodes), None if p.start is None else [p.start, p.end]) for p in found.parts], a.limit)
    out["bagian"] = [_part(p) for p in parts[:a.limit]]
    if len(parts) > a.limit:
        out["dipotong"] = f"{a.limit} dari {len(parts)} bagian."
    if a.tendon:
        t = next(t for t in found.tendons if t.name == a.tendon)
        out["tendon"] = {"tendon": t.title, "load_group": t.group, "angkur_m": rounded([t.start, t.end]), "elemen": _numbers(t.elements),
                         "stage_penarikan": t.stage}
    return out
