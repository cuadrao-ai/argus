"""A receipt sent by WhatsApp is read only while the owner's stored
receipt-reading setting is on."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest
from argus.domain.business.access import InMemoryAccessStore
from argus.domain.business.spaces import InMemorySpaceStore, PostgresSpaceStore
from argus.domain.ingestion.connections import InMemoryConnectionRepository
from argus.domain.ingestion.contract import ImportCandidate, SourceRef
from argus.domain.ingestion.documents.models import ExtractionBatch, ReceiptDetails
from argus.domain.ingestion.documents.service import (
    DocumentServiceError,
    DocumentsService,
)
from argus.domain.ingestion.documents.store import InMemoryDocumentStore
from argus.domain.ingestion.hub import IngestionHub
from argus.domain.ingestion.sink import SubmitResult
from argus.domain.ingestion.whatsapp.ai_consent import LINK_DISCLOSURES
from argus.domain.ingestion.whatsapp.held import HeldFile, held_files
from argus.domain.ingestion.whatsapp.senders import SenderBusinesses
from argus.domain.ingestion.whatsapp.store import InMemoryWhatsAppStore
from faker import Faker

from tests.business_reading_support import reading_setting, turn_reading
from tests.document_extractor_support import StubPreparation, start_request
from tests.document_reads_support import read_receipt
from tests.ingestion import whatsapp_cases as cases
from tests.ingestion.whatsapp_link_support import SYNTHETIC_TAX_ID, prepare_phone_business
from tests.ingestion.whatsapp_support import ALICE_PHONE, RECEIPT_PNG, Media, encode
from tests.test_financial_accounts_postgres import DSN
from tests.test_whatsapp_receipt_read_postgres import Extractor as ReceiptExtractor
from tests.test_whatsapp_webhook_postgres import Webhook, actions, users, webhook

__all__ = ["actions", "users", "webhook"]


class Extractor(StubPreparation):
    def __init__(self) -> None:
        self.calls = 0
        self.fail = False
        self.merchant: str | None = "Ferretería Ochoa"

    async def extract(self, **kwargs: Any) -> ExtractionBatch:
        await start_request(kwargs)
        self.calls += 1
        if self.fail:
            raise RuntimeError("provider down")
        return ExtractionBatch(
            candidates=(
                ImportCandidate(
                    source=SourceRef(
                        source="statement",
                        connection_id=kwargs["connection_id"],
                        external_id="document:p1:r1",
                        observed_at=kwargs["observed_at"],
                    ),
                    evidence="transaction",
                    amount="850.00",
                    merchant=self.merchant,
                    currency="DOP",
                    direction="outflow",
                ),
            )
        )


async def _world(*, on: bool) -> tuple[cases.World, Extractor, Callable[[bool], None]]:
    """The world, the provider stand-in and the owner's setting switch."""

    clock = cases.Clock()
    connections = InMemoryConnectionRepository()
    sink = Mock()
    sink.submit.return_value = SubmitResult(1, 0, 0)
    hub = IngestionHub(connections, box=None, sink=sink, clock=clock)
    extractor = Extractor()
    documents = DocumentsService(hub, InMemoryDocumentStore(connections), extractor)
    setting = reading_setting()
    documents.business_receipt_consent = setting
    access = InMemoryAccessStore()
    senders = SenderBusinesses(access, lambda _: SYNTHETIC_TAX_ID, lambda g: setting.status(g.space_id, g.owner_id))
    spaces, store = InMemorySpaceStore(), InMemoryWhatsAppStore(connections, access, senders.eligible_businesses)
    world = cases.build_world(
        documents=documents,
        store=store,
        clock=clock,
        alice=str(uuid4()),
        bob=str(uuid4()),
        spaces=spaces,
        access=access,
    )

    def turn(enabled: bool) -> None:
        turn_reading(setting, world.business(world.alice).space_id, world.alice, enabled)

    turn(True)
    await world.link(world.alice, ALICE_PHONE)
    if not on:
        turn(False)
    return world, extractor, turn


async def _deliver(world: cases.World, message_id: str) -> str:
    world.graph.media["700000000000201"] = Media(RECEIPT_PNG, "image/png")
    await world.deliver(cases.image("700000000000201", message_id))
    return world.record(message_id).connection_id


