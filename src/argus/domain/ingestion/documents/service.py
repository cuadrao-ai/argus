"""Capture first; preparation feeds reconciliation without financial writes."""

from __future__ import annotations

import asyncio
import hashlib
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass, replace
from datetime import datetime
from functools import cache, partial
from typing import TYPE_CHECKING, Protocol, TypeVar

from loguru import logger

from argus.domain.business.config import business_receipt_documents_enabled
from argus.domain.business.document_type import DocumentType
from argus.domain.business.read_budget import READ_BUDGET_REFUSALS
from argus.domain.document_geometry import ReceiptDocumentCrop
from argus.domain.ingestion.connections import (
    LIVE,
    ConnectionNotFound,
    DuplicateConnection,
    SourceConnection,
)
from argus.domain.ingestion.contract import ImportCandidate, SourceKind, SourceRef
from argus.domain.ingestion.documents.breaker import (
    Admission,
    AdmittedCall,
    ReadBreaker,
    ask_breaker,
)
from argus.domain.ingestion.documents.config import (
    CAPTURES_AT_ONCE,
    MAX_PROVIDER_CALLS,
    PROVIDER_CALLS_PER_READ,
)
from argus.domain.ingestion.documents.failures import (
    READS_PAUSED,
    FailureKind,
    alert_config,
    answer_kept,
    classify,
    database_down,
    held_back,
    next_take,
    provider_answered,
    repeats,
)
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    DocumentExtractionError,
    DraftProposal,
    DraftStatus,
    ExtractionBatch,
    ListedRead,
    PreparationJob,
    ReceiptDetails,
)
from argus.domain.ingestion.documents.objects import (
    IMAGE_MEDIA_TYPES,
    SourceStorageUnavailable,
    connection_prefix,
)
from argus.domain.ingestion.documents.preparation import (
    PreparedDocument,
    join_documents,
    prepare_document,
    validate_source,
)
from argus.domain.ingestion.documents.read_log import (
    ReadTimes,
    elapsed_ms,
    log_read,
    log_ready,
)
from argus.domain.ingestion.documents.rebuilt import (
    ensure_rebuilt_image,
    judged_the_file,
    keep_verdict,
)
from argus.domain.ingestion.documents.settling import (
    revised,
    settle_failed_read,
    waits_unread,
)
from argus.domain.ingestion.documents.storage_text import clean_extracted_text
from argus.domain.ingestion.documents.store import (
    CaptureHook,
    DocumentStore,
    DocumentTypeConflict,
    PairRead,
    download_source,
)
from argus.domain.ingestion.documents.store_postgres import PostgresDocumentStore
from argus.domain.ingestion.hub import IngestionHub
from argus.domain.ingestion.whatsapp.config import load_whatsapp_settings
from argus.domain.ingestion.whatsapp.held import (
    MARK,
    OWED,
    InMemoryHeldFiles,
    PostgresHeldFiles,
    finish_failed_write,
    held_files,
    is_held,
)
from argus.domain.ingestion.whatsapp.routing import (
    Routing,
    Trigger,
    log_routing,
    route_read,
)
from argus.domain.owner_scope import PERSONAL, BusinessSpace, OwnerScope, space_id

if TYPE_CHECKING:
    from psycopg import Connection

    from argus.domain.business.actions import BusinessActions
    from argus.domain.business.contracts.actions import Applied
    from argus.domain.business.contracts.dgii import TaxId
    from argus.domain.ingestion.whatsapp.held import HeldFile, HeldSource, Reason
    from argus.domain.ingestion.whatsapp.senders import Assignable

T = TypeVar("T")

# Marks a batch the owner entered by hand: one purchase, nothing read.
ENTERED_BY_OWNER = {"entered_by": "owner"}


def _read_without_draft(connection: SourceConnection) -> DocumentDraft:
    return DocumentDraft(
        connection_id=connection.id,
        filename="document",
        media_type="",
        sha256="",
        size_bytes=0,
        source_available=False,
        status="review_ready",
        created_at=connection.created_at,
        updated_at=connection.updated_at,
    )


def entered_by_owner(batch: ExtractionBatch | ListedRead | None) -> bool:
    return batch is not None and batch.entered_by == "owner"


def owner_entry_id(sha256: str) -> str:
    """The one purchase an owner enters by hand for a document, before or
    after it was read, so a repeat delivers the same observation."""

    return f"{sha256}:entered-by-owner"


def owner_purchase(draft: DocumentDraft, now: datetime) -> ImportCandidate:
    venta = draft.document_type == "venta"
    return ImportCandidate(
        source=SourceRef(
            source="statement",
            connection_id=draft.connection_id,
            external_id=owner_entry_id(draft.sha256),
            observed_at=now,
        ),
        evidence="transaction",
        direction="inflow" if venta else "outflow",
        kind_hint="income" if venta else "expense",
        uncertain=frozenset({"amount", "currency", "occurred_on"}),
    )


def lease_live(connection: SourceConnection, now: datetime) -> bool:
    return connection.lease_until is not None and connection.lease_until > now


class Extractor(Protocol):
    def prepare(
        self, content: bytes, media_type: str, *, rebuilt_image: bytes | None = None
    ) -> PreparedDocument: ...

    async def extract(
        self,
        *,
        content: bytes,
        filename: str,
        media_type: str,
        connection_id: str,
        observed_at: datetime,
        prepared: PreparedDocument | None = None,
        before_request: Callable[[], Awaitable[None]] | None = None,
        receipt_documents: bool = False,
    ) -> ExtractionBatch: ...


class ReadBudget(Protocol):
    def charge(self, business_id: str, now: datetime) -> str | None:
        """Count one read for this Business now, or return why it may not start."""


class DocumentServiceError(RuntimeError):
    def __init__(self, code: str, *, retryable: bool = False) -> None:
        super().__init__(code)
        self.code, self.retryable = code, retryable


def refuse_repeat(draft: DocumentDraft) -> None:
    """Refuse another read of a file whose last read ``repeats``. The refusal
    carries the code that read ended on, so a caller that writes the refusal
    on the draft leaves it as it is."""

    if repeats(draft.error_code):
        raise DocumentServiceError(draft.error_code)


def stored_filename(filename: str) -> str:
    """Without control or format characters (bidi overrides included), so a
    stored name can neither break a log line nor disguise its extension."""

    kept = "".join(c for c in filename if unicodedata.category(c) not in ("Cc", "Cf"))
    return kept[:80] or "document"


def document_ref(
    user_id: str, scope: OwnerScope, digest: str, namespace: str | None = None
) -> str:
    """The connection reference for one file in one scope.

    References are globally unique, so the same bytes uploaded in Personal and
    in Business must differ. The Personal form is the original one, unchanged.
    The same bytes under a ``namespace`` are an upload of their own.
    """

    space = space_id(scope)
    owner = user_id if space is None else f"{user_id}:{space}"
    ref = hashlib.sha256(f"{owner}:{digest}".encode()).hexdigest()
    return ref if namespace is None else f"{namespace}:{ref}"


@dataclass(frozen=True)
class DocumentOutcome:
    connection_id: str
    replayed: bool
    candidate_count: int
    status: DraftStatus = "saved"


@dataclass(frozen=True)
class Written:
    """What the outcome commit of a finished read writes, at its instant."""

    at: datetime
    draft: DocumentDraft
    attached: Applied | None = None
    #: Where the read of a held file sent it: the Business, and what landed there.
    routed: tuple[str, DocumentOutcome] | None = None
    #: The routing line of a held file, said once the commit is in.
    routing: Routing | None = None


@dataclass(frozen=True)
class ReceiptRead:
    draft: DocumentDraft
    read_pending: bool
    #: As ``DocumentStore.listed_reads`` returns it.
    batch: ListedRead | ExtractionBatch | None
    #: False when ``draft`` stands in for a read that has no stored draft yet.
    stored: bool


