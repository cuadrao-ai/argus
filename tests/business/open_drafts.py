"""What the type recheck is sent of open drafts: the answer of its statement,
worked out from whole events."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from argus.domain.business.document_type import PRINTED_PARTIES
from argus.domain.ingestion.reconcile.model import ImportEvent


def sent(events: Iterable[ImportEvent]) -> list[dict[str, Any]]:
    return [
        {
            "id": event.id,
            "version": event.version,
            PRINTED_PARTIES: event.resolution.get(PRINTED_PARTIES),
            **{
                name: draft.get(name)
                for name in ("document_type", "document_type_detected", "dgii_qr")
            },
            "fiscal": draft["facts"].get("fiscal"),
        }
        for event in events
        if (draft := event.resolution.get("business")) is not None
    ]
