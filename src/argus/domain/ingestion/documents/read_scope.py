"""Which drafts a read may be dispatched for."""

from __future__ import annotations

from argus.domain.ingestion.documents.models import DocumentDraft
from argus.domain.ingestion.whatsapp.held import is_held
from argus.domain.owner_scope import OwnerScope, space_id

READING_NOT_ALLOWED = "document_reading_not_allowed"


def read_refusal(scope: OwnerScope, draft: DocumentDraft) -> str | None:
    """A read is dispatched only for a Business, or for a held WhatsApp file.
    Each is charged before the provider call: the Business read budget, or the
    held daily cap. Any other Personal draft has nothing to charge, so it is
    refused with this code."""

    return None if space_id(scope) is not None or is_held(draft) else READING_NOT_ALLOWED
