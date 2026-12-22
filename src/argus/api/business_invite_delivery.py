"""The separately activated Business invite email hook; no Auth invitation token."""

from collections.abc import Callable
from functools import partial
from smtplib import (
    SMTPAuthenticationError,
    SMTPDataError,
    SMTPRecipientsRefused,
    SMTPSenderRefused,
)

from fastapi import Request
from loguru import logger
from psycopg import Connection

from argus.api.business_spaces import business_access, business_spaces
from argus.api.documents import NO_STORE
from argus.domain.business.access import AccessInvite, AccessList
from argus.domain.business.config import business_invite_admission_enabled
from argus.domain.business.invite_email import send_invite_email
from argus.domain.business.memberships import DeliveryState
from argus.domain.business.people import mail_name
from argus.domain.business.space_name import spanish_name
from argus.domain.business.spaces import PostgresSpaceStore
from argus.domain.postgres_connection import BorrowedConnection
from argus.settings_names import setting_value

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


def invitations_available() -> bool:
    """Invite email on, admission on, and a configured app origin; no connectivity probe."""

    enabled = (setting_value("BUSINESS_INVITE_EMAIL_ENABLED") or "false").strip().lower()
    origin = (setting_value("APP_ORIGIN") or "").strip()
    return (
        enabled in _TRUE_VALUES and business_invite_admission_enabled() and bool(origin)
    )


def require_invitations_available(request: Request) -> None:
    if invitations_available():
        return
    from argus.api.dependencies import problem

    raise problem(
        request,
        status_code=409,
        code="business_invitations_unavailable",
        title="Conflict",
        detail="Business invitations are not available.",
        headers=NO_STORE,
    )


def _prepare_send(
    access: AccessList,
    invite: AccessInvite,
    space_id: str,
    owner_id: str,
    connection: Connection | None,
    send_number: int,
    resend: bool,
) -> Callable[[], DeliveryState]:
    try:
        spaces = (
            PostgresSpaceStore(BorrowedConnection(connection))
            if connection is not None
            else business_spaces()
        )
        space = spaces.get(space_id) if spaces is not None else None
        owner = next((g for g in access.grants if g.grantee_id == owner_id), None)
        return partial(
            _send_invite,
            invite,
            space_id,
            (owner.display_name, owner.email or "") if owner is not None else None,
            space.name if space is not None else None,
            send_number,
            resend,
        )
    except Exception:
        return lambda: "uncertain"


def _send_invite(
    invite: AccessInvite,
    space_id: str,
    owner: tuple[str | None, str] | None,
    business_name: str | None,
    send_number: int,
    resend: bool,
) -> DeliveryState:
    if not invitations_available():
        return "not_configured"
    status = _attempt(invite, owner, business_name, send_number)
    # One line per send. No address and no link: the ids name the invite.
    logger.info(
        "business_invite_email_send invite_id={} space_id={} send_number={} resend={} status={}",
        invite.id,
        space_id,
        send_number,
        resend,
        status,
    )
    return status


def _attempt(
    invite: AccessInvite,
    owner: tuple[str | None, str] | None,
    business_name: str | None,
    send_number: int,
) -> DeliveryState:
    origin = (setting_value("APP_ORIGIN") or "").strip()
    try:
        if business_name is None or owner is None:
            raise LookupError("Invite labels unavailable")
        send_invite_email(
            invite=invite,
            owner_name=mail_name(*owner),
            business_name=spanish_name(business_name),
            sign_in_origin=origin,
            send_number=send_number,
        )
    except Exception as error:
        logger.warning(
            "business_invite_email_failed invite_id={} error={}",
            invite.id,
            type(error).__name__,
        )
        return (
            "failed"
            if isinstance(
                error,
                (
                    SMTPAuthenticationError,
                    SMTPDataError,
                    SMTPRecipientsRefused,
                    SMTPSenderRefused,
                    ValueError,
                    LookupError,
                ),
            )
            else "uncertain"
        )
    return "accepted"


def deliver_invite(
    request: Request,
    access: AccessList,
    invite: AccessInvite,
    space_id: str,
    owner_id: str,
    resend: bool = False,
) -> DeliveryState:
    """Send one invitation email. ``resend`` is the Reenviar button: the same
    invite and link again, within the send limits."""

    store = business_access()
    assert store is not None
    return store.deliver_invitation(
        space_id,
        owner_id,
        invite.id,
        lambda connection, send_number: _prepare_send(
            access, invite, space_id, owner_id, connection, send_number, resend
        ),
        resend,
    )
