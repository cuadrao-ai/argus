"""Reaction state, ordering and leases on disposable Postgres."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from argus.domain.business.spaces import PostgresSpaceStore
from argus.domain.ingestion.documents.models import DocumentExtractionError
from argus.domain.ingestion.whatsapp import document_step
from argus.domain.ingestion.whatsapp.held import held_files
from argus.domain.ingestion.whatsapp.reactions import FileReactions, PostgresReactions
from argus.domain.ingestion.whatsapp.replies import ReplyFailed
from faker import Faker

from tests.business_reading_support import turn_reading
from tests.document_extractor_support import start_request
from tests.document_reads_support import read_receipt
from tests.ingestion import whatsapp_cases as cases
from tests.ingestion.test_whatsapp_grouped_scheduling import _configure_replies
from tests.ingestion.whatsapp_link_support import prepare_phone_business
from tests.ingestion.whatsapp_support import (
    ALICE_PHONE,
    RECEIPT_PNG,
    Media,
    RecordingTransport,
    fixture,
)
from tests.test_whatsapp_intake_postgres import _worker
from tests.test_whatsapp_receipt_read_postgres import (
    _rig,
    _route,
    actions,
    pytestmark,
    users,
)
from workflows.read_resume import ReadResume

__all__ = ["_route", "actions", "pytestmark", "users"]

fake = Faker()


@pytest.fixture
def reads_finish_inside_the_request() -> None:
    """Each test takes the queued attempt after capture."""


def _reactions(world: cases.World) -> FileReactions:
    return FileReactions(
        ledger=world.store.reactions,
        codec=world.intake.reply_codec,
        transport=world.transport,
        clock=world.clock,
        enabled=lambda: True,
    )


def _kept(world: cases.World, message_id: str) -> tuple[str | None, bool]:
    """The reaction WhatsApp accepted, and whether any reaction state is still kept."""
    with world.documents.business_actions.authority.pool.connection() as db:
        shown, kept = db.execute(
            "select reaction,(reaction_envelope is not null or reaction_window_ends_at"
            " is not null or reaction_due_at is not null or reaction_lease_until is not null)"
            " from public.whatsapp_inbound_messages where provider_message_key=%s",
            (world.keys.message(message_id),),
        ).fetchone()
    return shown, kept


async def _pass(world: cases.World) -> None:
    """One worker pass, a minute after the last."""
    world.clock.now += timedelta(minutes=1)
    await _reactions(world).run_due()


async def _send(
    world: cases.World, message_id: str, mime: str = "image/png", content: bytes = RECEIPT_PNG
) -> dict:
    media_id = str(fake.random_number(digits=15, fix_len=True))
    world.graph.media[media_id] = Media(content, mime)
    body = fixture(
        "image_message.json",
        id=message_id,
        sender=ALICE_PHONE,
        image={"mime_type": mime, "id": media_id, "filename": "factura.gif"}
        if mime == "image/gif"
        else {"mime_type": mime, "id": media_id},
    )
    await world.deliver(body)
    return body


async def _saved(world: cases.World) -> tuple[str, str]:
    await world.link(world.alice, ALICE_PHONE)
    world.transport.sent.clear()
    message_id = f"wamid.{fake.uuid4()}"
    await _send(world, message_id)
    return message_id, world.record(message_id).connection_id


def _business_rnc(world: cases.World) -> str:
    with world.documents.business_actions.authority.pool.connection() as db:
        return db.execute(
            "select business_rnc from public.spaces where id=%s",
            (world.business(world.alice).space_id,),
        ).fetchone()[0]


def _business_name(world: cases.World, connection_id: str) -> str:
    with world.documents.business_actions.authority.pool.connection() as db:
        return db.execute(
            "select s.name from public.spaces s join public.financial_source_connections c"
            " on c.owner_space_id=s.id where c.id=%s",
            (connection_id,),
        ).fetchone()[0]


@pytest.mark.asyncio
async def test_a_saved_file_shows_eyes_then_check_once_its_read_finishes(actions, users):  # noqa: ANN001
    world, extractor = _rig(actions, users)
    message_id, connection_id = await _saved(world)
    assert [payload.get("status") or payload["type"] for payload in world.transport.sent] == [
        "read",
        "reaction",
    ]
    assert world.transport.reactions() == [(message_id, "👀")]

    await _pass(world)
    assert world.transport.reactions() == [(message_id, "👀")]

    assert await read_receipt(world.documents, world.alice, connection_id) == "prepared"
    await _reactions(world).run_due()
    assert world.transport.reactions() == [(message_id, "👀"), (message_id, "✅")]
    assert _kept(world, message_id) == ("✅", False)
    await _pass(world)
    assert world.transport.reactions() == [(message_id, "👀"), (message_id, "✅")]
    assert extractor.calls == 1



@pytest.mark.asyncio
async def test_routing_during_the_reaction_lease_is_sent_once_in_order(actions, users):
    world, _ = _rig(actions, users)
    message_id = await _saved_quietly(world)
    connection_id = world.record(message_id).connection_id
    started, release = asyncio.Event(), asyncio.Event()
    send = world.transport.send

    async def stall_pending(payload):
        if payload["reaction"]["emoji"] == "👀":
            started.set()
            await release.wait()
        await send(payload)

    world.transport.send = stall_pending
    world.clock.now += timedelta(minutes=1)
    runner = _reactions(world)
    first = asyncio.create_task(runner.run_due())
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        assert await read_receipt(world.documents, world.alice, connection_id) == "prepared"
        await runner.run_due()
        assert world.transport.reactions() == []
    finally:
        release.set()
        await first
    assert world.transport.reactions() == [(message_id, "👀")]
    await runner.run_due()
    assert world.transport.reactions() == [(message_id, "👀"), (message_id, "✅")]


@pytest.mark.asyncio
async def test_a_file_that_could_not_be_read_gets_pin(actions, users, monkeypatch):  # noqa: ANN001
    world, extractor = _rig(actions, users)

    async def encrypted(**kwargs: Any):  # noqa: ANN202
        await start_request(kwargs)
        raise DocumentExtractionError("encrypted_document")

    monkeypatch.setattr(extractor, "extract", encrypted)
    message_id, connection_id = await _saved(world)
    await read_receipt(world.documents, world.alice, connection_id)
    assert world.documents.store.draft(
        user_id=world.alice, connection_id=connection_id
    ).error_code == "encrypted_document"
    await _pass(world)
    assert world.transport.reactions() == [(message_id, "👀"), (message_id, "📌")]


@pytest.mark.asyncio
async def test_a_business_that_does_not_read_receipts_gets_pin_right_after_save(actions, users):  # noqa: ANN001
    world, extractor = _rig(actions, users)
    await world.link(world.alice, ALICE_PHONE)
    turn_reading(
        world.documents.business_receipt_consent,
        str(actions[1].actor.space_id),
        world.alice,
        False,
    )
    world.transport.sent.clear()
    message_id = f"wamid.{fake.uuid4()}"
    await _send(world, message_id)
    # A Business that does not read is not a destination: the file waits unread.
    [held] = held_files(world.documents.store).list_for_user(world.alice)
    assert (held.provider_message_key, held.reason) == (
        world.keys.message(message_id),
        "no_eligible_business",
    )
    assert world.transport.read_ids() == [message_id]
    assert world.transport.reactions() == [(message_id, "📌")]
    await _pass(world)
    assert world.transport.reactions() == [(message_id, "📌")]
    assert extractor.calls == 0


@pytest.mark.asyncio
async def test_pin_shows_while_the_read_limit_holds_the_read(actions, users, monkeypatch):  # noqa: ANN001
    world, extractor = _rig(actions, users)
    # A WhatsApp read counts for its sender until the file lands. This first
    # read names no Business, so it keeps the sender's one read of the day.
    extractor.buyer_rnc = None
    monkeypatch.setenv("CUADRAO_WHATSAPP_HELD_READS_PER_DAY", "1")
    spent, spent_file = await _saved(world)
    assert await read_receipt(world.documents, world.alice, spent_file) == "prepared"
    extractor.buyer_rnc = _business_rnc(world)
    message_id = f"wamid.{fake.uuid4()}"
    await _send(world, message_id, content=RECEIPT_PNG + b"waits")
    connection_id = world.record(message_id).connection_id
    assert (
        await read_receipt(world.documents, world.alice, connection_id)
        == "whatsapp_held_read_budget_day"
    )
    for _ in range(12):
        await _pass(world)
    assert sorted(world.transport.reactions()) == sorted([(spent, "👀"), (message_id, "👀"), (spent, "📌"), (message_id, "📌")])

    tomorrow = world.documents.hub.clock() + timedelta(days=1)
    assert (await asyncio.to_thread(ReadResume(world.documents).run, tomorrow))[
        "requeued"
    ] == 1
    monkeypatch.setenv("CUADRAO_WHATSAPP_HELD_READS_PER_DAY", "2")
    assert await read_receipt(world.documents, world.alice, connection_id) == "prepared"
    world.clock.now += timedelta(minutes=10)
    await _pass(world)
    assert world.transport.reactions()[4:] == [(message_id, "✅")]
    assert extractor.calls == 2


@pytest.mark.asyncio
async def test_a_file_we_did_not_save_gets_no_reaction(actions, users):  # noqa: ANN001
    world, _ = _rig(actions, users)
    await world.link(world.alice, ALICE_PHONE)
    world.transport.sent.clear()
    message_id = f"wamid.{fake.uuid4()}"
    await _send(world, message_id, "image/gif")
    assert world.record(message_id).status == "rejected"
    await _pass(world)
    world.clock.now += timedelta(minutes=2)
    assert await _worker(world).run_once()
    assert world.transport.reactions() == []
    assert world.transport.read_ids() == []
    assert world.transport.bodies() == [
        "Disculpa, no pudimos recibir este archivo.\n"
        "• factura.gif\n"
        "Envíalo como foto o PDF."
    ]


@pytest.mark.asyncio
async def test_a_redelivered_file_gets_its_reaction_once(actions, users):  # noqa: ANN001
    world, _ = _rig(actions, users)
    await world.link(world.alice, ALICE_PHONE)
    world.transport.sent.clear()
    message_id = f"wamid.{fake.uuid4()}"
    body = await _send(world, message_id)
    assert world.transport.reactions() == [(message_id, "👀")]
    await world.deliver(body)
    await _pass(world)
    assert world.transport.reactions() == [(message_id, "👀")]
    assert world.transport.read_ids() == [message_id]


@pytest.mark.asyncio
async def test_the_summary_reply_is_the_same_with_reactions(actions, users):  # noqa: ANN001
    world, _ = _rig(actions, users)
    message_id, connection_id = await _saved(world)
    await read_receipt(world.documents, world.alice, connection_id)
    await _pass(world)
    world.clock.now += timedelta(minutes=2)
    assert await _worker(world).run_once()
    [summary] = [payload for payload in world.transport.sent if payload.get("type") == "text"]
    assert summary["context"] == {"message_id": message_id}
    landed = world.record(message_id).connection_id
    assert summary["text"]["body"] == (
        "Recibimos tu factura, gracias.\n\n✅  Ya está en la Bandeja:\n"
        f"• {_business_name(world, landed)}: 1"
    )
    assert world.transport.reactions() == [(message_id, "👀"), (message_id, "✅")]


@pytest.mark.asyncio
async def test_the_document_worker_upkeep_sends_check(actions, users, monkeypatch):  # noqa: ANN001
    suffix = uuid4()
    monkeypatch.setattr(cases, "uuid4", lambda: suffix)
    world, _ = _rig(actions, users)
    message_id, connection_id = await _saved(world)
    await read_receipt(world.documents, world.alice, connection_id)
    sent = _configure_replies(monkeypatch, suffix)
    upkeep = document_step.FailureReplyUpkeep(
        world.store.reply_groups, clock=world.clock, reactions=world.store.reactions
    )
    world.clock.now += timedelta(minutes=1)
    await asyncio.to_thread(upkeep.send_due)
    assert [message["reaction"] for message in sent if message["type"] == "reaction"] == [
        {"message_id": message_id, "emoji": "✅"}
    ]


def _second_business(world: cases.World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two Businesses take the sender's files, so a file waits in Archivos sin negocio."""
    for key, value in {
        "INTAKE_ENABLED": "true",
        "VERIFY_TOKEN": "fake",
        "APP_SECRET": "fake",
        "ACCESS_TOKEN": "fake",
        "SENDER_KEY": "fake",
        "NUMBER_ID": "1234",
    }.items():
        monkeypatch.setenv("CUADRAO_WHATSAPP_" + key, value)
    from tests.ingestion.whatsapp_support import ENV

    monkeypatch.setenv("CUADRAO_INGESTION_SECRET_KEY", ENV["ARGUS_INGESTION_SECRET_KEY"])
    pool = world.documents.business_actions.authority.pool
    space, _ = PostgresSpaceStore(pool).create_additional(
        world.alice, fake.company(), "DO", str(uuid4())
    )
    prepare_phone_business(pool, space.id, world.alice)


