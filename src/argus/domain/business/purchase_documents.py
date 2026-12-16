"""Stored evidence and the one family relationship for purchase documents."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from argus.domain.business.authority import ActionError
from argus.domain.business.config import business_purchase_documents_enabled
from argus.domain.business.transactions import ActionTransaction
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    ExtractionBatch,
    PurchaseEvidence,
    several_receipts,
)
from argus.domain.ingestion.documents.purchase_reader import purchase_observation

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
_SCOPE = (
    " where l.space_id=%s and c.user_id=%s and l.draft_id=%s"
    " and s.kind='attachment' and s.source_key='attachment:'||s.connection_id::text"
    " and not l.receipt_part and c.status<>'disconnected'"
)

def parent_read(batch: ExtractionBatch) -> bool:
    return business_purchase_documents_enabled() and several_receipts(batch.receipt_count)


_NO_FAMILY_CHILD = (
    " and not exists (select 1 from public.business_purchase_documents f"
    " where f.child_draft_id=l.draft_id and f.space_id=l.space_id)"
)


@dataclass(frozen=True)
class PurchaseSource:
    source_id: UUID
    document: DocumentDraft
    read: ExtractionBatch


def recorded_parent(tx: ActionTransaction, draft_id: UUID | str) -> bool:
    if not business_purchase_documents_enabled():
        return False
    rows = tx.rows(
        "select d.batch->'receipt_count' as count" + _FILES + _SCOPE + _NO_FAMILY_CHILD,
        (tx.context.actor.space_id, tx.context.owner_id, draft_id),
    )
    return len(rows) == 1 and several_receipts(rows[0]["count"])


def parent_source(tx: ActionTransaction, draft_id: UUID | str) -> PurchaseSource | None:
    if not business_purchase_documents_enabled():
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
    return PurchaseSource(row["source_id"], DocumentDraft.model_validate(row["draft"]), read)


def require_record(tx: ActionTransaction, draft_id: UUID | str) -> None:
    if recorded_parent(tx, draft_id):
        raise ActionError("invalid_input", "draft_not_prepared")


def creations(tx: ActionTransaction, parent_id: UUID | str) -> dict[int, UUID]:
    return {
        row["purchase_index"]: row["child_draft_id"]
        for row in tx.rows(
            "select purchase_index,child_draft_id from public.business_purchase_documents"
            " where space_id=%s and parent_draft_id=%s",
            (tx.context.actor.space_id, parent_id),
        )
    }


def create_available(
    tx: ActionTransaction,
    parent_id: str,
    source: PurchaseSource,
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
        " and not argus_private.business_purchase_siblings("
        "l.space_id,s.connection_id,l.draft_id,%s)"
        " union all select 1 from public.financial_import_observations o"
        " join public.financial_import_events e on e.id=o.event_id and e.user_id=o.user_id"
        " where e.owner_space_id=%s and e.user_id=%s and o.connection_id=%s and e.id<>%s"
        " and not argus_private.business_purchase_siblings("
        "e.owner_space_id,o.connection_id,e.id,%s) limit 1",
        (space_id, upload, parent_id, parent_id,
         space_id, tx.context.owner_id, upload, parent_id, parent_id),
    )


def link(tx: ActionTransaction, parent: str, index: int, child: UUID) -> None:
    tx.rows(
        "insert into public.business_purchase_documents"
        "(space_id,parent_draft_id,purchase_index,child_draft_id) values(%s,%s,%s,%s)",
        (tx.context.actor.space_id, parent, index, child),
    )


@dataclass(frozen=True)
class PurchaseOriginRead:
    parent_draft_id: UUID
    source_id: UUID
    count: int
    index: int
    evidence: PurchaseEvidence


def child_read(tx: ActionTransaction, draft_id: UUID | str) -> PurchaseOriginRead | None:
    if not business_purchase_documents_enabled():
        return None
    rows = tx.rows(
        "select f.parent_draft_id,l.source_id,f.purchase_index,"
        " (d.batch->>'receipt_count')::int as count,"
        " d.batch->'purchases'->(f.purchase_index-1) as evidence"
        + _FILES + " join public.business_purchase_documents f"
        " on f.child_draft_id=l.draft_id and f.space_id=l.space_id"
        + _SCOPE
        + " and exists (select 1 from public.business_draft_sources original"
        " where original.space_id=l.space_id and original.source_id=l.source_id"
        " and original.draft_id=f.parent_draft_id)",
        (tx.context.actor.space_id, tx.context.owner_id, draft_id),
    )
    if not rows:
        return None
    [row] = rows
    return PurchaseOriginRead(
        row["parent_draft_id"], row["source_id"], row["count"], row["purchase_index"],
        PurchaseEvidence.model_validate(row["evidence"]),
    )


def child_batch(purchase: PurchaseEvidence) -> ExtractionBatch:
    """The ordinary projection's input from this purchase, never the full scan."""

    receipt = purchase.receipt
    return ExtractionBatch(
        readable=True,
        complete=purchase.complete,
        candidates=(),
        observations=(purchase_observation(receipt, page=purchase.page),),
        receipt=receipt,
        ecf_checks=purchase.ecf_checks,
        dgii_qr=purchase.dgii_qr,
    )


def child_family(
    rows, space_id: UUID, child: UUID | str, *, live_only: bool = False
) -> tuple[UUID, int] | None:
    """Parent and other linked children, under the command's existing owner lock.

    A deleted child keeps its reference until physical purge.
    """

    if not business_purchase_documents_enabled():
        return None
    result = rows(
        "select f.parent_draft_id, (select count(*)"
        " from public.business_purchase_documents s join public.financial_import_events e"
        " on e.id=s.child_draft_id and e.owner_space_id=s.space_id"
        " where s.space_id=f.space_id and s.parent_draft_id=f.parent_draft_id"
        " and s.child_draft_id<>f.child_draft_id"
        + (" and e.state<>'dismissed'" if live_only else "") + ") as others"
        " from public.business_purchase_documents f where f.space_id=%s and f.child_draft_id=%s",
        (space_id, child),
    )
    return (result[0]["parent_draft_id"], result[0]["others"]) if result else None


def purchase_child_ids(
    tx: ActionTransaction, draft_ids: list[UUID]
) -> set[UUID]:
    """Which targets are children, batched for reports and receipt projection."""

    if not draft_ids or not business_purchase_documents_enabled():
        return set()
    return {
        row["child_draft_id"] for row in tx.rows(
            "select child_draft_id from public.business_purchase_documents"
            " where space_id=%s and child_draft_id=any(%s)",
            (tx.context.actor.space_id, draft_ids),
        )
    }
