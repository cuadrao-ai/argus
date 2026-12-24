"""Replay, linking and isolation cases shared by the in-memory and Postgres runs.

Each case drives the real ``WhatsAppIntake`` with the real ``DocumentsService``
and a store; only the Graph API and the reply transport are scripted.
"""

from __future__ import annotations

import asyncio
import copy
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from itertools import count
from uuid import uuid4

import pytest
from argus.api.whatsapp import DocumentsDestination
from argus.domain.business.access import AccessStore, PostgresAccessStore
from argus.domain.business.people import mail_name
from argus.domain.business.scope import resolve_business_scope
from argus.domain.business.spaces import SpaceStore
from argus.domain.ingestion.documents.service import DocumentsService
from argus.domain.ingestion.secrets import SecretBox
from argus.domain.ingestion.whatsapp import intake as intake_module
from argus.domain.ingestion.whatsapp.identity import WhatsAppKeys
from argus.domain.ingestion.whatsapp.intake import (
    CLAIM_SECONDS,
    SERVICE_WINDOW,
    DeliveryInFlight,
    WhatsAppIntake,
)
from argus.domain.ingestion.whatsapp.media import GraphMedia
from argus.domain.ingestion.whatsapp.payload import parse_delivery
from argus.domain.ingestion.whatsapp.replies import reaction_payload
from argus.domain.ingestion.whatsapp.reply_groups import ReplyGroupCodec
from argus.domain.ingestion.whatsapp.store import Settlement
from argus.domain.ingestion.whatsapp.store_postgres import PostgresWhatsAppStore
from argus.domain.owner_scope import PERSONAL, BusinessSpace

from tests.ingestion.whatsapp_link_support import (
    ENGLISH_NOTICE,
    NOTICE,
    prepare_phone_business,
)
from tests.ingestion.whatsapp_support import (
    ALICE_PHONE,
    BOB_PHONE,
    DOCUMENT_FIXTURES,
    PHONE_NUMBER_ID,
    RECEIPT_PDF,
    RECEIPT_PNG,
    SENDER_KEY,
    STRANGER_PHONE,
    ExpiringBudget,
    FakeGraph,
    Media,
    RecordingTransport,
    RefusingExtractor,
    encode,
    fixture,
)

MAX_BYTES = 10 * 1024 * 1024
ORIGIN = "https://app.test"
_ids = count(1)


class Clock:
    def __init__(self) -> None:
        # Keep short waits within one UTC reply day, regardless of the run time.
        self.now = datetime.now(timezone.utc).replace(
            hour=12, minute=0, second=0, microsecond=0
        )

    def __call__(self) -> datetime:
        return self.now


@dataclass
class World:
    intake: WhatsAppIntake
    documents: DocumentsService
    store: object
    graph: FakeGraph
    transport: RecordingTransport
    clock: Clock
    alice: str
    bob: str
    keys: WhatsAppKeys
    spaces: SpaceStore
    memory_names: dict[str, str] = field(default_factory=dict)

    def business(self, owner: str) -> BusinessSpace:
        scope = resolve_business_scope(self.spaces, owner)
        assert scope is not None
        return scope.owner

    def rename(self, person: str, display_name: str) -> None:
        """Save the person's profile name."""

        if isinstance(self.store, PostgresWhatsAppStore):
            with self.store._pool.connection() as db:
                db.execute(
                    "update public.profiles set display_name=%s where id=%s",
                    (display_name, person),
                )
        else:
            self.memory_names[person] = display_name

    async def deliver(self, body: dict, sent_at: datetime | None = None) -> None:
        raw = encode(body, sent_at or self.clock.now)
        await self.intake.handle(parse_delivery(raw, phone_number_id=PHONE_NUMBER_ID))

    def issue(self, owner: str, language: str = "es-419"):  # noqa: ANN201
        return self.intake.issue_code(
            destination_owner_id=owner, reply_language=language,
            disclosure=NOTICE if language == "es-419" else ENGLISH_NOTICE,
        )

    async def link(self, owner: str, phone: str, language: str = "es-419") -> None:
        issued = self.issue(owner, language)
        await self.deliver(
            fixture(
                "text_link_code.json",
                id=f"wamid.LINK{next(_ids)}",
                sender=phone,
                text=f"CUADRAO {issued.code}",
            )
        )
        assert self.store.sender_link(sender_hash=self.keys.sender(phone)) is not None

    def captures(self, owner: str) -> list[str]:
        """Captured files wait in the sender's own partition. A Business holds
        none before a read names it."""

        connections = self.documents.hub.connections
        assert connections.list(user_id=owner, scope=self.business(owner)) == []
        return [
            row.id
            for row in connections.list(user_id=owner, scope=PERSONAL)
            if row.source == "statement"
        ]

    def record(self, message_id: str):  # noqa: ANN201
        return self.store.inbound(self.keys.message(message_id))

    @property
    def waiting(self) -> tuple[str, bool]:
        """A new file's status and consent: on Postgres its read is queued."""
        durable = isinstance(self.store, PostgresWhatsAppStore)
        return ("queued", True) if durable else ("saved", False)