@pytest.mark.asyncio
async def test_a_held_file_shows_eyes_until_its_read_settles(actions, users, monkeypatch):  # noqa: ANN001
    world, extractor = _rig(actions, users)
    _second_business(world, monkeypatch)
    message_id, connection_id = await _saved(world)
    [held] = held_files(world.documents.store).list_for_user(world.alice)
    assert held.connection_id == connection_id
    assert world.transport.reactions() == [(message_id, "👀")]
    await _pass(world)
    assert world.transport.reactions() == [(message_id, "👀")]

    assert await read_receipt(world.documents, world.alice, connection_id) == "prepared"
    await _pass(world)
    assert world.transport.reactions() == [(message_id, "👀"), (message_id, "✅")]
    assert extractor.calls == 1


@pytest.mark.asyncio
async def test_a_held_file_the_daily_cap_refuses_gets_pin(actions, users, monkeypatch):  # noqa: ANN001
    world, extractor = _rig(actions, users)
    extractor.buyer_rnc = None
    _second_business(world, monkeypatch)
    monkeypatch.setenv("CUADRAO_WHATSAPP_HELD_READS_PER_DAY", "1")
    first, first_file = await _saved(world)
    second = f"wamid.{fake.uuid4()}"
    await _send(world, second, content=RECEIPT_PNG + b"second")
    second_file = world.record(second).connection_id
    assert await read_receipt(world.documents, world.alice, first_file) == "prepared"
    assert (
        await read_receipt(world.documents, world.alice, second_file)
        == "whatsapp_held_read_budget_day"
    )
    await _pass(world)
    assert sorted(world.transport.reactions()) == sorted([(first, "👀"), (second, "👀"), (first, "📌"), (second, "📌")])
    assert extractor.calls == 1


