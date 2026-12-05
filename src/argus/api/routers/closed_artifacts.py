"""Refuse retired evidence-artifact endpoints."""

from fastapi import APIRouter, Depends, Request

from argus.api import state as api_state
from argus.api.dependencies import current_user, problem
from argus.api.schemas import Conversation, User


def _require_storage(request: Request) -> None:
    if api_state.supabase_gateway is None and api_state.PERSISTENCE_MODE != "memory":
        raise problem(
            request,
            status_code=503,
            code="conversation_storage_unavailable",
            title="Service Unavailable",
            detail="Conversation storage is unavailable.",
        )


router = APIRouter(
    prefix="/api/v1", tags=["conversations"], dependencies=[Depends(_require_storage)]
)


def _missing(request: Request, conversation: Conversation | None) -> None:
    detail = (
        "Conversation not found."
        if conversation is not None and conversation.surface == "business"
        else "Not Found"
    )
    raise problem(
        request, status_code=404, code="not_found", title="Not Found", detail=detail
    )


@router.api_route(
    "/evidence-artifacts/{artifact_id}/{rest:path}",
    methods=["GET", "POST", "PATCH", "DELETE"],
)
def closed_artifact_route(
    artifact_id: str,
    request: Request,
    rest: str = "",
    user: User = Depends(current_user),  # noqa: B008
) -> None:  # noqa: B008
    del rest, user
    artifact = api_state.store.evidence_artifacts.get(artifact_id)
    conversation_id = getattr(artifact, "source_conversation_id", None)
    _missing(
        request,
        api_state.store.conversations.get(conversation_id) if conversation_id else None,
    )
