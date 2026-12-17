"""Stored evidence and the one family relationship for receipt documents."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from argus.domain.business.authority import ActionError
from argus.domain.business.config import business_receipt_documents_enabled
from argus.domain.business.contracts.dossier import ReceiptDocumentSibling
from argus.domain.business.transactions import ActionTransaction
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    ExtractedObservation,
    ExtractionBatch,
    ReceiptDocumentEvidence,
    several_receipts,
)
from argus.domain.ingestion.reconcile.store_postgres import listed_event

# A receipt count identifies a family parent only on its own original.
DOCUMENT_PARENT_COUNT_SQL = (
    " case when f.child_draft_id is null and not l.receipt_part"
    " then d.batch->'receipt_count' end as document_count,"
)

# Both the parent and each child retain the original attachment; the additional
# uploaded file of a joined child is not the original.
_FILES = (
    " from public.business_draft_sources l"
    " join public.business_sources s on s.id=l.source_id and s.space_id=l.space_id"
    " join public.financial_source_connections c"
    " on c.id=s.connection_id and c.owner_space_id=l.space_id"
    " join public.financial_document_extractions d"
    " on d.connection_id=c.id and d.user_id=c.user_id"
)
_ORIGINAL_FILE = (
    " and s.kind='attachment' and s.source_key='attachment:'||s.connection_id::text"
    " and not l.receipt_part and c.status<>'disconnected'"
)
_SCOPE = " where l.space_id=%s and c.user_id=%s and l.draft_id=%s" + _ORIGINAL_FILE

def parent_read(batch: ExtractionBatch) -> bool:
    return business_receipt_documents_enabled() and several_receipts(batch.receipt_count)


_NO_FAMILY_CHILD = (
    " and not exists (select 1 from public.business_receipt_documents f"
    " where f.child_draft_id=l.draft_id and f.space_id=l.space_id)"
)


@dataclass(frozen=True)
class ReceiptDocumentSource:
    source_id: UUID
    document: DocumentDraft
    read: ExtractionBatch


def recorded_parent(tx: ActionTransaction, draft_id: UUID | str) -> bool:
    if not business_receipt_documents_enabled():
        return False
    rows = tx.rows(
        "select d.batch->'receipt_count' as count" + _FILES + _SCOPE + _NO_FAMILY_CHILD,
        (tx.context.actor.space_id, tx.context.owner_id, draft_id),
    )
    return len(rows) == 1 and several_receipts(rows[0]["count"])


def parent_source(tx: ActionTransaction, draft_id: UUID | str) -> ReceiptDocumentSource | None:
    if not business_receipt_documents_enabled():
        return None
    rows = tx.rows(
        "select l.source_id,d.draft,d.batch" + _FILES + _SCOPE
        + " and d.batch ? 'receipt_count'" + _NO_FAMILY_CHILD,
        (tx.context.actor.space_id, tx.context.owner_id, draft_id),
    )
    if len(rows) != 1:
        return None
    row = rows[0]
    read = ExtractionBatch.model_validate(row["batch"])
    if not several_receipts(read.receipt_count):
        return None
    return ReceiptDocumentSource(row["source_id"], DocumentDraft.model_validate(row["draft"]), read)


def require_record(tx: ActionTransaction, draft_id: UUID | str) -> None:
    if recorded_parent(tx, draft_id):
        raise ActionError("invalid_input", "draft_not_prepared")


def creations(tx: ActionTransaction, parent_id: UUID | str) -> dict[int, UUID]:
    return {
        row["document_index"]: row["child_draft_id"]
        for row in tx.rows(
            "select document_index,child_draft_id from public.business_receipt_documents"
            " where space_id=%s and parent_draft_id=%s",
            (tx.context.actor.space_id, parent_id),
        )
    }


def create_available(
    tx: ActionTransaction,
    parent_id: str,
    source: ReceiptDocumentSource,
    *,
    open_parent: bool,
    remaining: bool,
) -> bool:
    if not (
        open_parent and remaining and tx.context.actor.actor_kind == "member"
        and "prepare" in tx.authorization.permissions
    ):
        return False
    space_id = tx.context.actor.space_id
    upload = UUID(source.document.connection_id)
    return not tx.rows(
        "select 1 from public.business_draft_sources l"
        " join public.business_sources s on s.id=l.source_id and s.space_id=l.space_id"
        " where l.space_id=%s and s.connection_id=%s and l.draft_id<>%s"
        " and not argus_private.business_receipt_document_siblings("
        "l.space_id,s.connection_id,l.draft_id,%s)"
        " union all select 1 from public.financial_import_observations o"
        " join public.financial_import_events e on e.id=o.event_id and e.user_id=o.user_id"
        " where e.owner_space_id=%s and e.user_id=%s and o.connection_id=%s and e.id<>%s"
        " and not argus_private.business_receipt_document_siblings("
        "e.owner_space_id,o.connection_id,e.id,%s) limit 1",
        (space_id, upload, parent_id, parent_id,
         space_id, tx.context.owner_id, upload, parent_id, parent_id),
    )


def link(tx: ActionTransaction, parent: str, index: int, child: UUID) -> None:
    tx.rows(
        "insert into public.business_receipt_documents"
        "(space_id,parent_draft_id,document_index,child_draft_id) values(%s,%s,%s,%s)",
        (tx.context.actor.space_id, parent, index, child),
    )


@dataclass(frozen=True)
class ReceiptDocumentOriginRead:
    parent_draft_id: UUID
    source_id: UUID
    count: int
    index: int
    evidence: ReceiptDocumentEvidence
    siblings: tuple[ReceiptDocumentSibling, ...]


# Only the dossier needs the outlines. Read them with the child's authorized
# original, not from another attachment or a later read of a pair.
_SIBLINGS = (
    ", (select jsonb_agg(jsonb_build_object("
    " 'draft_id',sibling.child_draft_id,'name',doc->'receipt'->'merchant',"
    " 'page',doc->'page','area',doc->'area') order by sibling.document_index)"
    " from public.business_receipt_documents sibling"
    " join public.financial_import_events e"
    " on e.owner_space_id=sibling.space_id and e.id=sibling.child_draft_id"
    " join public.business_draft_sources link"
    " on link.space_id=sibling.space_id and link.draft_id=sibling.child_draft_id"
    " cross join lateral (select d.batch->'receipt_documents'->(sibling.document_index-1) as doc) entry"
    " where sibling.space_id=f.space_id and sibling.parent_draft_id=f.parent_draft_id"
    " and sibling.child_draft_id<>f.child_draft_id and link.source_id=l.source_id"
    " and not link.receipt_part and e.user_id=c.user_id and e.state<>'dismissed'"
    f" and {listed_event('e')}) as siblings"
)


def child_read(
    tx: ActionTransaction, draft_id: UUID | str, *, with_siblings: bool = False
) -> ReceiptDocumentOriginRead | None:
    return child_reads(tx, [draft_id], with_siblings=with_siblings).get(str(draft_id))


def child_reads(
    tx: ActionTransaction, draft_ids: Sequence[UUID | str], *, with_siblings: bool = False,
) -> dict[str, ReceiptDocumentOriginRead]:
    if not draft_ids or not business_receipt_documents_enabled():
        return {}
    rows = tx.rows(
        "select l.draft_id,f.parent_draft_id,l.source_id,f.document_index,"
        " (d.batch->>'receipt_count')::int as count,"
        " d.batch->'receipt_documents'->(f.document_index-1) as evidence"
        + (_SIBLINGS if with_siblings else "")
        + _FILES + " join public.business_receipt_documents f"
        " on f.child_draft_id=l.draft_id and f.space_id=l.space_id"
        + " where l.space_id=%s and c.user_id=%s and l.draft_id=any(%s::uuid[])"
        + _ORIGINAL_FILE
        + " and exists (select 1 from public.business_draft_sources original"
        " where original.space_id=l.space_id and original.source_id=l.source_id"
        " and original.draft_id=f.parent_draft_id)",
        (tx.context.actor.space_id, tx.context.owner_id, list(map(str, draft_ids))),
    )
    return {
        str(row["draft_id"]): ReceiptDocumentOriginRead(
            row["parent_draft_id"], row["source_id"], row["count"], row["document_index"],
            ReceiptDocumentEvidence.model_validate(row["evidence"]),
            tuple(ReceiptDocumentSibling.model_validate(item) for item in row.get("siblings") or ()),
        )
        for row in rows
    }


def document_observation(document: ReceiptDocumentEvidence) -> ExtractedObservation:
    """The same transaction for the parent list and the created document."""
    from argus.domain.ingestion.documents.extractor import _currency, plain_amount
    from argus.domain.ingestion.shortcuts.amounts import parse_amount

    receipt = document.receipt
    currency = _currency(receipt.currency) if receipt.currency else None
    amount = receipt.total
    if amount is not None and not plain_amount(amount):
        # The receipt can retain printed separators. An unresolved total is
        # a blank, not a reason to discard the row and book an item instead.
        parsed = parse_amount(amount, currency_code=currency)
        amount = parsed.amount if not parsed.uncertain and plain_amount(parsed.amount) else None
    return ExtractedObservation(
        page=document.page, row=1, evidence="transaction",
        direction=document.direction, kind_hint=document.kind_hint,
        amount=amount, currency=currency,
        occurred_on=receipt.occurred_on, merchant=receipt.merchant,
    )


def child_batch(document: ReceiptDocumentEvidence) -> ExtractionBatch:
    """The ordinary projection's input from this document, never the full scan."""

    return ExtractionBatch(
        readable=True,
        complete=document.complete,
        candidates=(),
        observations=(document_observation(document),),
        receipt=document.receipt,
        ecf_checks=document.ecf_checks,
        dgii_qr=document.dgii_qr,
    )


