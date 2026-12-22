from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Header,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from fastapi.concurrency import run_in_threadpool
from loguru import logger

from argus.api import documents
from argus.api.body_limits import refuses_with
from argus.api.business import BusinessContext, require_business_document_write
from argus.api.business_drafts import action_problem
from argus.api.dependencies import problem
from argus.api.documents import NO_STORE
from argus.domain.business.actions import part_upload, parts
from argus.domain.business.authority import ActionError
from argus.domain.business.config import business_receipt_parts_enabled
from argus.domain.business.contracts.actions import Applied
from argus.domain.business.contracts.parts import (
    PART_MEDIA_TYPES,
    AddedPart,
    JoinParts,
    JoinPartsCommand,
    SeparatePartsCommand,
)
from argus.domain.business.transactions import GrantImportStore
from argus.domain.ingestion.documents.models import DocumentExtractionError
from argus.domain.ingestion.documents.service import DocumentServiceError


def require_receipt_parts(request: Request) -> None:
    if not business_receipt_parts_enabled():
        raise problem(
            request,
            status_code=404,
            code="business_receipt_parts_unavailable",
            title="Not Found",
            detail="Joining two files as one receipt is not available.",
            headers=NO_STORE,
        )


_OFF = {
    404: {
        "description": "`business_receipt_parts_unavailable`: joining two files as one receipt is off on this server (`CUADRAO_BUSINESS_RECEIPT_PARTS_ENABLED`).",
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}},
    }
}
router = APIRouter(
    prefix="/business/drafts",
    tags=["business"],
    dependencies=[Depends(require_receipt_parts)],
    responses=_OFF,
)
Business = Annotated[BusinessContext, Depends(require_business_document_write)]
Key = Annotated[str | None, Header(alias="Idempotency-Key")]


def _grants(request: Request, context: BusinessContext) -> GrantImportStore:
    from argus.api.ingestion import unavailable_problem

    store = context.service.imports.store
    if not isinstance(store, GrantImportStore):
        raise unavailable_problem(request)
    return store


async def _read_now(context: BusinessContext, receipt_id: UUID) -> None:
    """Ask for the read a change left waiting, the way an upload asks for
    its own. The change itself is saved: a read that cannot start now leaves
    the file unread, and the record offers the read again."""

    try:
        await run_in_threadpool(context.service.queue, context.scope, str(receipt_id))
        await documents.dispatch_preparation(
            context.service.documents,
            context.scope.person_id,
            str(receipt_id),
            scope=context.scope.owner,
        )
    except DocumentServiceError as error:
        logger.warning(
            "business_receipt_part_read_not_started receipt_id={} code={}",
            receipt_id,
            error.code,
        )


async def _run(
    request: Request,
    response: Response,
    context: BusinessContext,
    command: JoinPartsCommand | SeparatePartsCommand,
    key: str | None,
) -> Applied:
    from argus.api.routers.financial_accounts import _required_idempotency_key

    response.headers.update(NO_STORE)
    store = _grants(request, context)
    try:
        result, read = await run_in_threadpool(
            parts.change,
            store.authority,
            store.context,
            command,
            _required_idempotency_key(request, key),
            store=context.service.documents.store,
        )
    except ActionError as error:
        raise action_problem(request, error.result) from None
    except DocumentExtractionError as error:
        raise documents.document_problem(request, error) from None
    if read is not None:
        await _read_now(context, read)
    return result


@router.post("/join", response_model=Applied)
async def join_parts(
    request: Request,
    response: Response,
    body: JoinParts,
    context: Business,
    idempotency_key: Key = None,
) -> Applied:
    """Two open records become one, and both files are read together once."""

    return await _run(
        request,
        response,
        context,
        JoinPartsCommand(draft_ids=body.draft_ids),
        idempotency_key,
    )


@router.post("/{draft_id}/separate", response_model=Applied)
async def separate_parts(
    request: Request,
    response: Response,
    draft_id: UUID,
    context: Business,
    idempotency_key: Key = None,
) -> Applied:
    """Both documents come back as they were before they were joined."""

    return await _run(
        request,
        response,
        context,
        SeparatePartsCommand(draft_id=draft_id),
        idempotency_key,
    )


def _too_large(request: Request) -> HTTPException:
    return documents.document_problem(request, DocumentExtractionError("document_too_large"))


@router.post("/{draft_id}/parts", response_model=AddedPart, max_body_size=documents.DOCUMENT_BODY_BYTES, responses={
    415: {"description": "`document_media_type_unsupported`: not one of the workspace receipt_limits.part_media_types."},
})
@refuses_with(_too_large)
async def add_part(
    request: Request,
    response: Response,
    draft_id: UUID,
    file: Annotated[UploadFile, File()],
    context: Business,
    idempotency_key: Key = None,
) -> AddedPart:
    from argus.api.routers.business import _problem
    from argus.api.routers.financial_accounts import _required_idempotency_key
    from argus.domain.ingestion.documents.config import load_document_extraction_settings

    response.headers.update(NO_STORE)
    key = _required_idempotency_key(request, idempotency_key)
    _grants(request, context)
    media_type = documents.require_upload_media_type(request, file.content_type or "", PART_MEDIA_TYPES)
    try:
        content = await file.read(load_document_extraction_settings().max_bytes + 1)
        result, queued = await part_upload.add(
            context.service,
            context.scope,
            draft_id,
            file.filename or "document",
            media_type,
            content,
            key,
        )
        if queued:
            await documents.dispatch_preparation(
                context.service.documents,
                context.scope.person_id,
                str(result.receipt_id),
                scope=context.scope.owner,
            )
        return result
    except ActionError as error:
        raise action_problem(request, error.result) from None
    except Exception as error:
        raise _problem(request, error) from None
