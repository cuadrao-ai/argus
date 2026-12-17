from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response

from argus.api.business_drafts import DraftContext, action_problem, require_drafts
from argus.api.documents import NO_STORE
from argus.domain.business.actions.receipt_documents import create
from argus.domain.business.authority import ActionError
from argus.domain.business.config import business_receipt_documents_enabled
from argus.domain.business.contracts.receipt_documents import (
    CreatedReceiptDocuments,
    CreateReceiptDocuments,
    CreateReceiptDocumentsCommand,
)

router = APIRouter(prefix="/business/drafts", tags=["business"])


def require_receipt_documents(request: Request) -> None:
    if not business_receipt_documents_enabled():
        error = ActionError("not_found", "business_record_not_found")
        raise action_problem(request, error.result)


@router.post(
    "/{draft_id}/create-documents",
    dependencies=[Depends(require_receipt_documents)],
    responses={
        403: {"description": "The caller cannot prepare documents in this Business."},
        404: {"description": "The feature is off or the parent does not exist in this Business."},
        409: {"description": "The version changed or the key names a different command."},
        422: {"description": "The selection cannot be made."},
    },
)
def create_documents(
    request: Request,
    response: Response,
    draft_id: UUID,
    body: CreateReceiptDocuments,
    context: Annotated[DraftContext, Depends(require_drafts)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> CreatedReceiptDocuments:
    from argus.api.routers.financial_accounts import _required_idempotency_key

    response.headers.update(NO_STORE)
    try:
        return create(
            context.service.authority,
            context.for_draft(draft_id),
            CreateReceiptDocumentsCommand(draft_id=draft_id, **body.model_dump()),
            _required_idempotency_key(request, idempotency_key),
        )
    except ActionError as error:
        raise action_problem(request, error.result) from None