async def _saved_quietly(world: cases.World) -> str:
    """A file saved while outbound is off: kept for a reaction, none sent yet."""
    await world.link(world.alice, ALICE_PHONE)
    world.intake.send_enabled = lambda: False
    message_id = f"wamid.{fake.uuid4()}"
    await _send(world, message_id)
    world.intake.send_enabled = lambda: True
    assert world.transport.reactions() == []
    return message_id


@pytest.mark.asyncio
async def test_a_file_saved_while_outbound_was_off_gets_its_reaction_once_it_is_on(actions, users):  # noqa: ANN001
    world, _ = _rig(actions, users)
    message_id = await _saved_quietly(world)
    await _pass(world)
    assert world.transport.reactions() == [(message_id, "👀")]


@pytest.mark.asyncio
async def test_a_sender_whose_claim_lapsed_never_sends_over_a_newer_reaction(
    actions, users, monkeypatch,
):  # noqa: ANN001
    world, _ = _rig(actions, users)
    message_id = await _saved_quietly(world)
    key = world.keys.message(message_id)
    connection_id = world.record(message_id).connection_id
    stalled, resume = asyncio.Event(), asyncio.Event()
    first_ledger = PostgresReactions(world.documents.business_actions.authority.pool)
    claim = first_ledger.claim
    loop = asyncio.get_running_loop()

    def slow_claim(message_key, *, now):
        result = claim(message_key, now=now)
        loop.call_soon_threadsafe(stalled.set)
        asyncio.run_coroutine_threadsafe(resume.wait(), loop).result(timeout=5)
        return result

    monkeypatch.setattr(first_ledger, "claim", slow_claim)
    late = RecordingTransport()
    first = FileReactions(
        ledger=first_ledger,
        codec=world.intake.reply_codec,
        transport=late,
        clock=world.clock,
        enabled=lambda: True,
    )
    holder = asyncio.create_task(first.react(key))
    try:
        await asyncio.wait_for(stalled.wait(), timeout=3)
        assert await read_receipt(world.documents, world.alice, connection_id) == "prepared"
        world.clock.now += timedelta(seconds=61)
        await _reactions(world).react(key)
    finally:
        resume.set()
        await holder
    assert world.transport.reactions() == [(message_id, "✅")]
    assert late.sent == []
    assert _kept(world, message_id) == ("✅", False)


