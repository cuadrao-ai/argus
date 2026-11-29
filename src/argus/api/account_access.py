from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal, Protocol

from fastapi import Request

from argus.api.schemas import AccountCapabilities

_TRUE_VALUES = {"1", "true", "yes", "on"}


def public_account_access_enabled() -> bool:
    return (
        os.getenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "").strip().lower()
        in _TRUE_VALUES
    )


class PermanentAccessGateway(Protocol):
    def private_alpha_email_disabled(self, email: str) -> bool: ...

    def private_alpha_email_allowed(self, email: str) -> bool: ...


class BusinessAdmission(Protocol):
    def admits_email(self, email: str) -> bool: ...


def permanent_account_access_allowed(
    gateway: PermanentAccessGateway,
    email: str,
    business: BusinessAdmission | None,
) -> bool:
    """Whether this email may sign up, sign in and keep a session.

    Open public access refuses only a disabled allowlist row. Closed, the
    allowlist admits its active rows, then, while
    ``CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED`` is true, a Business admits an
    email it holds a live invitation or grant for, unless a disabled row
    refuses it. With that switch off, the Business is never asked.
    """
    # business.config reaches api.dependencies, which imports this module.
    from argus.domain.business.config import business_invite_admission_enabled

    if public_account_access_enabled():
        return not gateway.private_alpha_email_disabled(email)
    if gateway.private_alpha_email_allowed(email):
        return True
    if business is None or not business_invite_admission_enabled():
        return False
    if gateway.private_alpha_email_disabled(email):
        return False
    return business.admits_email(email)


@dataclass(frozen=True)
class AccountContext:
    user_id: str
    capabilities: AccountCapabilities
    kind: Literal["registered"] = "registered"


def registered_capabilities() -> AccountCapabilities:
    return AccountCapabilities(
        can_create_additional_conversation=True,
        can_manage_conversation=True,
        can_save_decision=True,
        can_manage_account=True,
        can_use_omnisearch=True,
        can_search_current_workspace=True,
        can_use_grounded_discovery=True,
        can_submit_feedback=True,
    )


def registered_account_context(user_id: str) -> AccountContext:
    return AccountContext(user_id=user_id, capabilities=registered_capabilities())


def store_account_context(request: Request, context: AccountContext) -> None:
    request.state.account_context = context


def account_context(request: Request) -> AccountContext:
    context = getattr(request.state, "account_context", None)
    if not isinstance(context, AccountContext):
        raise RuntimeError("Verified account context was not established.")
    return context
