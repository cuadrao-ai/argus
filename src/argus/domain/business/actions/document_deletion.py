from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from uuid import UUID

from psycopg.types.json import Jsonb

from argus.domain.business.actions import document_ledger, plans
from argus.domain.business.annotations import supporting_uploads
from argus.domain.business.authority import ActionContext, ActionError
from argus.domain.business.contracts.actions import ActionOutcome, Applied
from argus.domain.business.contracts.deletion import (
    DeletedDocument,
    DeletingActor,
    DeletionReason,
    DocumentCommand,
    PreviousDocumentState,
    deletion,
)
from argus.domain.business.duplicates import flag_receipt_duplicates
from argus.domain.business.receipt_consent import BusinessReceiptConsentStore
from argus.domain.business.transactions import ActionTransaction, transaction
from argus.domain.ingestion.documents.models import DocumentDraft
from argus.domain.ingestion.reconcile.model import EventNotFound, ImportEvent
from argus.domain.ingestion.reconcile.store import ImportTx

if TYPE_CHECKING:
    from argus.domain.business.actions.service import BusinessActions

Rows = Callable[[str, tuple[Any, ...]], list[dict[str, Any]]]


def change_document(
    service: BusinessActions, context: ActionContext, command: DocumentCommand, key: str
) -> ActionOutcome:
    try:
        with transaction(service.authority, context, "approve") as tx:
            if context.actor.actor_kind != "member":
                raise ActionError("permission_denied", "business_human_command_required")
            saved = plans.receipt(tx, key, command)
            if saved is not None:
                return plans.replay(saved)
            plans.start_receipt(tx, key, command)
            try:
                with tx.connection.transaction():
                    result = (
                        _purge(tx, command)
                        if command.action == "purge_document"
                        else _change(tx, command, key)
                    )
            except ActionError as error:
                result = error.result
            return plans.finish_receipt(tx, key, result)
    except ActionError as error:
        return error.result


def target(
    rows: Rows, imports: ImportTx, space_id: UUID, owner_id: str, document_id: UUID
) -> tuple[ImportEvent | None, list[dict], tuple[ImportEvent, ...]]:
    """The draft (or generic candidates) and the uploads one document id names,
    the uploads locked. Either id of a document reaches the same rows."""

    # A supporting file's upload is no document: only its record's id reaches it.
    if supporting_uploads(rows, space_id, [document_id]):
        raise ActionError("not_found", "business_record_not_found")
    candidates = ()
    try:
        event = imports.event(str(document_id))
    except EventNotFound:
        event = None
    if event is None:
        linked = rows(
            "select distinct e.id from public.financial_import_events e"
            " left join public.business_draft_sources l on l.draft_id=e.id and l.space_id=e.owner_space_id"
            " left join public.business_sources s on s.id=l.source_id and s.space_id=l.space_id"
            " left join public.financial_import_observations o on o.event_id=e.id and o.user_id=e.user_id"
            " where e.owner_space_id=%s and e.user_id=%s"
            " and (s.connection_id=%s or o.connection_id=%s) order by e.id",
            (space_id, owner_id, document_id, document_id),
        )
        if len(linked) > 1:
            candidates = tuple(imports.event(str(row["id"])) for row in linked)
            if any("business" in candidate.resolution for candidate in candidates):
                raise ActionError("invalid_input", "business_document_ambiguous")
        elif linked:
            event = imports.event(str(linked[0]["id"]))
    from argus.domain.business.config import business_receipt_documents_enabled

    documents_enabled = business_receipt_documents_enabled()
    if documents_enabled and event is not None and rows(
        "select 1 from public.business_receipt_documents"
        " where space_id=%s and parent_draft_id=%s limit 1",
        (space_id, event.id),
    ):
        raise ActionError("invalid_input", "business_document_ambiguous")

    attachments = rows(
        "select d.connection_id,d.draft,c.lease_until from public.financial_document_extractions d"
        " join public.financial_source_connections c on c.id=d.connection_id and c.user_id=d.user_id"
        " where c.owner_space_id=%s and c.user_id=%s and c.status<>'disconnected'"
        " and (c.id=%s or c.id in ("
        " select s.connection_id from public.business_sources s"
        " join public.business_draft_sources l on l.source_id=s.id and l.space_id=s.space_id"
        " where l.draft_id=%s and l.space_id=%s"
        " union select o.connection_id from public.financial_import_observations o"
        " where o.event_id=%s and o.user_id=%s)) for update of c,d",
        (
            space_id,
            owner_id,
            document_id,
            event.id if event else None,
            space_id,
            event.id if event else None,
            owner_id,
        ),
    )
    if (
        event is not None
        and attachments
        and rows(
            "select 1 from public.business_draft_sources l"
            " join public.business_sources s on s.id=l.source_id and s.space_id=l.space_id"
            " where l.space_id=%s and s.connection_id=any(%s) and l.draft_id<>%s"
            + (" and not argus_private.business_receipt_document_siblings("
               "l.space_id,s.connection_id,l.draft_id,%s)" if documents_enabled else "")
            + " union select 1 from public.financial_import_observations o"
            " join public.financial_import_events e on e.id=o.event_id and e.user_id=o.user_id"
            " where e.owner_space_id=%s and e.user_id=%s and o.connection_id=any(%s) and e.id<>%s"
            + (" and not argus_private.business_receipt_document_siblings("
               "e.owner_space_id,o.connection_id,e.id,%s)" if documents_enabled else "") + " limit 1",
            (
                space_id,
                [row["connection_id"] for row in attachments],
                event.id,
                *((event.id,) if documents_enabled else ()),
                space_id,
                owner_id,
                [row["connection_id"] for row in attachments],
                event.id,
                *((event.id,) if documents_enabled else ()),
            ),
        )
    ):
        raise ActionError("invalid_input", "business_document_ambiguous")
    if event is None and not attachments:
        raise ActionError("not_found", "business_record_not_found")
    return event, attachments, candidates


