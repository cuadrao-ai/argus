"""Inline representations of a receipt in the selected Business."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from argus.api.business import (
    BusinessContext,
    MembershipRoute,
    grant_not_live_problem,
    require_business,
    require_business_surface,
)
from argus.api.documents import require_saved_documents
from argus.api.ingestion import IngestionContext, require_ingestion_context
from argus.api.routers.business import RECEIPT_TURN, _problem
from argus.domain.business.receipt_preview import RECEIPT_PREVIEW_TYPES
from argus.domain.ingestion.documents.service import DocumentsService

router = APIRouter(
    prefix="/business/receipts",
    tags=["business"],
    route_class=MembershipRoute,
    dependencies=[Depends(require_business_surface)],
)


@router.get(
    "/{receipt_id}/preview",
    response_class=Response,
    responses={
        200: {
            "description": "Inline receipt preview for a live Business read grant.",
            "content": {
                media_type: {"schema": {"type": "string", "format": "binary"}}
                for media_type in sorted(set(RECEIPT_PREVIEW_TYPES.values()))
            },
        },
        403: {
            "description": "Missing read permission or a grant that is no longer live."
        },
        404: {"description": "Receipt unavailable in the selected Business."},
        422: {"description": "Unsupported preview format or unavailable source."},
    },
    dependencies=[RECEIPT_TURN],
)
def preview_receipt(
    request: Request,
    receipt_id: str,
    documents: Annotated[DocumentsService, Depends(require_saved_documents)],
    actor: Annotated[IngestionContext, Depends(require_ingestion_context)],
    context: Annotated[BusinessContext, Depends(require_business)],
) -> Response:
    try:
        media_type, content = context.service.source(
            context.scope, receipt_id, preview=True
        )
    except Exception as error:
        raise _problem(request, error) from None
    # Object storage runs outside the grant transaction. The original grant
    # must still authorize this receipt when its bytes leave the server.
    live = require_business(request, None, documents, actor)
    if (
        live.scope.grant_id != context.scope.grant_id
        or live.scope.owner != context.scope.owner
    ):
        raise grant_not_live_problem(request)
    return Response(
        content,
        media_type=media_type,
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": "inline",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "X-Content-Type-Options": "nosniff",
        },
    )
