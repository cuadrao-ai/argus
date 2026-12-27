"""An assigned WhatsApp file's way into its Business, in two steps.

``assign`` runs in the request. It proves nothing itself: the caller hands it
the sender's proof. It writes the held rows to ``assigned`` and a Business file
whose bytes are not there yet, so the file shows as being read, and it tells
the documents worker in the same commit. ``land`` runs in the worker. It copies
the bytes inside the bucket with no lock and no connection held. Then one
transaction, which asks storage nothing, places the reading the file already
has, or queues the file's first read. The Business file as ``assign`` staged
it is the only mark that a landing is owed (``held.OWED``): the landing's
commit ends it, so a crash or a deploy resumes the landing and nothing lands
twice. Only bytes that are gone end one as unavailable. A landing that fails
for good leaves the file saved and unread, its source available while the
owner's copy is there. A copy whose Business file went meanwhile is erased.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, NamedTuple

from loguru import logger

from argus.domain.business.authority import ActionError
from argus.domain.business.transactions import lock_owner, record_whatsapp_upload
from argus.domain.ingestion.connections import ConnectionNotFound, SourceConnection
from argus.domain.ingestion.documents.failures import (
    classify,
    database_down,
    repeats,
)
from argus.domain.ingestion.documents.models import DocumentDraft
from argus.domain.ingestion.documents.objects import (
    SourceObjects,
    SourceStorageUnavailable,
)
from argus.domain.ingestion.documents.store_postgres import (
    PostgresDocumentStore,
    RebuiltCopy,
    lock_sources,
)
from argus.domain.ingestion.documents.wake import CHANNEL
from argus.domain.ingestion.whatsapp.held import (
    HeldFile,
    HeldSource,
    OwedLanding,
    PostgresHeldFiles,
)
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
#: The reason a Business file waits saved after a landing that failed for good.
LANDING_FAILED = "document_delivery_failed"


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
        read_person_id=row.user_id,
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


def land_owed(
    service: DocumentsService,
    page: int = PAGE,
    *,
    download_due: Callable[[], None] | None = None,
    reaction_due: Callable[[], None] | None = None,
) -> set[str]:
    """Try each assigned file that waits, once, and none after storage is down.
    Returns the Business files the pass found waiting, landed or not."""
    found: set[str] = set()
    if not isinstance(service.store, PostgresDocumentStore):
        return found
    files, after, storage_down = PostgresHeldFiles(service.store), None, False
    while True:
        if after is None and (download_due is not None or reaction_due is not None):
            now = service.hub.clock()
            rows = files.unlanded(
                page, after,
                check_downloads_at=now if download_due is not None else None,
                check_reactions_at=now if reaction_due is not None else None,
            )
            waiting = [row for row in rows if row[0]]
            signals = {row[1] for row in rows if not row[0]}
            if download_due is not None and "" in signals:
                download_due()
            if reaction_due is not None and "reaction" in signals:
                reaction_due()
        else:
            waiting = files.unlanded(page, after)
        for user_id, connection_id, since in waiting:
            found.add(connection_id)
            after = (since, connection_id)
            if storage_down:
                continue
            try:
                waited = _attempt(service, user_id, connection_id)
            except Exception as error:
                _failed(error, connection_id)
            else:
                storage_down = isinstance(waited, SourceStorageUnavailable)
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
    owed: storage, the database or a lock was not there, and a later pass
    tries again."""
    return _attempt(service, user_id, connection_id) is None


def _attempt(
    service: DocumentsService, user_id: str, connection_id: str
) -> Exception | None:
    """Land one assigned file, or settle it when its landing failed for good.
    Storage answers first, with no lock and no connection held. Then one
    transaction saves, and asks storage nothing. The error that leaves the
    landing owed, if one did."""
    assert isinstance(service.store, PostgresDocumentStore)
    files = PostgresHeldFiles(service.store)
    try:
        owed = files.owed(user_id, connection_id)
    except Exception as error:
        if not _waits(error):
            raise
        return _waiting(error, connection_id)
    if owed is None:
        return None
    copy = None
    try:
        copy = _copy(service.store.objects, owed)
        staged = _land(service, files, owed, copy)
    except Exception as error:
        if _waits(error):
            return _waiting(error, connection_id)
        _failed(error, connection_id)
        try:
            staged = _give_up(service, files, owed, copy, error)
        except Exception as settling:
            if not _waits(settling):
                raise
            return _waiting(settling, connection_id)
    if not staged:
        _drop(service.store, owed, connection_id)
    return None


def _waits(error: Exception) -> bool:
    """Whether a landing that raised ``error`` can land on a later try."""
    return (
        getattr(error, "retryable", False) is True
        or isinstance(error, SourceStorageUnavailable)
        or database_down(error)
    )


def _waiting(error: Exception, connection_id: str) -> Exception:
    logger.warning(
        "whatsapp_landing_waits connection_id={} failure_mode={}",
        connection_id,
        getattr(error, "code", type(error).__name__),
    )
    return error


def _failed(error: Exception, connection_id: str) -> None:
    capture_exception(error, job="whatsapp_landing")
    logger.warning(
        "whatsapp_landing_failed connection_id={} failure_mode={}",
        connection_id,
        type(error).__name__,
    )