async def _send(world: cases.World, message_id: str) -> str:
    """Deliver a receipt, then let the document worker take its attempt."""
    connection_id = await _deliver(world, message_id)
    await read_receipt(world.documents, world.alice, connection_id)
    return connection_id


def _status(world: cases.World, connection_id: str) -> str:
    return world.documents.get(
        user_id=world.alice,
        connection_id=connection_id,
        scope=world.documents.hub.connections.get_any_scope(
            user_id=world.alice, connection_id=connection_id
        ).scope,
    ).status


@pytest.mark.asyncio
async def test_finishing_the_read_sends_no_per_file_reply() -> None:
    world, extractor, _ = await _world(on=True)
    connection_id = await _deliver(world, "wamid.READ-ON")
    assert _status(world, connection_id) == "queued"
    assert extractor.calls == 0
    replies = world.transport.bodies()
    assert len(replies) == 1
    assert world.transport.read_ids() == ["wamid.READ-ON"]
    await read_receipt(world.documents, world.alice, connection_id)
    assert _status(world, connection_id) == "review_ready"
    assert extractor.calls == 1
    assert world.transport.bodies() == replies


@pytest.mark.asyncio
async def test_with_the_switch_off_the_receipt_waits_unread_and_no_follow_up() -> None:
    world, extractor, _ = await _world(on=False)
    connection_id = await _deliver(world, "wamid.READ-OFF")
    assert _status(world, connection_id) == "saved"
    assert extractor.calls == 0
    assert len(world.transport.bodies()) == 1
    assert world.transport.read_ids() == ["wamid.READ-OFF"]


@pytest.mark.asyncio
async def test_same_bytes_resent_in_a_new_message_keep_one_receipt_and_one_read() -> None:
    world, extractor, _ = await _world(on=True)
    connection_id = await _deliver(world, "wamid.READ-FIRST")
    await world.deliver(cases.image("700000000000201", "wamid.READ-RESENT"))
    await world.deliver(cases.image("700000000000201", "wamid.READ-RESENT"))
    assert extractor.calls == 0
    await read_receipt(world.documents, world.alice, connection_id)
    assert world.captures(world.alice) == [connection_id]
    assert world.captures(world.bob) == []
    assert extractor.calls == 1
    assert _status(world, connection_id) == "review_ready"
    assert world.record("wamid.READ-RESENT").connection_id == connection_id
    assert world.transport.read_ids() == ["wamid.READ-FIRST"]
    assert len(world.transport.bodies()) == 1


@pytest.mark.asyncio
async def test_with_outbound_off_the_receipt_is_read_and_nothing_is_sent() -> None:
    world, extractor, _ = await _world(on=True)
    sent_before = len(world.transport.sent)
    world.intake.send_enabled = lambda: False
    world.graph.media["700000000000201"] = Media(RECEIPT_PNG, "image/png")
    await world.deliver(cases.image("700000000000201", "wamid.READ-QUIET"))
    [connection_id] = world.captures(world.alice)
    await read_receipt(world.documents, world.alice, connection_id)
    assert _status(world, connection_id) == "review_ready"
    assert len(world.transport.sent) == sent_before


@pytest.mark.asyncio
async def test_prepare_from_the_web_with_the_switch_off_is_refused_not_queued() -> None:
    world, extractor, turn = await _world(on=True)
    connection_id = await _deliver(world, "wamid.READ-WEB")
    turn(False)
    await read_receipt(world.documents, world.alice, connection_id)
    scope = world.business(world.alice)
    with pytest.raises(DocumentServiceError) as refused:
        world.documents.queue(
            user_id=world.alice, connection_id=connection_id, consent=True, scope=scope
        )
    assert refused.value.code == "business_receipt_reading_off"
    assert _status(world, connection_id) == "saved"
    assert extractor.calls == 0


