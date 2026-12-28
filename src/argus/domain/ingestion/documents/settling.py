"""How a file that cannot be read is written down."""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from argus.domain.business.read_budget import READ_BUDGET_REFUSALS
from argus.domain.ingestion.connections import ConnectionNotFound
from argus.domain.ingestion.documents.models import DocumentDraft
from argus.domain.ingestion.documents.store import DocumentStore
from argus.domain.ingestion.whatsapp.held import finish_failed_write, is_held
from argus.domain.ingestion.whatsapp.routing import (
    Reason,
    log_unread_routing,
    refused_read_reason,
)

READING_WITHDRAWN = "document_reading_not_allowed"


def revised(draft: DocumentDraft, now: datetime, **changes: object) -> DocumentDraft:
    return draft.model_copy(
        update={**changes, "version": draft.version + 1, "updated_at": now}
    )


def waits_unread(code: str) -> bool:
    """A withdrawn permission or a spent budget is not a failure: the receipt
    waits saved and unread, the budget with its reason."""
    return code == READING_WITHDRAWN or code in READ_BUDGET_REFUSALS


def settle_failed_read(
    store: DocumentStore,
    *,
    user_id: str,
    draft: DocumentDraft,
    holder: str,
    code: str,
    now: datetime,
    held_reason: Reason | None = None,
) -> DocumentDraft | None:
    """The one place a file settles on ``code``, in one commit: the draft
    shows why, a held file's reason says so, and the connection records the
    failure as it releases ``holder``'s lease. Asked again with the same
    ``now`` once that commit is in, it writes nothing and answers the same.
    None when another writer changed the draft first: nothing was written."""
    settled = draft
    if draft.source_available:
        unread = waits_unread(code)
        settled = revised(
            draft,
            now,
            status="saved" if unread else "needs_attention",
            error_code=None if code == READING_WITHDRAWN else code,
            **({"consent": False} if unread else {}),
            source_available=code != "document_source_unavailable",
        )
    connection_id = draft.connection_id
    if is_held(draft) and held_reason is None:
        held_reason = refused_read_reason(code)

    def write(bound: DocumentStore) -> bool:
        if settled is not draft and not bound.update(
            user_id=user_id, draft=settled, expected_version=draft.version, holder=holder
        ):
            return False
        bound.connections.record_failure(
            connection_id=connection_id, holder=holder, code=code, status="error", now=now
        )
        return True

    if held_reason is None:
        with store.together() as bound:
            done = write(bound)
    else:
        done = finish_failed_write(store, user_id, draft, now, write, held_reason)
    if not done:
        try:
            row = store.connections.get_any_scope(
                user_id=user_id, connection_id=connection_id
            )
        except ConnectionNotFound:
            return None
        if not row.ended_at(now, code):
            return None
    if held_reason is not None:
        log_unread_routing(connection_id, held_reason, "read_refused")
    return settled


def settle_unread_file(
    store: DocumentStore, *, user_id: str, draft: DocumentDraft, code: str, now: datetime
) -> None:
    """Settle a file nothing has read as a read that ended on ``code`` does. One
    a read holds or waits for, or already finished, stays as that read or the
    person left it."""
    connections = store.connections
    connection_id, holder = draft.connection_id, str(uuid4())
    if not connections.lease(connection_id=connection_id, holder=holder, now=now):
        return
    try:
        current = store.draft(user_id=user_id, connection_id=connection_id)
        if (
            current is not None
            and current.sha256 == draft.sha256
            and (
                current.status == "saved"
                # Its last read failed for now, before it had an answer.
                or current.status == "needs_attention"
                and store.get(user_id=user_id, connection_id=connection_id) is None
            )
        ):
            settle_failed_read(
                store,
                user_id=user_id,
                draft=current,
                holder=holder,
                code=code,
                now=now,
            )
    finally:
        connections.release(connection_id=connection_id, holder=holder)
