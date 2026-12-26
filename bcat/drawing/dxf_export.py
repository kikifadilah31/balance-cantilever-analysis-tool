"""
bcat/drawing/dxf_export.py
==========================
Build a DXF drawing (as bytes) from a generated coordinate DataFrame.

This is the portable counterpart to the AutoCAD ``.scr`` script: a ``.dxf``
file opens in virtually any CAD package (AutoCAD, BricsCAD, LibreCAD, etc.)
without needing to run a script. Each station's Outer and Inner polygons are
drawn as closed LWPOLYLINEs on named layers, offset horizontally so adjacent
sections don't overlap — matching the ``.scr`` layout.

Kept free of UI code so it can be unit-tested directly.
"""

from __future__ import annotations

import io

import ezdxf

from bcat.box.schema import POLYGON_OUTER, POLYGON_INNER

# AutoCAD Color Index for the default layers.
_ACI_BLUE = 5
_ACI_RED = 1


def _polygon_points(rows, x_offset: float, decimals: int, close: bool):
    """Return [(x, y), ...] for one polygon, ready for an LWPOLYLINE.

    ``rows`` is a DataFrame slice for a single station+polygon. Points are
    ordered by ``Node``, X-shifted by ``x_offset`` and rounded to ``decimals``.
    When ``close`` is True a trailing vertex that duplicates the first is
    dropped (the polyline is closed by the CAD flag instead).
    """
    ordered = rows.sort_values("Node")
    pts = [
        (round(float(r["X"]) + x_offset, decimals), round(float(r["Y"]), decimals))
        for _, r in ordered.iterrows()
    ]
    if close and len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    return pts


def build_dxf_bytes(
    coord_df,
    stations,
    *,
    spacing: float = 20.0,
    decimals: int = 4,
    close: bool = True,
    outer_layer: str = "BG_OUTER",
    inner_layer: str = "BG_INNER",
) -> bytes:
    """Build a DXF document and return it as UTF-8 encoded bytes.

    Args:
        coord_df:    DataFrame with columns Station, Polygon, Node, X, Y.
        stations:    Iterable of station values to include (others ignored).
        spacing:     Horizontal gap between consecutive sections (m).
        decimals:    Coordinate rounding precision.
        close:       Close each polyline into a sealed region.
        outer_layer: Layer name for Outer polygons.
        inner_layer: Layer name for Inner polygons.

    Returns:
        bytes of a DXF (R2010) file.
    """
    doc = ezdxf.new("R2010")
    doc.layers.add(outer_layer, color=_ACI_BLUE)
    doc.layers.add(inner_layer, color=_ACI_RED)
    msp = doc.modelspace()

    station_list = sorted(stations)
    for idx, station_val in enumerate(station_list):
        x_offset = idx * spacing
        st_data = coord_df[coord_df["Station"].round(4) == round(float(station_val), 4)]
        if st_data.empty:
            continue

        for polygon, layer in ((POLYGON_OUTER, outer_layer), (POLYGON_INNER, inner_layer)):
            poly_rows = st_data[st_data["Polygon"] == polygon]
            if poly_rows.empty:
                continue
            pts = _polygon_points(poly_rows, x_offset, decimals, close)
            if len(pts) < 2:
                continue
            msp.add_lwpolyline(pts, close=close, dxfattribs={"layer": layer})

    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")
