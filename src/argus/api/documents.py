"""Document extraction wiring and registered-owner admission."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Collection
from dataclasses import dataclass
from typing import NoReturn
from urllib.parse import unquote

from fastapi import Depends, HTTPException, Request
from loguru import logger

from argus.api import state as api_state
from argus.api.dependencies import problem
from argus.api.financial_accounts import (
    FinancialAccountsContext,
    require_financial_accounts_context,
)
from argus.api.ingestion import (
    IngestionContext,
    connection_problem,
    ingestion_enabled,
    ingestion_hub,
    require_ingestion_context,
    require_ingestion_surface,
    unavailable_problem,
)
from argus.api.rate_limits import InFlightGate, SlidingWindowLimiter
from argus.domain.ingestion.connections import ConnectionNotFound
from argus.domain.ingestion.documents.config import (
    CAPTURES_AT_ONCE,
    SOURCE_MEDIA_TYPES,
    DocumentExtractionSettings,
    captures_at_once,
    load_document_extraction_settings,
)
from argus.domain.ingestion.documents.extractor import DocumentExtractor
from argus.domain.ingestion.documents.jobs import PreparationJobs
from argus.domain.ingestion.documents.models import DocumentExtractionError
from argus.domain.ingestion.documents.service import (
    DocumentServiceError,
    DocumentsService,
)
from argus.domain.ingestion.documents.store import InMemoryDocumentStore
from argus.domain.ingestion.hub import IngestionHub
from argus.domain.owner_scope import PERSONAL, OwnerScope

NO_STORE = {"Cache-Control": "no-store"}
_service: DocumentsService | None = None
# A rate for one process is an honest in-memory count. Per person: uploads at
# the configured rate and a few in flight at once, prepare and the reading
# toggle at five a minute. Spend is guarded by the Business read budget in
# Postgres, not here.
_minute = SlidingWindowLimiter()
_in_flight = InFlightGate()
_PREPARE_PER_MINUTE = 5


def documents_service() -> DocumentsService | None:
    return _service


def configure_documents(service: DocumentsService | None) -> None:
    global _service
    _service = service
    _minute.reset()
    _in_flight.reset()


def start_documents(app: object, hub: IngestionHub | None) -> None:
    if hub is None:
        configure_documents(None)
        return
    try:
        _start_documents(app, hub)
    except Exception as exc:
        logger.warning(
            "Document surface failed to start; other connectors stay available",
            failure_mode=type(exc).__name__,
        )
        configure_documents(None)


def _start_documents(app: object, hub: IngestionHub) -> None:
    # Register cleanup even when extraction is off, so disconnect still erases it.
    service = _service_over(app, hub, DocumentExtractor())
    configure_documents(service)


def start_saved_documents(app: object, hub: IngestionHub | None) -> None:
    """Ingestion is off: reading and removal only. No job starts and the
    extractor is switched off, so nothing here can reach a model."""

    configure_documents(
        None
        if hub is None
        else _service_over(
            app, hub, DocumentExtractor(DocumentExtractionSettings(enabled=False))
        )
    )


def _service_over(
    app: object, hub: IngestionHub, extractor: DocumentExtractor
) -> DocumentsService | None:
    pool = getattr(getattr(app, "state", None), "financial_accounts_pool", None)
    captures = CAPTURES_AT_ONCE
    if api_state.PERSISTENCE_MODE == "supabase":
        gateway = api_state.supabase_gateway
        if pool is None or gateway is None:
            return None
        from argus.domain.ingestion.documents.objects import SupabaseSourceObjects
        from argus.domain.ingestion.documents.store_postgres import PostgresDocumentStore

        store = PostgresDocumentStore(pool, SupabaseSourceObjects(gateway.client.storage))
        captures = captures_at_once(pool.max_size)
    else:
        store = InMemoryDocumentStore(hub.connections)
    from argus.domain.business.actions import BusinessActions
    from argus.domain.business.read_budget import InMemoryReadBudget, PostgresReadBudget
    from argus.domain.ingestion.documents.breaker import (
        InMemoryReadBreaker,
        PostgresReadBreaker,
    )
    from argus.domain.ingestion.reconcile.service import ReconciliationService

    actions = (
        BusinessActions(pool, hub.sink)
        if pool is not None and isinstance(hub.sink, ReconciliationService)
        else None
    )
    service = DocumentsService(
        hub,
        store,
        extractor,
        business_actions=actions,
        business_preparation_required=pool is not None,
        read_budget=InMemoryReadBudget() if pool is None else PostgresReadBudget(pool),
        read_breaker=InMemoryReadBreaker() if pool is None else PostgresReadBreaker(pool),
        captures_at_once=captures,
    )
    from argus.api.business_spaces import business_access
    from argus.domain.business.receipt_consent import BusinessReceiptConsentStore

    service.business_receipt_consent = BusinessReceiptConsentStore(
        pool, access_resolver=business_access if pool is None else None
    )
    return service


def require_saved_documents(request: Request) -> DocumentsService:
    """Reading and removing what the owner saved outlives every intake flag.

    Checked before authentication, so a missing service looks absent."""

    service = documents_service()
    if service is None:
        raise unavailable_problem(request)
    return service


def require_document_surface(
    request: Request,
    hub: IngestionHub = Depends(require_ingestion_surface),  # noqa: B008
) -> DocumentsService:
    service = documents_service()
    if (
        not load_document_extraction_settings().enabled
        or service is None
        or service.hub is not hub
    ):
        raise unavailable_problem(request)
    return service


@dataclass(frozen=True)
class DocumentContext:
    service: DocumentsService
    user_id: str


def require_saved_document_context(
    service: DocumentsService = Depends(require_saved_documents),  # noqa: B008
    accounts: FinancialAccountsContext = Depends(require_financial_accounts_context),  # noqa: B008
) -> DocumentContext:
    return DocumentContext(service, accounts.user_id)


def require_removal_surface(request: Request) -> tuple[IngestionHub, bool]:
    """The hub a disconnect goes through, and whether it may end only a
    document: with ingestion off no connector is running to revoke a grant."""

    hub = ingestion_hub()
    if ingestion_enabled() and hub is not None:
        return hub, False
    return require_saved_documents(request).hub, True


def require_connection_removal(
    request: Request,
    connection_id: str,
    surface: tuple[IngestionHub, bool] = Depends(require_removal_surface),  # noqa: B008
    accounts: FinancialAccountsContext = Depends(require_financial_accounts_context),  # noqa: B008
) -> IngestionContext:
    hub, documents_only = surface
    if documents_only:
        try:
            row = hub.connections.get(
                user_id=accounts.user_id, connection_id=connection_id, scope=PERSONAL
            )
        except ConnectionNotFound as error:
            raise connection_problem(request, error) from None
        if row.source != DocumentsService.source:
            raise unavailable_problem(request)
    return IngestionContext(hub=hub, user_id=accounts.user_id)


def _minute_scope(path: str) -> str:
    if path.endswith(("/prepare", "/resume", "/retry")):
        return "prepare"
    if path.endswith("/receipt-reading"):
        return "reading"
    return "upload"


def _wait_problem(request: Request, retry_after: int) -> HTTPException:
    return problem(
        request,
        status_code=429,
        code="document_rate_limited",
        title="Too Many Requests",
        detail="Wait before uploading another document.",
        headers={"Retry-After": str(retry_after), "Cache-Control": "no-store"},
    )


async def require_document_context(
    request: Request,
    service: DocumentsService = Depends(require_document_surface),  # noqa: B008
    context: IngestionContext = Depends(require_ingestion_context),  # noqa: B008
) -> AsyncIterator[DocumentContext]:
    """Runs before the handler reads the body, so a refused upload costs the API
    no bytes. The in-flight slot is held until the handler returns."""

    if request.method != "POST":
        yield DocumentContext(service, context.user_id)
        return
    scope = _minute_scope(request.url.path)
    settings = load_document_extraction_settings()
    key = f"{context.user_id}:{scope}"
    gated = scope == "upload"
    if gated and not _in_flight.take(key, limit=settings.uploads_in_flight):
        raise _wait_problem(request, 1)
    try:
        limit = settings.uploads_per_minute if gated else _PREPARE_PER_MINUTE
        retry = _minute.record_or_retry_after(keys=(key,), limit=limit, window_seconds=60)
        if retry is not None:
            raise _wait_problem(request, retry)
        yield DocumentContext(service, context.user_id)
    finally:
        if gated:
            _in_flight.release(key)


# The slot guards the handler's own work. FastAPI's default dependency scope
# releases after the response and its background tasks, so three receipts
# being read would hold the three slots; the function scope releases when the
# handler returns. Every caller takes the dependency from here.
DOCUMENT_CONTEXT = Depends(require_document_context, scope="function")


def require_upload_media_type(
    request: Request, content_type: str, allowed: Collection[str], *, detail: str = "Unsupported document"
) -> str:
    media_type = content_type.split(";", 1)[0].strip()
    if media_type not in allowed:
        raise problem(
            request,
            status_code=415,
            code="document_media_type_unsupported",
            title="Unsupported document",
            detail=detail,
            headers=NO_STORE,
        )
    return media_type


async def read_document_upload(request: Request) -> tuple[str, bytes]:
    """The media type and bounded raw bytes of an upload request body."""

    media_type = require_upload_media_type(
        request, request.headers.get("content-type", ""), SOURCE_MEDIA_TYPES,
        detail="Upload a PDF, JPEG, PNG, TXT, CSV, XLSX, XML or EML file.",
    )
    limit = load_document_extraction_settings().max_bytes
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > limit:
            raise problem(
                request,
                status_code=413,
                code="document_too_large",
                title="Document too large",
                detail=f"Upload a document of at most {limit / 1048576:g} MiB.",
                headers=NO_STORE,
            )
        content.extend(chunk)
    return media_type, bytes(content)


def document_filename(header: str | None) -> str:
    """``X-Document-Filename`` is percent-encoded UTF-8 (``encodeURIComponent``),
    which is pure ASCII. Anything else is raw UTF-8, read by the server as
    latin-1: it is recovered and never percent-decoded, and bytes that are not
    UTF-8 become replacement characters rather than mojibake."""

    if not header:
        return "document"
    if header.isascii():
        return unquote(header, errors="replace")
    return header.encode("latin-1").decode("utf-8", errors="replace")


async def dispatch_preparation(
    service: DocumentsService,
    user_id: str,
    connection_id: str,
    *,
    scope: OwnerScope,
) -> None:
    """Record one attempt for the read, the only way a receipt gets read.
    The API never reads it: ``python -m workflows.document_worker`` pulls it.

    Every channel queues the draft, then calls this. A read it refuses or
    cannot record is released (``release_unstarted``)."""

    try:
        await asyncio.to_thread(
            record_dispatch_preparation, service, user_id, connection_id, scope=scope
        )
    except Exception as error:
        await asyncio.to_thread(
            release_unstarted, service, user_id, connection_id, scope=scope, error=error
        )


def record_dispatch_preparation(
    service: DocumentsService,
    user_id: str,
    connection_id: str,
    *,
    scope: OwnerScope,
) -> None:
    """Record the owner binding and attempt using the service's database scope.
    ``read_refusal`` owns which drafts a read may be dispatched for."""
    from uuid import UUID

    from argus.domain.business.transactions import GrantImportStore
    from argus.domain.ingestion.documents.read_scope import read_refusal
    from argus.domain.owner_scope import space_id

    if space_id(scope) is None and (
        refused := read_refusal(
            scope, service.get(user_id=user_id, connection_id=connection_id, scope=scope)
        )
    ):
        raise DocumentServiceError(refused)
    if space_id(scope) is not None and (
        service.business_actions is not None or service.business_preparation_required
    ):
        imports = getattr(service.hub.sink, "store", None)
        if service.business_actions is None or not isinstance(imports, GrantImportStore):
            raise DocumentServiceError("business_preparation_unavailable")
        service.business_actions.capture_attachment_preparation(
            imports.context, UUID(connection_id), target=None
        )
    PreparationJobs(service).start(user_id=user_id, connection_id=connection_id)


def release_unstarted(
    service: DocumentsService,
    user_id: str,
    connection_id: str,
    *,
    scope: OwnerScope,
    error: Exception,
) -> NoReturn:
    """A queued read that could not start is not "reading": the draft waits
    saved, with the reason, for the owner to prepare, and ``error`` is raised.
    If the release fails too, ``error`` is still the one raised, with the
    release failure chained behind it."""

    try:
        service.release_queued(
            user_id=user_id,
            connection_id=connection_id,
            scope=scope,
            code=getattr(error, "code", "document_delivery_failed"),
        )
    except Exception as release_error:  # noqa: BLE001
        raise error from release_error
    raise error


async def queued_after_dispatch(
    service: DocumentsService, user_id: str, connection_id: str
) -> bool | None:
    """Whether the read is on its way once its dispatch settled:
    ``release_unstarted`` puts a read that could not start back to saved.
    None when the draft cannot be read."""

    try:
        draft = await asyncio.to_thread(
            service.store.draft, user_id=user_id, connection_id=connection_id
        )
    except Exception as error:  # noqa: BLE001
        logger.warning(
            "document_saved_state_unread failure_mode={}", type(error).__name__
        )
        return None
    return draft is not None and draft.status != "saved"


def document_problem(request: Request, error: Exception) -> HTTPException:
    if isinstance(error, ConnectionNotFound):
        return problem(
            request,
            status_code=404,
            code="financial_document_not_found",
            title="Not Found",
            detail="No such document.",
            headers=NO_STORE,
        )
    if isinstance(error, (DocumentServiceError, DocumentExtractionError)):
        unavailable = error.retryable or error.code in {
            "missing_vision_model",
            "missing_api_key",
            "document_tools_unavailable",
        }
        status = 503 if unavailable else 422
        if error.code in {
            "document_busy",
            "document_version_conflict",
            "document_entered_by_owner",
            "document_already_prepared",
            "document_type_conflict",
        }:
            status = 409
        if error.code == "document_disconnected":
            status = 410
        return problem(
            request,
            status_code=status,
            code=error.code,
            title="Document unavailable" if unavailable else "Document needs attention",
            detail="The document could not be prepared for review. Retry or upload a clearer copy.",
            headers=NO_STORE,
        )
    return problem(
        request,
        status_code=503,
        code="document_extraction_unavailable",
        title="Document unavailable",
        detail="Document extraction is temporarily unavailable.",
        headers=NO_STORE,
    )