@pytest.mark.asyncio
async def test_a_switch_turned_off_while_the_source_is_read_stops_before_the_provider() -> (
    None
):
    world, extractor, turn = await _world(on=True)
    store = world.documents.store
    source = store.source

    def revoke_while_reading(**kwargs: Any) -> bytes | None:
        turn(False)
        return source(**kwargs)

    store.source = revoke_while_reading
    connection_id = await _send(world, "wamid.READ-LATE")
    assert extractor.calls == 0
    assert _status(world, connection_id) == "saved"
    assert len(world.transport.bodies()) == 1
    assert world.transport.read_ids() == ["wamid.READ-LATE"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("party", "printed", "matches"),
    [
        pytest.param("buyer_rnc", "RNC: {rnc}", True, id="labeled-buyer"),
        pytest.param("buyer_rnc", "{rnc}", True, id="bare-buyer"),
        pytest.param("rnc", "RNC: {rnc}", True, id="labeled-issuer"),
        pytest.param("buyer_rnc", "RNC: no legible", False, id="no-clean-rnc"),
    ],
)
async def test_held_file_routes_by_the_tax_id_as_printed(
    faker: Faker, monkeypatch: pytest.MonkeyPatch, party: str, printed: str, matches: bool
) -> None:
    world, _, _ = await _world(on=True)
    [target] = world.store.eligible_businesses(world.alice)
    other = replace(target, space_id=str(faker.uuid4()), grant_id=str(faker.uuid4()))
    target_rnc, other_rnc = faker.numerify("1########"), faker.numerify("2########")
    senders = Mock(spec=SenderBusinesses)
    senders.eligible_businesses.return_value = (target, other)
    monkeypatch.setattr(
        "argus.domain.ingestion.whatsapp.senders.postgres_senders", lambda db: senders
    )
    db = Mock()
    db.execute.return_value.fetchall.return_value = [
        (target.space_id, target_rnc),
        (other.space_id, other_rnc),
    ]
    row = HeldFile(
        id=str(faker.uuid4()),
        user_id=world.alice,
        sender_link_id=str(faker.uuid4()),
        provider_message_key=faker.binary(length=32),
        connection_id=str(faker.uuid4()),
        reason="no_match",
        held_at=world.clock.now,
    )
    batch = ExtractionBatch(
        candidates=(),
        receipt=ReceiptDetails.model_validate(
            {"total": "100.00", "currency": "DOP", party: printed.format(rnc=target_rnc)}
        ),
        readable=True,
        complete=True,
    )
    outcome = Mock()
    adopt = Mock(return_value=(outcome, None))
    monkeypatch.setattr(world.documents, "_adopt_locked", adopt)

    files = Mock()
    monkeypatch.setattr(
        "argus.domain.ingestion.documents.service.PostgresHeldFiles", lambda store: files
    )

    result = world.documents._route_held(db, row, batch, new_delivery=False)

    if matches:
        assert result == (target.space_id, outcome)
        adopt.assert_called_once_with(db, row, target)
        files.finish.assert_not_called()
    else:
        assert result is None
        adopt.assert_not_called()
        files.finish.assert_called_once_with(
            db, world.alice, row.connection_id, "no_buyer_rnc", world.clock.now
        )


def _legacy_link(webhook: Webhook, faker: Faker) -> None:
    """Replace the fixture's current link with the pre-consent row shape."""
    old = webhook.store.destination_link(destination_owner_id=webhook.owner)
    assert old is not None
    link_id = str(faker.uuid4())
    with webhook.pool.connection() as db:
        db.execute(
            "update public.whatsapp_sender_links set status='revoked', revoked_at=now() where id=%s",
            (old.id,),
        )
        db.execute(
            "insert into public.whatsapp_sender_links"
            " (id,destination_owner_id,wa_id_hash,last4,reply_language,status,linked_at)"
            " select %s,destination_owner_id,wa_id_hash,last4,reply_language,'active',linked_at"
            " from public.whatsapp_sender_links where id=%s",
            (link_id, old.id),
        )


class BuyerExtractor(ReceiptExtractor):
    def __init__(self, buyer_rnc: str) -> None:
        super().__init__()
        self.buyer_rnc = buyer_rnc

    async def extract(self, **kwargs: Any) -> ExtractionBatch:
        batch = await super().extract(**kwargs)
        return batch.model_copy(
            update={"receipt": batch.receipt.model_copy(update={"buyer_rnc": self.buyer_rnc})}
        )


