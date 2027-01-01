"""Personal invitations are a separate access-request entry, never a grant."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from argus.api import state
from argus.api.account_access import personal_invitations_enabled
from argus.api.business_database import business_pool
from argus.api.dependencies import current_user, problem
from argus.api.documents import NO_STORE
from argus.api.routers.auth import _enforce_browser_auth_origin, _openapi_error_response
from argus.api.schemas import Language
from argus.domain import resend_email
from argus.domain.access_approval_email import (
    personal_invitation_link,
    render_personal_invitation,
)
from argus.domain.business.access import InvalidEmail
from argus.domain.business.people import mail_name
from argus.domain.business.reporting_file import RecordsFile
from argus.domain.email_address import MAX_EMAIL_LENGTH
from argus.domain.personal_invitation_card import InvitationCards, clean_form
from argus.domain.personal_invitations import (
    InvitationHistory,
    InvitationRefused,
    InvitationSnapshot,
    PersonalInvitations,
    Refusal,
)
from argus.settings_names import setting_value


def _available() -> None:
    if not personal_invitations_enabled():
        raise HTTPException(status_code=404, detail="Not found", headers=NO_STORE)


router = APIRouter(prefix="/api/v1/personal-invitations", tags=["personal-invitations"], dependencies=[Depends(_available)])


class PersonalInvitationsView(BaseModel):
    link: str
    sent: int
    joined: int
    history: tuple[InvitationHistory, ...]
    next_cursor: str | None


class PersonalInvitationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    email: str = Field(max_length=MAX_EMAIL_LENGTH)
    language: Language
    idempotency_key: UUID


def _store() -> PersonalInvitations:
    if not state.DATABASE_URL:
        raise HTTPException(status_code=503, detail="Unavailable", headers=NO_STORE)
    return PersonalInvitations(business_pool(state.DATABASE_URL))


def _origin() -> str:
    return setting_value("APP_ORIGIN") or ""


def _view(snapshot: InvitationSnapshot) -> PersonalInvitationsView:
    return PersonalInvitationsView(
        link=personal_invitation_link(_origin(), snapshot.code), sent=snapshot.sent, joined=snapshot.joined,
        history=snapshot.history, next_cursor=snapshot.next_cursor,
    )


@router.get("/available", openapi_extra={"security": []}, responses={404: _openapi_error_response("Invitations are unavailable.")})
def invitation_available(response: Response) -> dict[str, bool]:
    response.headers.update(NO_STORE)
    return {"enabled": True}


_READ_ERRORS = {
    401: _openapi_error_response("Sign-in is required."),
    404: _openapi_error_response("Invitations are unavailable."),
    503: _openapi_error_response("Invitations could not be read."),
}


@router.get("", response_model=PersonalInvitationsView, responses=_READ_ERRORS)
def read_personal_invitations(request: Request, response: Response, cursor: UUID | None = None) -> PersonalInvitationsView:
    user = current_user(request)
    response.headers.update(NO_STORE)
    return _view(_store().read(user.id, cursor))


def _refusal(request: Request, reason: Refusal) -> HTTPException:
    if reason is Refusal.DUPLICATE:
        return problem(request, status_code=409, code="personal_invite_email_duplicate", title="Duplicate", detail="This address was already invited.")
    if reason is Refusal.SENDER_LIMIT:
        return problem(request, status_code=429, code="personal_invite_sender_limit", title="Limit Reached", detail="The daily sender limit was reached.")
    return problem(
        request, status_code={Refusal.FAILED: 502, Refusal.OTHER_LIMIT: 429, Refusal.UNCERTAIN: 503}[reason],
        code="personal_invite_send_failed", title="Invitation Not Sent", detail="The invitation could not be confirmed.",
    )


@router.post("", response_model=PersonalInvitationsView, responses={
    **_READ_ERRORS,
    403: _openapi_error_response("Untrusted browser origin."),
    409: _openapi_error_response("This address was already invited."),
    429: _openapi_error_response("A mail limit was reached."),
    502: _openapi_error_response("Mail was refused."),
    503: _openapi_error_response("Mail acceptance could not be confirmed."),
})
def send_personal_invitation(request: Request, response: Response, body: PersonalInvitationCreate) -> PersonalInvitationsView:
    _enforce_browser_auth_origin(request)
    user = current_user(request)
    response.headers.update(NO_STORE)

    def transport(email: str, code: str) -> str:
        if not user.email:
            raise ValueError("Invitation identity unavailable")
        message = render_personal_invitation(
            sender_name=mail_name(user.display_name, user.email), language=body.language,
            origin=_origin(), asset_origin=setting_value("EMAIL_ASSET_ORIGIN") or "https://cuadrao.ai",
            code=code,
        )
        return resend_email.send_resend_email(
            recipient=email, subject=message["subject"], plain_text=message["text"], html=message["html"],
            idempotency_key=f"personal-invitation:{body.idempotency_key}",
        )

    try:
        return _view(_store().send(user.id, body.email, body.idempotency_key, transport))
    except InvalidEmail:
        raise problem(request, status_code=422, code="personal_invite_email_invalid", title="Invalid Address", detail="Enter a valid email address.") from None
    except InvitationRefused as refusal:
        raise _refusal(request, refusal.reason) from None


INVITE_CARD_HEADER = "X-Invite-Card"


def _cards() -> InvitationCards:
    if not state.DATABASE_URL:
        raise HTTPException(status_code=503, detail="Unavailable", headers=NO_STORE)
    return InvitationCards(business_pool(state.DATABASE_URL))


def invite_card_headers(file: RecordsFile, person_id: UUID | str) -> dict[str, str]:
    """The header that offers the invite card with this export, or none.

    Never fails or holds the export: with invitations off it does no work, and
    a decision the database cannot make is logged and answered as no card."""

    form = clean_form(file)
    if form is None or not personal_invitations_enabled() or not state.DATABASE_URL:
        return {}
    try:
        due = _cards().offer(person_id, datetime.now(timezone.utc))
    except Exception:
        logger.exception("The invite card could not be decided; the export goes without it.")
        return {}
    return {INVITE_CARD_HEADER: form} if due else {}


_CARD_ERRORS = {
    401: _openapi_error_response("Sign-in is required."),
    403: _openapi_error_response("Untrusted browser origin."),
    404: _openapi_error_response("Invitations are unavailable."),
}


@router.post("/card/shown", status_code=204, responses=_CARD_ERRORS)
def invite_card_shown(request: Request) -> Response:
    """The card was drawn. Counted only while it is still due, so a replay adds nothing."""

    _enforce_browser_auth_origin(request)
    user = current_user(request)
    _cards().shown(user.id, datetime.now(timezone.utc))
    return Response(status_code=204, headers=NO_STORE)


@router.post("/card/closed", status_code=204, responses=_CARD_ERRORS)
def invite_card_closed(request: Request) -> Response:
    """The person closed the card: it is never offered again."""

    _enforce_browser_auth_origin(request)
    user = current_user(request)
    _cards().closed(user.id, datetime.now(timezone.utc))
    return Response(status_code=204, headers=NO_STORE)
