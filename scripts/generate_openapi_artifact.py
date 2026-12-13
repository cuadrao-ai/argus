"""Regenerate docs/api/openapi.yaml from the canonical runtime document.

The checked artifact is a compatibility artifact, not a second authority: it is
produced from ``app.openapi()`` with the four approved non-product operations
removed and generation-noise keys (``summary``, ``operationId``) stripped.
Structural equivalence is enforced by tests/test_openapi_compatibility.py.
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "docs" / "api" / "openapi.yaml"

_ARTIFACT_NOISE_KEYS = ("summary", "operationId", "title")

_TOP_LEVEL_TAGS = [
    {
        "name": "backtest_runs",
        "description": "Retired. The backtest_runs table is dropped and no operation uses this tag.",
    },
]

_DESCRIPTION = (
    "Contract-first Alpha API for the Cuadrao Business web app. The investing "
    "chat and backtest products are retired. The backtest tables are dropped and "
    "no operation runs a chat turn or a backtest."
)

_METHOD_ORDER = ("get", "post", "put", "patch", "delete", "head", "options", "trace")


def _strip_noise(node: Any, *, in_properties: bool = False) -> Any:
    """Drop generation-noise annotation keys (``summary``, ``operationId``,
    ``title``). A ``properties`` mapping's keys are field names, never
    annotation keys, so they and everything beneath them are left alone."""

    if isinstance(node, dict):
        result: dict[str, Any] = {}
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                result[key] = _strip_noise(value, in_properties=True)
                continue
            if not in_properties and key in _ARTIFACT_NOISE_KEYS:
                continue
            result[key] = _strip_noise(value, in_properties=False)
        return result
    if isinstance(node, list):
        return [_strip_noise(item, in_properties=in_properties) for item in node]
    return node


def build_artifact_document() -> dict[str, Any]:
    from argus.api.main import app
    from argus.api.openapi_compat import EXCLUDED_OPERATIONS

    document = copy.deepcopy(app.openapi())
    for method, path in EXCLUDED_OPERATIONS:
        path_item = document.get("paths", {}).get(path)
        if isinstance(path_item, dict):
            path_item.pop(method, None)
            if not any(m in path_item for m in _METHOD_ORDER):
                document["paths"].pop(path, None)

    document["info"]["description"] = _DESCRIPTION
    document["tags"] = copy.deepcopy(_TOP_LEVEL_TAGS)
    document.pop("servers", None)

    ordered_paths: dict[str, Any] = {}
    for path in sorted(document.get("paths", {})):
        path_item = document["paths"][path]
        ordered_item = {
            method: path_item[method] for method in _METHOD_ORDER if method in path_item
        }
        for key in sorted(set(path_item) - set(ordered_item)):
            ordered_item[key] = path_item[key]
        ordered_paths[path] = ordered_item
    document["paths"] = ordered_paths

    components = document.get("components", {}).get("schemas", {})
    document.setdefault("components", {})["schemas"] = {
        name: components[name] for name in sorted(components)
    }

    # Noise keys (summary/operationId/title) are FastAPI generation artifacts
    # confined to path operations and component schemas. `info.title` is a
    # required top-level OpenAPI field and must not be touched.
    document["paths"] = _strip_noise(document["paths"])
    document["components"] = _strip_noise(document["components"])
    return document


def main() -> int:
    document = build_artifact_document()
    rendered = yaml.safe_dump(
        document,
        sort_keys=False,
        allow_unicode=True,
        width=88,
    )
    header = (
        "# Checked OpenAPI compatibility artifact. Generated from the canonical\n"
        "# FastAPI app.openapi() document by scripts/generate_openapi_artifact.py.\n"
        "# Structural gate: tests/test_openapi_compatibility.py (#234).\n"
    )
    ARTIFACT.write_text(header + rendered, encoding="utf-8")
    print(f"wrote {ARTIFACT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