def _parent_lifetime(
    tx: ActionTransaction, child: str, deleting: bool, marker: DeletedDocument, now: datetime
) -> None:
    from argus.domain.business.receipt_documents import child_family

    family = child_family(tx.rows, tx.context.actor.space_id, child, live_only=True)
    if family is None:
        return
    parent_id, others = family
    parent = tx.imports.event(str(parent_id))
    standing = deletion(parent.state, parent.resolution)
    resolution = dict(parent.resolution)
    if deleting and not others and standing is None:
        resolution["deleted"] = marker.model_copy(update={
            "previous_state": PreviousDocumentState(state=parent.state, group="attention"),
        }).stored()
        state = "dismissed"
    elif not deleting and standing is not None:
        resolution.pop("deleted")
        state = standing.previous_state.state
    else:
        return
    tx.imports.put_event(replace(
        parent, state=state, resolution=resolution, version=parent.version + 1,
        updated_at=now,
    ))


def reading_uploads(tx: ActionTransaction, attachments: list[dict]) -> set[UUID]:
    now = datetime.now(timezone.utc)
    permission = BusinessReceiptConsentStore().status_on_connection(
        tx.connection, str(tx.context.actor.space_id), tx.context.owner_id
    )
    return {
        row["connection_id"]
        for row in attachments
        if row.get("draft") and DocumentDraft.model_validate(row["draft"]).read_pending(
            business_permission=permission, lease_until=row["lease_until"], now=now,
        )
    }


def _purge(tx: ActionTransaction, command: DocumentCommand) -> Applied:
    from argus.domain.business.actions.document_purge import purge

    purged = purge(
        tx.connection,
        tx.imports,
        space_id=tx.context.actor.space_id,
        owner_id=tx.context.owner_id,
        document_id=command.document_id,
        reason="owner",
        now=datetime.now(timezone.utc),
    )
    # A second purge, or one that lost the race to the expiry, ends in the
    # same state and lists no second Activity entry.
    return Applied(outcome="applied" if purged else "replayed")


def delete(
    tx: ActionTransaction, document_id: UUID, key: str, reason: DeletionReason
) -> Applied:
    """Delete one document for a reason, inside the caller's command."""

    return _change(
        tx, DocumentCommand(action="delete_document", document_id=document_id), key, reason
    )


