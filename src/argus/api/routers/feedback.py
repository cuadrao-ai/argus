from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from loguru import logger

from argus.api import state as api_state
from argus.api.account_access import account_context
from argus.api.business import grant_not_live_problem
from argus.api.business_spaces import business_access
from argus.api.dependencies import current_user, problem
from argus.api.feedback_context import (
    AccountDeletionFeedback,
    FeedbackRequest,
    SearchFeedback,
)
from argus.api.feedback_notification import notify_feedback_submitted
from argus.api.rate_limits import SlidingWindowLimiter
from argus.api.schemas import SuccessResponse, User
from argus.domain.store import utcnow
from argus.domain.supabase_gateway import QuotaExceededError

router = APIRouter(prefix="/api/v1", tags=["feedback"])


@dataclass(frozen=True)
class Allowance:
    resource: str
    limits: tuple[tuple[str, int], ...]


FEEDBACK_ALLOWANCE = Allowance("feedback", (("day", 20), ("hour", 5)))
# Its own counter, so sending feedback can never block a deletion request.
ACCOUNT_DELETION_ALLOWANCE = Allowance(
    "account_deletion_requests", (("day", 50), ("hour", 20))
)

_MINUTE_SECONDS = 60
_minute = SlidingWindowLimiter()


def _quota_problem(request: Request, detail: str) -> HTTPException:
    return problem(
        request,
        status_code=429,
        code="too_many_requests",
        title="Quota Exceeded",
        detail=detail,
        headers={"Retry-After": str(_MINUTE_SECONDS)},
    )


def _check_this_minute(request: Request, user_id: str, allowance: Allowance) -> None:
    """One minute carries at most the hour's allowance. This asks no store."""
    retry_after = _minute.record_or_retry_after(
        keys=(f"{allowance.resource}:{user_id}",),
        limit=dict(allowance.limits)["hour"],
        window_seconds=_MINUTE_SECONDS,
    )
    if retry_after is not None:
        raise _quota_problem(request, f"Quota exceeded for {allowance.resource} (hour)")


def _require_member(request: Request, user_id: str, business_id: UUID) -> None:
    access = business_access()
    spaces = access.spaces_for(user_id) if access is not None else ()
    if all(space.space_id != str(business_id) for space in spaces):
        raise grant_not_live_problem(request)


@router.post("/feedback", response_model=SuccessResponse)
def feedback(
    payload: FeedbackRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    user: User = Depends(current_user),  # noqa: B008
) -> SuccessResponse:
    account = account_context(request)
    asks_deletion = isinstance(payload, AccountDeletionFeedback)
    allowance = ACCOUNT_DELETION_ALLOWANCE if asks_deletion else FEEDBACK_ALLOWANCE
    if api_state.supabase_gateway is not None:
        _check_this_minute(request, user.id, allowance)
    if isinstance(payload, SearchFeedback):
        _require_member(request, user.id, payload.context.business_id)
    context = payload.context.model_dump(mode="json", exclude_none=True)
    if asks_deletion:
        # The web sends this when POST /account/delete answers 404
        # (CUADRAO_ACCOUNT_DELETION_ENABLED is off).
        context.update(
            {
                "source": context.get("source") or "profile_modal",
                "account_email": user.email,
                "profile_language": user.language,
                "request_user_id": user.id,
                "requested_at": utcnow().isoformat(),
            }
        )

    if api_state.supabase_gateway is not None:
        try:
            api_state.supabase_gateway.check_and_increment_usage_limits(
                user_id=user.id,
                resource=allowance.resource,
                limits=list(allowance.limits),
            )
        except QuotaExceededError as exc:
            raise _quota_problem(request, str(exc)) from exc
        api_state.supabase_gateway.create_feedback(
            user_id=user.id,
            feedback_type=payload.type,
            message=payload.message,
            context=context,
        )
    else:
        api_state.store.feedback.append(
            {
                "user_id": user.id,
                "type": payload.type,
                "message": payload.message,
                "context": context,
            }
        )

    background_tasks.add_task(
        notify_feedback_submitted,
        feedback_type=payload.type,
        message=payload.message,
        context=context,
        account_kind=account.kind,
        language=user.language,
    )
    logger.info(
        "Feedback submitted",
        feedback_type=payload.type,
        feedback_source=context.get("source"),
        message_len=len(payload.message),
    )

    return SuccessResponse(success=True)
