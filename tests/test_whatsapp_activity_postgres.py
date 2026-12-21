"""A receipt that arrives by WhatsApp lists once in Actividad, as an upload by
the member the number is linked to."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from argus.api.whatsapp import whatsapp_runtime
from argus.domain.business.activity.queries import read_activity
from argus.domain.business.authority import authorize
from argus.domain.business.contracts.activity import ActivityFilters, ActivityItem
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.transactions import record_legacy_action
from argus.domain.owner_scope import BusinessSpace
from faker import Faker

from tests.document_reads_support import read_receipt
from tests.ingestion.whatsapp_cases import BOB_PHONE, image
from tests.ingestion.whatsapp_link_support import NOTICE
from tests.ingestion.whatsapp_support import RECEIPT_PNG, Media, encode, fixture
from tests.test_whatsapp_receipt_read_postgres import Extractor
from tests.test_whatsapp_webhook_postgres import (
    MEDIA_ID,
    MESSAGE_ID,
    Webhook,
    actions,
    pytestmark,
    reads_finish_inside_the_request,
    users,
    webhook,
)

__all__ = ["actions", "pytestmark", "reads_finish_inside_the_request", "users", "webhook"]

UPLOADS = ActivityFilters(areas=("documents",), groups=("uploads",))


@pytest.fixture
def member(webhook: Webhook, actions, users) -> dict[str, str]:
    """An editor of the owner's Business whose number is linked: the sender
    is not the person who keeps the Business's documents."""

    space, person, fake = str(actions[1].actor.space_id), users["other"], Faker()
    names = {"member": fake.unique.name(), "owner": fake.unique.name()}
    with webhook.pool.connection() as db:
        db.execute(
            "insert into public.business_client_grants"
            " (space_id, grantee_id, issuer_id, business_role)"
            " values (%s, %s, %s, 'editor')",
            (space, person, webhook.owner),
        )
        for who, display_name in ((person, names["member"]), (webhook.owner, names["owner"])):
            db.execute(
                "update public.profiles set display_name=%s where id=%s",
                (display_name, who),
            )
        [rnc] = db.execute(
            "select business_rnc from public.spaces where id=%s", (space,)
        ).fetchone()
    # Every read names this Business as the buyer, so the member's file lands there.
    webhook.documents.extractor = Extractor()
    webhook.documents.extractor.buyer_rnc = rnc
    runtime = whatsapp_runtime()
    issued = runtime.intake.issue_code(
        destination_owner_id=person, reply_language="es-419", disclosure=NOTICE
    )
    assert webhook.store.redeem_code(
        code_digest=runtime.intake.keys.code(issued.code),
        sender_hash=runtime.intake.keys.sender(BOB_PHONE),
        last4=BOB_PHONE[-4:],
        now=webhook.clock.now,
    )
    return {"id": person, "space": space, **names}


def uploads(webhook: Webhook, actions, person: str, filters=UPLOADS) -> list[ActivityItem]:
    authority = actions[0].authority
    context = authority.resolve_actor(
        TrustedActor(
            actor_id=UUID(person),
            actor_kind="member",
            space_id=actions[1].actor.space_id,
        )
    )
    page = read_activity(authority, context, limit=25, filters=filters)
    return [item for item in page.items if item.action == "receipt_upload"]


async def send(
    webhook: Webhook, message_id: str = MESSAGE_ID, content: bytes = RECEIPT_PNG
):
    webhook.graph.media[MEDIA_ID] = Media(content, "image/png")
    raw = encode(image(MEDIA_ID, message_id, BOB_PHONE), webhook.clock.now)
    response = await webhook.deliver(raw)
    assert response.status_code == 200, response.text
    record = webhook.store.inbound(whatsapp_runtime().intake.keys.message(message_id))
    if record.status == "captured":
        # A new file waits with its sender until its read lands it.
        await read_receipt(
            webhook.documents, record.destination_owner_id, record.connection_id
        )
    return raw


@pytest.mark.asyncio
async def test_a_capture_lists_once_as_the_linked_members_upload(
    webhook: Webhook, actions, member
):
    raw = await send(webhook)

    [(receipt, *_)] = webhook.drafts()
    [row] = uploads(webhook, actions, webhook.owner)
    assert (row.area, row.group, row.channel, row.restricted) == (
        "documents",
        "uploads",
        "whatsapp",
        False,
    )
    assert (row.actor.display_name, row.actor.kind) == (member["member"], "member")
    assert (row.object.kind, str(row.object.id)) == ("receipt", receipt)

    # The provider delivers the same message again, then the sender sends the
    # same bytes as a new message: the Business already holds this receipt.
    assert (await webhook.deliver(raw)).status_code == 200
    await send(webhook, f"{MESSAGE_ID}-AGAIN")

    assert [item.id for item in uploads(webhook, actions, webhook.owner)] == [row.id]


@pytest.mark.asyncio
async def test_a_receipt_the_business_already_holds_lists_nothing_new(
    webhook: Webhook, actions, member
):
    await webhook.documents.upload(
        user_id=webhook.owner,
        content=RECEIPT_PNG,
        filename="receipt.png",
        media_type="image/png",
        scope=BusinessSpace(member["space"]),
    )

    await send(webhook)

    assert webhook.store.inbound(webhook.key).status == "captured"
    assert uploads(webhook, actions, webhook.owner) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("refused", ["no_receipt", "unreadable_bytes", "media_gone"])
async def test_a_capture_that_saves_nothing_lists_nothing(
    webhook: Webhook, actions, member, refused
):
    if refused == "no_receipt":
        body = fixture("text_message.json", id=MESSAGE_ID, sender=BOB_PHONE)
    else:
        body = image(MEDIA_ID, MESSAGE_ID, BOB_PHONE)
        if refused == "unreadable_bytes":
            webhook.graph.media[MEDIA_ID] = Media(b"not an image", "image/png")

    await webhook.deliver(encode(body, webhook.clock.now))

    inbound = webhook.store.inbound(webhook.key)
    assert inbound.status in ("rejected", "failed") and webhook.drafts() == []
    assert uploads(webhook, actions, webhook.owner) == []


@pytest.mark.asyncio
async def test_members_and_managers_see_it_as_they_see_a_web_upload(
    webhook: Webhook, actions, member
):
    await send(webhook)
    web_receipt = str(uuid4())
    with webhook.pool.connection() as db:
        live = authorize(
            db,
            TrustedActor(
                actor_id=UUID(webhook.owner),
                actor_kind="member",
                space_id=UUID(member["space"]),
            ),
        )
        record_legacy_action(db, live, "receipt_upload", [web_receipt], uuid4().hex)

    for reader in (member["id"], webhook.owner):
        for filters in (ActivityFilters(), UPLOADS):
            seen = uploads(webhook, actions, reader, filters)
            assert sorted(
                (item.channel or "web", item.actor.display_name, item.restricted)
                for item in seen
            ) == [
                ("web", member["owner"], False),
                ("whatsapp", member["member"], False),
            ]