def _change(
    tx: ActionTransaction,
    command: DocumentCommand,
    key: str,
    reason: DeletionReason | None = None,
) -> Applied:
    from argus.domain.business.actions.document_purge import was_purged

    if was_purged(tx.connection, tx.context.actor.space_id, command.document_id):
        raise ActionError("not_found", "business_document_purged")
    event, attachments, candidates = target(
        tx.rows,
        tx.imports,
        tx.context.actor.space_id,
        tx.context.owner_id,
        command.document_id,
    )
    document = attachments[0]["draft"] if attachments else None
    state = event.state if event else document["status"]
    resolution = dict(event.resolution if event else document.get("resolution", {}))
    marker = deletion(state, resolution)
    deleting = command.action == "delete_document"
    now = datetime.now(timezone.utc)
    activity = None
    if deleting and marker is None:
        accepted = event is not None and state == "accepted" and "business" in resolution
        if (
            (event is not None and state != "open" and not (accepted and reason is None))
            or state == "dismissed"
            or any(
                candidate.state not in ("open", "dismissed") for candidate in candidates
            )
        ):
            raise ActionError("invalid_input", "business_document_not_open")
        if reading_uploads(tx, attachments):
            raise ActionError("invalid_input", "business_document_reading")
        group = "attention"
        if accepted:
            activity = document_ledger.original_activity(event)
            if document_ledger.linked_reason(tx, event, activity) is not None:
                raise ActionError("invalid_input", "business_document_linked")
            document_ledger.set_reversed(tx, activity, now)
            group = None
        elif event is not None and "business" in resolution:
            from argus.domain.business.actions.listos import draft_standings
            from argus.domain.business.bandeja_group import draft_group, listo_reason

            standing = draft_standings(tx, (event,))[event.id]
            group = draft_group(listo_reason(standing))
        marker = DeletedDocument(
            actor=DeletingActor(actor_id=tx.context.actor.actor_id),
            at=now,
            key=key,
            previous_state=PreviousDocumentState(
                state=state,
                group=group,
                events={candidate.id: candidate.state for candidate in candidates},
            ),
            reason=reason,
        )
        resolution["deleted"] = marker.stored()
        state = "dismissed"
    elif not deleting:
        if marker is None:
            raise ActionError("invalid_input", "business_document_not_deleted")
        if not marker.can_restore(now):
            raise ActionError("invalid_input", "business_document_restore_expired")
        state = marker.previous_state.state
        if event is not None and state == "accepted":
            activity = document_ledger.original_activity(event)
            document_ledger.set_reversed(tx, activity, None)
        resolution.pop("deleted")
    else:
        if event is not None and marker.previous_state.state == "accepted":
            activity = document_ledger.original_activity(event)
        return Applied(
            outcome="applied",
            draft_id=event.id if event else None,
            activity_id=activity,
            purge_at=marker.purge_at,
        )
    if event is not None:
        tx.imports.put_event(
            replace(
                event,
                state=state,
                resolution=resolution,
                activity_id=str(activity) if activity and not deleting else None,
                version=event.version + 1,
                updated_at=now,
            )
        )
        _parent_lifetime(tx, event.id, deleting, marker, now)
        if not deleting:
            _recheck_duplicates(tx, (event.id,))
        return Applied(
            outcome="applied",
            draft_id=event.id,
            version=tx.imports.event(event.id).version,
            activity_id=activity,
            purge_at=marker.purge_at if deleting else None,
        )
    for candidate in candidates:
        candidate_state = (
            "dismissed" if deleting else marker.previous_state.events[candidate.id]
        )
        if candidate.state != candidate_state:
            tx.imports.put_event(
                replace(
                    candidate,
                    state=candidate_state,
                    version=candidate.version + 1,
                    updated_at=datetime.now(timezone.utc),
                )
            )
    updated = {
        **document,
        "status": state,
        "resolution": resolution,
        "version": document["version"] + 1,
    }
    tx.rows(
        "update public.financial_document_extractions set draft=%s"
        " where user_id=%s and connection_id=%s",
        (Jsonb(updated), tx.context.owner_id, command.document_id),
    )
    if not deleting:
        _recheck_duplicates(tx, tuple(candidate.id for candidate in candidates))
    return Applied(outcome="applied", purge_at=marker.purge_at if deleting else None)


def _recheck_duplicates(tx: ActionTransaction, event_ids: tuple[str, ...]) -> None:
    from argus.domain.business.actions.duplicate_resolution import attachment_signature

    for event_id in event_ids:
        if tx.imports.event(event_id).state == "open":
            flag_receipt_duplicates(
                tx.imports,
                event_id,
                lambda draft_id: attachment_signature(tx, draft_id),
                symmetric=True,
            )
