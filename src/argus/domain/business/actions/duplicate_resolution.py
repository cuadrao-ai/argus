from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from functools import cache
from uuid import UUID, uuid4

from argus.domain.business.actions import document_deletion, mutations, plans, sources
from argus.domain.business.actions.fiscal import repeated_comprobantes
from argus.domain.business.annotations import OWN_SOURCE_SQL
from argus.domain.business.authority import ActionContext, ActionError, BusinessAuthority
from argus.domain.business.contracts.actions import (
    ActionOutcome,
    Applied,
    ExistingDraft,
    ResolveDuplicate,
    ResolveDuplicateCommand,
)
from argus.domain.business.contracts.deletion import deletion
from argus.domain.business.contracts.dossier import WebActionSource, web_action_text
from argus.domain.business.duplicates import (
    OPEN_OR_RECORDED,
    DuplicateSnapshot,
    different_purchase,
    event_key,
    evidence_signature,
    named_duplicates,
    pending_duplicates,
)
from argus.domain.business.transactions import ActionTransaction, transaction
from argus.domain.ingestion.documents.store_postgres import reading_sql
from argus.domain.ingestion.reconcile.model import EventNotFound, ImportEvent


def attachment_signature(tx: ActionTransaction, draft_id: str) -> str:
    return attachment_signatures(tx, (draft_id,))(draft_id)


def attachment_signatures(tx: ActionTransaction, draft_ids: Sequence[str]) -> Callable[[str], str]:
    from argus.domain.business.receipt_documents import child_reads

    children = child_reads(tx, draft_ids)
    grouped: dict[str, list[dict]] = {}
    for row in tx.rows(
        "select l.draft_id,s.id,s.connection_id,coalesce(d.source_sha256,d.draft->>'sha256') as source_sha256,"
        f"{reading_sql('d')} as batch"
        " from public.business_draft_sources l join public.business_sources s"
        " on s.id=l.source_id and s.space_id=l.space_id"
        " join public.financial_document_extractions d on d.connection_id=s.connection_id"
        " join public.financial_source_connections c on c.id=s.connection_id"
        " and c.owner_space_id=s.space_id"
        " where l.space_id=%s and l.draft_id=any(%s::uuid[]) and s.kind='attachment' and c.user_id=%s"
        f" and {OWN_SOURCE_SQL}"
        " order by s.id",
        (tx.context.actor.space_id, list(draft_ids), tx.context.owner_id),
    ) if draft_ids else ():
        draft_id = str(row.pop("draft_id"))
        child = children.get(draft_id)
        if child is not None and row["id"] == child.source_id:
            row["batch"] = child.evidence.model_dump(mode="json")
            row["document_index"] = child.index
        grouped.setdefault(draft_id, []).append(row)

    @cache
    def signature(draft_id: str) -> str:
        evidence = grouped.get(draft_id, [])
        if any(
            not re.fullmatch(r"[0-9a-f]{64}", row["source_sha256"] or "") for row in evidence
        ):
            raise ActionError("invalid_input", "duplicate_evidence_unavailable")
        return hashlib.sha256(
            json.dumps(evidence, sort_keys=True, default=str, separators=(",", ":")).encode()
        ).hexdigest()

    return signature


def pending_receipt_duplicates_for(
    tx: ActionTransaction, events: Iterable[ImportEvent],
) -> dict[str, tuple[str, ...]]:
    """Load the evidence of every named repeat once, under the same grant."""

    chosen = {event.id: event for event in events}
    asked = {event.id for event in chosen.values() if named_duplicates(event)}
    named = set().union(*(named_duplicates(chosen[draft_id]) for draft_id in asked))
    if not named:
        return {}
    others = tx.imports.events_of(OPEN_OR_RECORDED, sorted(named - chosen.keys()), []) if named - chosen.keys() else []
    snapshot = DuplicateSnapshot.read(tx.imports, (*chosen.values(), *others))

    @cache
    def sources() -> Callable[[str], str]:
        return attachment_signatures(tx, snapshot.decided)

    return {
        draft_id: pending_duplicates(snapshot, chosen[draft_id], lambda i: sources()(i))
        for draft_id in asked
    }


def _same_comprobante(tx: ActionTransaction, event: ImportEvent, other: ImportEvent) -> bool:
    twins = repeated_comprobantes(tx, [event]).get(UUID(event.id), ())
    return any(twin.id == UUID(other.id) for twin in twins)


def _other_at(tx: ActionTransaction, request: ResolveDuplicate) -> ImportEvent:
    """The other draft the request names, at the version the person saw."""

    try:
        other = tx.imports.event(str(request.other_draft_id))
    except EventNotFound:
        raise ActionError("not_found", "business_record_not_found") from None
    if other.version != request.other_version:
        raise ActionError("stale_version", "stale_version")
    if other.state not in ("open", "accepted") or "business" not in other.resolution:
        raise ActionError("invalid_input", "duplicate_pair_not_available")
    return other


