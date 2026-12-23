"""Public current-note and supporting-file commands for an existing record."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response

from argus.api.business import require_business_surface
from argus.api.business_drafts import DraftContext, with_review_note
from argus.api.business_reports import Context, ReportingRoute, _run
from argus.api.dependencies import problem
from argus.api.documents import (
    DOCUMENT_BODY_BYTES,
    SOURCE_MEDIA_TYPES,
    IngestionContext,
    document_filename,
    read_document_upload,
    require_document_context,
    require_ingestion_context,
    require_saved_documents,
)
from argus.domain.business.annotations import EditCurrentNote, NoteResult, edit_note
from argus.domain.business.authority import ActionContext, ActionError
from argus.domain.business.contracts.dossier import BusinessDossier
from argus.domain.business.reporting_query import Contract
from argus.domain.business.supporting_files import (
    SupportingLinkCommand,
    SupportingLinkResult,
    SupportingResult,
    append_file,
    change_file_link,
)
from argus.domain.ingestion.documents.preparation import DocumentExtractionError
from argus.domain.ingestion.documents.service import (
    DocumentServiceError,
    DocumentsService,
)

router = APIRouter(
    route_class=ReportingRoute, dependencies=[Depends(require_business_surface)]
)

Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=80)]
Version = Annotated[int, Header(alias="X-Draft-Version", ge=1)]


class NoteResponse(Contract):
    result: NoteResult
    dossier: BusinessDossier


class SupportingResponse(Contract):
    result: SupportingResult
    dossier: BusinessDossier


class SupportingLinkResponse(Contract):
    result: SupportingLinkResult
    dossier: BusinessDossier


def _dossier(context, actor, draft_id: UUID) -> BusinessDossier:  # noqa: ANN001
    return with_review_note(
        context.service.dossier(actor, draft_id),
        space_id=str(actor.actor.space_id),
        service=context.service,
    )


@router.put("/drafts/{draft_id}/current-note", response_model=NoteResponse)
def update_current_note(
    request: Request,
    response: Response,
    draft_id: UUID,
    body: EditCurrentNote,
    context: Context,
    key: Key,
) -> NoteResponse:
    def command() -> NoteResponse:
        actor = context.for_draft(draft_id)
        result = edit_note(context.service.authority, actor, draft_id, body, key)
        return NoteResponse(result=result, dossier=_dossier(context, actor, draft_id))

    return _run(request, response, command)


def _preparer(context: DraftContext, draft_id: UUID) -> ActionContext:
    actor = context.for_draft(draft_id)
    if "prepare" not in actor.permissions:
        raise ActionError("permission_denied", "business_permission_denied")
    return actor


async def _upload_slot(
    request: Request,
    documents: Annotated[DocumentsService, Depends(require_saved_documents)],
    context: Annotated[IngestionContext, Depends(require_ingestion_context)],
) -> AsyncIterator[DocumentsService]:
    """The upload limits of ``DOCUMENT_CONTEXT``, without its reading switch."""

    async with asynccontextmanager(require_document_context)(request, documents, context):
        yield documents


@router.post(
    "/drafts/{draft_id}/supporting-files",
    response_model=SupportingResponse,
    responses={
        429: {
            "description": "`document_rate_limited`: this person's upload limits, shared with receipts.",
            "headers": {"Retry-After": {"schema": {"type": "integer"}}},
        }
    },
    max_body_size=DOCUMENT_BODY_BYTES,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                media: {"schema": {"type": "string", "format": "binary"}}
                for media in SOURCE_MEDIA_TYPES
            },
        }
    },
)
async def upload_supporting_file(
    request: Request,
    response: Response,
    draft_id: UUID,
    context: Context,
    key: Key,
    version: Version,
    documents: Annotated[DocumentsService, Depends(_upload_slot, scope="function")],
    filename: Annotated[str | None, Header(alias="X-Document-Filename")] = None,
) -> SupportingResponse:
    actor = await asyncio.to_thread(
        _run, request, response, lambda: _preparer(context, draft_id)
    )
    media_type, content = await read_document_upload(request)

    def append() -> SupportingResult:
        return append_file(
            context.service.authority,
            documents,
            actor,
            draft_id,
            version,
            document_filename(filename),
            media_type,
            content,
            key,
        )

    try:
        result = await documents.capture(lambda: _run(request, response, append))
    except (DocumentServiceError, DocumentExtractionError) as error:
        raise problem(
            request,
            status_code=503 if getattr(error, "retryable", False) else 422,
            code=error.code,
            title="Supporting file unavailable",
            detail=error.code,
            headers={"Cache-Control": "no-store"},
        ) from None
    dossier = await asyncio.to_thread(
        _run, request, response, lambda: _dossier(context, actor, draft_id)
    )
    return SupportingResponse(result=result, dossier=dossier)


def _change_link(
    request: Request,
    response: Response,
    context: Context,
    key: str,
    command: SupportingLinkCommand,
) -> SupportingLinkResponse:
    def change() -> SupportingLinkResponse:
        actor = context.for_draft(command.draft_id)
        result = change_file_link(context.service.authority, actor, command, key)
        return SupportingLinkResponse(
            result=result, dossier=_dossier(context, actor, command.draft_id)
        )

    return _run(request, response, change)


@router.delete(
    "/drafts/{draft_id}/supporting-files/{source_id}",
    response_model=SupportingLinkResponse,
)
def unlink_supporting_file(
    request: Request,
    response: Response,
    draft_id: UUID,
    source_id: UUID,
    context: Context,
    key: Key,
    version: Version,
) -> SupportingLinkResponse:
    command = SupportingLinkCommand(
        action="unlink_supporting_file",
        draft_id=draft_id,
        expected_version=version,
        source_id=source_id,
    )
    return _change_link(request, response, context, key, command)


@router.post(
    "/drafts/{draft_id}/supporting-files/{source_id}/restore",
    response_model=SupportingLinkResponse,
)
def restore_supporting_file(
    request: Request,
    response: Response,
    draft_id: UUID,
    source_id: UUID,
    context: Context,
    key: Key,
    version: Version,
) -> SupportingLinkResponse:
    command = SupportingLinkCommand(
        action="restore_supporting_file",
        draft_id=draft_id,
        expected_version=version,
        source_id=source_id,
    )
    return _change_link(request, response, context, key, command)
