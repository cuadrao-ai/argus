"""Who can bring a file into a Business by WhatsApp, on the signed webhook."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from hashlib import sha256

import pytest
from argus.api.whatsapp import whatsapp_runtime
from argus.domain.ingestion.documents.models import ExtractionBatch
from argus.domain.ingestion.whatsapp.held import held_files
from argus.domain.owner_scope import PERSONAL, BusinessSpace

from tests.account_closure_support import CLOSURES, close_account, closed_account
from tests.ingestion.whatsapp_cases import ALICE_PHONE, image
from tests.ingestion.whatsapp_link_support import NOTICE
from tests.ingestion.whatsapp_support import BOB_PHONE, RECEIPT_PNG, encode, fixture
from tests.test_whatsapp_webhook_postgres import (
    MEDIA_ID,
    Webhook,
    _download,
    actions,
    pytestmark,
    reads_finish_inside_the_request,
    users,
    webhook,
)

__all__ = ["actions", "pytestmark", "reads_finish_inside_the_request", "users", "webhook"]


@pytest.fixture(autouse=True)
def no_allowlist_entry_outlives_the_test(webhook: Webhook) -> Iterator[None]:
    yield
    with webhook.pool.connection() as db:
        db.execute(
            "delete from public.private_alpha_allowlist where email ="
            " (select lower(btrim(email)) from auth.users where id = %s)",
            (webhook.owner,),
        )


def _record(webhook: Webhook, message_id: str):  # noqa: ANN202
    return webhook.store.inbound(whatsapp_runtime().intake.keys.message(message_id))


def _code_of_a_new_editor(webhook: Webhook, editor: str) -> str:
    """Give ``editor`` the webhook's Business, and issue their link code."""
    with webhook.pool.connection() as db:
        db.execute(
            "insert into public.business_client_grants"
            " (space_id, grantee_id, issuer_id, business_role) values (%s, %s, %s, 'editor')",
            (webhook.space, editor, webhook.owner),
        )
    return whatsapp_runtime().intake.issue_code(
        destination_owner_id=editor, reply_language="es-419", disclosure=NOTICE
    ).code


async def _text(webhook: Webhook, message_id: str, sender: str, code: str) -> None:
    body = fixture("text_link_code.json", id=message_id, sender=sender, text=f"CUADRAO {code}")
    assert (await webhook.post(encode(body, webhook.clock.now))).status_code == 200


async def _send(webhook: Webhook, message_id: str, sender: str = ALICE_PHONE) -> None:
    webhook.signed_receipt(RECEIPT_PNG)
    raw = encode(image(MEDIA_ID, message_id, sender), webhook.clock.now)
    assert (await webhook.deliver(raw)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("fact", CLOSURES)
async def test_a_closed_account_is_a_phone_with_no_link_until_it_opens(
    webhook: Webhook, fact: str
) -> None:
    downloads = len(webhook.graph.requests)
    with closed_account(webhook.owner, fact):
        await _send(webhook, "wamid.CLOSED")

    refused = _record(webhook, "wamid.CLOSED")
    assert (refused.status, refused.error_code) == ("rejected", "whatsapp_sender_not_linked")
    assert (refused.destination_owner_id, refused.connection_id) == (None, None)
    assert webhook.drafts() == [] and webhook.replies == []
    assert len(webhook.graph.requests) == downloads

    await _send(webhook, "wamid.OPEN")
    accepted = _record(webhook, "wamid.OPEN")
    assert (accepted.status, accepted.destination_owner_id) == ("captured", webhook.owner)


@pytest.mark.parametrize("fact", CLOSURES)
def test_no_read_names_a_closed_accounts_link_or_businesses(
    webhook: Webhook, fact: str
) -> None:
    sender = whatsapp_runtime().intake.keys.sender(ALICE_PHONE)

    def answers() -> tuple:
        store = webhook.store
        return (
            store.sender_link(sender_hash=sender),
            store.sender_links([sender]).get(sender),
            store.destination_link(destination_owner_id=webhook.owner),
            store.active_capture_link(webhook.owner),
            store.eligible_businesses(webhook.owner) or None,
        )

    linked = answers()
    assert None not in linked
    with closed_account(webhook.owner, fact):
        assert answers() == (None,) * len(linked)
        assert (
            webhook.store.held_read_refusal(
                owner_id=webhook.owner, sender_link_id=linked[0].id
            )
            == "no_eligible_business"
        )
    assert answers() == linked


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("entry", "lands"),
    [("missing", True), ("active", True), ("requested", True), ("disabled", False)],
)
async def test_only_a_disabled_allowlist_entry_closes_the_account(
    webhook: Webhook, entry: str, lands: bool
) -> None:
    with webhook.pool.connection() as db:
        db.execute(
            "update auth.users set email = upper(email) where id = %s", (webhook.owner,)
        )
        if entry != "missing":
            db.execute(
                "insert into public.private_alpha_allowlist (email, role, disabled_at)"
                " select lower(email), %s::text, case when %s then now() end"
                " from auth.users where id = %s",
                (
                    "requested" if entry == "requested" else "user",
                    entry == "disabled",
                    webhook.owner,
                ),
            )
    await _send(webhook, "wamid.ENTRY")
    assert (_record(webhook, "wamid.ENTRY").status == "captured") is lands