@pytest.mark.asyncio
async def test_reaction_state_is_erased_when_the_window_ends(actions, users):  # noqa: ANN001
    world, _ = _rig(actions, users)
    message_id, _ = await _saved(world)
    world.clock.now += timedelta(hours=24)
    await _pass(world)
    assert world.transport.reactions() == [(message_id, "👀")]
    assert _kept(world, message_id) == ("👀", False)


@pytest.mark.asyncio
async def test_reaction_state_is_erased_when_the_sender_link_ends(actions, users):  # noqa: ANN001
    world, _ = _rig(actions, users)
    message_id, connection_id = await _saved(world)
    world.store.revoke(destination_owner_id=world.alice, now=world.clock.now)
    world.store.reactions.expire(now=world.clock.now)
    assert _kept(world, message_id) == ("👀", False)
    await read_receipt(world.documents, world.alice, connection_id)
    await _pass(world)
    assert world.transport.reactions() == [(message_id, "👀")]


@pytest.mark.asyncio
async def test_reaction_state_is_erased_with_the_erased_sender(actions, users):  # noqa: ANN001
    world, _ = _rig(actions, users)
    message_id, _ = await _saved(world)
    link = world.record(message_id).sender_link_id
    pool = world.documents.business_actions.authority.pool
    with pool.connection() as db, db.transaction():
        # What account erasure does to a receipt another member can still open.
        db.execute(
            "update public.whatsapp_sender_links set destination_owner_id=null,wa_id_hash=null,"
            "status='revoked',linked_at=null,revoked_at=now(),reply_language=null where id=%s",
            (link,),
        )
        db.execute(
            "update public.whatsapp_inbound_messages set destination_owner_id=null,"
            "sender_hash=null where sender_link_id=%s",
            (link,),
        )
    assert _kept(world, message_id) == ("👀", False)


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["100", "131008", "131009", "131051"])
async def test_a_reaction_whatsapp_refuses_is_not_retried(actions, users, code):  # noqa: ANN001
    world, _ = _rig(actions, users)
    message_id = await _saved_quietly(world)

    async def refuse(payload: dict) -> None:
        refused.append(payload)
        raise ReplyFailed(f"400:{code}", graph_code=code)

    refused: list[dict] = []
    world.transport.send = refuse
    await _pass(world)
    await _pass(world)
    assert len(refused) == 1
    assert _kept(world, message_id) == (None, False)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        ReplyFailed("400:130429", graph_code="130429"),
        ReplyFailed("400:131056", graph_code="131056"),
        ReplyFailed("500:131000", graph_code="131000"),
        ReplyFailed("transport", outcome_unknown=True),
    ],
    ids=["throughput", "pair_rate", "unknown", "transport"],
)
async def test_a_reaction_that_fails_for_now_is_sent_on_a_later_pass(actions, users, failure):  # noqa: ANN001
    world, _ = _rig(actions, users)
    message_id = await _saved_quietly(world)
    deliver = world.transport.send
    attempts: list[dict] = []

    async def fail_once(payload: dict) -> None:
        attempts.append(payload)
        if len(attempts) == 1:
            raise failure
        await deliver(payload)

    world.transport.send = fail_once
    await _pass(world)
    assert world.transport.reactions() == []
    await _pass(world)
    assert world.transport.reactions() == [(message_id, "👀")]
    assert len(attempts) == 2