def build_world(
    *,
    documents: DocumentsService,
    store: object,
    clock: Clock,
    alice: str,
    bob: str,
    spaces: SpaceStore,
    access: AccessStore,
) -> World:
    for owner in (alice, bob):
        space, _ = spaces.create(owner, "Mi negocio")
        access.ensure_owner_grant(space.id, owner)
        if isinstance(access, PostgresAccessStore):
            prepare_phone_business(access.pool, space.id, owner)
    graph, transport = FakeGraph(), RecordingTransport()
    # A key per world keeps message digests unique across runs on a shared database.
    keys = WhatsAppKeys(f"{SENDER_KEY}-{uuid4()}")
    intake = WhatsAppIntake(
        store=store,
        keys=keys,
        media=GraphMedia(
            client=graph.client(),
            access_token="test-access-token",
            graph_api_version="v23.0",
            max_bytes=MAX_BYTES,
        ),
        destination=DocumentsDestination(documents, store),
        clock=clock,
        transport=transport,
        app_origin=ORIGIN,
        max_bytes=MAX_BYTES,
        reply_codec=ReplyGroupCodec(SecretBox(b"w" * 32), keys),
    )
    world = World(
        intake, documents, store, graph, transport, clock, alice, bob, keys, spaces
    )
    if not isinstance(store, PostgresWhatsAppStore):
        store.account_name = lambda person: mail_name(
            world.memory_names.get(person), f"{person}@example.test"
        )
    return world


def image(media_id: str, message_id: str, sender: str = ALICE_PHONE) -> dict:
    return fixture(
        "image_message.json",
        id=message_id,
        sender=sender,
        image={"mime_type": "image/png", "id": media_id},
    )


