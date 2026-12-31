"""Kode bearing menurut arah yang ditahan."""

from __future__ import annotations

from bcat.project.model import Bearing

#: Kode artikulasi dan artinya, menurut (memanjang ditahan, melintang ditahan).
KINDS = {(True, True): ("FIX", "tetap"), (False, True): ("OD TRANS", "bebas memanjang"), (True, False): ("OD LONG", "bebas melintang"),
         (False, False): ("MD", "bebas semua arah")}
#: Kepanjangan kodenya.
CODES = "FIX: Fixed. OD: One Direction, LONG atau TRANS arah yang ditahan. MD: Multi Direction."


def articulation(b: Bearing) -> str:
    """``FIX``, ``OD LONG``, ``OD TRANS``, atau ``MD``, seperti di :data:`CODES`."""
    return KINDS[b.fixed_longitudinal, b.fixed_transverse][0]