@pytest.mark.asyncio
async def test_an_account_closed_before_the_download_saves_nothing(webhook: Webhook) -> None:
    raw = webhook.signed_receipt(RECEIPT_PNG)
    assert (await webhook.post(raw)).status_code == 200
    downloads = len(webhook.graph.requests)
    with closed_account(webhook.owner, "banned"):
        assert await _download() == 1
    ended = webhook.store.inbound(webhook.key)
    assert (ended.status, ended.error_code) == ("failed", "sender_link_revoked")
    assert webhook.drafts() == [] and len(webhook.graph.requests) == downloads
    assert await _download() == 0


@pytest.mark.asyncio
async def test_an_account_closed_before_a_new_file_settles_keeps_no_copy(
    webhook: Webhook, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload, staged = webhook.documents.upload, []

    async def upload_then_close(**kwargs):  # noqa: ANN003, ANN202
        staged.append(await upload(**kwargs))
        close_account(webhook.owner, "banned")
        return staged[-1]

    monkeypatch.setattr(webhook.documents, "upload", upload_then_close)
    await _send(webhook, "wamid.STAGED")

    ended = _record(webhook, "wamid.STAGED")
    assert len(staged) == 1
    assert (ended.status, ended.connection_id, ended.error_code) == (
        "rejected", None, "sender_link_revoked",
    )
    assert webhook.drafts() == []


@pytest.mark.asyncio
async def test_a_file_already_waiting_outlives_the_closed_account(webhook: Webhook) -> None:
    await _send(webhook, "wamid.WAITING")
    files = held_files(webhook.documents.store)
    [waiting] = files.list_for_user(webhook.owner)
    with closed_account(webhook.owner, "banned"):
        await _send(webhook, "wamid.LATER")
        assert files.list_for_user(webhook.owner) == [waiting]
        assert (
            webhook.documents.store.source(
                user_id=webhook.owner, connection_id=waiting.connection_id
            )
            == RECEIPT_PNG
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("downloaded", [True, False])
async def test_a_reply_or_reaction_owed_to_a_closed_account_ends(
    webhook: Webhook, downloaded: bool
) -> None:
    raw = webhook.signed_receipt(RECEIPT_PNG)
    assert (await webhook.post(raw)).status_code == 200
    if downloaded:
        assert await _download() == 1
    groups, later = webhook.store.reply_groups, webhook.clock.now + timedelta(minutes=4)

    def owed(table: str, condition: str = "true") -> int:
        with webhook.pool.connection() as db:
            return db.execute(
                f"select count(*) from public.{table} where {condition}"
                " and sender_hash = %s",
                (whatsapp_runtime().intake.keys.sender(ALICE_PHONE),),
            ).fetchone()[0]

    assert owed("whatsapp_reply_groups") == 1
    with closed_account(webhook.owner, "banned"):
        await _download()
        while (claim := groups.claim(now=later, limit=10)) is not None:
            if isinstance(claim, datetime):
                break
            if claim is not True:
                groups.finish(claim, now=later, outcome="sent")
        assert owed("whatsapp_reply_groups") == owed("whatsapp_reply_attempts") == 0
        webhook.store.reactions.expire(now=webhook.clock.now + timedelta(hours=25))
        assert owed("whatsapp_inbound_messages", "reaction_envelope is not null") == 0


@pytest.mark.asyncio
async def test_a_closed_accounts_code_links_no_phone(webhook: Webhook) -> None:
    intake = whatsapp_runtime().intake
    issued = intake.issue_code(
        destination_owner_id=webhook.owner, reply_language="es-419", disclosure=NOTICE
    )
    with closed_account(webhook.owner, "banned"):
        await _text(webhook, "wamid.CODE", BOB_PHONE, issued.code)
    assert _record(webhook, "wamid.CODE").error_code == "whatsapp_link_code_invalid"
    assert webhook.store.sender_link(sender_hash=intake.keys.sender(BOB_PHONE)) is None
    assert webhook.store.sender_link(sender_hash=intake.keys.sender(ALICE_PHONE)) is not None


@pytest.mark.asyncio
async def test_another_person_can_link_the_phone_of_a_closed_account(
    webhook: Webhook, users: dict[str, str]
) -> None:
    other, phone = users["other"], whatsapp_runtime().intake.keys.sender(ALICE_PHONE)
    code = _code_of_a_new_editor(webhook, other)
    with closed_account(webhook.owner, "banned"):
        await _text(webhook, "wamid.RELINK", ALICE_PHONE, code)

    assert _record(webhook, "wamid.RELINK").status == "linked"
    assert webhook.store.sender_link(sender_hash=phone).destination_owner_id == other
    # The account is open again here, and its phone now belongs to someone else.
    assert webhook.store.destination_link(destination_owner_id=webhook.owner) is None
    await _send(webhook, "wamid.NEXT")
    landed = _record(webhook, "wamid.NEXT")
    assert (landed.status, landed.destination_owner_id) == ("captured", other)


ENDINGS = {
    "grant": "update public.business_client_grants set revoked_at = clock_timestamp()"
    " where space_id = %(space)s and grantee_id = %(person)s",
    "reading": "update public.business_receipt_reading_consents"
    " set revoked_at = clock_timestamp() where space_id = %(space)s and revoked_at is null",
    "link": "update public.whatsapp_sender_links set status = 'revoked', revoked_at = now()"
    " where destination_owner_id = %(person)s and status = 'active'",
    "account": CLOSURES["banned"][0],
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ending", "settled"),
    [
        ("grant", "captured"),
        ("reading", "captured"),
        ("link", "rejected"),
        ("account", "rejected"),
    ],
)
async def test_a_business_file_outlives_the_access_of_a_sender_who_resent_it(
    webhook: Webhook,
    users: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    ending: str,
    settled: str,
) -> None:
    """Access ends after the resend matched the Business file and before it settles."""

    documents, editor = webhook.documents, users["other"]
    saved = await documents.upload(
        user_id=webhook.owner,
        content=RECEIPT_PNG,
        filename="negocio.png",
        media_type="image/png",
        scope=BusinessSpace(webhook.space),
    )
    with webhook.pool.connection() as db:
        db.execute(
            "update public.financial_document_extractions"
            " set draft = draft || '{\"source_available\": false}', batch = %s::jsonb"
            " where connection_id = %s",
            (ExtractionBatch(candidates=()).model_dump_json(), saved.connection_id),
        )
    await _text(webhook, "wamid.LINK", BOB_PHONE, _code_of_a_new_editor(webhook, editor))

    def business_file() -> tuple:
        with webhook.pool.connection() as db:
            return db.execute(
                "select c.status, c.owner_space_id::text, d.draft, d.batch, d.source_path"
                " from public.financial_source_connections c"
                " join public.financial_document_extractions d on d.connection_id = c.id"
                " where c.id = %s",
                (saved.connection_id,),
            ).fetchone()

    before = business_file()
    eligible = webhook.store.eligible_businesses

    def eligible_then_ended(person_id: str) -> tuple:
        grants = eligible(person_id)
        assert [grant.space_id for grant in grants] == [webhook.space]
        with webhook.pool.connection() as db:
            assert (
                db.execute(
                    ENDINGS[ending], {"space": webhook.space, "person": editor}
                ).rowcount
                == 1
            )
        return grants

    monkeypatch.setattr(webhook.store, "eligible_businesses", eligible_then_ended)
    await _send(webhook, "wamid.RESENT", BOB_PHONE)

    assert business_file() == before
    assert documents.store.objects.get(before[-1]) == RECEIPT_PNG
    resent = _record(webhook, "wamid.RESENT")
    assert resent.status == settled
    if settled == "captured":
        own = documents.get(
            user_id=editor, connection_id=resent.connection_id, scope=PERSONAL
        )
        assert own.sha256 == sha256(RECEIPT_PNG).hexdigest()
    else:
        assert (resent.connection_id, resent.error_code) == (None, "sender_link_revoked")
