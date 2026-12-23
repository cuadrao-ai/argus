"""How a file that cannot be read is written down."""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from argus.domain.business.read_budget import READ_BUDGET_REFUSALS
from argus.domain.ingestion.connections import ConnectionRepository
from argus.domain.ingestion.connections_postgres import PostgresConnectionRepository
from argus.domain.ingestion.documents.models import DocumentDraft
from argus.domain.ingestion.documents.store import DocumentStore
from argus.domain.ingestion.whatsapp.held import (
    BoundPool,
    InMemoryHeldFiles,
    held_files,
    is_held,
)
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
    connections: ConnectionRepository,
    *,
    user_id: str,
    draft: DocumentDraft,
    holder: str,
    code: str,
    now: datetime,
    held_reason: Reason | None = None,
) -> DocumentDraft | None:
    """The one place a file settles on ``code``: the draft shows why, a held
    file's reason says so, and the connection records the failure as it
    releases ``holder``'s lease. A held file's reason is stored in the commit
    that releases the lease. None when the draft changed first: nothing was
    written."""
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
        if not store.update(
            user_id=user_id, draft=settled, expected_version=draft.version, holder=holder
        ):
            return None
    connection_id = draft.connection_id
    if is_held(draft) and held_reason is None:
        held_reason = refused_read_reason(code)
    failure = dict(
        connection_id=connection_id, holder=holder, code=code, status="error", now=now
    )
    if held_reason is None:
        connections.record_failure(**failure)
        return settled
    log_unread_routing(connection_id, held_reason, "read_refused")
    files = held_files(store)
    if isinstance(files, InMemoryHeldFiles):
        files.finish(user_id, connection_id, held_reason, now)
        connections.record_failure(**failure)
        return settled
    with files.pool.connection() as db, db.transaction():
        files.set_reason(db, user_id, connection_id, held_reason, now)
        PostgresConnectionRepository(BoundPool(db)).record_failure(**failure)
    return settled


def settle_unread_file(
    store: DocumentStore, *, user_id: str, draft: DocumentDraft, code: str, now: datetime
) -> None:
    """Settle a file nothing has read as a read that ended on ``code`` does. One
    a read holds or waits for, or already finished, stays as that read or the
    person left it."""
    files = held_files(store)
    connections = (
        store.connections
        if isinstance(files, InMemoryHeldFiles)
        else PostgresConnectionRepository(files.pool)
    )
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
                connections,
                user_id=user_id,
                draft=current,
                holder=holder,
                code=code,
                now=now,
            )
    finally:
        connections.release(connection_id=connection_id, holder=holder)