def _read_pair(
    tx: ActionTransaction,
    event: ImportEvent,
    other: ImportEvent,
    source_signature: Callable[[str], str],
) -> bool:
    """Whether the read-facts warning between the two still waits for a decision."""

    key = event_key(event, tx.imports.observations)
    return (
        other.id != event.id
        and other.id in pending_duplicates(tx.imports, event, source_signature)
        and event.attention in (None, "possible_duplicate")
        and (
            (event.attention_detail or {}).get("basis") == "read_facts"
            or bool(event.resolution.get("different_purchases"))
        )
        and key is not None
        and key == event_key(other, tx.imports.observations)
    )


def _delete_as_duplicate(
    tx: ActionTransaction,
    draft_id: UUID,
    request: ResolveDuplicate,
    key: str,
    source_signature: Callable[[str], str],
) -> Applied:
    try:
        event = tx.imports.event(str(draft_id))
    except EventNotFound:
        raise ActionError("not_found", "business_record_not_found") from None
    marker = deletion(event.state, event.resolution)
    if marker is not None and marker.reason == "duplicate":
        # Already in Eliminados for this reason: a repeat ends in the same
        # state and writes nothing.
        return Applied(outcome="replayed", draft_id=event.id, version=event.version)
    event = mutations.event_at(
        tx, ExistingDraft(draft_id=draft_id, version=request.version)
    )
    other = _other_at(tx, request)
    if not _same_comprobante(tx, event, other) and not _read_pair(
        tx, event, other, source_signature
    ):
        raise ActionError("invalid_input", "duplicate_pair_not_available")
    return document_deletion.delete(tx, draft_id, key, "duplicate")


def resolve(
    authority: BusinessAuthority,
    context: ActionContext,
    draft_id: UUID,
    request: ResolveDuplicate,
    key: str,
) -> ActionOutcome:
    command = ResolveDuplicateCommand(draft_id=draft_id, request=request)
    deleting = request.decision == "same_purchase"
    try:
        # Deleting a document is the owner's alone, whatever names the delete.
        with transaction(authority, context, "approve" if deleting else "prepare") as tx:
            if context.actor.actor_kind != "member":
                raise ActionError("permission_denied", "business_human_command_required")
            def source_signature(event_id: str) -> str:
                return attachment_signature(tx, event_id)
            saved = plans.receipt(tx, key, command)
            if saved is not None:
                if not deleting and (saved.get("outcome") or {}).get("outcome") == "applied":
                    try:
                        event = tx.imports.event(str(draft_id))
                        other = tx.imports.event(str(request.other_draft_id))
                    except EventNotFound:
                        raise ActionError(
                            "not_found", "business_record_not_found"
                        ) from None
                    if not different_purchase(tx.imports, event, other, source_signature):
                        raise ActionError("stale_version", "duplicate_evidence_changed")
                return plans.replay(saved)
            plans.start_receipt(tx, key, command)
            try:
                with tx.connection.transaction():
                    if deleting:
                        result = _delete_as_duplicate(
                            tx, draft_id, request, key, source_signature
                        )
                    else:
                        result = _keep_as_different(
                            tx, draft_id, command, key, source_signature
                        )
            except ActionError as error:
                result = error.result
            return plans.finish_receipt(tx, key, result)
    except ActionError as error:
        return error.result


def _keep_as_different(
    tx: ActionTransaction,
    draft_id: UUID,
    command: ResolveDuplicateCommand,
    key: str,
    source_signature: Callable[[str], str],
) -> ActionOutcome:
    request = command.request
    event = mutations.event_at(
        tx, ExistingDraft(draft_id=draft_id, version=request.version)
    )
    other = _other_at(tx, request)
    if _same_comprobante(tx, event, other):
        # One comprobante can be approved only once, for purchases and sales.
        raise ActionError("invalid_input", "duplicate_same_comprobante")
    if not _read_pair(tx, event, other, source_signature):
        raise ActionError("invalid_input", "duplicate_pair_not_available")
    resolution = dict(event.resolution)
    decisions = dict(resolution.get("different_purchases", {}))
    decisions[other.id] = {
        "self": evidence_signature(tx.imports, event),
        "other": evidence_signature(tx.imports, other),
        "source_self": source_signature(event.id),
        "source_other": source_signature(other.id),
    }
    resolution["different_purchases"] = decisions
    remaining = tuple(
        i
        for i in pending_duplicates(tx.imports, event, source_signature)
        if i != other.id
    )
    event = replace(
        event,
        resolution=resolution,
        possible_duplicates=remaining,
        attention="possible_duplicate" if remaining else None,
        attention_detail=event.attention_detail if remaining else None,
        version=event.version + 1,
        updated_at=datetime.now(timezone.utc),
    )
    evidence = WebActionSource(
        id=uuid4(),
        received_at=datetime.now(timezone.utc),
        text=web_action_text(command.model_dump(mode="json")),
    )
    source_id = sources.record_source(
        tx, f"web:{tx.context.actor.actor_id}:{key}", evidence
    )
    facts = mutations.facts_of(event)
    return mutations.save_revision(
        tx,
        event,
        facts,
        facts,
        (source_id,),
        tx.authorization.provenance,
        None,
    )
