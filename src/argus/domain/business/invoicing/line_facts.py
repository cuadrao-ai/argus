"""What an invoice line can hold and say. The app reads the same file."""

from __future__ import annotations

import json
from importlib.resources import files

_FACTS = json.loads(
    files("cuadrao_shared").joinpath("invoice_lines.json").read_text("utf-8")
)
#: Menu order. None ever leaves, because saved drafts are read with it.
UNIT_CODES: tuple[int, ...] = tuple(_FACTS["units"]["codes"])
DEFAULT_UNIT: int = _FACTS["units"]["default"]
WHOLE_DIGITS: int = _FACTS["numbers"]["whole_digits"]
DECIMALS: int = _FACTS["numbers"]["decimals"]
MAX_QUANTITY: int = _FACTS["numbers"]["max_quantity"]
#: The e-CF code of an exempt line.
EXEMPT: int = _FACTS["exempt_indicator"]
