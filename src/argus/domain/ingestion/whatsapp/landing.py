"""An assigned WhatsApp file's way into its Business, in two steps.

``assign`` runs in the request. It proves nothing itself: the caller hands it
the sender's proof. It writes the held rows to ``assigned`` and a Business file
whose bytes are not there yet, so the file shows as being read, and it tells
the documents worker in the same commit. ``land`` runs in the worker. It copies
the bytes inside the bucket, then places the reading the file already has, or
queues the file's first read. The Business file as ``assign`` staged it is the
only mark that a landing is owed (``held.OWED``): the landing's commit ends
it, so a crash or a deploy resumes the landing and nothing lands twice. Only
bytes that are gone end one as unavailable.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from loguru import logger

from argus.domain.business.authority import ActionError
from argus.domain.business.transactions import lock_owner, record_whatsapp_upload
from argus.domain.ingestion.connections import ConnectionNotFound, SourceConnection
from argus.domain.ingestion.documents.failures import classify, repeats
from argus.domain.ingestion.documents.models import DocumentDraft
from argus.domain.ingestion.documents.objects import (
    SourceStorageUnavailable,
    source_path,
)
from argus.domain.ingestion.documents.store_postgres import (
    PostgresDocumentStore,
    RebuiltCopy,
    lock_sources,
)
from argus.domain.ingestion.documents.wake import CHANNEL
from argus.domain.ingestion.whatsapp.held import HeldFile, HeldSource, PostgresHeldFiles
from argus.domain.owner_scope import PERSONAL, BusinessSpace
from argus.observability.envelope import capture_exception

if TYPE_CHECKING:
    from argus.domain.ingestion.documents.service import (
        DocumentOutcome,
        DocumentsService,
    )
    from argus.domain.ingestion.whatsapp.senders import Assignable

#: Files one statement lists for a pass.
PAGE = 20


def assign(
    service: DocumentsService,
    db: Any,
    row: HeldFile,
    held: HeldSource | None,
    proof: Assignable,
) -> DocumentOutcome | None:
    """Hand a held file to the Business ``proof`` names. None when that
    Business already holds these bytes: nothing was written."""
    from argus.domain.ingestion.documents.service import (
        DocumentOutcome,
        DocumentServiceError,
        document_ref,
    )

    now = service.hub.clock()
    if held is None:
        raise DocumentServiceError("held_file_unavailable")
    if held.lease_until is not None and held.lease_until > now:
        raise DocumentServiceError("document_busy", retryable=True)
    owner, space = proof.owner_id, str(proof.sender.context.actor.space_id)
    scope, original = BusinessSpace(space), held.draft
    lock_owner(db, owner)
    lock_sources(db, owner)
    target = service.hub.connections.claim(
        db,
        user_id=owner,
        source=service.source,
        external_ref=document_ref(owner, scope, original.sha256),
        label="Document",
        now=now,
        scope=scope,
    )
    if target is None:
        return None
    assert isinstance(service.store, PostgresDocumentStore)
    service.store.stage(
        db,
        user_id=owner,
        draft=DocumentDraft(
            connection_id=target,
            filename=original.filename,
            media_type=original.media_type,
            sha256=original.sha256,
            size_bytes=original.size_bytes,
            consent=True,
            business_reading_consent_id=proof.consent_id,
            source_text=original.source_text,
            status="queued",
            created_at=now,
            updated_at=now,
        ),
        rebuilt=RebuiltCopy(
            held.rebuilt_media_type, held.rebuilt_size_bytes, held.rebuilt_sha256
        )
        if held.rebuilt_path
        else None,
    )
    record_whatsapp_upload(db, proof.sender, target)
    if not PostgresHeldFiles(service.store).assign_messages(
        db, row, space, target, now
    ):
        raise DocumentServiceError("held_message_unavailable")
    return DocumentOutcome(target, False, 0, "queued")


def land_owed(service: DocumentsService, page: int = PAGE) -> set[str]:
    """Try each assigned file that waits, once. Returns the Business files the
    pass found waiting, landed or not."""
    found: set[str] = set()
    if not isinstance(service.store, PostgresDocumentStore):
        return found
    files, after = PostgresHeldFiles(service.store), None
    while True:
        waiting = files.unlanded(page, after)
        for user_id, connection_id, since in waiting:
            found.add(connection_id)
            try:
                land(service, user_id, connection_id)
            except Exception as error:
                capture_exception(error, job="whatsapp_landing")
                logger.warning(
                    "whatsapp_landing_failed connection_id={} failure_mode={}",
                    connection_id,
                    type(error).__name__,
                )
            after = (since, connection_id)
        if len(waiting) < page:
            return found


def land_first(service: DocumentsService, connection_id: str) -> None:
    """The bytes of this Business file arrived again. A file that still waits
    for its landing lands now, so the read it already has stays its only read.
    A caller inside a transaction of its own cannot start a landing, and one
    whose landing did not finish cannot go on: both are told to come back."""
    from argus.domain.ingestion.documents.service import DocumentServiceError

    if not isinstance(service.store, PostgresDocumentStore):
        return
    sender = PostgresHeldFiles(service.store).owing(connection_id)
    if sender is None:
        return
    if service.in_caller_transaction or not land(service, sender, connection_id):
        raise DocumentServiceError("document_busy", retryable=True)


def land(service: DocumentsService, user_id: str, connection_id: str) -> bool:
    """Place one assigned file in its Business, once. False leaves the landing
    owed: storage or a lock was not there, and a later pass tries again."""
    from argus.domain.ingestion.documents.service import DocumentServiceError

    assert isinstance(service.store, PostgresDocumentStore)
    files = PostgresHeldFiles(service.store)
    try:
        with files.landing(user_id, connection_id) as (db, row, held, owner):
            if row is not None:
                # A landing recovers only inside the savepoints it marks itself.
                _land(service.on_connection(db, recovers=False), db, row, held, owner)
    except (SourceStorageUnavailable, DocumentServiceError) as error:
        if isinstance(error, DocumentServiceError) and not error.retryable:
            raise
        logger.warning(
            "whatsapp_landing_waits connection_id={} failure_mode={}",
            connection_id,
            getattr(error, "code", type(error).__name__),
        )
        return False
    return True


def _land(
    scoped: DocumentsService, db: Any, row: HeldFile, held: HeldSource | None, owner: str
) -> None:
    from argus.domain.ingestion.documents.service import DocumentServiceError

    target, space = row.assigned_connection_id, row.assigned_space_id
    assert target is not None and space is not None
    scope = BusinessSpace(space)
    lock_owner(db, owner)
    lock_sources(db, owner)
    try:
        connection = scoped._connection(owner, target, scope=scope)
        draft = scoped._stored_draft(connection)
    except ConnectionNotFound:
        return
    except DocumentServiceError as error:
        if error.code not in ("document_disconnected", "document_source_unavailable"):
            raise
        # The Business file was deleted while it waited.
        return
    if draft.status != "queued" or draft.source_available:
        # Not the file the assignment staged: someone settled it since.
        return
    if held is None or not _copy(scoped, owner, held):
        scoped._update(
            owner,
            draft,
            status="needs_attention",
            consent=False,
            error_code="document_source_unavailable",
        )
        return
    draft = scoped._update(owner, draft, source_available=True)
    try:
        with db.transaction():
            _place(scoped, db, row, held, connection, draft)
    except (ActionError, DocumentServiceError) as error:
        if getattr(error, "retryable", False):
            raise
        withdrawn = error.code == "document_reading_not_allowed"
        logger.warning(
            "whatsapp_landing_refused connection_id={} code={}", target, error.code
        )
        scoped._update(
            owner,
            draft,
            status="saved",
            consent=False,
            error_code=None if withdrawn else error.code,
        )


def _copy(scoped: DocumentsService, owner: str, held: HeldSource) -> bool:
    """Put the file's bytes under the Business owner inside the bucket.
    False: they are gone, from the held copy and from the owner's path."""
    objects, sha256 = scoped.store.objects, held.draft.sha256
    wanted = [(held.source_path, "sealed")]
    if held.rebuilt_path:
        wanted.append((held.rebuilt_path, "rebuilt"))
    for path, kind in wanted:
        destination = source_path(user_id=owner, sha256=sha256, kind=kind)
        if path is None or path == destination:
            if not objects.exists(destination):
                return False
        elif objects.copy(path, destination) == "missing":
            return False
    return True


