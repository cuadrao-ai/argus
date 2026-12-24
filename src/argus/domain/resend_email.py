from __future__ import annotations

import json
import os
import re
import smtplib
import ssl
import unicodedata
from collections.abc import Callable
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Literal

from loguru import logger

SMTP_PASSWORD_ENV = "CUADRAO_APPROVAL_EMAIL_SMTP_PASSWORD"
# Owned by the shared support contact. The web build falls back to the same file.
SUPPORT_EMAIL_ADDRESS: str = json.loads(
    files("cuadrao_shared").joinpath("support_contact.json").read_text()
)["email"]

_SMTP_HOST = "smtp.resend.com"
_SMTP_PORT = 465
_SMTP_USERNAME = "resend"
_SMTP_TIMEOUT_SECONDS = 10.0
_SENDER_ADDRESS = "no-responder@mail.cuadrao.ai"
_SENDER_HEADER = "Cuadrao <no-responder@mail.cuadrao.ai>"

_LINK_MARK = re.compile(r"@|://|\bwww\.", re.IGNORECASE)
_DOTTED_WORD = re.compile(
    r"(?<![\w-])((?:[\w-]+\.)+)(xn--[\w-]+|[^\W_]+)(/\w)?", re.IGNORECASE
)
_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})
_EMOJI_JOINER = "\u200d"
#: "Dra.De la Cruz", "J.R.De León" and "Pérez Hnos.SRL" end like a domain. After an
#: initial or one of these abbreviations, one of these endings continues a name.
_ABBREVIATIONS = frozenset(
    "arq cia cía colm dist dr dra farm fco ferr hna hno hnos ing inv lic licda licdo ma ntra"
    " prof profa rep rest sr sra srta sta sto vda".split()
)
_NAME_ENDINGS = frozenset({"de", "la", "ltda", "sa", "sas", "srl"})


@cache
def _domain_endings() -> frozenset[str]:
    listed = Path(__file__).with_name("top_level_domains.txt").read_text("ascii")
    _source, _, names = listed.partition("\n")
    return frozenset(names.split())


def _is_domain(owners: str, ending: str, path: str) -> bool:
    ending = ending.lower()
    if (
        not path
        and ending in _NAME_ENDINGS
        and all(
            len(owner) == 1 or owner in _ABBREVIATIONS
            for owner in owners.lower()[:-1].split(".")
        )
    ):
        return False
    try:
        return ending.encode("idna").decode() in _domain_endings()
    except UnicodeError:
        return False


def prints_as_plain_text(name: str) -> bool:
    """Whether a mail can carry ``name`` as typed: a mail program turns no part
    of it into a link, and no character hides or reorders the text around it."""

    visible = name.replace(_EMOJI_JOINER, "")
    if any(unicodedata.category(c) in _HIDDEN_CATEGORIES for c in visible):
        return False
    text = unicodedata.normalize("NFKC", visible).replace("\u3002", ".")
    return not _LINK_MARK.search(text) and not any(
        _is_domain(*parts) for parts in _DOTTED_WORD.findall(text)
    )


class MailNotAccepted(RuntimeError):
    """A definite refusal, rather than an unknown delivery result."""



DeliveryOutcome = Literal["accepted", "failed", "uncertain"]


def delivery_outcome(send: Callable[[], object], *, purpose: str, reference: str) -> DeliveryOutcome:
    """A definite refusal permits a new attempt; ambiguous acceptance does not."""
    try:
        send()
    except (
        MailNotAccepted, smtplib.SMTPAuthenticationError, smtplib.SMTPDataError,
        smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, ValueError,
    ) as exc:
        logger.warning("{} mail failed id={} reason={}", purpose, reference, type(exc).__name__)
        return "failed"
    except Exception as exc:
        logger.warning("{} mail unsettled id={} reason={}", purpose, reference, type(exc).__name__)
        return "uncertain"
    return "accepted"


def _require_accepted(code: int) -> None:
    if code not in {250, 251}:
        raise MailNotAccepted("Resend SMTP delivery was not accepted.")


def send_resend_email(
    *,
    recipient: str,
    subject: str,
    plain_text: str,
    html: str,
    idempotency_key: str | None = None,
) -> str:
    """Deliver one message through Resend SMTP and return the provider receipt."""

    password = (os.getenv(SMTP_PASSWORD_ENV) or "").strip()
    if not password:
        raise MailNotAccepted("Resend SMTP configuration is unavailable.")

    message = MIMEMultipart("alternative")
    message["From"] = _SENDER_HEADER
    message["Reply-To"] = SUPPORT_EMAIL_ADDRESS
    message["To"] = recipient
    message["Subject"] = subject
    if idempotency_key is not None:
        message["Resend-Idempotency-Key"] = idempotency_key
    message.attach(MIMEText(plain_text, "plain", "utf-8"))
    message.attach(MIMEText(html, "html", "utf-8"))

    with smtplib.SMTP_SSL(
        _SMTP_HOST,
        _SMTP_PORT,
        timeout=_SMTP_TIMEOUT_SECONDS,
        context=ssl.create_default_context(),
    ) as smtp:
        smtp.login(_SMTP_USERNAME, password)
        mail_code, _ = smtp.mail(_SENDER_ADDRESS)
        _require_accepted(mail_code)
        recipient_code, _ = smtp.rcpt(recipient)
        _require_accepted(recipient_code)
        data_code, raw_receipt = smtp.data(message.as_string())
        _require_accepted(data_code)

    return raw_receipt.decode("utf-8", errors="replace").strip()
