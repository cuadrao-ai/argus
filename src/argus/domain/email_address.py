"""What an email address may be. The app and the site read the same file."""

from __future__ import annotations

import json
import re
from importlib.resources import files

_RULE = json.loads(
    files("cuadrao_shared").joinpath("email_address.json").read_text("utf-8")
)
MAX_EMAIL_LENGTH: int = _RULE["max_length"]


def email_valid(value: str) -> bool:
    return re.fullmatch(_RULE["pattern"], value.strip()) is not None
