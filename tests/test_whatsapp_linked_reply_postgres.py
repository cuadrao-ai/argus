"""The reply to a phone that connects names the account it joined."""

from __future__ import annotations

from io import StringIO

import psycopg
import pytest
from argus.api.whatsapp import whatsapp_runtime
from argus.domain.ingestion.whatsapp.ai_consent import LINK_DISCLOSURES
from argus.domain.ingestion.whatsapp.store import SenderLink
from loguru import logger

from tests.ingestion.whatsapp_support import (
    BOB_PHONE,
    RECEIPT_PNG,
    STRANGER_PHONE,
    encode,
    fixture,
)
from tests.ingestion.whatsapp_unlinked_cases import INVALID_CODE
from tests.test_whatsapp_sender_access_postgres import _code_of_a_new_editor
from tests.test_whatsapp_webhook_postgres import (
    Webhook,
    actions,
    pytestmark,
    reads_finish_inside_the_request,
    users,
    webhook,
)

__all__ = ["actions", "pytestmark", "reads_finish_inside_the_request", "users", "webhook"]

SPANISH = (
    "Listo, este WhatsApp quedó conectado a la cuenta de {}. "
    "Envía aquí la foto o el PDF de tus facturas."
)
ENGLISH = (
    "Done, this WhatsApp is connected to {}'s account. "
    "Send a photo or PDF of your invoices here."
)


def _profile(webhook: Webhook, display_name: str | None) -> str:
    """Save the owner's profile name; the email they sign in with."""

    with webhook.pool.connection() as db:
        db.execute(
            "update public.profiles set display_name=%s where id=%s",
            (display_name, webhook.owner),
        )
        return db.execute(
            "select email from auth.users where id=%s", (webhook.owner,)
        ).fetchone()[0]


def _code(webhook: Webhook, language: str = "es-419") -> str:
    return whatsapp_runtime().intake.issue_code(
        destination_owner_id=webhook.owner,
        reply_language=language,
        disclosure=LINK_DISCLOSURES[language],
    ).code


async def _text(webhook: Webhook, message_id: str, sender: str, text: str) -> None:
    body = fixture("text_link_code.json", id=message_id, sender=sender, text=text)
    assert (await webhook.post(encode(body, webhook.clock.now))).status_code == 200


def _bodies(webhook: Webhook) -> list[str]:
    return [reply["text"]["body"] for reply in webhook.replies if "text" in reply]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("language", "sentence"), [("es-419", SPANISH), ("en", ENGLISH)], ids=["es", "en"]
)
@pytest.mark.parametrize(
    ("saved", "shown"),
    [("  Ana Pérez ", "Ana Pérez"), (None, None), ("www.example.test", None)],
    ids=["name", "no-name", "link-like"],
)
async def test_the_reply_names_the_account_by_name_else_email(
    webhook: Webhook, language: str, sentence: str, saved: str | None, shown: str | None
) -> None:
    email = _profile(webhook, saved)
    account, logs = shown or email, StringIO()
    code = _code(webhook, language)
    sink = logger.add(logs, format="{message} {extra} {exception}", level=0)
    try:
        await _text(webhook, "wamid.CONNECT", BOB_PHONE, code)
    finally:
        logger.remove(sink)

    assert _bodies(webhook) == [sentence.format(account)]
    assert webhook.replies[0]["to"] == BOB_PHONE
    with webhook.pool.connection() as db:
        rows = db.execute(
            "select m::text from public.whatsapp_inbound_messages m where sender_hash=%s",
            (whatsapp_runtime().intake.keys.sender(BOB_PHONE),),
        ).fetchall()
    # The message and the day's reply.
    assert len(rows) == 2
    kept = logs.getvalue() + str(rows)
    assert "whatsapp_reply" in kept
    assert account not in kept and email not in kept


UNREADABLE = {
    "deleted": (
        "delete from public.business_client_grants where grantee_id=%s",
        "delete from auth.users where id=%s",
    ),
    "no-name-or-email": ("update auth.users set email=null where id=%s",),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", UNREADABLE)
async def test_an_account_the_reply_cannot_name_gets_none_and_keeps_the_days_reply(
    webhook: Webhook,
    users: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    ending: str,
) -> None:
    person, read = users["other"], webhook.store.sender_link

    def read_then_ended(**kwargs: bytes) -> SenderLink | None:
        link = read(**kwargs)
        with webhook.pool.connection() as db:
            for statement in UNREADABLE[ending]:
                assert db.execute(statement, (person,)).rowcount == 1
        return link

    code = _code_of_a_new_editor(webhook, person)
    monkeypatch.setattr(webhook.store, "sender_link", read_then_ended)
    suppressed = []
    sink = logger.add(
        lambda message: suppressed.append(message.record["extra"]["reason"]),
        filter=lambda record: record["extra"].get("event") == "whatsapp_reply_suppressed",
    )
    try:
        await _text(webhook, "wamid.UNREADABLE", BOB_PHONE, code)
    finally:
        logger.remove(sink)
    assert webhook.replies == []
    assert suppressed == ["unknown_sender"]

    webhook.store.revoke(destination_owner_id=person, now=webhook.clock.now)
    await _text(webhook, "wamid.LATER", BOB_PHONE, "ZZZZ2222")
    assert _bodies(webhook) == [INVALID_CODE]


@pytest.mark.asyncio
async def test_only_a_phone_that_connects_reads_the_account(
    webhook: Webhook, monkeypatch: pytest.MonkeyPatch
) -> None:
    execute, reads = psycopg.Cursor.execute, []

    def noted(self, query, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        text = query if isinstance(query, str) else query.as_string(self.connection)
        if "public.profiles" in text:
            reads.append(text)
        return execute(self, query, *args, **kwargs)

    code = _code(webhook)
    monkeypatch.setattr(psycopg.Cursor, "execute", noted)
    await _text(webhook, "wamid.TEXT", BOB_PHONE, "hola")
    await _text(webhook, "wamid.EXPIRED", STRANGER_PHONE, "ZZZZ2222")
    assert (await webhook.deliver(webhook.signed_receipt(RECEIPT_PNG))).status_code == 200
    assert reads == []

    await _text(webhook, "wamid.CONNECT", BOB_PHONE, code)
    assert len(reads) == 1
