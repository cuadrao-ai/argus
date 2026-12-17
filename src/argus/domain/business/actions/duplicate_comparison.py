"""The reviewed document beside the one it may repeat: the main data of
both, which of it differs, and what the fiscal numbers recommend."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from argus.domain.business.actions.facts import facts_of
from argus.domain.business.contracts.actions import ResolveDuplicateCommand
from argus.domain.business.contracts.dossier import (
    ComparedDocument,
    ComparedField,
    ComparedFile,
    DuplicateComparison,
    DuplicateRevision,
    SourceEvidence,
    WebActionSource,
)
from argus.domain.business.contracts.facts import FiscalFacts, Known
from argus.domain.business.duplicates import recommendation, same_value
from argus.domain.business.record_origin import (
    DraftArrival,
    UploadIntake,
    draft_arrivals,
)
from argus.domain.business.transactions import ActionTransaction
from argus.domain.ingestion.reconcile.model import EventNotFound, ImportEvent

_VALUES: tuple[ComparedField, ...] = (
    "counterparty",
    "occurred_on",
    "amount",
    "currency",
    "fiscal_number",
)


def _known(fact: object) -> Any:
    return fact.value if isinstance(fact, Known) else None


def _comparison_files(
    tx: ActionTransaction, arrivals: Mapping[UUID, DraftArrival],
) -> dict[UUID, dict[str, Any]]:
    ids = sorted({arrival.file_source_id for arrival in arrivals.values() if arrival.file_source_id})
    if not ids:
        return {}
    files = tx.rows(
        "select s.id,s.connection_id,s.channel,(d.draft->>'created_at')::timestamptz as received_at,"
        " d.draft->>'filename' as filename,d.draft->>'media_type' as media_type,"
        " coalesce(d.source_sha256,d.draft->>'sha256') as sha256"
        " from public.business_sources s join public.financial_document_extractions d"
        " on d.connection_id=s.connection_id where s.space_id=%s and s.id=any(%s)",
        (tx.context.actor.space_id, ids),
    )
    return {row["id"]: row for row in files}


def duplicate_revisions(
    tx: ActionTransaction, sources: Sequence[SourceEvidence]
) -> dict[UUID, DuplicateRevision]:
    """By web action source, the different-purchase decisions it recorded, each
    naming the other document by its merchant and file as they read now."""

    found: dict[UUID, DuplicateRevision] = {}
    for source in sources:
        if not isinstance(source, WebActionSource):
            continue
        command = json.loads(source.text)
        if command.get("action") != "resolve_duplicate":
            continue
        request = ResolveDuplicateCommand.model_validate(command).request
        if request.decision != "different_purchase":
            continue
        other_id = str(request.other_draft_id)
        try:
            counterparty = _known(facts_of(tx.imports.event(other_id)).counterparty)
        except EventNotFound:
            counterparty = None
        arrival = draft_arrivals(tx, [request.other_draft_id]).get(request.other_draft_id)
        found[source.id] = DuplicateRevision(
            decision=request.decision,
            other_draft_id=request.other_draft_id,
            other_counterparty=counterparty,
            other_filename=arrival.filename if arrival else None,
        )
    return found


def _document(
    event: ImportEvent, approved_at: datetime | None, arrival: DraftArrival | None,
    files: Mapping[UUID, dict[str, Any]],
) -> tuple[ComparedDocument, Any]:
    """The document and the digest of its file, which never leaves the server."""

    facts = facts_of(event)
    file = files.get(arrival.file_source_id) if arrival and arrival.file_source_id else None
    amount = _known(facts.amount)
    fiscal = facts.fiscal or FiscalFacts()
    return (
        ComparedDocument(
            draft_id=event.id,
            counterparty=_known(facts.counterparty),
            occurred_on=_known(facts.occurred_on),
            amount=None if amount is None else str(amount),
            currency=_known(facts.currency),
            fiscal_number=_known(fiscal.ncf) or _known(fiscal.ecf),
            file=file
            and ComparedFile(
                connection_id=file["connection_id"],
                filename=file["filename"],
                media_type=file["media_type"],
                channel=file["channel"],
                received_at=file["received_at"],
            ),
            received_at=arrival.received_at if arrival else None,
            approved_at=approved_at,
            state=event.state,
        ),
        file and file["sha256"],
    )


def compare(
    tx: ActionTransaction,
    event: ImportEvent,
    other: ImportEvent,
    other_approvals: list[dict[str, Any]],
    intake: UploadIntake,
) -> DuplicateComparison:
    """``other_approvals`` is the other draft's approval receipt when it is
    recorded; the reviewed draft is open and has none. ``intake`` are the
    Business's arrivals the dossier already read."""

    times = {other.id: other_approvals[0]["created_at"]} if other_approvals else {}
    return compare_many(tx, event, (other,), times, intake)[other.id]


def compare_many(
    tx: ActionTransaction,
    event: ImportEvent,
    others: Sequence[ImportEvent],
    approved_at: Mapping[str, datetime],
    intake: UploadIntake,
) -> dict[str, DuplicateComparison]:
    if not others:
        return {}
    here = UUID(event.id)
    arrivals = draft_arrivals(tx, [here, *(UUID(other.id) for other in others)], intake)
    files = _comparison_files(tx, arrivals)
    document, digest = _document(event, None, arrivals.get(here), files)
    return {
        other.id: _compare(document, digest, *_document(
            other, approved_at.get(other.id), arrivals.get(UUID(other.id)), files,
        ))
        for other in others
    }


def _compare(
    document: ComparedDocument, digest: str | None,
    counterpart: ComparedDocument, other_digest: str | None,
) -> DuplicateComparison:
    differences = [
        name
        for name in _VALUES
        if not same_value(name, getattr(document, name), getattr(counterpart, name))
    ]
    if digest != other_digest:
        differences.append("file")
    return DuplicateComparison(
        document=document,
        other=counterpart,
        differences=tuple(differences),
        recommendation=recommendation(
            document.fiscal_number, counterpart.fiscal_number
        ),
    )
