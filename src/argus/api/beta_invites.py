"""Lifecycle and dependencies for the beta invite surface."""

from __future__ import annotations

import os
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request
from loguru import logger

from argus.api import state as api_state
from argus.api.dependencies import current_user, problem
from argus.api.schemas import User
from argus.domain.business.beta_invites.errors import InviteError

INVITES_FLAG = "CUADRAO_BETA_INVITES_ENABLED"
TRUE_VALUES = frozenset({"1", "true", "yes", "on"})

_invites = None


def invites_enabled() -> bool:
    return os.getenv(INVITES_FLAG, "").strip().lower() in TRUE_VALUES


def invites_store():  # noqa: ANN201
    return _invites


def configure_invites_store(store) -> None:  # noqa: ANN001
    global _invites
    _invites = store


def start_invites() -> None:
    """Beta invites, the group link and the gate. Postgres only; memory stays off."""
    configure_invites_store(None)
    if not invites_enabled():
        return
    if not _code_secret_ready("Beta invites"):
        return
    if api_state.PERSISTENCE_MODE != "supabase" or not api_state.DATABASE_URL:
        logger.warning(
            "Beta invites need DATABASE_URL in supabase mode; surface stays off"
        )
        return
    try:
        from argus.api.business_database import business_pool
        from argus.domain.business.beta_invites.invites import PostgresInviteStore

        pool = business_pool(api_state.DATABASE_URL)
        configure_invites_store(PostgresInviteStore(pool))
    except Exception:
        logger.exception("Beta invite surface failed to start; leaving off")
        configure_invites_store(None)


def _code_secret_ready(surface: str) -> bool:
    """Fail closed: a surface that makes or looks up codes needs the secret."""
    from argus.domain.business.beta_invites.invite_codes import code_secret_problem

    reason = code_secret_problem()
    if reason is None:
        return True
    logger.error(
        "{} stay off: invite code secret unusable ({}). Set CUADRAO_INVITE_CODE_SECRET.",
        surface,
        reason,
    )
    return False


def stop_invites() -> None:
    configure_invites_store(None)


def require_invites_surface(request: Request):  # noqa: ANN201
    store = invites_store()
    if not invites_enabled() or store is None:
        raise problem(
            request,
            status_code=404,
            code="invites_unavailable",
            title="Not Found",
            detail="Invites are not available.",
        )
    return store


@dataclass(frozen=True)
class InvitesContext:
    store: object
    user_id: str


def require_invites_context(
    store=Depends(require_invites_surface),  # noqa: ANN001, B008
    user: User = Depends(current_user),  # noqa: B008
) -> InvitesContext:
    return InvitesContext(store=store, user_id=user.id)


_STATUS = {
    "founder_required": 403,
    "beta_invite_required": 403,
    "invite_request_invalid": 422,
    "verified_user_required": 401,
    "invite_codes_unavailable": 503,
}
_WAITLIST_CODES = frozenset(
    {
        "beta_invite_required",
        "group_link_full",
        "invitation_expired",
        "invitation_revoked",
        "invitation_consumed",
        "invitation_not_found",
    }
)


def waitlist_context(request: Request, code: str) -> dict | None:
    """Beta redeem failures point at the waitlist, so the screen can say so."""
    if code not in _WAITLIST_CODES or not request.url.path.startswith("/api/v1/invites"):
        return None
    store = invites_store()
    url = store.settings.waitlist_url if store is not None else None
    return {"waitlist_url": url} if url else None


def domain_problem(request: Request, error: Exception) -> HTTPException:
    if isinstance(error, InviteError):
        status = 404 if error.code.endswith("not_found") else 409
        status = _STATUS.get(error.code, status)
        return problem(
            request,
            status_code=status,
            code=error.code,
            title=error.code.replace("_", " ").capitalize(),
            detail=error.detail,
            context=waitlist_context(request, error.code),
        )
    from argus.api.financial_accounts import domain_problem as financial_problem

    return financial_problem(request, error)
