"""The reply and reactions follow the persisted WhatsApp state on Postgres."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import psycopg
import pytest
from argus.api.documents import dispatch_preparation
from argus.domain.ingestion.documents.wake import CHANNEL
from argus.domain.ingestion.whatsapp.held import held_files
from argus.domain.ingestion.whatsapp.landing import land_owed
from argus.domain.ingestion.whatsapp.replies import ReplyFailed
from argus.domain.owner_scope import BusinessSpace

from tests.document_reads_support import read_receipt
from tests.ingestion.whatsapp_support import RECEIPT_PNG
from tests.tax_id_support import business_rnc
from tests.test_financial_accounts_postgres import DSN
from tests.test_whatsapp_intake_postgres import _worker
from tests.test_whatsapp_reactions_postgres import (
    _kept,
    _reactions,
    _saved,
    _second_business,
    _send,
)
from tests.test_whatsapp_receipt_read_postgres import (
    _rig,
    _route,
    actions,
    pytestmark,
    reads_finish_inside_the_request,
    users,
)
from workflows.held_recheck import HeldRecheck

__all__ = ["_route", "actions", "pytestmark", "reads_finish_inside_the_request", "users"]


@pytest.mark.asyncio
@pytest.mark.parametrize("recheck", (False, True))
async def test_a_held_file_gets_pin_then_check_as_soon_as_it_is_assigned(
    actions, users, monkeypatch, recheck,
):
    world, extractor = _rig(actions, users)
    _second_business(world, monkeypatch)
    buyer = business_rnc()
    extractor.buyer_rnc = buyer
    message_id, connection_id = await _saved(world)
    key = world.keys.message(message_id)

    with psycopg.connect(DSN, autocommit=True) as listener:
        listener.execute(f"listen {CHANNEL}")
        assert await read_receipt(world.documents, world.alice, connection_id) == "prepared"
        notice = await asyncio.to_thread(lambda: list(listener.notifies(timeout=1, stop_after=1)))
    assert len(notice) == 1
    await _reactions(world).run_due()
    assert world.transport.reactions() == [(message_id, "👀"), (message_id, "📌")]

    [held] = held_files(world.documents.store).list_for_user(world.alice)
    assert (held.state, held.reason) == ("held", "no_match")
    space = world.business(world.alice).space_id
    if recheck:
        with world.store._pool.connection() as db:
            db.execute(
                "update public.spaces set business_rnc=%s,business_tax_id_type='rnc' where id=%s",
                (buyer, space),
            )
        assert (await asyncio.to_thread(HeldRecheck(world.documents).run))["placed"] == 1
    else:
        result = await asyncio.to_thread(
            world.documents.adopt, user_id=world.alice, held_id=held.id, business_id=space
        )
        assert result.status == "queued"
    target = world.store.inbound(key).connection_id
    tick = asyncio.get_running_loop()
    observed = []

    def on_reaction_due():
        async def send_and_observe():
            observed.append(world.transport.reactions()[:])
            await _reactions(world).run_due()

        asyncio.run_coroutine_threadsafe(send_and_observe(), tick).result(timeout=5)

    landings = await asyncio.to_thread(land_owed, world.documents, reaction_due=on_reaction_due)
    assert observed == [[(message_id, "👀"), (message_id, "📌")]]
    assert world.transport.reactions()[-1] == (message_id, "✅")
    assert _kept(world, message_id) == ("✅", False)
    assert recheck or target in landings

    world.clock.now += timedelta(minutes=1)
    attempt = world.store.reply_groups.claim(now=world.clock.now, limit=10)
    assert (
        attempt.outcomes.businesses[0][1], attempt.outcomes.held, attempt.outcomes.reading
    ) == (1, 0, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ("before_capture", "stale_custodian", "before_read", "after_unknown_eyes"))
async def test_exact_web_repeat_has_no_reaction_and_only_one_paid_read(
    actions, users, monkeypatch, when,
):
    world, extractor = _rig(actions, users)
    from tests.ingestion.whatsapp_support import ALICE_PHONE

    await world.link(world.alice, ALICE_PHONE)
    world.transport.sent.clear()
    content = RECEIPT_PNG + uuid4().bytes
    message_id = f"wamid.{uuid4()}"
    space = world.business(world.alice).space_id

    async def web_read():
        scope = BusinessSpace(space)
        documents = world.documents.for_sender(world.alice, scope)
        web = await documents.upload(
            user_id=world.alice,
            scope=scope,
            media_type="image/png",
            filename="synthetic.png",
            content=content,
        )
        await dispatch_preparation(documents, world.alice, web.connection_id, scope=scope)
        assert await read_receipt(world.documents, world.alice, web.connection_id) == "prepared"
        return web.connection_id

    if when in ("before_capture", "stale_custodian"):
        received_web = await web_read()
        if when == "stale_custodian":
            [grant] = world.store.eligible_businesses(world.alice)
            assert grant.owner_id == world.alice != world.bob
            # The capture grant was read before the custody move committed.
            stale = replace(grant, owner_id=world.bob)
            eligible = world.store.eligible_businesses

            def prior_grant(person):
                assert person == world.alice
                monkeypatch.setattr(world.store, "eligible_businesses", eligible)
                return (stale,)

            monkeypatch.setattr(world.store, "eligible_businesses", prior_grant)
    else:
        send = world.transport.send

        async def lose_eyes(payload):
            if payload.get("reaction", {}).get("emoji") == "👀":
                raise ReplyFailed("transport", outcome_unknown=True)
            await send(payload)

        if when == "after_unknown_eyes":
            world.transport.send = lose_eyes
    await _send(world, message_id, content=content)
    captured = world.record(message_id).connection_id
    if when in ("before_read", "after_unknown_eyes"):
        assert _kept(world, message_id) == (
            None if when == "after_unknown_eyes" else "👀", True
        )
        received_web = await web_read()
        assert await read_receipt(world.documents, world.alice, captured) == "prepared"

    await _reactions(world).run_due()
    last = world.record(message_id)
    assert last.connection_id == received_web
    assert _kept(world, message_id) == (None, False)
    expected = {
        "before_capture": [],
        "stale_custodian": [],
        "before_read": [(message_id, "👀"), (message_id, "")],
        "after_unknown_eyes": [(message_id, "")],
    }
    assert world.transport.reactions() == expected[when]
    assert extractor.calls == 1

    world.clock.now += timedelta(minutes=1)
    assert await _worker(world).run_once()
    assert world.transport.bodies() == ["Esta ya la teníamos, gracias. No se guardó dos veces."]
    await _reactions(world).run_due()
    assert world.transport.reactions() == expected[when]