@pytest.mark.asyncio
async def test_a_pass_claims_nothing_once_its_share_is_spent(actions, users):  # noqa: ANN001
    world, _ = _rig(actions, users)
    message_id = await _saved_quietly(world)
    world.clock.now += timedelta(minutes=1)
    await _reactions(world).run_due(until=asyncio.get_running_loop().time())
    assert world.transport.reactions() == []
    await _reactions(world).run_due()
    assert world.transport.reactions() == [(message_id, "👀")]


@pytest.mark.asyncio
async def test_release_cannot_miss_a_state_commit_which_is_still_in_flight(actions, users):
    world, _ = _rig(actions, users)
    message_id = await _saved_quietly(world)
    key = world.keys.message(message_id)
    connection_id = world.record(message_id).connection_id
    ledger = world.store.reactions
    claim = ledger.claim(key, now=world.clock.now)
    assert claim is not None
    files = held_files(world.documents.store)
    with world.store._pool.connection() as db, db.transaction():
        files.set_reason(db, world.alice, connection_id, "no_match", world.clock.now)
        releasing = asyncio.create_task(
            asyncio.to_thread(ledger.release, claim, shown="👀", due_at=claim.window_ends_at)
        )
        # Without serialization the release can finish against the old state.
        await asyncio.wait({releasing}, timeout=0.15)
    await asyncio.wait_for(releasing, timeout=3)
    assert ledger.due(now=world.clock.now, limit=5) == [key]
    await _reactions(world).run_due()
    assert world.transport.reactions() == [(message_id, "📌")]
