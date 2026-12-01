from __future__ import annotations

import json
from importlib.resources import files

# Owned by the shared brand file. The app and the site read the same file.
BRAND_NAME: str = json.loads(
    files("cuadrao_shared").joinpath("brand.json").read_text("utf-8")
)["name"]
