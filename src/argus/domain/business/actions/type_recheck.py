"""The open drafts a Business's first tax id types again.

A draft read while the Business had no number is a receipt the read chose:
nothing told a sale from a purchase. The first number is that missing fact,
so the read's rule runs once more over the drafts still open.
"""

from __future__ import annotations

from loguru import logger

from argus.domain.business.actions import dossier, mutations
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.actions import ExistingDraft
from argus.domain.business.contracts.facts import BusinessResolution, Known
from argus.domain.business.document_type import (
    Party,
    buyer_tax_id,
    issuer_tax_id,
    resolved_document_type,
    saved_parties,
)
from argus.domain.business.fiscal_identity import ncf_kind, normalized_taxpayer_id
from argus.domain.business.transactions import ActionTransaction
from argus.domain.ingestion.documents.models import ExtractionBatch


def recheck_open_drafts(tx: ActionTransaction) -> int:
    """Makes a Venta of each open receipt the read chose whose issuer is the
    Business's own number, still marked as the read's choice. The issuer is
    the one the read printed, whatever RNC a person has set since. A type a
    person named and an approved record stay. A draft the change refuses stays a
    receipt the person may switch, so it never blocks saving the number.
    Each revision stores why it exists; the answer is how many were written."""

    own = mutations.business_tax_id(tx)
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
        read_rnc = (
            fiscal.rnc.value
            if fiscal is not None and isinstance(fiscal.rnc, Known)
            else None
        )
        number = mutations.saved_number(resolution.facts)
        allows = ncf_kind(number)
        repick = (
            allows is not None and allows.buyer_issued and not allows.filer_is_supplier
            and normalized_taxpayer_id(own) is not None
            and normalized_taxpayer_id(read_rnc) == normalized_taxpayer_id(own)
        )
        if not resolution.document_type_detected and not repick:
            continue
        issuer, buyer = (
            saved_parties(event.resolution)
            or _newest_printed(tx, event.id)
            or (Party(tax_id=read_rnc), Party())
        )
        document_type, detected = resolved_document_type(
            None,
            issuer_tax_id(resolution.dgii_qr, issuer.tax_id),
            own,
            buyer_tax_id=buyer_tax_id(resolution.dgii_qr, buyer.tax_id),
            number=number,
        )
        if document_type != "venta" and not repick:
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
                mutations.revise(
                    tx,
                    ExistingDraft(draft_id=event.id, version=event.version),
                    None,
                    source_ids,
                    actor,
                    document_type=document_type,
                    document_type_detected=resolution.document_type_detected if repick else detected,
                    reason="business_rnc_set",
                )
        except ActionError as error:
            logger.warning(
                "business_document_type_recheck_refused draft_id={} code={}",
                event.id,
                error.code,
            )
            continue
        moved += 1
        logger.info(
            "business_document_type_rechecked draft_id={} type={}",
            event.id,
            document_type,
        )
    return moved


def _newest_printed(tx: ActionTransaction, draft_id: str) -> tuple[Party, Party] | None:
    """The parties of a draft read before they were kept, from its stored read."""

    stored = dossier.newest_read(tx, draft_id, with_receipt=False)
    return stored and mutations.printed_parties(ExtractionBatch.model_validate(stored[1]))