async def _post_one_file(webhook: Webhook, faker: Faker) -> None:
    media_id = faker.numerify("7##############")
    webhook.graph.media[media_id] = Media(RECEIPT_PNG, "image/png")
    raw = encode(cases.image(media_id, f"wamid.{faker.uuid4()}"), webhook.clock.now)
    response = await webhook.post(raw)
    assert response.status_code == 200, response.text


@pytest.mark.owner_acts
@pytest.mark.skipif(not DSN, reason="Disposable database required")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("since_linking", "buyer_print"),
    [
        ("no_consent_row", "{rnc}"),
        ("revoked_row", "{rnc}"),
        ("new_notice", "{rnc}"),
        ("new_model", "{rnc}"),
        pytest.param("new_notice", "RNC: {rnc}", id="labeled-buyer"),
    ],
)
async def test_a_linked_phone_is_read_and_routed_by_rnc(
    webhook: Webhook,
    faker: Faker,
    monkeypatch: pytest.MonkeyPatch,
    since_linking: str,
    buyer_print: str,
) -> None:
    extra, _ = PostgresSpaceStore(webhook.pool).create_additional(
        webhook.owner, faker.company(), "DO", str(faker.uuid4())
    )
    prepare_phone_business(webhook.pool, extra.id, webhook.owner)
    assert len(webhook.store.eligible_businesses(webhook.owner)) == 2
    if since_linking == "no_consent_row":
        _legacy_link(webhook, faker)
    elif since_linking == "revoked_row":
        with webhook.pool.connection() as db:
            db.execute(
                "update public.business_whatsapp_ai_consents"
                " set revoked_at=clock_timestamp(),revoked_by=owner_id where owner_id=%s",
                (webhook.owner,),
            )
    elif since_linking == "new_notice":
        monkeypatch.setitem(LINK_DISCLOSURES, "es-419", faker.sentence())
    else:
        model = faker.word()
        monkeypatch.setattr(
            "argus.domain.ingestion.whatsapp.receipt_consent.receipt_provider_route",
            lambda: {"gateway": "openrouter", "interpretation": [{"model": model}], "reply": []},
        )
    with webhook.pool.connection() as db:
        [buyer_rnc] = db.execute(
            "select business_rnc from public.spaces where id=%s", (extra.id,)
        ).fetchone()
    extractor = BuyerExtractor(buyer_print.format(rnc=buyer_rnc))
    monkeypatch.setattr(webhook.documents, "extractor", extractor)
    webhook.clock.now = datetime.now(timezone.utc)

    await _post_one_file(webhook, faker)
    [held] = held_files(webhook.documents.store).list_for_user(webhook.owner)
    [(_, _, job, _)] = webhook.drafts()
    assert job is not None
    await read_receipt(webhook.documents, webhook.owner, held.connection_id)

    [held] = held_files(webhook.documents.store).list_for_user(webhook.owner)
    assert (held.state, held.assigned_space_id) == ("assigned", extra.id)
    assert extractor.calls == 1


@pytest.mark.owner_acts
@pytest.mark.skipif(not DSN, reason="Disposable database required")
@pytest.mark.asyncio
async def test_a_linked_phone_with_no_eligible_business_keeps_the_file_unread(
    webhook: Webhook, faker: Faker, monkeypatch: pytest.MonkeyPatch
) -> None:
    _legacy_link(webhook, faker)
    [grant] = webhook.store.eligible_businesses(webhook.owner)
    turn_reading(reading_setting(webhook.pool), grant.space_id, grant.owner_id, False)
    assert webhook.store.eligible_businesses(webhook.owner) == ()
    extractor = ReceiptExtractor()
    monkeypatch.setattr(webhook.documents, "extractor", extractor)

    await _post_one_file(webhook, faker)

    [held] = held_files(webhook.documents.store).list_for_user(webhook.owner)
    assert (held.state, held.reason) == ("held", "no_eligible_business")
    [(_, draft, job, _)] = webhook.drafts()
    assert (draft["status"], job) == ("saved", None)
    assert extractor.calls == 0