async def linked_image_is_saved_unqueued_and_replay_converges(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    world.graph.media["700000000000101"] = Media(RECEIPT_PNG, "image/png")
    body = image("700000000000101", "wamid.CASE-IMAGE")

    await world.deliver(body)
    await world.deliver(body)

    [connection_id] = world.captures(world.alice)
    draft = world.documents.get(
        user_id=world.alice,
        connection_id=connection_id,
        scope=PERSONAL,
    )
    assert (draft.status, draft.consent) == world.waiting
    record = world.record("wamid.CASE-IMAGE")
    assert (record.status, record.connection_id, record.destination_owner_id) == (
        "captured",
        connection_id,
        world.alice,
    )
    # A held file is no Business document yet.
    for owner in (world.alice, world.bob):
        assert world.store.captured_connections(destination_owner_id=owner) == set()
    assert RefusingExtractor.calls == 0
    assert world.transport.read_ids() == ["wamid.CASE-IMAGE"]
    assert len(world.transport.bodies()) == 1
    assert world.graph.hosts() == {"graph.facebook.com", "lookaside.fbsbx.com"}


async def document_message_is_captured(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    world.graph.media["700000000000102"] = Media(RECEIPT_PDF, "application/pdf")
    await world.deliver(
        fixture(
            "document_message.json",
            id="wamid.CASE-PDF",
            document={
                "filename": "factura.pdf",
                "mime_type": "application/pdf",
                "id": "700000000000102",
            },
        )
    )
    [connection_id] = world.captures(world.alice)
    draft = world.documents.get(
        user_id=world.alice,
        connection_id=connection_id,
        scope=PERSONAL,
    )
    assert (draft.filename, draft.media_type, draft.status) == (
        "factura.pdf",
        "application/pdf",
        world.waiting[0],
    )


async def unknown_sender_is_rejected_without_capture(world: World) -> None:
    world.graph.media["700000000000103"] = Media(RECEIPT_PNG, "image/png")
    await world.deliver(image("700000000000103", "wamid.CASE-STRANGER", STRANGER_PHONE))
    await world.deliver(
        fixture("text_message.json", id="wamid.CASE-CLAIM", sender=STRANGER_PHONE)
    )

    assert world.captures(world.alice) == [] and world.captures(world.bob) == []
    for message_id in ("wamid.CASE-STRANGER", "wamid.CASE-CLAIM"):
        record = world.record(message_id)
        assert (record.status, record.error_code, record.destination_owner_id) == (
            "rejected",
            "whatsapp_sender_not_linked",
            None,
        )
    assert world.graph.requests == []
    assert world.transport.bodies() == []


async def expired_and_reused_codes_are_refused(world: World) -> None:
    expired = world.issue(world.alice)
    world.clock.now += timedelta(minutes=11)
    await world.deliver(
        fixture(
            "text_link_code.json",
            id="wamid.CASE-EXPIRED",
            text=f"CUADRAO {expired.code}",
        )
    )
    fresh = world.issue(world.alice)
    await world.deliver(
        fixture(
            "text_link_code.json", id="wamid.CASE-FIRST", text=f"cuadrao {fresh.code}"
        )
    )
    await world.deliver(
        fixture(
            "text_link_code.json",
            id="wamid.CASE-REUSED",
            sender=STRANGER_PHONE,
            text=f"CUADRAO {fresh.code}",
        )
    )

    statuses = [
        (world.record(m).status, world.record(m).error_code)
        for m in ("wamid.CASE-EXPIRED", "wamid.CASE-FIRST", "wamid.CASE-REUSED")
    ]
    assert statuses == [
        ("rejected", "whatsapp_link_code_invalid"),
        ("linked", None),
        ("rejected", "whatsapp_link_code_invalid"),
    ]
    assert world.store.sender_link(sender_hash=world.keys.sender(STRANGER_PHONE)) is None
    link = world.store.destination_link(destination_owner_id=world.alice)
    assert link.last4 == "1234"


async def superseded_code_is_refused(world: World) -> None:
    first = world.issue(world.alice)
    world.issue(world.alice)
    await world.deliver(
        fixture("text_link_code.json", id="wamid.CASE-OLD", text=f"CUADRAO {first.code}")
    )
    assert world.record("wamid.CASE-OLD").error_code == "whatsapp_link_code_invalid"


async def oversize_and_unsupported_media_are_rejected(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    world.graph.media["700000000000104"] = Media(
        RECEIPT_PNG, "image/png", file_size=MAX_BYTES + 1
    )
    world.graph.media["700000000000105"] = Media(
        RECEIPT_PNG, "image/png", content_length=str(MAX_BYTES + 1)
    )
    world.graph.media["700000000000106"] = Media(b"GIF89a", "image/gif")
    world.graph.media["700000000000107"] = Media(b"not really a png", "image/png")
    await world.deliver(image("700000000000104", "wamid.CASE-BIG-META"))
    await world.deliver(image("700000000000105", "wamid.CASE-BIG-STREAM"))
    await world.deliver(image("700000000000106", "wamid.CASE-GIF-META"))
    await world.deliver(
        fixture(
            "image_message.json",
            id="wamid.CASE-GIF",
            image={"mime_type": "image/gif", "id": "700000000000106"},
        )
    )
    await world.deliver(image("700000000000107", "wamid.CASE-FAKE-PNG"))

    assert world.captures(world.alice) == []
    codes = {
        message_id: (world.record(message_id).status, world.record(message_id).error_code)
        for message_id in (
            "wamid.CASE-BIG-META",
            "wamid.CASE-BIG-STREAM",
            "wamid.CASE-GIF-META",
            "wamid.CASE-GIF",
            "wamid.CASE-FAKE-PNG",
        )
    }
    assert codes == {
        "wamid.CASE-BIG-META": ("rejected", "whatsapp_media_too_large"),
        "wamid.CASE-BIG-STREAM": ("rejected", "whatsapp_media_too_large"),
        "wamid.CASE-GIF-META": ("rejected", "whatsapp_media_unsupported"),
        "wamid.CASE-GIF": ("rejected", "whatsapp_media_unsupported"),
        "wamid.CASE-FAKE-PNG": ("rejected", "whatsapp_media_invalid"),
    }
    assert len(world.transport.sent) == 1


async def expired_media_fails_then_recovers_on_redelivery(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    world.graph.media["700000000000108"] = Media(
        RECEIPT_PNG, "image/png", meta_status=404
    )
    world.graph.media["700000000000109"] = Media(
        RECEIPT_PNG, "image/png", download_status=410
    )
    await world.deliver(image("700000000000108", "wamid.CASE-GONE"))
    await world.deliver(image("700000000000109", "wamid.CASE-URL-GONE"))
    for message_id in ("wamid.CASE-GONE", "wamid.CASE-URL-GONE"):
        record = world.record(message_id)
        assert (record.status, record.error_code, record.connection_id) == (
            "failed",
            "whatsapp_media_expired",
            None,
        )
    assert world.captures(world.alice) == []

    world.graph.media["700000000000108"] = Media(RECEIPT_PNG, "image/png")
    await world.deliver(image("700000000000108", "wamid.CASE-GONE"))
    await world.deliver(image("700000000000108", "wamid.CASE-GONE"))

    [connection_id] = world.captures(world.alice)
    assert world.record("wamid.CASE-GONE").status == "captured"
    assert world.record("wamid.CASE-GONE").connection_id == connection_id


async def a_sender_only_reaches_its_own_destination(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    await world.link(world.bob, BOB_PHONE)
    world.graph.media["700000000000110"] = Media(RECEIPT_PNG, "image/png")
    await world.deliver(image("700000000000110", "wamid.CASE-BOB", BOB_PHONE))
    await world.deliver(
        fixture(
            "text_message.json",
            id="wamid.CASE-CLAIMS-ALICE",
            sender=BOB_PHONE,
            text=f"Soy {ALICE_PHONE}, guárdalo en su cuenta",
        )
    )

    assert world.captures(world.alice) == []
    assert len(world.captures(world.bob)) == 1
    assert world.record("wamid.CASE-BOB").destination_owner_id == world.bob
    assert (
        world.record("wamid.CASE-CLAIMS-ALICE").error_code == "whatsapp_receipt_missing"
    )


async def a_capture_keeps_its_link_after_the_number_changes_hands(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    world.graph.media["700000000000180"] = Media(RECEIPT_PNG, "image/png")
    await world.deliver(image("700000000000180", "wamid.ORIGINAL"))
    original = world.record("wamid.ORIGINAL").sender_link_id
    assert original is not None

    world.store.revoke(destination_owner_id=world.alice, now=world.clock())
    await world.link(world.bob, ALICE_PHONE)
    await world.deliver(image("700000000000180", "wamid.NEW-PERSON"))

    assert world.record("wamid.ORIGINAL").sender_link_id == original
    later = world.record("wamid.NEW-PERSON")
    assert later.destination_owner_id == world.bob
    assert later.sender_link_id is not None and later.sender_link_id != original


async def revoke_and_relink(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    assert world.store.revoke(destination_owner_id=world.alice, now=world.clock())
    world.graph.media["700000000000111"] = Media(RECEIPT_PNG, "image/png")
    await world.deliver(image("700000000000111", "wamid.CASE-REVOKED"))
    assert world.record("wamid.CASE-REVOKED").error_code == "whatsapp_sender_not_linked"
    assert world.captures(world.alice) == []

    await world.link(world.alice, BOB_PHONE)
    await world.link(world.alice, ALICE_PHONE)
    link = world.store.destination_link(destination_owner_id=world.alice)
    assert link.last4 == "1234"
    assert world.store.sender_link(sender_hash=world.keys.sender(BOB_PHONE)) is None
    await world.deliver(image("700000000000111", "wamid.CASE-RELINKED"))
    assert len(world.captures(world.alice)) == 1


async def a_name_saved_after_the_code_is_the_one_the_reply_carries(world: World) -> None:
    world.rename(world.alice, "Ana Pérez")
    issued = world.issue(world.alice)
    world.rename(world.alice, "Ana Rosa Pérez")
    await world.deliver(
        fixture("text_link_code.json", id="wamid.CASE-RENAMED", text=issued.code)
    )
    assert world.transport.bodies() == [
        "Listo, este WhatsApp quedó conectado a la cuenta de Ana Rosa Pérez. "
        "Envía aquí la foto o el PDF de tus facturas."
    ]


async def english_owner_gets_english_only(world: World) -> None:
    world.rename(world.alice, "Ana Pérez")
    await world.link(world.alice, ALICE_PHONE, "en")
    world.graph.media["700000000000115"] = Media(RECEIPT_PNG, "image/png")
    await world.deliver(image("700000000000115", "wamid.CASE-ENGLISH"))
    await world.deliver(image("700000000000115", "wamid.CASE-ENGLISH-AGAIN"))
    assert len(world.captures(world.alice)) == 1
    assert world.transport.read_ids() == ["wamid.CASE-ENGLISH"]
    assert world.transport.bodies() == [
        "Done, this WhatsApp is connected to Ana Pérez's account. "
        "Send a photo or PDF of your invoices here."
    ]


async def same_bytes_in_a_new_message_keep_one_file_and_read_status(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    world.graph.media["700000000000116"] = Media(RECEIPT_PNG, "image/png")
    await world.deliver(image("700000000000116", "wamid.CASE-FIRST-COPY"))
    await world.deliver(image("700000000000116", "wamid.CASE-SECOND-COPY"))
    await world.deliver(image("700000000000116", "wamid.CASE-SECOND-COPY"))

    [connection_id] = world.captures(world.alice)
    for message_id in ("wamid.CASE-FIRST-COPY", "wamid.CASE-SECOND-COPY"):
        record = world.record(message_id)
        assert (record.status, record.connection_id) == ("captured", connection_id)
    assert world.transport.bodies()[1:] == []
    assert world.transport.read_ids() == ["wamid.CASE-FIRST-COPY"]


async def a_live_claim_blocks_a_concurrent_redelivery(world: World) -> None:
    store, now = world.store, world.clock()
    key, sender = world.keys.message("wamid.CASE-CLAIM"), world.keys.sender(ALICE_PHONE)
    lease = timedelta(seconds=90)

    def claim(at: datetime):  # noqa: ANN202
        return store.claim(
            provider_message_key=key, sender_hash=sender, now=at, claim_until=at + lease
        )

    first = claim(now)
    assert first.claimed
    assert not claim(now + timedelta(seconds=1)).claimed
    lapsed = now + lease + timedelta(seconds=1)
    second = claim(lapsed)
    assert second.claimed
    settled = Settlement("rejected", error_code="whatsapp_sender_not_linked")
    assert (
        store.settle(
            provider_message_key=key,
            claim_until=first.record.claim_until,
            settlement=settled,
            now=lapsed,
        )
        is None
    )
    assert store.inbound(key).status == "received"
    assert (
        store.settle(
            provider_message_key=key,
            claim_until=second.record.claim_until,
            settlement=settled,
            now=lapsed,
        )
        == settled
    )
    assert not claim(lapsed + lease * 2).claimed
    assert store.inbound(key).status == "rejected"


async def redelivery_during_a_live_claim_asks_for_retry(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    world.graph.media["700000000000112"] = Media(RECEIPT_PNG, "image/png")
    now = world.clock()
    claimed = world.store.claim(
        provider_message_key=world.keys.message("wamid.CASE-INFLIGHT"),
        sender_hash=world.keys.sender(ALICE_PHONE),
        now=now,
        claim_until=now + timedelta(seconds=CLAIM_SECONDS),
    )
    assert claimed.claimed
    world.clock.now += timedelta(seconds=30)
    with pytest.raises(DeliveryInFlight):
        await world.deliver(image("700000000000112", "wamid.CASE-INFLIGHT"))
    assert world.captures(world.alice) == []

    world.clock.now += timedelta(seconds=CLAIM_SECONDS)
    await world.deliver(image("700000000000112", "wamid.CASE-INFLIGHT"))
    [connection_id] = world.captures(world.alice)
    assert world.record("wamid.CASE-INFLIGHT").connection_id == connection_id


async def an_expired_capture_claim_cannot_settle_or_prepare(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    world.graph.media["700000000000155"] = Media(RECEIPT_PNG, "image/png")
    world.intake.renew_seconds = 3600
    destination = world.intake.destination
    original = destination.capture
    prepared = []

    async def capture_then_expire(**kwargs):  # noqa: ANN003, ANN202
        captured = await original(**kwargs)
        world.clock.now += timedelta(seconds=CLAIM_SECONDS)
        return captured

    def prepare(connection, settlement):  # noqa: ANN001, ANN202
        prepared.append(settlement)
        return True

    body = image("700000000000155", "wamid.CASE-EXPIRED-CAPTURE")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(destination, "capture", capture_then_expire)
        patch.setattr(destination, "prepare", prepare, raising=False)
        with pytest.raises(DeliveryInFlight):
            await world.deliver(body)
    assert world.record("wamid.CASE-EXPIRED-CAPTURE").status == "received"
    assert prepared == []
    assert len(world.transport.sent) == 1


async def slow_processing_times_out_as_failed_and_recovers(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    world.graph.media["700000000000113"] = Media(RECEIPT_PNG, "image/png")
    started, cancelled = asyncio.Event(), asyncio.Event()

    class Stalled:
        async def fetch(self, media_id: str):  # noqa: ANN202
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(world.intake, "media", Stalled())
        patch.setattr(intake_module, "_bounded", ExpiringBudget(started))
        with pytest.raises(asyncio.TimeoutError):
            await world.deliver(image("700000000000113", "wamid.CASE-SLOW"))
    assert cancelled.is_set()
    record = world.record("wamid.CASE-SLOW")
    assert (record.status, record.error_code, record.claim_until) == (
        "failed",
        "whatsapp_processing_timeout",
        None,
    )

    await world.deliver(image("700000000000113", "wamid.CASE-SLOW"))
    assert world.record("wamid.CASE-SLOW").status == "captured"
    assert len(world.captures(world.alice)) == 1


async def revoking_also_ends_unused_codes(world: World) -> None:
    pending = world.issue(world.alice)
    world.store.revoke(destination_owner_id=world.alice, now=world.clock())
    await world.deliver(
        fixture(
            "text_link_code.json",
            id="wamid.CASE-AFTER-REVOKE",
            text=f"CUADRAO {pending.code}",
        )
    )
    assert (
        world.record("wamid.CASE-AFTER-REVOKE").error_code == "whatsapp_link_code_invalid"
    )
    assert world.store.destination_link(destination_owner_id=world.alice) is None


async def no_reply_outside_the_service_window(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    replies = len(world.transport.sent)
    world.graph.media["700000000000114"] = Media(RECEIPT_PNG, "image/png")
    await world.deliver(
        image("700000000000114", "wamid.CASE-OLD-MESSAGE"),
        sent_at=world.clock.now - SERVICE_WINDOW - timedelta(minutes=1),
    )
    assert world.record("wamid.CASE-OLD-MESSAGE").status == "captured"
    assert len(world.transport.sent) == replies
    world.graph.media["700000000000114"] = Media(RECEIPT_PNG + b"recent", "image/png")
    await world.deliver(
        image("700000000000114", "wamid.CASE-RECENT"),
        sent_at=world.clock.now - SERVICE_WINDOW + timedelta(minutes=1),
    )
    # Reactions are kept on Postgres only, where the file's read is on the way.
    reacted = isinstance(world.store, PostgresWhatsAppStore)
    assert world.transport.sent[replies:] == [
        {"messaging_product": "whatsapp", "status": "read", "message_id": "wamid.CASE-RECENT"},
        *[reaction_payload(to=ALICE_PHONE, message_id="wamid.CASE-RECENT", emoji="👀")]
        * reacted,
    ]


FORWARDED = (
    # fixture, media bytes, media type, the filename the draft keeps
    ("image_forwarded.json", "cord-test-0.jpg", "image/jpeg", "whatsapp-image"),
    ("image_frequently_forwarded.json", "receipt-dop.png", "image/png", "whatsapp-image"),
    (
        "document_forwarded.json",
        "statement-dop.pdf",
        "application/pdf",
        "factura-reenviada.pdf",
    ),
    ("image_with_caption.json", "cord-test-1.jpg", "image/jpeg", "whatsapp-image"),
)


async def forwarded_and_captioned_messages_capture_like_a_direct_send(
    world: World,
) -> None:
    """Owners forward receipts from their own chats. A forward or a caption
    changes nothing: the linked sender decides the owner, and only the media
    id in the delivered message is fetched."""

    await world.link(world.alice, ALICE_PHONE)
    link_before = world.store.sender_link(sender_hash=world.keys.sender(ALICE_PHONE))
    for name, source, media_type, filename in FORWARDED:
        body = fixture(name)
        message = body["entry"][0]["changes"][0]["value"]["messages"][0]
        media_id = message[message["type"]]["id"]
        world.graph.media[media_id] = Media(
            (DOCUMENT_FIXTURES / source).read_bytes(), media_type
        )
        direct = copy.deepcopy(body)
        direct_message = direct["entry"][0]["changes"][0]["value"]["messages"][0]
        direct_message.pop("context", None)
        caption = direct_message[direct_message["type"]].pop("caption", None)
        parsed = parse_delivery(
            encode(body, world.clock.now), phone_number_id=PHONE_NUMBER_ID
        ).messages[0]
        assert parsed.caption == caption
        assert (
            replace(parsed, caption=None)
            == parse_delivery(
                encode(direct, world.clock.now), phone_number_id=PHONE_NUMBER_ID
            ).messages[0]
        )
        before = len(world.graph.requests)

        await world.deliver(body)

        record = world.record(message["id"])
        assert (record.status, record.destination_owner_id) == ("captured", world.alice)
        draft = world.documents.get(
            user_id=world.alice,
            connection_id=record.connection_id,
            scope=PERSONAL,
        )
        assert (draft.filename, draft.media_type, draft.status, draft.consent) == (
            filename,
            media_type,
            *world.waiting,
        )
        assert draft.source_text == caption
        fetched = world.graph.requests[before:]
        assert [(r.method, r.url.host) for r in fetched] == [
            ("GET", "graph.facebook.com"),
            ("GET", "lookaside.fbsbx.com"),
        ]
        assert fetched[0].url.path == f"/v23.0/{media_id}"
        assert dict(fetched[1].url.params) == {"mid": media_id}
    assert len(world.captures(world.alice)) == len(FORWARDED)
    assert world.captures(world.bob) == []
    assert world.store.sender_link(sender_hash=world.keys.sender(ALICE_PHONE)) == (
        link_before
    )
    assert RefusingExtractor.calls == 0


CAPTIONS = (
    "le metí 850 a los materiales",
    "  gasolina de ayer, saqué de mi bolsillo\n\ny mil pesos del peaje  ",
    "como dos mil de la reparación, creo q fue el martes",
    "Paid cash for the printer ink, no sé si hay factura",
    "",
    "   ",
)


async def a_caption_is_kept_verbatim_as_source_text(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    for number, caption in enumerate(CAPTIONS):
        media_id = f"70000000000{number:04d}"
        message_id = f"wamid.CASE-CAPTION-{number}"
        content = RECEIPT_PNG + bytes([number])
        world.graph.media[media_id] = Media(content, "image/png")
        body = image(media_id, message_id)
        message = body["entry"][0]["changes"][0]["value"]["messages"][0]
        message["image"]["caption"] = caption
        await world.deliver(body)
        record = world.record(message_id)
        assert record.status == "captured"
        draft = world.documents.get(
            user_id=world.alice,
            connection_id=record.connection_id,
            scope=PERSONAL,
        )
        assert draft.source_text == (caption.strip() or None)
        assert (draft.status, draft.consent) == world.waiting
    assert RefusingExtractor.calls == 0


async def _revoke_while_capturing(
    world: World,
    language: str,
    media_id: str,
    message_id: str,
    relink_phone: str | None = None,
) -> None:
    await world.link(world.alice, ALICE_PHONE, language)
    world.graph.media[media_id] = Media(RECEIPT_PNG, "image/png")
    destination = world.intake.destination
    capture = destination.capture

    async def capture_then_revoke(**kwargs):  # noqa: ANN003, ANN202
        captured = await capture(**kwargs)
        world.store.revoke(destination_owner_id=world.alice, now=world.clock.now)
        if relink_phone is not None:
            await world.link(world.alice, relink_phone)
        return captured

    destination.capture = capture_then_revoke  # type: ignore[method-assign]
    await world.deliver(image(media_id, message_id))

    record = world.record(message_id)
    assert (
        record.status,
        record.error_code,
        record.connection_id,
        record.destination_owner_id,
    ) == ("rejected", "sender_link_revoked", None, world.alice)
    assert world.store.captured_connections(destination_owner_id=world.alice) == set()
    assert [
        row.id
        for row in world.documents.hub.connections.list(
            user_id=world.alice, scope=PERSONAL
        )
        if row.status != "disconnected"
    ] == []


async def a_link_revoked_before_settling_keeps_no_capture(world: World) -> None:
    await _revoke_while_capturing(
        world, "es-419", "700000000000140", "wamid.CASE-REVOKED-IN-FLIGHT"
    )
    assert world.transport.bodies()[1:] == []


async def a_link_revoked_before_settling_stays_silent_in_english(
    world: World,
) -> None:
    await _revoke_while_capturing(
        world, "en", "700000000000141", "wamid.CASE-REVOKED-IN-FLIGHT-EN"
    )
    assert world.transport.bodies()[1:] == []


async def a_number_linked_after_the_revoke_keeps_no_capture(world: World) -> None:
    await _revoke_while_capturing(
        world, "es-419", "700000000000142", "wamid.CASE-REVOKED-RELINKED", BOB_PHONE
    )


async def the_same_number_relinked_mid_capture_cannot_settle_the_old_delivery(world: World) -> None:
    await _revoke_while_capturing(
        world, "es-419", "700000000000143", "wamid.SAME-NUMBER-NEW-LINK", ALICE_PHONE
    )


async def a_linked_sender_text_is_never_a_link_attempt(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE, "en")
    other = world.issue(world.bob)
    texts = {
        "wamid.CASE-LINKED-WORD": "Cuadrao, le metí 850 a los materiales",
        "wamid.CASE-LINKED-CODE": f"CUADRAO {other.code}",
        "wamid.CASE-LINKED-BAD": "CUADRAO ZZZZ2222",
    }
    for message_id, text in texts.items():
        await world.deliver(fixture("text_message.json", id=message_id, text=text))
        record = world.record(message_id)
        assert (record.status, record.error_code) == (
            "rejected",
            "whatsapp_receipt_missing",
        )
    link = world.store.destination_link(destination_owner_id=world.alice)
    assert link.last4 == "1234"
    assert world.store.destination_link(destination_owner_id=world.bob) is None
    assert world.transport.bodies()[1:] == []


async def an_unlinked_sender_links_with_a_code_anywhere_in_the_text(
    world: World,
) -> None:
    issued = world.issue(world.alice)
    await world.deliver(
        fixture(
            "text_message.json",
            id="wamid.CASE-ADDRESSED",
            text="Cuadrao, le metí 850 a los materiales",
        )
    )
    await world.deliver(
        fixture(
            "text_message.json",
            id="wamid.CASE-SENTENCE",
            text=f"hola! mi codigo es {issued.code.lower()}, gracias",
        )
    )
    assert world.record("wamid.CASE-ADDRESSED").error_code == (
        "whatsapp_sender_not_linked"
    )
    assert world.record("wamid.CASE-SENTENCE").status == "linked"
    assert world.store.sender_link(sender_hash=world.keys.sender(ALICE_PHONE)) is not None


async def a_failed_code_from_a_stranger_answers_in_spanish(world: World) -> None:
    await world.deliver(
        fixture(
            "text_link_code.json",
            id="wamid.CASE-BAD-STRANGER",
            sender=STRANGER_PHONE,
            text="CUADRAO ZZZZ2222",
        )
    )
    assert world.transport.bodies()[-1] == (
        "Ese código venció o ya se usó. Crea uno nuevo en Cuadrao."
    )


async def one_failing_message_does_not_stop_the_rest(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    world.graph.media["700000000000117"] = Media(RECEIPT_PNG, "image/png")
    world.graph.media["700000000000118"] = Media(RECEIPT_PDF, "application/pdf")
    original = world.intake.destination.capture

    attempts: list[str] = []
    failing = True

    async def fail_png(**kwargs):  # noqa: ANN003, ANN202
        attempts.append(kwargs["media_type"])
        if failing and kwargs["media_type"] == "image/png":
            raise RuntimeError("storage hiccup")
        return await original(**kwargs)

    world.intake.destination.capture = fail_png
    body = image("700000000000117", "wamid.CASE-BATCH-1")
    second = fixture(
        "document_message.json",
        id="wamid.CASE-BATCH-2",
        document={"mime_type": "application/pdf", "id": "700000000000118"},
    )
    messages = body["entry"][0]["changes"][0]["value"]["messages"]
    messages.append(second["entry"][0]["changes"][0]["value"]["messages"][0])

    with pytest.raises(RuntimeError, match="storage hiccup"):
        await world.deliver(body)
    assert world.record("wamid.CASE-BATCH-1").status == "failed"
    assert world.record("wamid.CASE-BATCH-2").status == "captured"
    assert len(world.captures(world.alice)) == 1

    failing = False
    await world.deliver(body)
    await world.deliver(body)
    assert attempts == ["image/png", "application/pdf", "image/png"]
    assert world.record("wamid.CASE-BATCH-1").status == "captured"
    assert len(world.captures(world.alice)) == 2


async def media_urls_off_the_meta_allowlist_are_never_fetched(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE)
    untrusted = {
        "700000000000121": "http://lookaside.fbsbx.com/whatsapp_business/attachments/",
        "700000000000122": "https://attacker.example/whatsapp_business/attachments/",
        "700000000000123": "https://lookaside.fbsbx.com.attacker.example/x",
        "700000000000124": "https://lookaside.fbsbx.com:8443/whatsapp_business/",
        "700000000000125": "https://user:pw@lookaside.fbsbx.com/whatsapp_business/",
    }
    for media_id, url in untrusted.items():
        world.graph.media[media_id] = Media(RECEIPT_PNG, "image/png", url=url)
        await world.deliver(image(media_id, f"wamid.CASE-HOST-{media_id}"))
        record = world.record(f"wamid.CASE-HOST-{media_id}")
        assert (record.status, record.error_code) == (
            "failed",
            "whatsapp_media_untrusted",
        )
    assert world.graph.hosts() == {"graph.facebook.com"}
    assert world.captures(world.alice) == []


async def unsupported_messages_record_their_type_and_wait_for_the_worker(world: World) -> None:
    await world.link(world.alice, ALICE_PHONE, "en")
    for number, kind in enumerate(("audio", "sticker", "video")):
        body = fixture("audio_message.json", id=f"wamid.CASE-KIND-{number}", type=kind)
        await world.deliver(body)
        record = world.record(f"wamid.CASE-KIND-{number}")
        assert (record.status, record.error_code, record.connection_id) == (
            "rejected",
            "whatsapp_message_unsupported",
            None,
        )
    await world.deliver(
        fixture("audio_message.json", id="wamid.CASE-KIND-0", type="audio")
    )
    assert world.transport.bodies()[1:] == []
    assert world.transport.read_ids() == []
    assert world.captures(world.alice) == []

    before = len(world.transport.sent)
    await world.deliver(
        fixture(
            "audio_message.json",
            id="wamid.CASE-KIND-STRANGER",
            sender=STRANGER_PHONE,
            type="audio",
        )
    )
    assert world.record("wamid.CASE-KIND-STRANGER").error_code == (
        "whatsapp_sender_not_linked"
    )
    assert world.transport.bodies()[before:] == []


CASES = (
    linked_image_is_saved_unqueued_and_replay_converges,
    document_message_is_captured,
    unknown_sender_is_rejected_without_capture,
    expired_and_reused_codes_are_refused,
    superseded_code_is_refused,
    a_name_saved_after_the_code_is_the_one_the_reply_carries,
    oversize_and_unsupported_media_are_rejected,
    expired_media_fails_then_recovers_on_redelivery,
    a_sender_only_reaches_its_own_destination,
    a_capture_keeps_its_link_after_the_number_changes_hands,
    revoke_and_relink,
    a_live_claim_blocks_a_concurrent_redelivery,
    redelivery_during_a_live_claim_asks_for_retry,
    an_expired_capture_claim_cannot_settle_or_prepare,
    slow_processing_times_out_as_failed_and_recovers,
    revoking_also_ends_unused_codes,
    no_reply_outside_the_service_window,
    same_bytes_in_a_new_message_keep_one_file_and_read_status,
    forwarded_and_captioned_messages_capture_like_a_direct_send,
    unsupported_messages_record_their_type_and_wait_for_the_worker,
    a_caption_is_kept_verbatim_as_source_text,
    a_link_revoked_before_settling_keeps_no_capture,
    the_same_number_relinked_mid_capture_cannot_settle_the_old_delivery,
    a_link_revoked_before_settling_stays_silent_in_english,
    a_number_linked_after_the_revoke_keeps_no_capture,
    a_linked_sender_text_is_never_a_link_attempt,
    an_unlinked_sender_links_with_a_code_anywhere_in_the_text,
    a_failed_code_from_a_stranger_answers_in_spanish,
    one_failing_message_does_not_stop_the_rest,
    media_urls_off_the_meta_allowlist_are_never_fetched,
)