def child_family(
    rows, space_id: UUID, child: UUID | str, *, live_only: bool = False
) -> tuple[UUID, int] | None:
    """Parent and other linked children, under the command's existing owner lock.

    A deleted child keeps its reference until physical purge.
    """

    if not business_receipt_documents_enabled():
        return None
    result = rows(
        "select f.parent_draft_id, (select count(*)"
        " from public.business_receipt_documents s join public.financial_import_events e"
        " on e.id=s.child_draft_id and e.owner_space_id=s.space_id"
        " where s.space_id=f.space_id and s.parent_draft_id=f.parent_draft_id"
        " and s.child_draft_id<>f.child_draft_id"
        + (" and e.state<>'dismissed'" if live_only else "") + ") as others"
        " from public.business_receipt_documents f where f.space_id=%s and f.child_draft_id=%s",
        (space_id, child),
    )
    return (result[0]["parent_draft_id"], result[0]["others"]) if result else None


def document_child_ids(
    tx: ActionTransaction, draft_ids: list[UUID]
) -> set[UUID]:
    """Which targets are children, batched for reports and receipt projection."""

    if not draft_ids or not business_receipt_documents_enabled():
        return set()
    return {
        row["child_draft_id"] for row in tx.rows(
            "select child_draft_id from public.business_receipt_documents"
            " where space_id=%s and child_draft_id=any(%s)",
            (tx.context.actor.space_id, draft_ids),
        )
    }