class DocumentsService:
    source: SourceKind = "statement"

    def __init__(
        self,
        hub: IngestionHub,
        store: DocumentStore,
        extractor: Extractor,
        *,
        business_actions: BusinessActions | None = None,
        business_preparation_required: bool = False,
        read_budget: ReadBudget | None = None,
        read_breaker: ReadBreaker | None = None,
        captures_at_once: int = CAPTURES_AT_ONCE,
    ) -> None:
        self.hub, self.store, self.extractor = hub, store, extractor
        # Captures this process runs at once. The store guards the data: one
        # file's bytes and row are written by one capture at a time.
        self._capture_slot = asyncio.Semaphore(captures_at_once)
        self.business_actions = business_actions
        # The owner's stored receipt-reading setting: the only consent for a
        # Business read, asked again at the moment of each read.
        self.business_receipt_consent = None
        # Reads a Business may start today and this month, charged just before
        # the provider is reached, whichever channel the receipt came from.
        self.read_budget = read_budget
        self.read_breaker = read_breaker  # Stops sends while the provider fails.
        # An app with a Postgres pool never falls back to legacy Business
        # delivery; without a pool there is no canonical wiring to require.
        self.business_preparation_required = business_preparation_required
        #: True for the copy ``on_connection`` binds to a caller's transaction.
        self.in_caller_transaction = False
        hub.register(self)

    def revoke(self, connection: SourceConnection, credential: str | None) -> None:
        """An uploaded document has no provider grant to revoke."""

    def forget(self, connection: SourceConnection) -> None:
        self.store.forget(user_id=connection.user_id, connection_id=connection.id)

    def _connection(
        self, user_id: str, connection_id: str, *, scope: OwnerScope
    ) -> SourceConnection:
        row = self.hub.connections.get(
            user_id=user_id, connection_id=connection_id, scope=scope
        )
        if row.source != self.source:
            raise ConnectionNotFound()
        if row.status not in LIVE:
            raise DocumentServiceError("document_disconnected")
        return row

    def get(
        self, *, user_id: str, connection_id: str, scope: OwnerScope
    ) -> DocumentDraft:
        return self._stored_draft(self._connection(user_id, connection_id, scope=scope))

    def _stored_draft(self, connection: SourceConnection) -> DocumentDraft:
        user_id, connection_id = connection.user_id, connection.id
        draft = self.store.draft(user_id=user_id, connection_id=connection_id)
        if draft is None:
            if self.store.get(user_id=user_id, connection_id=connection_id) is None:
                raise DocumentServiceError("document_source_unavailable")
            return _read_without_draft(connection)
        # An expired attempt is the sweep's to settle; a read never settles it.
        return draft

    def _read_source(self, user_id: str, connection_id: str) -> bytes:
        try:
            content = self.store.source(user_id=user_id, connection_id=connection_id)
        except SourceStorageUnavailable:
            raise DocumentServiceError(
                "document_storage_unavailable", retryable=True
            ) from None
        if content is None:
            raise DocumentServiceError("document_source_unavailable")
        return content

    def _keeps_image_of(self, user_id: str, draft: DocumentDraft) -> str:
        """The file whose row names the rebuilt copy of ``draft``'s image."""
        previous = draft.resolution.get("held_image_source")
        if previous is not None and is_held(draft):
            # The rebuilt image is keyed by sender and digest. Keep its original
            # owner so an independently expiring resend never pins that path.
            origin = self.get(user_id=user_id, connection_id=previous, scope=PERSONAL)
            if not is_held(origin) or origin.sha256 != draft.sha256:
                raise DocumentServiceError("document_source_changed")
            return origin.connection_id
        return draft.connection_id

    def readable_copy(
        self, user_id: str, draft: DocumentDraft, *, source_content: bytes | None = None
    ) -> tuple[str, bytes] | None:
        """What a person or a read opens: an image's rebuilt copy, built when
        missing, or the file itself. The caller has authorized it."""
        if draft.media_type not in IMAGE_MEDIA_TYPES:
            return download_source(
                self.store, user_id=user_id, connection_id=draft.connection_id
            )
        keeper = self._keeps_image_of(user_id, draft)
        try:
            return ensure_rebuilt_image(
                store=self.store,
                user_id=user_id,
                connection_id=keeper,
                source_content=source_content,
            )
        except DocumentExtractionError as error:
            if keeper != draft.connection_id and judged_the_file(error):
                keep_verdict(self.store, user_id, draft, error.code)
            raise

    def source_bytes(
        self, *, user_id: str, connection_id: str, scope: OwnerScope
    ) -> bytes:
        """A draft whose stored object is gone says so (``source_available``
        false) instead of promising a source that cannot be read."""

        self._connection(user_id, connection_id, scope=scope)
        try:
            try:
                draft = self.store.draft(user_id=user_id, connection_id=connection_id)
                source = (
                    self.readable_copy(user_id, draft) if draft is not None else None
                )
                self._connection(user_id, connection_id, scope=scope)
            except SourceStorageUnavailable:
                raise DocumentServiceError(
                    "document_storage_unavailable", retryable=True
                ) from None
            if source is None:
                raise DocumentServiceError("document_source_unavailable")
            return source[1]
        except DocumentServiceError as error:
            if error.code == "document_source_unavailable":
                draft = self.store.draft(user_id=user_id, connection_id=connection_id)
                if (
                    draft is not None
                    and draft.source_available
                    and draft.status != "preparing"
                ):
                    try:
                        self._update(user_id, draft, source_available=False)
                    except DocumentServiceError:
                        pass
            raise

    def _update(
        self,
        user_id: str,
        draft: DocumentDraft,
        *,
        holder: str | None = None,
        claim: str | None = None,
        read_person_id: str | None = None,
        **changes: object,
    ) -> DocumentDraft:
        updated = self.revise(draft, **changes)
        if not self.store.update(
            user_id=user_id,
            draft=updated,
            expected_version=draft.version,
            holder=holder,
            claim=claim,
            read_person_id=read_person_id,
        ):
            raise DocumentServiceError("document_version_conflict", retryable=True)
        return updated

    def revise(self, draft: DocumentDraft, **changes: object) -> DocumentDraft:
        return revised(draft, self.hub.clock(), **changes)

    def update_proposal(
        self,
        *,
        user_id: str,
        connection_id: str,
        version: int,
        proposal: DraftProposal,
        scope: OwnerScope,
    ) -> DocumentDraft:
        draft = self.get(user_id=user_id, connection_id=connection_id, scope=scope)
        if draft.status == "dismissed":
            raise DocumentServiceError("business_document_deleted")
        if version != draft.version or draft.status == "preparing":
            raise DocumentServiceError("document_version_conflict", retryable=True)
        return self._update(user_id, draft, proposal=proposal)

    def on_connection(self, db: Connection, *, recovers: bool = True) -> DocumentsService:
        """Use the caller's transaction for publication, preparation and settlement.
        Each borrow marks a savepoint, so a caller can recover from a failure
        inside one. ``recovers`` false marks none: that caller recovers only
        inside the savepoints it marks itself."""
        from argus.domain.business.actions import BusinessActions
        from argus.domain.ingestion.connections_postgres import (
            PostgresConnectionRepository,
        )
        from argus.domain.postgres_connection import BorrowedConnection

        class Savepoints(BorrowedConnection):
            @contextmanager
            def connection(self, timeout: float | None = None) -> Iterator[Connection]:
                # Repository calls can recover a duplicate-key error inside this transaction.
                with db.transaction():
                    yield db

        pool = Savepoints(db) if recovers else BorrowedConnection(db)
        assert isinstance(self.store, PostgresDocumentStore)
        scoped = copy(self)
        scoped.in_caller_transaction = True
        scoped.hub = copy(self.hub)
        scoped.hub.connections = PostgresConnectionRepository(pool)
        scoped.store = PostgresDocumentStore(pool, self.store.objects)
        if self.business_actions is not None:
            scoped.business_actions = BusinessActions(pool, self.business_actions.imports)
        if self.business_receipt_consent is not None:
            scoped.business_receipt_consent = copy(self.business_receipt_consent)
            scoped.business_receipt_consent.pool = pool
        return scoped

    def for_sender(self, person_id: str, scope: BusinessSpace) -> DocumentsService:
        """Bind a delivery to the sender's current grant."""
        from argus.api.business_drafts import bind_to_grant
        from argus.domain.business.contracts.authority import TrustedActor
        from argus.domain.ingestion.reconcile.service import ReconciliationService

        if self.business_actions is None or not isinstance(
            self.hub.sink, ReconciliationService
        ):
            return self
        context = self.business_actions.resolve_actor(
            TrustedActor(actor_id=person_id, actor_kind="member", space_id=scope.space_id)
        )
        return bind_to_grant(self, self.hub, self.business_actions, context, "prepare")[0]

    async def upload(
        self,
        *,
        user_id: str,
        content: bytes,
        filename: str,
        media_type: str,
        consent: bool = False,
        proposal: DraftProposal | None = None,
        source_text: str | None = None,
        scope: OwnerScope,
        on_capture: CaptureHook | None = None,
        context_only: bool = False,
        document_type: DocumentType | None = None,
        defer_capture: bool = False,
        namespace: str | None = None,
        read_person_id: str | None = None,
    ) -> DocumentOutcome:
        """Save the bytes, or leave publication to a delivery's settlement."""
        consent_id = None
        if space_id(scope) is not None:
            permission = await asyncio.to_thread(
                self._business_permission, scope, user_id
            )
            consent = permission["enabled"] and not context_only
            consent_id = permission["consent_id"] if consent else None

        return await self.capture(
            partial(
                self._upload,
                user_id=user_id,
                content=content,
                filename=filename,
                media_type=media_type,
                consent=consent,
                proposal=proposal,
                source_text=source_text,
                scope=scope,
                on_capture=on_capture,
                consent_id=consent_id,
                document_type=document_type,
                defer_capture=defer_capture,
                namespace=namespace,
                read_person_id=read_person_id,
            )
        )

    async def capture(self, save: Callable[[], T]) -> T:
        """Run ``save``, which stores a file, off the event loop and inside one
        of the captures this process runs at once."""

        def settle() -> T | BaseException:
            try:
                return save()
            except BaseException as error:
                # SystemExit/KeyboardInterrupt must travel as data: raising
                # either inside the worker Task stops the caller's event loop.
                return error

        async with self._capture_slot:
            worker = asyncio.create_task(asyncio.to_thread(settle))
            try:
                result = await asyncio.shield(worker)
            except asyncio.CancelledError:
                # A thread cannot be cancelled. Keep its slot and caller alive
                # until the write settles, even if cancellation repeats.
                while not worker.done():
                    try:
                        await asyncio.shield(worker)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                if not worker.cancelled():
                    worker.exception()
                raise
            if isinstance(result, BaseException):
                raise result
            return result

    def _upload(
        self,
        *,
        user_id: str,
        content: bytes,
        filename: str,
        media_type: str,
        consent: bool,
        proposal: DraftProposal | None,
        source_text: str | None,
        scope: OwnerScope,
        on_capture: CaptureHook | None,
        consent_id: str | None = None,
        document_type: DocumentType | None = None,
        namespace: str | None = None,
        defer_capture: bool = False,
        read_person_id: str | None = None,
    ) -> DocumentOutcome:
        validate_source(content, media_type)
        digest = hashlib.sha256(content).hexdigest()
        external_ref = document_ref(user_id, scope, digest, namespace)
        replayed = False
        try:
            connection = self.hub.connections.create(
                user_id=user_id,
                source=self.source,
                external_ref=external_ref,
                label="Document",
                now=self.hub.clock(),
                scope=scope,
            )
        except DuplicateConnection as error:
            if error.elsewhere:
                raise DocumentServiceError("document_unavailable") from None
            connection = self._connection(user_id, error.existing_id, scope=scope)
            replayed = True
            if space_id(scope) is not None:
                from argus.domain.ingestion.whatsapp.landing import land_first

                land_first(self, connection.id)
        queue_read = consent and not defer_capture
        draft = DocumentDraft(
            connection_id=connection.id,
            filename=stored_filename(filename),
            media_type=media_type,
            proposal=proposal or DraftProposal(),
            sha256=digest,
            resolution={MARK: True} if namespace == MARK and scope == PERSONAL else {},
            size_bytes=len(content),
            consent=queue_read,
            business_reading_consent_id=consent_id,
            source_text=source_text,
            document_type=document_type,
            status="queued" if queue_read else "saved",
            source_available=not defer_capture,
            created_at=self.hub.clock(),
            updated_at=self.hub.clock(),
        )
        try:
            captured = self.store.capture(
                user_id=user_id, draft=draft, content=content, on_capture=on_capture,
                read_person_id=read_person_id or user_id,
            )
        except SourceStorageUnavailable:
            raise DocumentServiceError(
                "document_storage_unavailable", retryable=True
            ) from None
        except DocumentTypeConflict:
            raise DocumentServiceError("document_type_conflict") from None
        if not captured:
            raise DocumentServiceError("document_disconnected")
        return self.outcome(
            user_id=user_id, connection_id=connection.id, replayed=replayed, scope=scope
        )

    def publish_capture(
        self,
        *,
        user_id: str,
        connection_id: str,
        scope: OwnerScope,
        error_code: str | None = None,
    ) -> DocumentDraft:
        """Make a staged capture available after its delivery has been accepted."""
        draft = self.get(user_id=user_id, connection_id=connection_id, scope=scope)
        if not draft.source_available:
            draft = self._update(
                user_id,
                draft,
                source_available=True,
                error_code=error_code if error_code is not None else draft.error_code,
            )
        return draft

    def outcome(
        self, *, user_id: str, connection_id: str, replayed: bool, scope: OwnerScope
    ) -> DocumentOutcome:
        draft = self.get(user_id=user_id, connection_id=connection_id, scope=scope)
        batch = self.store.get(user_id=user_id, connection_id=connection_id)
        return DocumentOutcome(
            connection_id, replayed, len(batch.candidates) if batch else 0, draft.status
        )

    def release_queued(
        self, *, user_id: str, connection_id: str, scope: OwnerScope, code: str
    ) -> None:
        """A queued read that could not start waits saved, unread, with its reason.
        One store write checks and releases, so a dispatch that records an
        attempt for this version, or any writer that moves the draft, keeps it."""

        draft = self.get(user_id=user_id, connection_id=connection_id, scope=scope)
        if draft.status == "queued":
            released = self.revise(draft, status="saved", consent=False, error_code=code)
            finish_failed_write(
                self.store, user_id, draft, self.hub.clock(),
                lambda store: store.update(
                    user_id=user_id, draft=released,
                    expected_version=draft.version, unstarted=True,
                ),
            )

    def _business_permission(self, scope: OwnerScope, user_id: str) -> dict:
        """The owner's setting for this Business; off when the service has none."""

        if self.business_receipt_consent is None:
            return {"enabled": False, "consent_id": None}
        return self.business_receipt_consent.status(space_id(scope), user_id)

    def _reading_allowed(self, user_id: str, connection_id: str) -> bool:
        """A Personal upload carries its own consent. A Business receipt is read
        only under the owner's current setting, the one it was queued under."""

        row = self.hub.connections.get_any_scope(
            user_id=user_id, connection_id=connection_id
        )
        if space_id(row.scope) is None:
            return True
        draft = self.store.draft(user_id=user_id, connection_id=connection_id)
        return bool(
            draft and draft.reading_allowed(self._business_permission(row.scope, user_id))
        )

    def get_with_read_pending(
        self, *, user_id: str, connection_id: str, scope: OwnerScope
    ) -> tuple[DocumentDraft, bool]:
        connection = self._connection(user_id, connection_id, scope=scope)
        draft = self._stored_draft(connection)
        return draft, self._read_pending(
            draft,
            connection,
            scope,
            lambda: self._business_permission(scope, user_id),
            self.hub.clock(),
        )

    def receipt_reads(
        self,
        *,
        user_id: str,
        connections: Sequence[SourceConnection],
        scope: OwnerScope,
    ) -> dict[str, ReceiptRead]:
        """``get_with_read_pending`` of every live upload in ``connections``
        and what a list row uses of its read, from one store read. An upload
        whose source is unavailable is left out."""

        stored = self.store.listed_reads(
            user_id=user_id, connection_ids=[connection.id for connection in connections]
        )
        permission = cache(lambda: self._business_permission(scope, user_id))
        now = self.hub.clock()
        found = {}
        for connection in connections:
            draft, batch = stored.get(connection.id, (None, None))
            saved = draft is not None
            if not saved:
                if batch is None:
                    continue
                draft = _read_without_draft(connection)
            found[connection.id] = ReceiptRead(
                draft, self._read_pending(draft, connection, scope, permission, now), batch, saved
            )
        return found

    @staticmethod
    def _read_pending(
        draft: DocumentDraft,
        connection: SourceConnection,
        scope: OwnerScope,
        permission: Callable[[], dict],
        now: datetime,
    ) -> bool:
        return draft.read_pending(
            business_permission=permission()
            if draft.status == "queued" and space_id(scope) is not None
            else None,
            lease_until=connection.lease_until,
            now=now,
        )

    def queue(
        self,
        *,
        user_id: str,
        connection_id: str,
        consent: bool,
        scope: OwnerScope,
        expected_version: int | None = None,
        read_person_id: str | None = None,
    ) -> DocumentOutcome:
        """``expected_version`` queues only the draft its caller chose: one
        that moved since is someone else's, and is left to them."""

        draft = self.get(user_id=user_id, connection_id=connection_id, scope=scope)
        if expected_version is not None and draft.version != expected_version:
            raise DocumentServiceError("document_version_conflict", retryable=True)
        if draft.status == "dismissed":
            raise DocumentServiceError("business_document_deleted")
        if draft.status == "preparing":
            raise DocumentServiceError("document_busy", retryable=True)
        batch = self.store.get(user_id=user_id, connection_id=connection_id)
        if entered_by_owner(batch):
            # Preparing now would read a second purchase from the same receipt.
            raise DocumentServiceError("document_entered_by_owner")
        if batch is None:
            refuse_repeat(draft)
            if not consent:
                raise DocumentServiceError("document_extraction_consent_required")
            if not draft.source_available:
                raise DocumentServiceError("document_source_unavailable")
            if space_id(scope) is not None:
                permission = self._business_permission(scope, user_id)
                if not permission["enabled"]:
                    # A click is a fresh action: it is told why nothing was queued.
                    raise DocumentServiceError("business_receipt_reading_off")
                draft = self._update(
                    user_id, draft, business_reading_consent_id=permission["consent_id"]
                )
            self._update(
                user_id, draft, status="queued", consent=True, error_code=None,
                read_person_id=read_person_id if draft.status != "queued" else None,
            )
        return self.outcome(
            user_id=user_id,
            connection_id=connection_id,
            replayed=batch is not None,
            scope=scope,
        )

    async def enter(
        self, *, user_id: str, connection_id: str, scope: OwnerScope
    ) -> DocumentOutcome:
        """The owner records this document's one purchase by hand.

        Unread, it saves one purchase observation with nothing read, marked
        entered by the owner, and delivers it to review like extracted
        candidates. Read, the batch stays as read and the same observation is
        delivered beside it; the caller decides that the read settled no
        purchase. The owner's values then become that import's resolution. No
        extractor is called. Repeating it delivers the same observation again,
        so an interrupted entry is finished. A queued or preparing document is
        refused.
        """

        draft = self.get(user_id=user_id, connection_id=connection_id, scope=scope)
        if draft.status == "dismissed":
            raise DocumentServiceError("business_document_deleted")
        if draft.status in ("queued", "preparing"):
            raise DocumentServiceError("document_busy", retryable=True)
        batch = self.store.get(user_id=user_id, connection_id=connection_id)
        if batch is not None and not entered_by_owner(batch):
            purchase = owner_purchase(draft, self.hub.clock())
            self._deliver(user_id, connection_id, (purchase,), scope)
            return self.outcome(
                user_id=user_id, connection_id=connection_id, replayed=False, scope=scope
            )
        if batch is None:
            holder = str(uuid.uuid4())
            repo = self.hub.connections
            if not repo.lease(
                connection_id=connection_id, holder=holder, now=self.hub.clock()
            ):
                raise DocumentServiceError("document_busy", retryable=True)
            try:
                entered = ExtractionBatch(
                    candidates=(owner_purchase(draft, self.hub.clock()),),
                    receipt=ReceiptDetails(),
                    metadata=dict(ENTERED_BY_OWNER),
                )
                if not self.store.save(
                    user_id=user_id,
                    connection_id=connection_id,
                    holder=holder,
                    now=self.hub.clock(),
                    batch=entered,
                ):
                    raise DocumentServiceError("document_lease_lost", retryable=True)
            finally:
                repo.release(connection_id=connection_id, holder=holder)
            # A read saved before the lease was taken is kept by ``save``.
            if not entered_by_owner(
                self.store.get(user_id=user_id, connection_id=connection_id)
            ):
                raise DocumentServiceError("document_already_prepared")
        return await self.resume(
            user_id=user_id, connection_id=connection_id, scope=scope
        )

    async def resume(
        self,
        *,
        user_id: str,
        connection_id: str,
        queued_only: bool = False,
        attempt_id: str | None = None,
        scope: OwnerScope,
    ) -> DocumentOutcome:
        from argus.domain.ingestion.documents.jobs import _to_end

        holder = str(uuid.uuid4())
        repo = self.hub.connections
        leased = False

        def open_read() -> tuple[
            SourceConnection, DocumentDraft, ExtractionBatch | None, PreparationJob | None
        ]:
            nonlocal leased
            connection = self._connection(user_id, connection_id, scope=scope)
            draft = self.get(user_id=user_id, connection_id=connection_id, scope=scope)
            batch = self.store.get(user_id=user_id, connection_id=connection_id)
            if batch is None and (
                not draft.consent or (queued_only and draft.status != "queued")
            ):
                raise DocumentServiceError("document_preparation_not_queued")
            if draft.status == "dismissed":
                raise DocumentServiceError("business_document_deleted")
            if draft.status == "preparing":
                raise DocumentServiceError("document_busy", retryable=True)
            if batch is None:
                refuse_repeat(draft)
            if batch is None and not self._reading_allowed(user_id, connection_id):
                if draft.status == "queued":
                    self._update(user_id, draft, status="saved", consent=False)
                raise DocumentServiceError("document_reading_not_allowed")
            if not repo.lease(
                connection_id=connection_id, holder=holder, now=self.hub.clock()
            ):
                raise DocumentServiceError("document_busy", retryable=True)
            leased = True
            job = None
            if attempt_id is not None:
                # Checked under the lease: a reconciler cannot supersede a held lease.
                job = self.store.job(user_id=user_id, connection_id=connection_id)
                if (
                    job is None
                    or job.attempt_id != attempt_id
                    or job.draft_version != draft.version
                ):
                    raise DocumentServiceError("document_attempt_superseded")
            return connection, draft, batch, job

        try:
            connection, draft, batch, job = await _to_end(open_read)
            outcome = await self._resume_leased(
                connection, draft, batch, job, holder, attempt_id
            )
            # The write that ends a take gives its lease up.
            leased = False
            return outcome
        finally:
            if leased:
                try:
                    await _to_end(
                        partial(repo.release, connection_id=connection_id, holder=holder)
                    )
                except Exception as error:
                    if not database_down(error):
                        raise
                    # The take's own end stands. The lease runs out by itself.
                    logger.warning(
                        "document_lease_not_released connection_id={} failure_mode={}",
                        connection_id, type(error).__name__,
                    )

    async def _resume_leased(
        self,
        connection: SourceConnection,
        draft: DocumentDraft,
        batch: ExtractionBatch | None,
        job: PreparationJob | None,
        holder: str,
        attempt_id: str | None,
    ) -> DocumentOutcome:
        from argus.domain.ingestion.documents.jobs import _to_end

        user_id, connection_id, scope = (
            connection.user_id, connection.id, connection.scope
        )
        repo = self.hub.connections
        calls_left = (
            MAX_PROVIDER_CALLS - job.provider_calls
            if job is not None else PROVIDER_CALLS_PER_READ
        )
        replayed = batch is not None
        # Whether the answer is written down: a second try does not save it again.
        saved = replayed
        # What the last try's outcome commit wrote. The connection row says if it is in.
        wrote: Written | None = None
        # When this take's failure was first written down and said.
        failed_at: datetime | None = None
        from argus.domain.business import analytics as business_analytics

        # Set once a provider call is admitted: only such a read is reported.
        provider_called = False
        # The last call the breaker admitted in this take.
        call: AdmittedCall | None = None

        async def ended(answered: bool) -> None:
            if call is not None:
                await _to_end(partial(call.end, self.hub.clock(), answered))

        finishing_held = False
        sent_at = answered_at = read_ms = None

        def ready(code: str | None = None, at: datetime | None = None) -> None:
            # Only the worker's take has a job: it alone logs where the read's time went.
            if job is not None:
                log_ready(
                    connection_id,
                    ReadTimes(
                        job.asked_at or draft.created_at,
                        job.dispatched_at,
                        sent_at,
                        answered_at,
                    ),
                    at or self.hub.clock(),
                    attempt=job.attempt,
                    code=code,
                )

        business = False
        pair = None

        def claim_read() -> DocumentOutcome | None:
            nonlocal business, draft
            business = self._canonical_business(connection_id, scope)
            if business:
                self.business_actions.check_attachment_preparation(
                    user_id=user_id,
                    connection_id=connection_id,
                    scope=scope,
                    holder=holder,
                    attempt_id=attempt_id,
                )
            if batch is None and is_held(draft) and isinstance(self.store, PostgresDocumentStore):
                duplicate = self._repeat_held_read(draft, user_id, holder)
                if duplicate:
                    ready()
                    return duplicate
            if batch is None:
                # The claim names the attempt; a flag-off writer names none.
                draft = self._update(
                    user_id,
                    draft,
                    holder=holder,
                    claim=attempt_id,
                    status="preparing",
                    error_code=None,
                )
            return None

        def prepare(content: bytes) -> tuple[PairRead | None, PreparedDocument]:
            if hashlib.sha256(content).hexdigest() != draft.sha256:
                raise DocumentServiceError("document_source_changed")
            paired = self.store.pair(user_id=user_id, connection_id=connection_id)
            return paired, self._prepared(user_id, draft, content, paired)

        def admit_call() -> None:
            nonlocal call, draft
            if calls_left <= 0:
                raise DocumentServiceError("extraction_provider_failed")
            if not self._reading_allowed(user_id, connection_id):
                raise DocumentServiceError("document_reading_not_allowed")
            if business:
                self.business_actions.check_attachment_preparation(
                    user_id=user_id,
                    connection_id=connection_id,
                    scope=scope,
                    holder=holder,
                    attempt_id=attempt_id,
                )
            # Before anything is charged: a held read was never sent.
            admission = (
                ask_breaker(self.read_breaker, "admit", self.hub.clock()) or Admission()
            )
            if admission.until is not None:
                raise held_back(
                    DocumentServiceError(READS_PAUSED),
                    admission.until - self.hub.clock(),
                )
            call = AdmittedCall(self.read_breaker, admission)
            if is_held(draft):
                draft = self._charge_held_read(user_id, draft, holder, attempt_id)
            elif attempt_id is not None and not self.store.mark_provider_call(
                user_id=user_id, connection_id=connection_id,
                attempt_id=attempt_id, holder=holder, now=self.hub.clock(),
            ):
                raise DocumentServiceError("document_lease_lost", retryable=True)
            business_id = space_id(scope)
            if not is_held(draft) and business_id is not None and self.read_budget is not None:
                refused = self.read_budget.charge(business_id, self.hub.clock())
                if refused is not None:
                    raise DocumentServiceError(refused)

        async def before_request() -> None:
            nonlocal provider_called, calls_left
            # Asked again in the same take: the provider gave up on the call before.
            await ended(False)
            try:
                await _to_end(admit_call)
            except asyncio.CancelledError:
                # The thread may have admitted a call, but this request never sent it.
                await ended(False)
                raise
            assert call is not None
            call.sent = provider_called = True
            calls_left -= 1

        async def ended_by(write: Callable[[], T]) -> T:
            """Run the write that ends this take, to its end. One that follows
            the provider's answer is tried again while the database cannot
            answer."""
            if answered_at is None:
                return await _to_end(write)
            return await answer_kept(
                partial(_to_end, write), self.hub.clock, answered_at, connection_id
            )

        def save_read() -> None:
            nonlocal batch, finishing_held, saved
            assert batch is not None
            if not saved:
                batch = clean_extracted_text(batch)
                self._validate(batch, connection_id)
                if not self.store.save(
                    user_id=user_id,
                    connection_id=connection_id,
                    holder=holder,
                    now=self.hub.clock(),
                    batch=batch,
                    pair=pair.id if pair is not None else None,
                ):
                    raise DocumentServiceError("document_lease_lost", retryable=True)
                saved = True
            self._validate(batch, connection_id)
            if not entered_by_owner(batch) and not self._reading_allowed(
                user_id, connection_id
            ):
                raise DocumentServiceError("document_reading_not_allowed")
            if not repo.renew(
                connection_id=connection_id, holder=holder, now=self.hub.clock()
            ):
                raise DocumentServiceError("document_lease_lost", retryable=True)
            at, held = self.hub.clock(), is_held(draft)

            def keep(written: Written) -> None:
                nonlocal wrote
                if held and isinstance(files := held_files(self.store), InMemoryHeldFiles):
                    files.finish(user_id, connection_id, "no_match", at)
                wrote = written

            if held and not load_whatsapp_settings().intake_ready:
                raise DocumentServiceError("document_reading_not_allowed")
            if held and isinstance(self.store, PostgresDocumentStore):
                finishing_held = True
                self._finish_held_read(connection, draft, batch, holder, at, keep)
            else:
                self._finish_read(connection, draft, batch, holder, attempt_id, business, at, keep)

        def finish_read() -> DocumentOutcome:
            if wrote is not None and repo.get_any_scope(
                user_id=user_id, connection_id=connection_id
            ).ended_at(wrote.at):
                # This take's end is in: only what follows it is left.
                self._stamp_read(connection, wrote.draft, holder, attempt_id, wrote.attached)
            else:
                save_read()
            assert wrote is not None and batch is not None
            if not finishing_held:
                repo.release(connection_id=connection_id, holder=holder)
            if wrote.routing is not None:
                log_routing(connection_id, wrote.routing, "read_finished")
            self._land_routed(user_id, wrote.draft, wrote.routed)
            ready()
            business_id = space_id(scope)
            if provider_called and business_id is not None:
                business_analytics.document_read(
                    business_id=business_id,
                    user_id=user_id,
                    metadata=batch.metadata,
                    latency_ms=read_ms or 0,
                    issue_code=batch.issues[0].code if batch.issues else None,
                )
                draft_id = getattr(wrote.attached, "draft_id", None)
                if draft_id is not None:
                    business_analytics.document_needs_review(
                        business_id=business_id,
                        user_id=user_id,
                        reasons=partial(
                            self.business_actions.review_gaps,
                            user_id=user_id,
                            connection_id=connection_id,
                            scope=scope,
                            draft_id=draft_id,
                        ),
                    )
            return DocumentOutcome(
                connection_id, replayed, len(batch.candidates), wrote.draft.status
            )

        def finish_failure(error: Exception) -> None:
            nonlocal failed_at
            from argus.domain.business.authority import ActionError

            failure = classify(error)
            if failure.kind == "database":
                # The read did not fail. The sweep takes it again.
                return
            # A second try writes the same end and says nothing twice.
            again = failed_at is not None
            failed_at = failed_at or self.hub.clock()
            code = (
                error.code
                if isinstance(
                    error, (DocumentServiceError, DocumentExtractionError, ActionError)
                )
                else "document_extraction_failed"
            )
            if not again and code in {
                "unreadable_document",
                "not_a_receipt",
                "receipt_requires_review",
            }:
                logger.warning(
                    "document_preparation_refused connection_id={} code={}",
                    connection_id,
                    code,
                )
            if not again and failure.kind == "config":
                alert_config(connection_id, code, error)
            requeue = next_take(
                failure,
                attempt_id,
                partial(self.store.job, user_id=user_id, connection_id=connection_id),
            )
            metadata = getattr(error, "metadata", None)
            try:
                if requeue is not None:
                    # The draft stays claimed and shows as being read: the
                    # puller writes its next take once the lease is released.
                    error.requeue = requeue
                    if provider_called:
                        log_read(
                            connection_id,
                            metadata or {},
                            read_ms,
                            code=code,
                            kind=failure.kind,
                            retry_in_s=requeue.wait_seconds,
                        )
                else:
                    self._settle_failed_read(
                        connection,
                        draft,
                        holder,
                        code,
                        failure.kind,
                        metadata=metadata,
                        duration_ms=read_ms,
                        held_reason=getattr(error, "held_reason", None),
                        now=failed_at,
                    )
                    if code not in READ_BUDGET_REFUSALS:
                        # Logged by ``run_attempt`` unless the sweep takes the
                        # read again. A refused read waits for ``ReadResume``.
                        error.ready = partial(ready, code, self.hub.clock())
            except (ConnectionNotFound, DocumentServiceError) as unsettled:
                # The file is gone, or another writer has its draft. The sweep
                # ends a draft that this leaves claimed.
                logger.warning(
                    "document_read_not_settled connection_id={} code={} failure_mode={}",
                    connection_id, code, getattr(unsettled, "code", type(unsettled).__name__),
                )
            business_id = space_id(scope)
            if provider_called and business_id is not None:
                business_analytics.document_read(
                    business_id=business_id,
                    user_id=user_id,
                    metadata=metadata
                    or (batch.metadata if batch is not None else {}),
                    latency_ms=read_ms or 0,
                    code=code,
                )

        try:
            duplicate = await _to_end(claim_read)
            if duplicate:
                return duplicate
            if batch is None:
                content = await _to_end(
                    partial(self._read_source, user_id, connection_id)
                )
                pair, prepared = await _to_end(partial(prepare, content))
                sent_at = self.hub.clock()
                # The one place an admitted call ends at the breaker: however
                # ``extract`` returns, the call that is out is told once.
                receipt_documents = (
                    business and pair is None
                    and (draft.media_type == "application/pdf" or draft.media_type in IMAGE_MEDIA_TYPES)
                    and business_receipt_documents_enabled()
                )
                try:
                    batch = await self.extractor.extract(
                        content=content,
                        filename=draft.filename,
                        media_type=draft.media_type,
                        connection_id=connection_id,
                        observed_at=self.hub.clock(),
                        prepared=prepared,
                        before_request=before_request,
                        **({"receipt_documents": True} if receipt_documents else {}),
                    )
                except Exception as error:
                    answered_at = self.hub.clock()
                    read_ms = elapsed_ms(sent_at, answered_at)
                    await ended(provider_answered(error))
                    # A read nobody reads again keeps what its QR stated.
                    batch = getattr(error, "kept", None)
                    if batch is None:
                        raise
                    log_read(
                        connection_id,
                        batch.metadata,
                        read_ms,
                        code=error.code,
                        kind=classify(error).kind,
                    )
                else:
                    answered_at = self.hub.clock()
                    read_ms = elapsed_ms(sent_at, answered_at)
                    await ended(True)
                    log_read(connection_id, batch.metadata, read_ms)
            return await ended_by(finish_read)
        except Exception as error:
            if not finishing_held:
                await ended_by(partial(finish_failure, error))
            raise

    def _prepared(
        self,
        user_id: str,
        draft: DocumentDraft,
        content: bytes,
        pair: PairRead | None,
    ) -> PreparedDocument:
        """The document one request reads: the file, or the file and the one
        it is joined to as one receipt, in page order."""

        prepared = self._prepare_file(user_id, draft, content)
        if pair is None:
            return prepared
        other = self.store.draft(user_id=user_id, connection_id=pair.other)
        if other is None:
            raise DocumentServiceError("document_source_unavailable")
        joined = self._prepare_file(
            user_id, other, self._read_source(user_id, pair.other), crop=pair.crop
        )
        return (
            join_documents(prepared, joined)
            if pair.leads
            else join_documents(joined, prepared)
        )

    def _prepare_file(
        self, user_id: str, draft: DocumentDraft, content: bytes, *, crop: ReceiptDocumentCrop | None = None
    ) -> PreparedDocument:
        rebuilt_image = None
        if draft.media_type in IMAGE_MEDIA_TYPES:
            try:
                image = self.readable_copy(user_id, draft, source_content=content)
            except SourceStorageUnavailable:
                raise DocumentServiceError(
                    "document_storage_unavailable", retryable=True
                ) from None
            if image is None:
                raise DocumentServiceError("document_source_unavailable")
            rebuilt_image = image[1]
        if crop is not None:
            return prepare_document(
                content, draft.media_type, rebuilt_image=rebuilt_image, crop=crop
            )
        return self.extractor.prepare(
            content, draft.media_type, rebuilt_image=rebuilt_image
        )

    def _finish_read(
        self,
        connection: SourceConnection,
        draft: DocumentDraft,
        batch: ExtractionBatch,
        holder: str,
        attempt_id: str | None,
        business: bool,
        now: datetime | None = None,
        keep: Callable[[Written], None] | None = None,
    ) -> tuple[DocumentDraft, Applied | None]:
        """Build what a read becomes. The hand-off replays by its receipt and
        the stamp changes nothing when asked again. Between them one commit
        holds the outcome: the draft's status and the success recorded at
        ``now``. ``keep`` gets what that commit writes, before it commits."""
        user_id, connection_id, scope = (
            connection.user_id,
            connection.id,
            connection.scope,
        )
        attached = None
        if business:
            from argus.domain.business.contracts.actions import canonical_input_hash

            attached = self.business_actions.prepare_attachment(
                expected_batch_sha256=canonical_input_hash(batch),
                user_id=user_id,
                connection_id=connection_id,
                scope=scope,
                holder=holder,
                attempt_id=attempt_id,
            )
        elif batch.candidates and not is_held(draft):
            self._deliver(user_id, connection_id, batch.candidates, scope)
            if space_id(scope) is not None:
                self._flag_business_duplicates(user_id, connection_id, scope)
        at = now or self.hub.clock()
        with self.store.together() as store:
            if draft.source_available:
                read = self.revise(
                    draft,
                    status="needs_attention" if batch.issues else "review_ready",
                    error_code=batch.issues[0].code if batch.issues else None,
                )
                if not store.update(
                    user_id=user_id, draft=read, expected_version=draft.version, holder=holder
                ):
                    raise DocumentServiceError("document_version_conflict", retryable=True)
                draft = read
            if not store.connections.record_success(
                connection_id=connection_id,
                holder=holder,
                expected_cursor=connection.cursor,
                cursor="delivered",
                now=at,
            ):
                raise DocumentServiceError("document_lease_lost", retryable=True)
            if keep is not None:
                keep(Written(at, draft, attached))
        self._stamp_read(connection, draft, holder, attempt_id, attached)
        return draft, attached

    def _stamp_read(
        self,
        connection: SourceConnection,
        draft: DocumentDraft,
        holder: str,
        attempt_id: str | None,
        attached: Applied | None,
    ) -> None:
        if attached is not None and attached.draft_id is not None:
            self.business_actions.complete_attachment_read(
                user_id=connection.user_id,
                connection_id=connection.id,
                scope=connection.scope,
                holder=holder,
                attempt_id=attempt_id,
                document_version=draft.version,
                prepared=attached,
            )

    def _settle_failed_read(
        self,
        connection: SourceConnection,
        draft: DocumentDraft,
        holder: str,
        code: str,
        kind: FailureKind,
        *,
        metadata: Mapping[str, object] | None = None,
        duration_ms: int | None = None,
        held_reason: Reason | None = None,
        now: datetime | None = None,
    ) -> DocumentDraft:
        """Settle a read that ended on ``code`` and log it. ``metadata`` and
        ``duration_ms`` are those of a read whose provider call was made.
        ``held_reason`` is why a held file's read was refused. ``now`` is the
        instant a take that tries again first settled at."""
        settled = settle_failed_read(
            self.store,
            user_id=connection.user_id,
            draft=draft,
            holder=holder,
            code=code,
            now=now or self.hub.clock(),
            held_reason=held_reason,
        )
        # A receipt that waits unread after a provider call still logs the call.
        if not waits_unread(code) or metadata:
            log_read(connection.id, metadata or {}, duration_ms, code=code, kind=kind)
        if settled is None:
            raise DocumentServiceError("document_version_conflict", retryable=True)
        return settled

    def _charge_held_read(
        self, user_id: str, draft: DocumentDraft, holder: str, attempt_id: str | None
    ) -> DocumentDraft:
        from argus.domain.ingestion.whatsapp.held import charge_read

        def charge(store: DocumentStore, held_id: str | None = None) -> DocumentDraft:
            charged_at = self.hub.clock()
            if attempt_id is not None and not store.mark_provider_call(
                user_id=user_id,
                connection_id=draft.connection_id,
                attempt_id=attempt_id,
                holder=holder,
                now=charged_at,
            ):
                raise DocumentServiceError("document_lease_lost", retryable=True)
            refused = charge_read(
                store, user_id, draft.connection_id, charged_at, self.read_budget
            )
            if refused is not None:
                raise DocumentServiceError(refused)
            marked = draft.model_copy(
                update={
                    "resolution": {
                        **draft.resolution,
                        "held_read_charged_at": charged_at.isoformat(),
                        **({"held_read_id": held_id} if held_id else {}),
                    }
                }
            )
            # The job still owns this version. Replacing its attempt after a
            # crash must not replace the day its provider call actually cost.
            if not store.update(
                user_id=user_id,
                draft=marked,
                holder=holder,
                expected_version=draft.version,
            ):
                raise DocumentServiceError("document_lease_lost", retryable=True)
            return marked

        if not load_whatsapp_settings().intake_ready:
            raise DocumentServiceError("document_reading_not_allowed")
        if not isinstance(self.store, PostgresDocumentStore):
            return charge(self.store)
        from argus.domain.ingestion.whatsapp.store_postgres import PostgresWhatsAppStore
        from argus.domain.postgres_connection import BorrowedConnection

        refused = DocumentServiceError("document_reading_not_allowed")
        files = PostgresHeldFiles(self.store)
        with files.pool.connection() as db, db.transaction():
            original = files.open_id(db, user_id, draft.connection_id)
            if original is not None:
                reason = PostgresWhatsAppStore(BorrowedConnection(db)).held_read_refusal(
                    owner_id=user_id, sender_link_id=original[0]
                )
                if reason is None:
                    return charge(self.on_connection(db).store, original[1])
                # ``_settle_failed_read`` stores it as it releases the lease.
                refused.held_reason = reason
        raise refused

    def _finish_held_read(
        self,
        connection: SourceConnection,
        draft: DocumentDraft,
        batch: ExtractionBatch,
        holder: str,
        now: datetime,
        keep: Callable[[Written], None],
    ) -> None:
        files = PostgresHeldFiles(self.store)
        user_id = connection.user_id
        with files.pool.connection() as db, db.transaction():
            record = files.open_id(db, user_id, connection.id)
            if record is None:
                raise DocumentServiceError("held_file_unavailable")
            scoped = self.on_connection(db)
            with PostgresHeldFiles(scoped.store).assignment(user_id, record[1]) as (
                _,
                row,
            ):
                if row is None or row.state not in ("pending", "held"):
                    raise DocumentServiceError("held_file_unavailable")
                draft, _ = scoped._finish_read(
                    connection, draft, batch, holder, None, False, now
                )
                scoped.hub.connections.release(connection_id=connection.id, holder=holder)
                said: list[Routing] = []
                routed = scoped._route_held(
                    db, row, batch, trigger="read_finished", log=said.append
                )
                keep(Written(now, draft, routed=routed, routing=said[0]))

    @staticmethod
    def _resent_connection(user_id: str, message_key: bytes) -> str:
        return str(uuid.uuid5(uuid.UUID(user_id), message_key.hex()))

    def discard_unpublished_held_copy(
        self, *, user_id: str, message_key: bytes, digest: str
    ) -> None:
        """Clean a scoped copy after a failed publication, including an uncertain commit."""
        from argus.domain.ingestion.documents.store_postgres import lock_sources

        target = self._resent_connection(user_id, message_key)
        path = (
            connection_prefix(user_id=user_id, connection_id=target)
            + bytes.fromhex(digest).hex()
        )
        with PostgresHeldFiles(self.store).pool.connection() as db, db.transaction():
            lock_sources(db, user_id)
            if not db.execute(
                "select 1 from public.financial_document_extractions where user_id=%s and source_path=%s",
                (user_id, path),
            ).fetchone():
                self.store.objects.remove(path)

    def reopen_held_delivery(
        self,
        *,
        user_id: str,
        previous_id: str,
        message_key: bytes,
        content: bytes,
        filename: str,
        media_type: str,
        source_text: str | None,
    ) -> DocumentOutcome:
        """Stage a resend independently of the retained receipt's expiry and original inbound."""
        from psycopg.types.json import Jsonb

        validate_source(content, media_type)
        digest = hashlib.sha256(content).hexdigest()
        files = PostgresHeldFiles(self.store)
        with files.assignment(user_id, previous_id) as (db, previous):
            if previous is None or previous.state != "assigned":
                raise DocumentServiceError("held_file_unavailable")
            scoped = self.on_connection(db)
            original = scoped.get(
                user_id=user_id, connection_id=previous.connection_id, scope=PERSONAL
            )
            if not is_held(original) or original.sha256 != digest:
                raise DocumentServiceError("document_source_changed")
            batch = scoped.store.get(
                user_id=user_id, connection_id=previous.connection_id
            )
            target = self._resent_connection(user_id, message_key)
            namespace = f"{MARK}:{message_key.hex()}"
            try:
                scoped.hub.connections.create(
                    connection_id=target,
                    user_id=user_id,
                    source=self.source,
                    external_ref=document_ref(user_id, PERSONAL, digest, namespace),
                    label="Document",
                    now=self.hub.clock(),
                    scope=PERSONAL,
                )
            except DuplicateConnection as duplicate:
                if duplicate.elsewhere or duplicate.existing_id != target:
                    raise DocumentServiceError("document_source_changed") from None
                return scoped.outcome(
                    user_id=user_id, connection_id=target, scope=PERSONAL, replayed=True
                )
            # A repeat owns the new delivery's caption and filename. Only the
            # private sender's same-byte read and sanitized image may carry over.
            provenance = {
                MARK: True,
                "held_image_source": original.resolution.get(
                    "held_image_source", original.connection_id
                ),
            }
            status: DraftStatus = "saved"
            if batch is not None:
                self._validate(batch, original.connection_id)
                provenance["held_read_id"] = original.resolution.get("held_read_id", previous_id)
                if original.resolution.get("held_read_settled"):
                    provenance["held_read_settled"] = True
                batch = self._rebind_batch(
                    batch,
                    target,
                    filename=stored_filename(filename),
                    media_type=media_type,
                )
                status = "needs_attention" if batch.issues else "review_ready"
            now = self.hub.clock()
            draft = DocumentDraft(
                connection_id=target,
                filename=stored_filename(filename),
                media_type=media_type,
                sha256=digest,
                size_bytes=len(content),
                source_text=source_text,
                resolution=provenance,
                created_at=now,
                updated_at=now,
                status=status,
                error_code=batch.issues[0].code if batch and batch.issues else None,
            )
            path = connection_prefix(user_id=user_id, connection_id=target) + digest
            db.execute(
                "insert into public.financial_document_extractions(connection_id,user_id,draft,batch,"
                "created_at,source_bucket,source_path,source_media_type,source_size_bytes,source_sha256)"
                " values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    target,
                    user_id,
                    Jsonb(draft.model_dump(mode="json")),
                    Jsonb(batch.model_dump(mode="json")) if batch else None,
                    now,
                    scoped.store.objects.bucket,
                    path,
                    media_type,
                    len(content),
                    digest,
                ),
            )
            try:
                scoped.store.objects.put(path, content, media_type)
            except Exception:
                # The scoped path belongs exclusively to the rolled-back draft.
                scoped.store.objects.remove(path)
                raise
            return DocumentOutcome(
                target, False, len(batch.candidates) if batch else 0, draft.status
            )

    @staticmethod
    def _rebind_batch(
        batch: ExtractionBatch,
        target: str,
        *,
        filename: str | None = None,
        media_type: str | None = None,
    ) -> ExtractionBatch:
        candidates = []
        for candidate in batch.candidates:
            changes = {
                "source": candidate.source.model_copy(update={"connection_id": target})
            }
            if filename is not None:
                changes["attachments"] = tuple(
                    attachment.model_copy(
                        update={"filename": filename, "media_type": media_type}
                    )
                    for attachment in candidate.attachments
                )
            candidates.append(candidate.model_copy(update=changes))
        return batch.model_copy(update={"candidates": tuple(candidates)})

    def _repeat_held_read(
        self, draft: DocumentDraft, user: str, holder: str
    ) -> DocumentOutcome | None:
        from argus.domain.ingestion.whatsapp.senders import taking_files
        from argus.domain.ingestion.whatsapp.store_postgres import PostgresWhatsAppStore
        from argus.domain.postgres_connection import BorrowedConnection

        assert isinstance(self.store, PostgresDocumentStore)
        files = PostgresHeldFiles(self.store)
        with files.pool.connection() as db, db.transaction():
            original = files.open_id(db, user, draft.connection_id)
            if original is None:
                return None
            scoped = self.on_connection(db, recovers=False)
            with PostgresHeldFiles(scoped.store).assignment(user, original[1]) as (_, row):
                if row is None or row.state not in ("pending", "held"):
                    return None
                store = PostgresWhatsAppStore(BorrowedConnection(db))
                if store.active_capture_link(user) != original[0]:
                    return None
                eligible = taking_files(db, user)
                repeat = self.store.saved_hash(db, draft.sha256, list(eligible))
                if repeat is None:
                    return None
                return scoped._settle_repeat(
                    db, row, draft, repeat.space_id, repeat.connection_id, holder=holder
                )

    def _settle_repeat(
        self, db: Connection, row: HeldFile, draft: DocumentDraft, space: str, target: str,
        *, holder: str | None = None,
    ) -> DocumentOutcome:
        from argus.domain.ingestion.whatsapp.store_postgres import PostgresWhatsAppStore

        if not PostgresHeldFiles(self.store).assign_messages(
            db, row, space, target, self.hub.clock()
        ):
            raise DocumentServiceError("held_message_unavailable")
        PostgresWhatsAppStore.mark_repeat_on(db, row.user_id, row.connection_id, target)
        resolution = draft.resolution
        charged = resolution.get("held_read_charged_at")
        if isinstance(charged, str) and not resolution.get("held_read_settled"):
            PostgresHeldFiles(self.store).budget(self.read_budget).refund(
                row.user_id, datetime.fromisoformat(charged)
            )
            resolution = {**resolution, "held_read_settled": True}
        self._update(
            row.user_id, draft, holder=holder, status="saved", consent=False,
            resolution=resolution,
        )
        if holder is not None:
            self.hub.connections.release(connection_id=row.connection_id, holder=holder)
        return DocumentOutcome(target, True, 0, "saved")

    def route_saved_hold(
        self, *, user_id: str, held_id: str
    ) -> tuple[str, DocumentOutcome] | None:
        if not load_whatsapp_settings().intake_ready or not isinstance(
            self.store, PostgresDocumentStore
        ):
            raise DocumentServiceError("whatsapp_unavailable")
        with PostgresHeldFiles(self.store).assignment(user_id, held_id) as (db, row):
            if row is None or row.state not in ("pending", "held"):
                return None
            scoped = self.on_connection(db)
            batch = scoped.store.get(user_id=user_id, connection_id=row.connection_id)
            return scoped._route_held(db, row, batch, trigger="delivery") if batch else None

    def _land_routed(
        self, user_id: str, original: DocumentDraft, routed: tuple[str, DocumentOutcome] | None
    ) -> None:
        from argus.domain.ingestion.whatsapp.landing import land

        if routed is not None and not routed[1].replayed:
            self._report_whatsapp_arrival(original, user_id, routed[0])
            land(self, user_id, routed[1].connection_id)

    def _route_held(
        self, db: Connection, row: HeldFile, batch: ExtractionBatch, *, trigger: Trigger,
        eligible: Mapping[str, tuple[TaxId, Assignable]] | None = None,
        source: HeldSource | None = None,
        log: Callable[[Routing], None] | None = None,
    ) -> tuple[str, DocumentOutcome] | None:
        """``log`` gets the one routing line of this decision. A caller whose
        commit can be tried again says it after the commit."""
        from argus.domain.ingestion.whatsapp import landing
        from argus.domain.ingestion.whatsapp.senders import taking_files

        log = log or partial(log_routing, row.connection_id, trigger=trigger)
        files = PostgresHeldFiles(self.store)
        if eligible is None:
            eligible = taking_files(db, row.user_id)
        decision = route_read({space: tax.value for space, (tax, _) in eligible.items()}, batch)
        if not isinstance(decision.route, BusinessSpace):
            log(decision)
            files.set_reason(db, row.user_id, row.connection_id, decision.route, self.hub.clock())
            return None
        space = decision.route.space_id
        proof = eligible[space][1]
        source = source or files.source_for(db, row)
        if source is None:
            raise DocumentServiceError("held_file_unavailable")
        placed = landing.assign(self, db, row, source, proof)
        if placed is None:
            repeat = self.store.saved_hash(db, source.draft.sha256, [space])
            if repeat is not None:
                result = self._settle_repeat(db, row, source.draft, repeat.space_id, repeat.connection_id)
            else:
                try:
                    with db.transaction():
                        # The shared move handles a duplicate insert in its own savepoint.
                        result, _ = self.on_connection(db)._adopt_locked(db, row, space, proof.owner_id)
                        self._update(row.user_id, source.draft, resolution={
                            **source.draft.resolution, "held_read_settled": True,
                        })
                except DocumentServiceError as error:
                    if not error.retryable or trigger == "recheck":
                        raise
                    # The saved read stays available to re-check while the destination is busy.
                    files.set_reason(db, row.user_id, row.connection_id, "read_failed", self.hub.clock())
                    log(replace(decision, route="read_failed"))
                    return None
            log(decision)
            return space, result
        log(decision)
        original = self._connection(row.user_id, row.connection_id, scope=PERSONAL)
        self._settle_held_charge(db, original, source.draft, space, self.hub.clock())
        self._update(row.user_id, source.draft, resolution={
            **source.draft.resolution, "held_read_settled": True,
        })
        return space, placed

    def adopt(self, *, user_id: str, held_id: str, business_id: str) -> DocumentOutcome:
        """Assign a sender's retained file under their current Business grant.
        The documents worker lands it after the answer (``whatsapp.landing``)."""
        from argus.domain.ingestion.whatsapp import landing
        from argus.domain.ingestion.whatsapp.senders import assignable

        if not load_whatsapp_settings().webhook_ready or not isinstance(
            self.store, PostgresDocumentStore
        ):
            raise DocumentServiceError("whatsapp_unavailable")
        with PostgresHeldFiles(self.store).assigning(user_id, held_id) as (db, found):
            proof = assignable(db, user_id, business_id)
            row, held = found()
            if proof is None:
                raise DocumentServiceError("business_permission_denied")
            if row is None or row.state in ("expired", "pending"):
                raise DocumentServiceError("held_file_unavailable")
            staged = (
                None
                if row.state == "assigned"
                else landing.assign(self, db, row, held, proof)
            )
        if staged is None:
            # Already assigned, or the Business holds these bytes: nothing was
            # written, and the one-step assignment decides under its own locks.
            return self._adopt_in_one_step(user_id, held_id, business_id)
        self._report_whatsapp_arrival(held.draft, user_id, business_id)
        return staged

    def _adopt_in_one_step(
        self, user_id: str, held_id: str, business_id: str
    ) -> DocumentOutcome:
        from argus.domain.ingestion.whatsapp.senders import postgres_senders

        with PostgresHeldFiles(self.store).assignment(user_id, held_id) as (db, row):
            grants = postgres_senders(db).eligible_businesses(user_id)
            grant = next((g for g in grants if g.space_id == business_id), None)
            if grant is None:
                raise DocumentServiceError("business_permission_denied")
            if row is None or row.state in ("expired", "pending"):
                raise DocumentServiceError("held_file_unavailable")
            scoped = self.on_connection(db)
            if row.state == "assigned":
                if row.assigned_space_id != business_id:
                    raise DocumentServiceError("held_file_already_assigned")
                return scoped.outcome(
                    user_id=grant.owner_id,
                    connection_id=row.assigned_connection_id,
                    scope=BusinessSpace(business_id),
                    replayed=True,
                )
            result, draft = scoped._adopt_locked(db, row, grant.space_id, grant.owner_id)
        if not result.replayed:
            self._report_whatsapp_arrival(draft, user_id, business_id)
        return result

    @staticmethod
    def _report_whatsapp_arrival(
        draft: DocumentDraft, person: str, business: str
    ) -> None:
        from argus.domain.business.analytics import document_received

        document_received(
            channel="whatsapp",
            business_id=business,
            user_id=person,
            media_type=draft.media_type,
            size_bytes=draft.size_bytes,
        )

    def _adopt_locked(
        self, db: Connection, row: HeldFile, business_id: str, owner: str
    ) -> tuple[DocumentOutcome, DocumentDraft]:
        from argus.domain.business.authority import ActionError
        from argus.domain.business.transactions import (
            lock_owner,
            record_whatsapp_upload,
            whatsapp_uploader,
        )
        from argus.domain.ingestion.documents.objects import source_path
        from argus.domain.ingestion.documents.store_postgres import lock_sources, named

        user, original = row.user_id, row.connection_id
        connection = self._connection(user, original, scope=PERSONAL)
        now = self.hub.clock()
        if lease_live(connection, now):
            raise DocumentServiceError("document_busy", retryable=True)
        draft = self._stored_draft(connection)
        batch = self.store.get(user_id=user, connection_id=original)
        files = PostgresHeldFiles(self.store)
        scope = BusinessSpace(business_id)
        lock_owner(db, owner)
        lock_sources(db, owner)
        source = self._read_source(user, original)
        rebuilt = self.store.rebuilt(
            user_id=user, connection_id=self._keeps_image_of(user, draft)
        )
        paths = [source_path(user_id=owner, sha256=draft.sha256)]
        if rebuilt:
            paths.append(
                source_path(user_id=owner, sha256=draft.sha256, kind="rebuilt")
            )
        new_paths = [path for path in paths if self.store.objects.get(path) is None]
        try:
            with db.transaction():
                if batch is not None:
                    self._settle_held_charge(db, connection, draft, business_id, now)
                destination = self.for_sender(user, scope)
                result = destination._receive_held(scope, owner, draft, source, rebuilt, batch, sender=user)
                if not result.replayed:
                    try:
                        sender = whatsapp_uploader(db, user, business_id)
                    except ActionError:
                        raise DocumentServiceError("business_permission_denied") from None
                    record_whatsapp_upload(db, sender, result.connection_id)
                # Older captures can share one Personal connection. The assignment
                # lock settles all its original messages with the same single read.
                siblings = files.open_siblings(db, user, original)
                for held_id, message, link in siblings:
                    if not files.settle(
                        user_id=user,
                        held_id=held_id,
                        business_id=scope.space_id,
                        connection_id=result.connection_id,
                        now=now,
                    ):
                        raise DocumentServiceError("held_file_unavailable")
                    moved = db.execute(
                        "update public.whatsapp_inbound_messages set connection_id=%s"
                        " where provider_message_key=%s and sender_link_id=%s and destination_owner_id=%s"
                        " and connection_id=%s and status='captured'",
                        (result.connection_id, message, link, user, original),
                    )
                    if moved.rowcount != 1:
                        raise DocumentServiceError("held_message_unavailable")
                if batch is None:
                    self._update(
                        user, draft, status="saved", consent=False, error_code=None
                    )
        except Exception:
            # The SQL savepoint rolled back. Only remove unpublished copies while
            # still holding the custodian's object lock. Other receipts can share them.
            for path in new_paths:
                if not named(db, path):
                    self.store.objects.remove(path)
            raise
        return result, draft

    def _settle_held_charge(
        self,
        db: Connection,
        connection: SourceConnection,
        draft: DocumentDraft,
        business_id: str,
        now: datetime,
        *,
        landing: str | None = None,
    ) -> None:
        """Hand the held read's charge to the Business, once. ``landing`` is
        the Business file a landing is placing: its hand-over is this call."""
        if draft.resolution.get("held_read_settled"):
            return
        origin = draft.resolution.get("held_read_id")
        if origin:
            row = db.execute(
                f"select h.state,{OWED},h.assigned_connection_id::text"
                " from public.whatsapp_held_files h"
                " join public.financial_source_connections c on c.id=h.connection_id and c.user_id=h.user_id"
                " join public.financial_document_extractions d on d.connection_id=c.id and d.user_id=c.user_id"
                " where h.id=%s and h.user_id=%s and c.owner_space_id is null and d.draft->>'sha256'=%s",
                (origin, connection.user_id, draft.sha256),
            ).fetchone()
            if row is None or row[0] == "expired":
                raise DocumentServiceError("held_read_charge_missing")
            # An assignment hands the charge over when it lands, not before.
            if row[0] == "assigned" and not (row[1] or row[2] == landing):
                return
        instant = self._held_charge_time(connection, draft)
        if instant is None:
            raise DocumentServiceError("held_read_charge_missing")
        if not origin:
            # Older charge records have a time but no held-row ID. A previous
            # assignment after that charge has already settled it under the lock.
            if db.execute(
                "select 1 from public.whatsapp_held_files h where h.user_id=%s"
                " and h.connection_id=%s and h.state='assigned' and h.held_at<=%s"
                f" and h.settled_at>=%s and not {OWED}"
                " and h.assigned_connection_id::text is distinct from %s",
                (connection.user_id, connection.id, instant, instant, landing),
            ).fetchone():
                return
        transfer = (
            PostgresHeldFiles(self.store)
            .budget(self.read_budget)
            .hand_over(
                connection.user_id,
                business_id,
                now,
                charged_at=instant,
            )
        )
        if transfer == "no_held_read":
            raise DocumentServiceError("held_read_charge_missing")

    def _held_charge_time(
        self, connection: SourceConnection, draft: DocumentDraft
    ) -> datetime | None:
        charged_at = draft.resolution.get("held_read_charged_at")
        if isinstance(charged_at, str):
            return datetime.fromisoformat(charged_at)
        # A pre-marker read proves its debit day only if the entire call
        # fits within one billing day.
        from argus.domain.ingestion.email_intake.budget import business_day

        job = self.store.job(user_id=connection.user_id, connection_id=connection.id)
        admission = job.provider_call_started_at if job else None
        end = connection.last_success_at
        if (
            admission
            and end
            and admission <= end
            and business_day(admission) == business_day(end)
        ):
            return admission
        return None

    def _receive_held(
        self,
        scope: BusinessSpace,
        owner: str,
        original: DocumentDraft,
        source: bytes,
        rebuilt: tuple[str, bytes] | None,
        batch: ExtractionBatch | None,
        *,
        sender: str,
    ) -> DocumentOutcome:
        from argus.api.documents import record_dispatch_preparation
        from argus.domain.business.actions.mutations import read_refusal
        from argus.domain.business.authority import ActionError

        permission = self._business_permission(scope, owner)
        if not permission["enabled"]:
            raise DocumentServiceError("business_permission_denied")
        # A held read that ``repeats`` is this file's read in the Business too.
        repeated = batch is None and repeats(original.error_code)
        result = self._upload(
            user_id=owner,
            content=source,
            filename=original.filename,
            media_type=original.media_type,
            consent=not repeated,
            consent_id=permission["consent_id"],
            proposal=None,
            source_text=original.source_text,
            scope=scope,
            on_capture=None,
            read_person_id=sender,
        )
        target = result.connection_id
        if result.replayed and result.status in (
            "review_ready",
            "needs_attention",
            "dismissed",
        ):
            if (
                self.store.get(user_id=owner, connection_id=target) is not None
                or result.status == "dismissed"
                or repeats(
                    self.get(user_id=owner, connection_id=target, scope=scope).error_code
                )
            ):
                return result
        if rebuilt and not self.store.save_rebuilt(
            user_id=owner, connection_id=target, media_type=rebuilt[0], content=rebuilt[1]
        ):
            raise DocumentServiceError("document_source_unavailable")
        if repeated:
            landed = self.get(user_id=owner, connection_id=target, scope=scope)
            # A copy the Business already holds, unread and with no read under
            # way, ends where this file's read ended.
            if not result.replayed or (
                landed.status not in ("queued", "preparing")
                and self.store.get(user_id=owner, connection_id=target) is None
            ):
                self._update(
                    owner,
                    landed,
                    status="needs_attention",
                    error_code=original.error_code,
                )
            return self.outcome(
                user_id=owner, connection_id=target, scope=scope, replayed=result.replayed
            )
        if result.replayed and result.status != "queued":
            self.queue(user_id=owner, connection_id=target, scope=scope, consent=True)
        record_dispatch_preparation(self, owner, target, scope=scope)
        if batch is None:
            return self.outcome(
                user_id=owner, connection_id=target, scope=scope, replayed=result.replayed
            )
        rebound = self._rebind_batch(batch, target)
        connection = self._connection(owner, target, scope=scope)
        holder = str(uuid.uuid4())
        if not self.hub.connections.lease(
            connection_id=target, holder=holder, now=self.hub.clock()
        ):
            raise DocumentServiceError("document_busy", retryable=True)
        if not self.store.save(
            user_id=owner,
            connection_id=target,
            holder=holder,
            now=self.hub.clock(),
            batch=rebound,
        ):
            raise DocumentServiceError("document_lease_lost", retryable=True)
        job = self.store.job(user_id=owner, connection_id=target)
        draft = self._stored_draft(connection)
        try:
            draft, _ = self._finish_read(
                connection, draft, rebound, holder, job.attempt_id, True
            )
        except ActionError as error:
            # A saved read the hand-off refuses lands as a refused web read does.
            if error.code != read_refusal(rebound):
                raise
            draft = self._settle_failed_read(
                connection, draft, holder, error.code, classify(error).kind
            )
        self.hub.connections.release(connection_id=target, holder=holder)
        return DocumentOutcome(
            target, result.replayed, len(rebound.candidates), draft.status
        )

    def _canonical_business(self, connection_id: str, scope: OwnerScope) -> bool:
        """A Business receipt takes the canonical bridge when it is wired.

        Without a pool, the legacy import path keeps the receipt and the
        fallback is logged; with a pool, a missing bridge fails closed."""

        if space_id(scope) is None:
            return False
        if self.business_actions is not None:
            return True
        if self.business_preparation_required:
            raise DocumentServiceError("business_preparation_unavailable")
        logger.warning(
            "business_legacy_delivery",
            connection_id=connection_id,
            space_id=space_id(scope),
        )
        return False

    def _deliver(
        self,
        user_id: str,
        connection_id: str,
        candidates: tuple[ImportCandidate, ...],
        scope: OwnerScope,
    ) -> None:
        if self.hub.sink is None:
            raise DocumentServiceError("document_delivery_failed", retryable=True)
        try:
            result = self.hub.sink.submit(
                user_id=user_id,
                connection_id=connection_id,
                candidates=candidates,
                scope=scope,
            )
        except Exception:
            raise DocumentServiceError(
                "document_delivery_failed", retryable=True
            ) from None
        if result.ignored:
            raise DocumentServiceError("document_disconnected")

    def _flag_business_duplicates(
        self, user_id: str, connection_id: str, scope: OwnerScope
    ) -> None:
        """A Business receipt delivered without the bridge still gets the
        duplicate mark on its event, from the same read-facts rule."""

        from argus.domain.business.duplicates import (
            events_of_connection,
            flag_receipt_duplicates,
        )
        from argus.domain.ingestion.reconcile.service import ReconciliationService

        if not isinstance(self.hub.sink, ReconciliationService):
            # Only the real import store holds the events to compare.
            return
        with self.hub.sink.store.transaction(user_id, scope=scope) as tx:
            for event in events_of_connection(tx, connection_id):
                flag_receipt_duplicates(tx, event.id)

    @staticmethod
    def _validate(batch: ExtractionBatch, connection_id: str) -> None:
        keys = set()
        for candidate in batch.candidates:
            if (
                candidate.source.source != "statement"
                or candidate.source.connection_id != connection_id
                or candidate.status == "removed"
                or candidate.source.replaces_external_id is not None
                or candidate.key in keys
            ):
                raise DocumentServiceError("document_invalid_extraction")
            keys.add(candidate.key)
