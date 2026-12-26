"""The flat tendon table: the schema shared by the Direct-Input editor, the
import/export CSV, and the project file.

These two functions are exact inverses and are the single definition of how a
:class:`~bcat.tendon.models.Tendon` maps onto a table row. The column names
deliberately differ from the dataclass field names — they use the drawing-office
vocabulary the engineer types (``y_ducting`` / ``y_blister``) rather than the
geometry engine's (``y_straight`` / ``y_end``) — so this mapping layer is the
place that translation lives.

Kept here (not in the UI) so the project serialiser and the tests can use
it without importing the UI.
"""

from __future__ import annotations

import math

from bcat.tendon.models import Tendon

# Column order for the Direct-Input tendon table (also the import/export CSV
# schema and the project file's ``tendon.direct_rows``).
TENDON_TABLE_COLUMNS = [
    "name", "position", "tdn_property", "node_start", "node_end",
    "node_radius_start", "node_radius_end", "radius", "y_ducting", "z_ducting",
    "y_blister", "z_blister", "y_blister_end", "z_blister_end", "load_group",
]


def _isna(v) -> bool:
    """True for None / NaN, without needing pandas (rows may be plain dicts)."""
    if v is None:
        return True
    return isinstance(v, float) and math.isnan(v)


def tendon_to_row(t: Tendon) -> dict:
    """Tendon -> a table row (inverse of :func:`row_to_tendon`)."""
    return {
        "name": t.name, "position": t.position, "tdn_property": t.tdn_property,
        "node_start": t.node_start, "node_end": t.node_end,
        "node_radius_start": t.node_radius_start, "node_radius_end": t.node_radius_end,
        "radius": t.radius, "y_ducting": t.y_straight, "z_ducting": t.z_input,
        "y_blister": t.y_end, "z_blister": t.z_blister,
        "y_blister_end": t.y_end_finish, "z_blister_end": t.z_blister_finish,
        "load_group": t.load_group,
    }


def row_to_tendon(r) -> Tendon:
    """One table row -> a Tendon (raises on bad values).

    Accepts anything indexable by column name with a ``.get`` (a dict or a
    pandas Series). Blank optional cells (None/NaN) fall back to the Tendon
    defaults: ``radius`` 0.0, the two ``*_finish`` anchors None.
    """
    return Tendon(
        name=str(r["name"]).strip(), position=str(r["position"]).strip().upper(),
        tdn_property=str(r["tdn_property"]).strip(),
        node_start=int(r["node_start"]), node_end=int(r["node_end"]),
        node_radius_start=int(r["node_radius_start"]), node_radius_end=int(r["node_radius_end"]),
        y_straight=float(r["y_ducting"]), y_end=float(r["y_blister"]),
        z_input=float(r["z_ducting"]), z_blister=float(r["z_blister"]),
        radius=0.0 if _isna(r.get("radius")) else float(r["radius"]),
        y_end_finish=None if _isna(r.get("y_blister_end")) else float(r["y_blister_end"]),
        z_blister_finish=None if _isna(r.get("z_blister_end")) else float(r["z_blister_end"]),
        load_group=str(r["load_group"]).strip(),
    )
