"""The DGII's codes for a type of income. The app draws its choices from the same file."""

from __future__ import annotations

import json
from importlib.resources import files

INCOME_TYPES: tuple[int, ...] = tuple(
    json.loads(
        files("cuadrao_shared").joinpath("invoice_income_types.json").read_text("utf-8")
    )["codes"]
)
