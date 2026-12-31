"""CSV setara macro workbook precamber (sheet T1_OUT, T2_OUT, dan T3_OUT). Dari ``pcc/export/csv_macro.py``.

Satu file setiap komponen, tabel, dan bagian dek::

    ,,,CURRENT DISPLACEMENT P2 DZ (mm),SEGMENT,<segmen>...
    ,,,,COL NUMBER,1,2,...
    ,,,,STA,<stasiun>...
    ,,,,NODE,<node>...
    DATA,DIRECTION,STAGE,STAGE SEQUENTIAL,TYPE STAGE
    CURRENT DISPLACEMENT P2,DZ (mm),<bagian>,<nama stage>,<pekerjaan>,<nilai>...

Desimalnya titik dan pemisahnya koma, supaya tetap terbaca macro itu. Sel kosong: jointnya belum ada.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections.abc import Sequence

import numpy as np

from bcat.precamber.export.scope import PARTS, TABLES, Scope, scale, scopes, shown_stages, slug, table_of
from bcat.precamber.geometry import Precamber
from bcat.stages.plan import CODE_NAMES


def table(x: Precamber, s: Scope, kind: str, part: str, codes: Sequence[str]) -> str:
    title = f"{TABLES[kind].upper()} DISPLACEMENT" + (f" {s.name}" if s.pier is not None else "")
    direction, values, out = f"{part} ({scale(part)[1]})", table_of(x, kind, part)[:, s.rows], io.StringIO()
    joints = [x.joints[i] for i in s.rows]
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["", "", "", f"{title} {direction}", "SEGMENT", *(j.segment for j in joints)])
    w.writerow(["", "", "", "", "COL NUMBER", *range(1, len(joints) + 1)])
    w.writerow(["", "", "", "", "STA", *(round(float(v), 6) for v in s.x)])
    w.writerow(["", "", "", "", "NODE", *(j.node for j in joints)])
    w.writerow(["DATA", "DIRECTION", "STAGE", "STAGE SEQUENTIAL", "TYPE STAGE"])
    for k in shown_stages(x, codes):
        name = x.tables.stages[k]
        work = " + ".join(CODE_NAMES[code].upper() for code in x.codes[k])
        w.writerow([title, direction, re.sub(r"^\d+_", "", name), name, work,
                    *("" if not np.isfinite(v) else round(float(v), 6) + 0.0 for v in values[k])])
    return out.getvalue()


def archive(x: Precamber, codes: Sequence[str], parts: Sequence[str] = tuple(PARTS)) -> bytes:
    """Semua pier dan seluruh jembatan (``ALL``), dalam satu ZIP."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for s in scopes(x):
            folder, name = ("csv_all", "ALL") if s.pier is None else ("csv_pier", slug(s.name))
            for part in parts:
                for kind, title in TABLES.items():
                    z.writestr(f"{folder}/{part}_{title.upper()}_DISPLACEMENT_{name}.csv", table(x, s, kind, part, codes).encode("utf-8-sig"))
    return out.getvalue()
