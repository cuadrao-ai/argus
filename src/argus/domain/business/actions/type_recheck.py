"""The open drafts a Business's first tax id types again.

A draft read while the Business had no number is a receipt the read chose:
nothing told a sale from a purchase, nor the Business from the seller on a
comprobante it issued. The first number is that missing fact, so the read's
rules run once more over the drafts still open.
"""

from __future__ import annotations

from loguru import logger

from argus.domain.business.actions import mutations
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.actions import ExistingDraft
from argus.domain.business.contracts.facts import BusinessResolution, Known
from argus.domain.business.document_type import (
    buyer_tax_id,
    issuer_tax_id,
    resolved_document_type,
)
from argus.domain.business.fiscal_identity import (
    misread_of,
    normalized_taxpayer_id,
    self_billed,
)
from argus.domain.business.transactions import ActionTransaction


def recheck_open_drafts(tx: ActionTransaction) -> int:
    """Makes a Venta of each open receipt the read chose whose issuer is the
    Business's own number, still marked as the read's choice. A type a person
    named and an approved record stay. A purchase the Business issued stays a
    receipt, and names its seller again when the read had put the Business
    there. A draft the change refuses stays as it was, so it never blocks
    saving the number. Each revision stores why it exists; the answer is how
    many drafts became a Venta."""

    own = mutations.business_tax_id(tx)
    own_digits = normalized_taxpayer_id(own)
    moved = 0
    actor = tx.authorization.provenance.model_copy(update={"actor_kind": "extractor"})
    for event in tx.imports.events(("open",)):
        saved = event.resolution.get("business")
        if saved is None:
            continue
        resolution = BusinessResolution.model_validate(saved)
        if resolution.document_type == "venta":
            continue
        fiscal = resolution.facts.fiscal
        rnc = fiscal.rnc if fiscal is not None and isinstance(fiscal.rnc, Known) else None
        read_rnc = rnc.value if rnc is not None else None
        number = mutations.saved_number(resolution.facts)
        document_type = resolution.document_type
        if resolution.document_type_detected:
            document_type, _ = resolved_document_type(
                None,
                issuer_tax_id(resolution.dgii_qr, read_rnc),
                own,
                buyer_tax_id=buyer_tax_id(resolution.dgii_qr, None),
                number=number,
            )
        sale = document_type == "venta"
        names_us = (
            self_billed(number)
            and own_digits is not None
            and rnc is not None
            and rnc.origin in mutations.READ_ORIGINS
            and misread_of(rnc.value, own_digits)
        )
        if not sale and not names_us:
            continue
        source_ids = tuple(
            row["source_id"]
            for row in tx.rows(
                "select source_id from public.business_draft_sources"
                " where space_id=%s and draft_id=%s order by source_id",
                (tx.context.actor.space_id, event.id),
            )
        )
        try:
            with tx.connection.transaction():
                written = mutations.revise(
                    tx,
                    ExistingDraft(draft_id=event.id, version=event.version),
                    None,
                    source_ids,
                    actor,
                    document_type="venta" if sale else None,
                    document_type_detected=sale,
                    reason="business_rnc_set",
                )
        except ActionError as error:
            logger.warning(
                "business_document_type_recheck_refused draft_id={} code={}",
                event.id,
                error.code,
            )
            continue
        if written.version == event.version:
            continue
        moved += sale
        logger.info(
            "business_document_type_rechecked draft_id={} type={}",
            event.id,
            document_type,
        )
    return moved
