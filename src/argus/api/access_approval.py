"""Admin access-approval mail. The durable reservation commits before SMTP."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Request
from loguru import logger
from pydantic import BaseModel

from argus.api import state
from argus.api.account_access import account_context, personal_invitations_enabled
from argus.api.dependencies import current_user
from argus.api.documents import NO_STORE
from argus.api.schemas import Language
from argus.domain import resend_email
from argus.domain.access_approval_email import MailVariant, render_access_mail
from argus.domain.business.people import mail_name
from argus.domain.supabase_gateway import SupabaseGateway
from argus.settings_names import setting_value

#: Support notices of waiting access requests in one UTC day.
ACCESS_REQUEST_NOTICES_PER_DAY = 50


class AccessApprovalView(BaseModel):
    email: str
    state: Literal["waiting", "approved", "already_approved", "mail_failed"]


def admin_request(request: Request, request_id: str) -> tuple[SupabaseGateway, str]:
    if not personal_invitations_enabled():
        raise HTTPException(status_code=404, detail="Not found", headers=NO_STORE)
    current_user(request)
    if not account_context(request).admin:
        raise HTTPException(status_code=403, detail="Forbidden", headers=NO_STORE)
    try:
        canonical = str(UUID(request_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found", headers=NO_STORE) from None
    gateway = state.supabase_gateway
    assert gateway is not None
    return gateway, canonical


def _mail(
    variant: MailVariant, email: str, language: Language, request_id: str, key: str,
    inviter_name: str | None = None,
) -> None:
    message = render_access_mail(
        variant,
        email=email,
        language=language,
        origin=setting_value("APP_ORIGIN") or "",
        asset_origin=setting_value("EMAIL_ASSET_ORIGIN") or "https://cuadrao.ai",
        request_id=request_id,
        inviter_name=inviter_name,
    )
    resend_email.send_resend_email(
        recipient=resend_email.SUPPORT_EMAIL_ADDRESS if variant == "notice" else email,
        subject=message["subject"],
        plain_text=message["text"],
        html=message["html"],
        idempotency_key=key,
    )


def _deliver_mail(
    variant: MailVariant, email: str, language: Language, request_id: str, key: str,
    inviter_name: str | None = None,
) -> resend_email.DeliveryOutcome:
    return resend_email.delivery_outcome(
        lambda: _mail(variant, email, language, request_id, key, inviter_name),
        purpose=f"Access {variant}", reference=request_id,
    )


def send_access_request_notice(gateway: SupabaseGateway, request_id: str) -> None:
    if not personal_invitations_enabled():
        return
    try:
        result = gateway.client.rpc(
            "reserve_access_request_notice",
            {"p_request_id": request_id, "p_limit": ACCESS_REQUEST_NOTICES_PER_DAY},
        ).execute().data
        if not isinstance(result, dict):
            return
        inviter = (
            mail_name(result.get("inviter_display_name"), result["inviter_email"])
            if result.get("inviter_email") else None
        )
        outcome = _deliver_mail(
            "notice", result["email"], "es-419", request_id,
            f"access-request:{result['send_key']}", inviter_name=inviter,
        )
        gateway.client.rpc(
            "complete_access_request_notice",
            {"p_request_id": request_id, "p_claim_id": result["claim_id"], "p_outcome": outcome},
        ).execute()
    except Exception as exc:
        logger.warning("Access request notice failed id={} reason={}", request_id, type(exc).__name__)


def _view(result: object) -> AccessApprovalView:
    if result is None:
        raise HTTPException(status_code=404, detail="Not found", headers=NO_STORE)
    return AccessApprovalView.model_validate(result)


def read_approval(gateway: SupabaseGateway, request_id: str) -> AccessApprovalView:
    result = gateway.client.rpc(
        "read_access_approval", {"p_request_id": request_id}
    ).execute().data
    return _view(result)


def approve(gateway: SupabaseGateway, request_id: str) -> AccessApprovalView:
    result = gateway.client.rpc(
        "reserve_access_approval", {"p_request_id": request_id}
    ).execute().data
    if not isinstance(result, dict) or "claim_id" not in result:
        return _view(result)

    outcome = _deliver_mail(
        "approval", result["email"], result["language"], request_id,
        f"access-approval:{result['send_key']}",
    )
    finished = gateway.client.rpc(
        "complete_access_approval",
        {"p_request_id": request_id, "p_claim_id": result["claim_id"], "p_outcome": outcome},
    ).execute().data
    if not finished:
        return read_approval(gateway, request_id)
    return AccessApprovalView(
        email=result["email"], state="approved" if outcome == "accepted" else "mail_failed"
    )
