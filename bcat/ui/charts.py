"""Opsi grafik ECharts sebagai fungsi murni."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, NamedTuple

from bcat.segmentation.check import SegmentRow
from bcat.segmentation.issues import num
from bcat.sni.loads.spektrum import ParameterSpektrum
from bcat.tendon.capacity import Joint

LIGHT = {"ink": "#1b2330", "muted": "#586174", "grid": "#e2e6ed", "one": "#257de0", "two": "#f47230",
         "three": "#00b894", "over": "#dc3c3d", "surface": "#ffffff"}
DARK = {"ink": "#e8ecf3", "muted": "#a4aec0", "grid": "#2d3545", "one": "#338ced", "two": "#e76624",
        "three": "#00a888", "over": "#ff7b7b", "surface": "#1e2430"}

_ID = "Number(v).toLocaleString('id-ID', {maximumFractionDigits: %d})"


def _format(digits: int, unit: str = "") -> str:
    return f"(v) => {_ID % digits} + '{unit}'"


def _axis(name: str, theme: dict[str, str], **more: Any) -> dict[str, Any]:
    return {"type": "value", "name": name, "nameTextStyle": {"color": theme["muted"]},
            "axisLabel": {"color": theme["muted"], ":formatter": _format(3)},
            "axisLine": {"lineStyle": {"color": theme["muted"]}},
            "splitLine": {"lineStyle": {"color": theme["grid"]}}, **more}


def _frame(theme: dict[str, str], **more: Any) -> dict[str, Any]:
    return {"backgroundColor": "transparent", "animation": False,
            "textStyle": {"color": theme["ink"], "fontFamily": "Inter, Roboto, sans-serif"}, **more}


def _tooltip(theme: dict[str, str], **more: Any) -> dict[str, Any]:
    return {"backgroundColor": theme["surface"], "borderColor": theme["grid"], "textStyle": {"color": theme["ink"]},
            **more}


def _lines(series: Sequence[tuple[str, str, str, list[list[float]]]], theme: dict[str, str]) -> dict[str, Any]:
    """Momen di setiap sambungan, satu sumbu. Isi ``series``: (nama, warna, bentuk titik, data)."""
    return _frame(
        theme,
        legend={"top": 0, "right": 0, "textStyle": {"color": theme["ink"]}},
        grid={"left": 78, "right": 24, "top": 44, "bottom": 46},
        tooltip=_tooltip(theme, trigger="axis", **{":valueFormatter": _format(0, " kNm")}),
        xAxis=_axis("Jarak dari muka inti pier table (m)", theme, nameLocation="middle", nameGap=28, min=0),
        yAxis=_axis("kNm", theme, min=0),
        series=[{"name": name, "type": "line", "data": data, "symbol": symbol, "symbolSize": 8,
                 "lineStyle": {"width": 2, "color": theme[color]}, "color": theme[color],
                 "itemStyle": {"color": theme[color], "borderColor": theme["surface"], "borderWidth": 1}}
                for name, color, symbol, data in series if data])


def moment_chart(rows: Sequence[SegmentRow], dark: bool = False) -> dict[str, Any]:
    """Momen kantilever di setiap sambungan, tanpa tendon."""
    return _lines([("Berat sendiri + traveller", "one", "circle", [[r.s0, r.moment] for r in rows]),
                   ("Berat sendiri", "three", "rect", [[r.s0, r.own] for r in rows]),
                   ("Beton basah", "two", "triangle", [[r.s0, r.wet] for r in rows if r.wet is not None])],
                  DARK if dark else LIGHT)


def capacity_chart(rows: Sequence[SegmentRow], joints: Sequence[Joint], dark: bool = False) -> dict[str, Any]:
    """Momen dan M_kap di setiap sambungan, pada tahap yang cadangannya paling kecil."""
    return _lines([("Momen", "one", "circle", [[r.s0, j.moment] for r, j in zip(rows, joints)]),
                   ("M_kap", "two", "diamond", [[r.s0, j.capacity] for r, j in zip(rows, joints)])],
                  DARK if dark else LIGHT)


def weight_chart(rows: Sequence[SegmentRow], capacity: float | None, dark: bool = False) -> dict[str, Any]:
    """Berat basah setiap segmen terhadap rata-ratanya dan kapasitas traveller, kN."""
    t, cast = DARK if dark else LIGHT, [r for r in rows if r.index]
    weights = [r.wet_weight for r in cast]
    mean = sum(weights) / len(weights)

    def whole(value: float) -> str:
        return f"{value:,.0f}".replace(",", ".")

    def bar(r: SegmentRow) -> dict[str, Any]:
        over = r.capacity_ratio is not None and r.capacity_ratio > 1 + 1e-9
        share = "" if r.capacity_ratio is None else f"<br>{num(r.capacity_ratio * 100, 1)}% kapasitas"
        return {"value": round(r.wet_weight, 3), "itemStyle": {"color": t["over" if over else "one"]},
                "tooltip": {"formatter": f"<b>{r.name}</b>, {num(r.length)} m<br>{whole(r.wet_weight)} kN{share}"}}

    def level(name: str, value: float, style: str) -> dict[str, Any]:
        """Garis mendatar yang nilainya tertulis di keterangan, supaya tidak menimpa batang di layar sempit."""
        look = {"color": t["ink"], "type": style, "width": 1.5}
        return {"name": f"{name} {whole(value)} kN", "type": "line", "data": [], "symbol": "none", "lineStyle": look,
                "color": t["ink"], "markLine": {"symbol": "none", "silent": True, "animation": False, "data": [
                    {"yAxis": value, "lineStyle": look, "label": {"show": False}}]}}

    # Lima sampai delapan garis bantu dengan jarak bulat.
    peak = max(*weights, mean, capacity or 0.0) * 1.1
    size = 10 ** math.floor(math.log10(peak))
    step = next(k * size for k in (0.1, 0.2, 0.25, 0.5, 1, 2) if peak / (k * size) <= 8)

    levels = [level("rata-rata", mean, "dotted")]
    if capacity is not None:
        levels.insert(0, level("kapasitas traveller", capacity, "dashed"))
    return _frame(
        t, legend={"top": 0, "left": 0, "itemWidth": 30, "itemStyle": {"opacity": 0}, "textStyle": {"color": t["ink"]},
                   "data": [s["name"] for s in levels]},
        grid={"left": 66, "right": 12, "top": 66, "bottom": 28}, tooltip=_tooltip(t, trigger="item"),
        xAxis={"type": "category", "data": [r.name for r in cast], "axisLabel": {"color": t["muted"]},
               "axisTick": {"show": False}, "axisLine": {"lineStyle": {"color": t["muted"]}}},
        yAxis=_axis("kN", t, min=0, max=math.ceil(peak / step) * step, interval=step,
                    **{"axisLabel": {"color": t["muted"], ":formatter": _format(0)}}),
        series=[{"name": "Berat basah", "type": "bar", "data": [bar(r) for r in cast], "barMaxWidth": 34,
                 "barCategoryGap": "30%", "itemStyle": {"borderRadius": [4, 4, 0, 0]}}, *levels])


class StressPoint(NamedTuple):
    """Satu ujung elemen di grafik tegangan."""
    station: float
    values: tuple[float, ...]     # MPa, menurut urutan garisnya
    limit: float | None           # kosong = tidak dibatasi
    ok: bool
    tip: str                      # HTML
    lower: float | None = None    # batas kedua, di bawah nol
    crossed: float | None = None  # nilai yang melewati batas; kosong = yang terbesar


def _areas(segments: Sequence[tuple[str, float, float]], chosen: str, t: dict[str, str]) -> dict[str, Any]:
    """Bidang setiap segmen yang bisa diklik. Butuh seri sendiri: seri yang "silent" ikut mendiamkan bidangnya."""
    clear = {"color": "rgba(0,0,0,0)"}
    return {"name": "Segmen", "type": "line", "data": [], "markArea": {
        "silent": False, "animation": False, "label": {"show": False}, "itemStyle": clear,
        "emphasis": {"label": {"show": False}, "itemStyle": {"color": t["one"], "opacity": 0.1}},
        "data": [[{"name": name, "xAxis": a, "itemStyle": {"color": t["one"], "opacity": 0.2} if name == chosen else clear},
                  {"xAxis": b}] for name, a, b in segments]}}


def stress_chart(names: Sequence[str], runs: Sequence[Sequence[StressPoint]], segments: Sequence[tuple[str, float, float]],
                 chosen: str, piers: Sequence[tuple[str, float]], axis: str, dark: bool = False,
                 deck: tuple[float, float] | None = None) -> dict[str, Any]:
    """Tegangan dan batasnya di sepanjang dek. ``runs``: ruas yang menerus; di antaranya garisnya putus.

    ``segments`` bisa diklik: ``componentType`` "markArea" dengan nama segmennya. ``chosen``: yang disorot. ``deck``: kedua ujung
    dek, supaya setiap pier tetap di tempatnya walau baru sebagian dek yang dicor; kosong = hanya selebar ``segments``."""
    t = DARK if dark else LIGHT
    low, high = deck or (segments[0][1], segments[-1][2])

    def joined(value: Any) -> list[list[Any]]:
        out: list[list[Any]] = []
        for run in runs:
            out += [*([[run[0].station, None]] if out else []), *([p.station, value(p)] for p in run)]
        return out

    def line(name: str, color: str, data: list, width: float, style: str = "solid", z: int = 4) -> dict[str, Any]:
        return {"name": name, "type": "line", "data": data, "showSymbol": False, "symbol": "circle", "symbolSize": 7, "silent": True,
                "lineStyle": {"width": width, "color": t[color], "type": style}, "color": t[color], "z": z}

    # Garis pertama di atas, supaya tetap terlihat di tempat keduanya sama.
    lines = [line(name, color, joined(lambda p, k=k: round(p.values[k], 4)), 2, z=5 - k)
             for k, (name, color) in enumerate(zip(names, ("one", "two")))]
    points = [p for run in runs for p in run]
    bounds = [line("Batas", "ink", joined(lambda p, name=name: _gaps(getattr(p, name))), 1.6, "dashed")
              for name in ("limit", "lower") if any(getattr(p, name) is not None for p in points)]
    over = [[p.station, round(max(p.values) if p.crossed is None else p.crossed, 4)] for p in points if not p.ok]
    crossed = {"name": "Melewati batas", "type": "scatter", "data": over, "symbolSize": 8, "silent": True, "color": t["over"], "z": 6,
               "itemStyle": {"color": t["over"], "borderColor": t["surface"], "borderWidth": 1}}
    lines[0]["markLine"] = _pier_marks(piers, t, segments)
    # Isi tip menurut stasiun; di batas elemen kedua sisinya tampil.
    tips: dict[str, list[str]] = {}
    for run in runs:
        for p in run:
            tips.setdefault(f"{p.station:g}", []).append(p.tip)
    keeper = (bounds or lines)[0]                 # garis yang membawa isi tipnya
    keeper["data"] = [[s, v, "" if v is None else "<hr style='margin:4px 0;opacity:.3'>".join(tips[f"{s:g}"])] for s, v in keeper["data"]]
    show = "(ps) => { const p = ps.find((p) => p.data && p.data[2]); return p ? p.data[2] : ''; }"
    return _frame(
        t, legend={"top": 0, "left": 0, "textStyle": {"color": t["ink"]}, "data": [
            *names, *(["Batas"] if bounds else []), *(["Melewati batas"] if over else [])]},
        grid={"left": 56, "right": 16, "top": 58, "bottom": 46},
        tooltip=_tooltip(t, trigger="axis", confine=True, **{":formatter": show}),
        xAxis=_axis("Stasiun (m)", t, nameLocation="middle", nameGap=28, min=low, max=high,
                    splitLine={"show": False}, axisLabel={"color": t["muted"], ":formatter": _format(1), "showMinLabel": False,
                                                          "showMaxLabel": False}),
        yAxis=_axis(axis, t, nameTextStyle={"color": t["muted"], "align": "left"}, axisLine={"show": False}),
        series=[_areas(segments, chosen, t), *lines, *bounds, *([crossed] if over else [])])


def _pier_marks(piers: Sequence[tuple[str, float]], t: dict[str, str], segments: Sequence[tuple[str, float, float]] = (),
                down: bool = False) -> dict[str, Any]:
    """As setiap pier, dan sambungan setiap segmen bila diberikan. ``down``: sumbu tegaknya terbalik; namanya tetap di atas."""
    edges = sorted({round(v, 6) for _, a, b in segments for v in (a, b)})
    return {"silent": True, "animation": False, "symbol": "none", "label": {"show": False}, "data": [
        {"xAxis": v, "lineStyle": {"color": t["grid"], "width": 1, "type": "solid"}} for v in edges] + [
        {"xAxis": v, "lineStyle": {"color": t["muted"], "width": 1.4, "type": [8, 3, 2, 3]},
         "label": {"show": True, "formatter": name, "position": "start" if down else "end", "color": t["ink"], "fontWeight": "bold",
                   "distance": 4}} for name, v in piers]}


def _gaps(value: float | None) -> float | None:
    """NaN menjadi kosong, supaya garisnya putus."""
    return None if value is None or math.isnan(value) else round(value, 4)


def deck_chart(lines: Sequence[tuple[str, str, Sequence[tuple[Any, ...]]]], piers: Sequence[tuple[str, float]], axis: str, unit: str,
               digits: int, levels: Sequence[tuple[str, float]] = (), dark: bool = False,
               segments: Sequence[tuple[str, float, float]] = (), chosen: str = "", down: bool = False,
               deck: tuple[float, float] | None = None, dashed: Sequence[str] = (), symbols: bool = False) -> dict[str, Any]:
    """Nilai di sepanjang dek. ``lines``: (nama, warna, titik (stasiun, nilai)); NaN memutus garisnya. Titik boleh membawa judul
    tipnya; kosong = stasiunnya. ``symbols``: setiap titiknya terlihat. ``levels``: garis mendatar,
    yang pertama batasnya.
    ``segments``, ``chosen``, dan ``deck`` seperti di :func:`stress_chart`. ``down``: positif ke bawah. ``dashed``: nama garis yang putus-putus."""
    t = DARK if dark else LIGHT
    ends = [s for _, _, points in lines for s, *_ in points]
    low, high = min(ends), max(ends)
    series = [{"name": name, "type": "line", "data": [[round(s, 6), _gaps(v), *title] for s, v, *title in points], "showSymbol": symbols, "symbol": "circle",
               "symbolSize": 7, "lineStyle": {"width": 2, "color": t[color], **({"type": "dashed"} if name in dashed else {})}, "color": t[color],
               "z": 6 - k} for k, (name, color, points) in enumerate(lines)]
    series[0]["markLine"] = _pier_marks(piers, t, segments, down)
    if segments:
        low, high = deck or (segments[0][1], segments[-1][2])
        for s in series:
            s["silent"] = True                    # klik di garisnya tetap memilih segmennya
    for k, (name, value) in enumerate(levels):
        color, style = (t["muted"], "dotted") if k else (t["ink"], "dashed")
        series.append({"name": name, "type": "line", "data": [[low, round(value, 4)], [high, round(value, 4)]], "symbol": "none",
                       "silent": True, "lineStyle": {"width": 1.6, "color": color, "type": style}, "color": color, "z": 3})
    fixed = "".join(f" + '<br>{name} ' + f({value:.4f}, {digits}) + '{unit}'" for name, value in levels)
    names = [name for name, *_ in lines]
    tip = (f"(ps) => {{ const f = (v, d) => Number(v).toLocaleString('id-ID', {{maximumFractionDigits: d}}); "
           f"const own = ps.filter((p) => {names!r}.includes(p.seriesName) && p.data[1] !== null); if (!own.length) return ''; "
           f"return (own[0].data[2] || 'Sta ' + f(own[0].data[0], 2)) + own.map((p) => '<br>' + p.marker + p.seriesName + ' ' + f(p.data[1], {digits}) "
           f"+ '{unit}').join(''){fixed}; }}")
    return _frame(
        t, legend={"show": len(series) > 1, "data": [s["name"] for s in series], "top": 0, "left": 0, "textStyle": {"color": t["ink"]}},
        grid={"left": 62, "right": 16, "top": 58 if len(series) > 1 else 40, "bottom": 46},
        tooltip=_tooltip(t, trigger="axis", confine=True, **{":formatter": tip}),
        xAxis=_axis("Stasiun (m)", t, nameLocation="middle", nameGap=28, min=low, max=high, splitLine={"show": False},
                    axisLabel={"color": t["muted"], ":formatter": _format(1), "showMinLabel": False, "showMaxLabel": False}),
        yAxis=_axis(axis, t, **({"inverse": True, "nameLocation": "start"} if down else {"scale": True}),
                    nameTextStyle={"color": t["muted"], "align": "left"}, axisLine={"show": False}),
        series=[*([_areas(segments, chosen, t)] if segments else []), *series])


def history_chart(stages: Sequence[str], values: Sequence[float], chosen: int, axis: str, unit: str, digits: int,
                  dark: bool = False) -> dict[str, Any]:
    """Satu nilai di akhir setiap stage. ``chosen``: stage yang ditandai garis tegak."""
    t = DARK if dark else LIGHT
    return _frame(
        t, grid={"left": 70, "right": 16, "top": 40, "bottom": 46},
        tooltip=_tooltip(t, trigger="axis", confine=True, **{":valueFormatter": f"(v) => v == null ? '-' : ({_format(digits, unit)})(v)"}),
        xAxis={"type": "category", "data": list(stages), "name": "Nomor stage", "nameLocation": "middle", "nameGap": 28,
               "nameTextStyle": {"color": t["muted"]}, "axisLine": {"lineStyle": {"color": t["muted"]}},
               "axisLabel": {"color": t["muted"], ":formatter": "(name) => name.split('_')[0]"}},
        yAxis=_axis(axis, t, nameTextStyle={"color": t["muted"], "align": "left"}, axisLine={"show": False}),
        series=[{"name": axis.split(" (")[0], "type": "line", "data": [_gaps(v) for v in values], "symbol": "circle", "symbolSize": 5,
                 "showAllSymbol": True, "lineStyle": {"width": 2, "color": t["one"]}, "color": t["one"],
                 "markLine": {"silent": True, "animation": False, "symbol": "none", "label": {"show": False},
                              "data": [{"xAxis": chosen, "lineStyle": {"color": t["muted"], "width": 1.4, "type": "solid"}}]}}])


def spectrum_chart(points: Sequence[tuple[float, float]], p: ParameterSpektrum, dark: bool = False) -> dict[str, Any]:
    """Spektrum respons rencana, dengan batas dataran T0 dan Ts."""
    t = DARK if dark else LIGHT
    text = {"color": t["ink"], "fontSize": 12}
    limits = [{"xAxis": value, "label": {"formatter": f"{name} {num(value, 3)}", "position": "insideStartTop", "rotate": 0,
                                         "align": "left", "offset": [5, 0], **text}}
              for name, value in (("T0", p.t_0), ("Ts", p.t_s))]
    marks = [{"coord": [(p.t_0 + p.t_s) / 2, p.s_ds], "value": f"S_DS {num(p.s_ds, 3)}", "label": {"position": "top"}},
             {"coord": [0, p.a_s], "value": f"A_s {num(p.a_s, 3)}", "label": {"position": "right", "distance": 26}}]
    return _frame(
        t, grid={"left": 58, "right": 24, "top": 40, "bottom": 46},
        tooltip=_tooltip(t, trigger="axis", **{":valueFormatter": _format(4, " g")}),
        xAxis=_axis("Periode T (detik)", t, nameLocation="middle", nameGap=28, min=0, max=points[-1][0],
                    axisPointer={"label": {"show": False}}),
        yAxis=_axis("Percepatan C_sm (g)", t, min=0, nameTextStyle={"color": t["muted"], "align": "left"}),
        series=[{"name": "C_sm", "type": "line", "data": [list(v) for v in points], "showSymbol": False, "symbol": "circle",
                 "symbolSize": 8, "lineStyle": {"width": 2, "color": t["one"]}, "color": t["one"],
                 "areaStyle": {"color": t["one"], "opacity": 0.1},
                 "markLine": {"symbol": "none", "silent": True, "animation": False, "data": limits,
                              "lineStyle": {"color": t["muted"], "type": "dashed", "width": 1}},
                 "markPoint": {"symbol": "circle", "symbolSize": 8, "silent": True, "animation": False, "data": marks,
                               "itemStyle": {"color": t["one"], "borderColor": t["surface"], "borderWidth": 2},
                               "label": {"distance": 6, "fontWeight": "bold", **text}}}])
