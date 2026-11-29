"""The owner's permission to read the receipts they send by WhatsApp."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from argus.domain.ingestion.whatsapp.ai_consent import AIConsentStore
from argus.llm.openrouter import resolve_openrouter_model


def receipt_provider_route() -> dict[str, Any]:
    """The model that reads a receipt. The web shows it under the disclosure."""

    model = resolve_openrouter_model(task="document_extraction")
    if not model:
        raise ValueError("no receipt reading model is configured")
    return {"gateway": "openrouter", "interpretation": [{"model": model}], "reply": []}


def receipt_consent_store(pool) -> AIConsentStore:  # noqa: ANN001
    return AIConsentStore(pool, receipt_provider_route)


def held_read_refusal(
    consent: dict[str, Any] | None,
) -> Literal["no_eligible_business", "read_failed"] | None:
    """Translate the current consent answer to the held file's waiting reason."""

    if consent and consent["enabled"]:
        return None
    if consent and consent["reason"] == "whatsapp_setup_required":
        return "no_eligible_business"
    return "read_failed"


def receipt_reading_enabled(store: AIConsentStore, owner_id: str) -> bool:
    """True only while the owner's permission is on, current and unrevoked."""

    return held_read_refusal(store.status(UUID(owner_id))) is None
