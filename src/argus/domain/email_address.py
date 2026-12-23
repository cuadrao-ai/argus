"""The longest email address. The app and the site read the same file."""

from __future__ import annotations

import json
from importlib.resources import files

MAX_EMAIL_LENGTH: int = json.loads(
    files("cuadrao_shared").joinpath("email_address.json").read_text("utf-8")
)["max_length"]
