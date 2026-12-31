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
            PRINTED_PARTIES: {
                side: {key: value for key, value in party.items() if key != "name"}
                for side, party in printed.items()
            } if (printed := event.resolution.get(PRINTED_PARTIES)) is not None else None,
            **{
                name: draft.get(name)
                for name in ("document_type", "document_type_detected", "dgii_qr")
            },
            "fiscal": (
                {"rnc": fiscal["rnc"]}
                if (fiscal := draft["facts"].get("fiscal")) and fiscal.get("rnc") is not None
                else None
            ),
            **{
                key: (((fiscal or {}).get(key)) or {}).get("value")
                for key in ("ncf", "ecf")
            },
        }
        for event in events
        if (draft := event.resolution.get("business")) is not None
    ]