class _OwnerCopy(NamedTuple):
    """What storage answered for one landing, before any lock."""

    #: The sealed copy is at the path the Business file names.
    sealed: bool
    #: The rebuilt copy the Business file names could not be put there.
    rebuilt_lost: bool


def _copy(objects: SourceObjects, owed: OwedLanding) -> _OwnerCopy:
    """Put the file's bytes under the Business owner inside the bucket. A
    sealed copy that is not there means the original is gone, from the held
    copy and from the owner's path. A rebuilt copy that is not there, because
    it is being written or was lost, leaves the Business file as one never
    rebuilt, and is built when needed."""
    held = owed.source

    def there(path: str | None, destination: str) -> bool:
        if path is None or path == destination:
            return objects.exists(destination)
        return objects.copy(path, destination) != "missing"

    if not there(held.source_path if held else None, owed.sealed_path):
        return _OwnerCopy(False, False)
    rebuilt = held.rebuilt_path if held else None
    return _OwnerCopy(
        True,
        bool(rebuilt and owed.rebuilt_path and not there(rebuilt, owed.rebuilt_path)),
    )


def _staged(
    scoped: DocumentsService, owed: OwedLanding, fresh: OwedLanding | None
) -> tuple[SourceConnection, DocumentDraft] | None:
    """The Business file as the assignment staged it, read under the locks.
    None once it was deleted or settled. Storage answered for the objects the
    rows named then: a file whose rows name other objects now waits."""
    from argus.domain.ingestion.documents.service import DocumentServiceError

    if fresh is None:
        return None
    if not owed.same_objects(fresh):
        raise DocumentServiceError("document_busy", retryable=True)
    target, space = fresh.file.assigned_connection_id, fresh.file.assigned_space_id
    assert target is not None and space is not None
    try:
        connection = scoped._connection(fresh.owner, target, scope=BusinessSpace(space))
        draft = scoped._stored_draft(connection)
    except ConnectionNotFound:
        return None
    except DocumentServiceError as error:
        if error.code not in ("document_disconnected", "document_source_unavailable"):
            raise
        # The Business file was deleted while it waited.
        return None
    if draft.status != "queued" or draft.source_available:
        # Not the file the assignment staged: someone settled it since.
        return None
    return connection, draft


def _land(
    service: DocumentsService,
    files: PostgresHeldFiles,
    owed: OwedLanding,
    copy: _OwnerCopy,
) -> bool:
    """Save the landing. False when the Business file is not staged any more."""
    from argus.domain.ingestion.documents.service import DocumentServiceError

    with files.landing(owed) as (db, fresh):
        # A landing recovers only inside the savepoints it marks itself.
        scoped = service.on_connection(db, recovers=False)
        staged = _staged(scoped, owed, fresh)
        if staged is None:
            return False
        assert fresh is not None
        connection, draft = staged
        held, owner, target = fresh.source, fresh.owner, connection.id
        if held is None or not copy.sealed:
            if copy.sealed:
                scoped._update(
                    owner,
                    draft,
                    status="saved",
                    consent=False,
                    error_code=LANDING_FAILED,
                    source_available=True,
                )
            else:
                scoped._update(
                    owner,
                    draft,
                    status="needs_attention",
                    consent=False,
                    error_code="document_source_unavailable",
                )
            return True
        if copy.rebuilt_lost:
            db.execute(
                "update public.financial_document_extractions set rebuilt_bucket=null,"
                "rebuilt_path=null,rebuilt_media_type=null,rebuilt_size_bytes=null,"
                "rebuilt_sha256=null where user_id=%s and connection_id=%s",
                (owner, target),
            )
        draft = scoped._update(owner, draft, source_available=True)
        try:
            with db.transaction():
                _place(scoped, db, fresh.file, held, connection, draft)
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
        return True


def _give_up(
    service: DocumentsService,
    files: PostgresHeldFiles,
    owed: OwedLanding,
    copy: _OwnerCopy | None,
    error: Exception,
) -> bool:
    """The Business file waits saved and unread with the failure's code, as a
    refused landing does, so no pass tries it again. False when it is not
    staged any more. Storage or the database that cannot answer raises, and
    the landing stays owed."""
    code = getattr(error, "code", None)
    if copy is None:
        # The copy itself failed: whether the owner's path holds the bytes.
        copy = _OwnerCopy(service.store.objects.exists(owed.sealed_path), False)
    with files.landing(owed) as (db, fresh):
        scoped = service.on_connection(db, recovers=False)
        staged = _staged(scoped, owed, fresh)
        if staged is None:
            return False
        scoped._update(
            owed.owner,
            staged[1],
            status="saved",
            consent=False,
            error_code=code if isinstance(code, str) else LANDING_FAILED,
            source_available=copy.sealed,
        )
        return True


def _drop(store: PostgresDocumentStore, owed: OwedLanding, connection_id: str) -> None:
    """The Business file went while its bytes were being copied: a copy that
    no row names is erased."""
    try:
        store.drop_unnamed(
            user_id=owed.owner,
            paths=[path for path in (owed.sealed_path, owed.rebuilt_path) if path],
        )
    except Exception as error:
        if not _waits(error):
            capture_exception(error, job="whatsapp_landing")
        logger.warning(
            "whatsapp_landing_copy_not_erased connection_id={} failure_mode={}",
            connection_id,
            type(error).__name__,
        )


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
