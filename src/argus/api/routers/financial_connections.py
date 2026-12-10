"""Disconnect a saved source and settle its local and remote cleanup."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from argus.api.documents import require_connection_removal
from argus.api.ingestion import (
    IngestionContext,
    connection_problem,
)
from argus.api.routers.financial_connections_schemas import (
    DisconnectResponse,
    connection_response,
)
from argus.domain.owner_scope import PERSONAL

router = APIRouter(prefix="/financial-connections", tags=["financial-connections"])


@router.post("/{connection_id}/disconnect", response_model=DisconnectResponse)
def disconnect_financial_connection(
    request: Request,
    connection_id: str,
    context: IngestionContext = Depends(require_connection_removal),  # noqa: B008
) -> DisconnectResponse:
    """Idempotent: disconnecting an ended connection returns it unchanged.

    With ingestion off only a saved document can be disconnected."""

    try:
        outcome = context.hub.disconnect(
            user_id=context.user_id, connection_id=connection_id, scope=PERSONAL
        )
    except Exception as error:
        raise connection_problem(request, error) from None
    return DisconnectResponse(
        connection=connection_response(outcome.connection),
        provider_revocation=outcome.provider_revocation,
        unreviewed_removed=outcome.unreviewed_removed,
    )