def _place(
    scoped: DocumentsService,
    db: Any,
    row: HeldFile,
    held: HeldSource,
    connection: SourceConnection,
    draft: DocumentDraft,
) -> None:
    """The record of a file that was read, or the first read of one that was not."""
    from argus.api.documents import bind_preparation, record_dispatch_preparation
    from argus.domain.business.actions.mutations import read_refusal
    from argus.domain.ingestion.documents.service import DocumentServiceError

    user, original, scope = row.user_id, row.connection_id, connection.scope
    owner, target = connection.user_id, connection.id
    now = scoped.hub.clock()
    destination = scoped.for_sender(user, scope)
    if not draft.reading_allowed(destination._business_permission(scope, owner)):
        raise DocumentServiceError("document_reading_not_allowed")
    batch = scoped.store.get(user_id=user, connection_id=original)
    if batch is None:
        if repeats(held.draft.error_code):
            # A held read that ``repeats`` is this file's read in the Business too.
            destination._update(
                owner,
                draft,
                status="needs_attention",
                consent=False,
                error_code=held.draft.error_code,
            )
        else:
            record_dispatch_preparation(destination, owner, target, scope=scope)
            db.execute("select pg_notify(%s,'')", (CHANNEL,))
        scoped._update(user, held.draft, status="saved", consent=False, error_code=None)
        return
    personal = scoped._connection(user, original, scope=PERSONAL)
    scoped._settle_held_charge(
        db, personal, held.draft, scope.space_id, now, landing=target
    )
    bind_preparation(destination, target, scope=scope)
    rebound = destination._rebind_batch(batch, target)
    holder = str(uuid.uuid4())
    connections = destination.hub.connections
    if not connections.lease(connection_id=target, holder=holder, now=now):
        raise DocumentServiceError("document_busy", retryable=True)
    if not destination.store.save(
        user_id=owner, connection_id=target, holder=holder, now=now, batch=rebound
    ):
        raise DocumentServiceError("document_lease_lost", retryable=True)
    try:
        destination._finish_read(connection, draft, rebound, holder, None, True)
    except ActionError as error:
        # A saved read the hand-off refuses lands as a refused web read does.
        if error.code != read_refusal(rebound):
            raise
        destination._settle_failed_read(
            connection, draft, holder, error.code, classify(error).kind
        )
    connections.release(connection_id=target, holder=holder)
