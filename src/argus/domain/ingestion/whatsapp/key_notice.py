"""When the WhatsApp key ends, as WhatsApp reports it, and the mail that says so.

The key asks about itself. The reference names an app token or a developer's
user token as the caller, and the debugging guide takes any valid token of the
same app. Neither names a system user key, so staging has to prove this call.
https://developers.facebook.com/docs/graph-api/reference/debug_token/
https://developers.facebook.com/docs/facebook-login/guides/%20access-tokens/debugging
"""

from __future__ import annotations

import html
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx
from loguru import logger

from argus.domain.ingestion.whatsapp.config import WhatsAppSettings
from argus.domain.ingestion.whatsapp.media import (
    GRAPH_HOST,
    KEY_REJECTED_CODES,
    graph_error,
    safe_graph_log_value,
)
from argus.domain.resend_email import SUPPORT_EMAIL_ADDRESS, send_resend_email

# Each day here is mailed only while that many days are left. The mail provider
# remembers an idempotency key for 24 hours, so a restart cannot repeat a mail.
# https://resend.com/docs/dashboard/emails/idempotency-keys
_NOTICE_DAYS = frozenset({14, 7, 3, 2, 1})
RETRY_AFTER = timedelta(hours=1)
_DAY = timedelta(days=1)
_QUESTION_REFUSED_CODE = "100"
_TIMEOUT = httpx.Timeout(10.0)


@dataclass(frozen=True)
class Accepted:
    ends_at: datetime | None

    def __str__(self) -> str:
        return (
            f"ends {self.ends_at:%Y-%m-%d %H:%M} UTC" if self.ends_at else "no end date"
        )


@dataclass(frozen=True)
class Rejected:
    def __str__(self) -> str:
        return "rejected"


@dataclass(frozen=True)
class QuestionRefused:
    """WhatsApp does not let this key ask, which says nothing about the key."""


@dataclass(frozen=True)
class Unread:
    reason: str


@dataclass(frozen=True)
class KeyNotice:
    idempotency_key: str
    subject: str
    plain_text: str


def inspect_key(
    client: httpx.Client, *, access_token: str, graph_api_version: str
) -> Accepted | Rejected | QuestionRefused | Unread:
    try:
        response = client.get(
            f"https://{GRAPH_HOST}/{graph_api_version}/debug_token",
            params={"input_token": access_token},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=_TIMEOUT,
            follow_redirects=False,
        )
    except httpx.HTTPError as exc:
        return Unread(type(exc).__name__)
    code = graph_error(response).get("code")
    if response.status_code < 500:
        if code in KEY_REJECTED_CODES:
            return Rejected()
        if code == _QUESTION_REFUSED_CODE:
            return QuestionRefused()
    if response.status_code != 200:
        return Unread(
            f"status {response.status_code},"
            f" code {safe_graph_log_value('graph_code', code)}"
        )
    try:
        data = response.json()["data"]
        if data["is_valid"] is False:
            return Rejected()
        ends_at = data["expires_at"]
        # Zero is a key without an end date.
        if ends_at == 0:
            return Accepted(None)
        return Accepted(datetime.fromtimestamp(ends_at, timezone.utc))
    except (ValueError, KeyError, TypeError, OverflowError, OSError):
        return Unread("payload")


def due_notice(
    answer: Accepted | Rejected, *, environment: str, now: datetime
) -> KeyNotice | None:
    """The mail this answer calls for now. Equal keys carry equal words."""

    if isinstance(answer, Rejected):
        return _notice(
            f"rejected/{now:%Y-%m-%d}",
            environment,
            "WhatsApp rejects the key",
            "WhatsApp rejects the key.",
        )
    if answer.ends_at is not None:
        days = math.ceil((answer.ends_at - now) / _DAY)
        if days in _NOTICE_DAYS:
            left = f"{days} {'day' if days == 1 else 'days'}"
            return _notice(
                f"{answer.ends_at:%Y%m%dT%H%M%S}/{days}",
                environment,
                f"WhatsApp key: {left} left",
                f"The WhatsApp key ends within {left},"
                f" on {answer.ends_at:%Y-%m-%d at %H:%M} UTC.",
            )
    return None


def _notice(occasion: str, environment: str, summary: str, lead: str) -> KeyNotice:
    return KeyNotice(
        idempotency_key=f"whatsapp-key/{environment}/{occasion}",
        subject=f"{summary} ({environment})",
        plain_text="\n".join(
            (
                lead,
                "",
                f"Environment: {environment}",
                "Staging and production share one key, so this affects both.",
                "",
                "What to do:",
                "1. Create a new 60-day WhatsApp key.",
                "2. Replace CUADRAO_WHATSAPP_ACCESS_TOKEN in the API and the worker"
                " of both environments.",
                "3. Redeploy all four services.",
            )
        ),
    )


def _until_next_day(ends_at: datetime | None, now: datetime) -> timedelta:
    """The wait until a minute into the next day. Days count back from the end of
    the key, or start at midnight UTC, so no notice day passes between checks."""

    day_start = ends_at or now.replace(hour=0, minute=0, second=0, microsecond=0)
    return (day_start - now) % _DAY + timedelta(minutes=1)


def check_key(
    client: httpx.Client,
    settings: WhatsAppSettings,
    *,
    environment: str,
    now: datetime,
    last_sent: str | None,
) -> tuple[str | None, timedelta]:
    """Ask once and mail what is due. Return the last notice that was sent and the
    wait until the next check."""

    answer = inspect_key(
        client,
        access_token=settings.access_token.get_secret_value(),
        graph_api_version=settings.graph_api_version,
    )
    if isinstance(answer, Unread):
        logger.warning(f"WhatsApp key check got no answer: {answer.reason}")
        return last_sent, RETRY_AFTER
    ends_at = answer.ends_at if isinstance(answer, Accepted) else None
    wait = _until_next_day(ends_at, now)
    if isinstance(answer, QuestionRefused):
        logger.warning("WhatsApp key check refused: the key may not ask about itself")
        return last_sent, wait
    logger.info(f"WhatsApp key check: {answer}")
    notice = due_notice(answer, environment=environment, now=now)
    if notice is None or notice.idempotency_key == last_sent:
        return last_sent, wait
    send_resend_email(
        recipient=SUPPORT_EMAIL_ADDRESS,
        subject=notice.subject,
        plain_text=notice.plain_text,
        html=f"<pre>{html.escape(notice.plain_text)}</pre>",
        idempotency_key=notice.idempotency_key,
    )
    logger.info(f"WhatsApp key notice sent: {notice.subject}")
    return notice.idempotency_key, wait
