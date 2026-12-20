"""Routing and held reasons for a WhatsApp file."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from loguru import logger

from argus.domain.business.fiscal_identity import normalized_taxpayer_id, printed_tax_id
from argus.domain.business.read_budget import HELD_READ_REFUSAL
from argus.domain.owner_scope import BusinessSpace

if TYPE_CHECKING:
    from argus.domain.ingestion.documents.models import ExtractionBatch

Reason = Literal[
    "no_buyer_rnc", "no_match", "two_matches", "no_eligible_business",
    "held_read_cap", "read_failed",
]
Trigger = Literal["arrival", "read_finished", "read_refused", "delivery", "recheck"]
# The reasons of a file with no read to route by.
UNREAD_REASONS: frozenset[str] = frozenset(
    {"no_eligible_business", "held_read_cap", "read_failed"}
)


@dataclass(frozen=True)
class Routing:
    """One decision: the Business that takes the file, or why it stays held."""

    route: BusinessSpace | Reason
    eligible: int
    issuer: bool
    buyer: bool


def route_document(
    eligible: Mapping[str, str], *, issuer: str | None, buyer: str | None
) -> BusinessSpace | Reason:
    """A held read must match a fiscal party even if the sender lost another grant."""
    if not eligible:
        return "no_eligible_business"

    buyer_id = normalized_taxpayer_id(buyer)
    parties = {normalized_taxpayer_id(issuer), buyer_id} - {None}
    matches = [
        BusinessSpace(space_id)
        for space_id, tax_id in eligible.items()
        if normalized_taxpayer_id(tax_id) in parties
    ]
    if len(matches) == 1:
        return matches[0]
    if matches:
        return "two_matches"
    return "no_match" if buyer_id else "no_buyer_rnc"


def route_read(eligible: Mapping[str, str], batch: ExtractionBatch) -> Routing:
    """Only a successful read can route by a fiscal ID."""
    from argus.domain.business.actions.mutations import read_refusal
    from argus.domain.business.document_type import buyer_tax_id, issuer_tax_id
    from argus.domain.business.receipts import cant_read

    if cant_read(read_refusal(batch)):
        return Routing("read_failed", len(eligible), False, False)
    receipt, qr = batch.receipt, batch.dgii_qr
    issuer = issuer_tax_id(qr, printed_tax_id(receipt.rnc) if receipt else None)
    buyer = buyer_tax_id(qr, printed_tax_id(receipt.buyer_rnc) if receipt else None)
    return Routing(
        route_document(eligible, issuer=issuer, buyer=buyer),
        len(eligible),
        normalized_taxpayer_id(issuer) is not None,
        normalized_taxpayer_id(buyer) is not None,
    )


def unread_reason(*, eligible: bool, linked: bool = True) -> Reason:
    """A pending read exposes no reason until it ends."""
    return "no_eligible_business" if linked and not eligible else "read_failed"


def refused_read_reason(code: str) -> Reason:
    """The reason of a held file whose read ended on ``code`` with nothing to route by."""
    return "held_read_cap" if code == HELD_READ_REFUSAL else "read_failed"


def log_routing(connection_id: str, routing: Routing, trigger: Trigger) -> None:
    route = "business" if isinstance(routing.route, BusinessSpace) else routing.route
    _log(connection_id, route, trigger, routing.eligible, routing.issuer, routing.buyer)


def log_unread_routing(
    connection_id: str, route: Reason | Literal["read_restarted"],
    trigger: Trigger, eligible: int = 0,
) -> None:
    _log(connection_id, route, trigger, eligible, False, False)


def _log(
    connection_id: str, route: str, trigger: Trigger, eligible: int, issuer: bool, buyer: bool
) -> None:
    """One line per decision, never carrying a fiscal ID or sender number."""
    fields = {
        "connection_id": connection_id,
        "route": route,
        "eligible": eligible,
        "buyer_rnc": buyer,
        "issuer_rnc": issuer,
        "trigger": trigger,
    }
    text = " ".join(f"{name}={value}" for name, value in fields.items())
    logger.bind(**fields).info(f"whatsapp_file_routed {text}")
