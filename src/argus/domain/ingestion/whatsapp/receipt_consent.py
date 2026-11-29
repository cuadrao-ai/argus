"""The model route that reads receipts sent by WhatsApp, email or upload."""

from __future__ import annotations

from typing import Any

from argus.llm.openrouter import resolve_openrouter_model


def receipt_provider_route() -> dict[str, Any]:
    """The model that reads a receipt. The web shows it under the disclosure."""

    model = resolve_openrouter_model(task="document_extraction")
    if not model:
        raise ValueError("no receipt reading model is configured")
    return {"gateway": "openrouter", "interpretation": [{"model": model}], "reply": []}
