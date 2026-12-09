from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Header, Request, Response, UploadFile

from argus.api import documents
from argus.api.business import BusinessContext, require_business_document_write
from argus.api.business_drafts import DraftContext, action_problem, require_drafts
from argus.api.documents import NO_STORE
from argus.domain.business.actions import part_upload, parts
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.actions import Applied
from argus.domain.business.contracts.parts import (
    PART_MEDIA_TYPES,
    AddedPart,
    JoinParts,
    JoinPartsCommand,
    SeparatePartsCommand,
)
from argus.domain.ingestion.documents.models import DocumentExtractionError

router = APIRouter(prefix="/business/drafts", tags=["business"])
Drafts = Annotated[DraftContext, Depends(require_drafts)]
Key = Annotated[str | None, Header(alias="Idempotency-Key")]


def _run(
    request: Request,
    response: Response,
    context: DraftContext,
    command: JoinPartsCommand | SeparatePartsCommand,
    key: str | None,
) -> Applied:
    from argus.api.routers.financial_accounts import _required_idempotency_key

    response.headers.update(NO_STORE)
    try:
        return parts.change(
            context.service,
            context.for_space(request),
            command,
            _required_idempotency_key(request, key),
            store=documents.require_saved_documents(request).store,
        )
    except ActionError as error:
        raise action_problem(request, error.result) from None
    except DocumentExtractionError as error:
        raise documents.document_problem(request, error) from None


@router.post("/join", response_model=Applied)
def join_parts(
    request: Request,
    response: Response,
    body: JoinParts,
    context: Drafts,
    idempotency_key: Key = None,
) -> Applied:
    return _run(
        request,
        response,
        context,
        JoinPartsCommand(draft_ids=body.draft_ids),
        idempotency_key,
    )


@router.post("/{draft_id}/separate", response_model=Applied)
def separate_parts(
    request: Request,
    response: Response,
    draft_id: UUID,
    context: Drafts,
    idempotency_key: Key = None,
) -> Applied:
    return _run(
        request,
        response,
        context,
        SeparatePartsCommand(draft_id=draft_id),
        idempotency_key,
    )


@router.post("/{draft_id}/parts", response_model=AddedPart, responses={
    415: {"description": "`document_media_type_unsupported`: not one of the workspace receipt_limits.part_media_types."},
})
async def add_part(
    request: Request,
    response: Response,
    draft_id: UUID,
    file: Annotated[UploadFile, File()],
    context: Annotated[BusinessContext, Depends(require_business_document_write)],
    idempotency_key: Key = None,
) -> AddedPart:
    from argus.api.ingestion import unavailable_problem
    from argus.api.routers.business import _problem
    from argus.api.routers.financial_accounts import _required_idempotency_key
    from argus.domain.business.transactions import GrantImportStore
    from argus.domain.ingestion.documents.config import load_document_extraction_settings

    response.headers.update(NO_STORE)
    key = _required_idempotency_key(request, idempotency_key)
    if not isinstance(context.service.imports.store, GrantImportStore):
        raise unavailable_problem(request)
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
