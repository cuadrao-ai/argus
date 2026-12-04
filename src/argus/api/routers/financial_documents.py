"""Read-only: the Personal drafts a person holds. No route here saves or reads one."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response

from argus.api.documents import (
    DocumentContext,
    document_problem,
    require_saved_document_context,
)
from argus.domain.ingestion.documents.config import SOURCE_MEDIA_TYPES
from argus.domain.ingestion.documents.service import DocumentServiceError
from argus.domain.owner_scope import PERSONAL

router = APIRouter(prefix="/financial-documents", tags=["financial-documents"])


_DRAFT_RESPONSE = (
    "Returns the saved draft and its optional `preparation`. In "
    "`preparation.receipt`, `issue_date_printed` (string or null) is the issue "
    "date exactly as the receipt prints it, copied before it is interpreted, "
    "`buyer_rnc` (string or null) is the RNC of the buyer as printed, and "
    "`buyer_name` (string or null) is the name of the buyer as printed. "
    "`payment_form` (`01` to `07` or null) "
    "and `expense_type` (`01` to `11` or null) are the DGII Forma de pago and "
    "Tipo de gasto codes the reader read; null means it read none. "
    "`receipt_kind` (`goods`, `services`, `mixed` or `unknown`) is the "
    "reader's kind of the whole purchase. "
    "A held WhatsApp draft refused by its daily cap stays saved with "
    "`error_code=whatsapp_held_read_budget_day`; the existing resume pass "
    "can queue it on the next Santo Domingo day while intake is ready."
)


def _draft(context: DocumentContext, connection_id: str) -> dict[str, object]:
    draft = context.service.get(
        user_id=context.user_id, connection_id=connection_id, scope=PERSONAL
    )
    batch = context.service.store.get(
        user_id=context.user_id, connection_id=connection_id
    )
    return {
        **draft.model_dump(mode="json"),
        "preparation": batch.model_dump(mode="json", exclude={"metadata"})
        if batch
        else None,
    }


@router.get("", description="Lists Personal drafts except held WhatsApp files, before pagination.")
def list_documents(
    request: Request,
    response: Response,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    context: DocumentContext = Depends(require_saved_document_context),  # noqa: B008
) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    try:
        items = []
        for connection in context.service.hub.connections.list(
            user_id=context.user_id, scope=PERSONAL
        ):
            if connection.source == "statement" and connection.status != "disconnected":
                try:
                    from argus.domain.ingestion.whatsapp.held import is_held

                    draft = context.service.get(
                        user_id=context.user_id, connection_id=connection.id, scope=PERSONAL
                    )
                    if not is_held(draft):
                        items.append(draft.model_dump(mode="json"))
                except DocumentServiceError as error:
                    if error.code != "document_source_unavailable":
                        raise
        return {
            "items": items[offset : offset + limit],
            "next_offset": offset + limit if offset + limit < len(items) else None,
        }
    except Exception as error:
        raise document_problem(request, error) from None


@router.get("/{connection_id}", description=_DRAFT_RESPONSE)
def get_document(
    request: Request,
    response: Response,
    connection_id: str,
    context: DocumentContext = Depends(require_saved_document_context),  # noqa: B008
) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return _draft(context, connection_id)
    except Exception as error:
        raise document_problem(request, error) from None


@router.get("/{connection_id}/source")
def get_source(
    request: Request,
    connection_id: str,
    context: DocumentContext = Depends(require_saved_document_context),  # noqa: B008
) -> Response:
    try:
        before = context.service.get(
            user_id=context.user_id, connection_id=connection_id, scope=PERSONAL
        )
        from argus.domain.ingestion.documents.models import DocumentExtractionError
        from argus.domain.ingestion.documents.objects import SourceStorageUnavailable
        from argus.domain.ingestion.documents.rebuilt import ensure_rebuilt_image

        try:
            ensure_rebuilt_image(
                store=context.service.store,
                user_id=context.user_id,
                connection_id=connection_id,
            )
            download = context.service.store.download_source(
                user_id=context.user_id, connection_id=connection_id
            )
        except SourceStorageUnavailable:
            raise DocumentServiceError(
                "document_storage_unavailable", retryable=True
            ) from None
        except DocumentExtractionError:
            raise DocumentServiceError("document_source_unavailable") from None
        after = context.service.get(
            user_id=context.user_id, connection_id=connection_id, scope=PERSONAL
        )
        if (before.sha256, before.media_type) != (after.sha256, after.media_type):
            raise DocumentServiceError("document_source_unavailable")
        if download is None:
            raise DocumentServiceError("document_source_unavailable")
        media_type, content = download
        suffix = SOURCE_MEDIA_TYPES[media_type]
        return Response(
            content,
            media_type=media_type,
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": f'attachment; filename="document.{suffix}"',
            },
        )
    except Exception as error:
        raise document_problem(request, error) from None
