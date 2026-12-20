"""Repeat checks against saved reads, over a disposable local database."""

import asyncio
from uuid import uuid4

import pytest
from argus.domain.ingestion.whatsapp.reactions import file_state

from tests.document_reads_support import read_receipt
from tests.test_whatsapp_landing_postgres import adopt, records, upload_to_business

actions, users = adopt.actions, adopt.users
desk, sender, pool = adopt.desk, adopt.sender, adopt.held.pool
reads_finish_inside_the_request = adopt.reads_finish_inside_the_request
pytestmark = adopt.pytestmark
held = adopt.held


@pytest.mark.parametrize("namespace", [None, "attachment"])
def test_a_whatsapp_read_reuses_saved_web_bytes_without_charging(sender, namespace):
    content = b"%PDF-" + uuid4().bytes
    existing = upload_to_business(sender, content, namespace=namespace)
    assert existing.status == "queued"
    assert asyncio.run(
        read_receipt(sender.service, sender.custodian, existing.connection_id)
    ) == "prepared"
    assert adopt.counts(sender) == (1, 0)
    row = held.upload(sender, content=content)
    adopt.inbound(sender, row)

    assert file_state(sender.service, row.connection_id) == "working"
    assert held.read(sender, row) == "prepared"

    assert adopt.counts(sender) == (1, 0)
    assert records(sender) == sender.extractor.calls == 1
    assert file_state(sender.service, row.connection_id) == "done"
    with sender.pool.connection() as db:
        target, duplicate = db.execute(
            "select connection_id::text,capture_duplicate from public.whatsapp_inbound_messages"
            " where provider_message_key=%s",
            (row.provider_message_key,),
        ).fetchone()
    assert (target, duplicate) == (existing.connection_id, False)
    assert file_state(sender.service, target) == "done"


def test_a_saved_read_in_a_business_without_sender_access_is_not_reused(sender):
    from argus.domain.ingestion.documents.jobs import PreparationJobs

    from tests.ingestion.whatsapp_link_support import prepare_phone_business
    from tests.test_business_spaces_migration_postgres import owned_space

    content = b"%PDF-" + uuid4().bytes
    existing = upload_to_business(sender, content)
    assert asyncio.run(
        read_receipt(sender.service, sender.custodian, existing.connection_id)
    ) == "prepared"
    with sender.pool.connection() as db:
        db.execute(
            "update public.business_client_grants set revoked_at=now() where id=%s",
            (sender.grant,),
        )
        other = owned_space(db, sender.owner)
    prepare_phone_business(sender.pool, other, sender.owner)
    row = held.upload(sender, content=content)
    adopt.inbound(sender, row)
    PreparationJobs(sender.service).start(user_id=sender.owner, connection_id=row.connection_id)
    assert held.read(sender, row) == "prepared"

    assert adopt.counts(sender) == (1, 1)
    assert sender.extractor.calls == 2
    with sender.pool.connection() as db:
        assert db.execute(
            "select connection_id::text,capture_duplicate from public.whatsapp_inbound_messages"
            " where provider_message_key=%s",
            (row.provider_message_key,),
        ).fetchone() == (row.connection_id, False)


def name_business(sender, monkeypatch):
    with sender.pool.connection() as db:
        buyer = db.execute(
            "select business_rnc from public.spaces where id=%s", (sender.space,)
        ).fetchone()[0]
    extract = sender.extractor.extract

    async def read_buyer(**kwargs):
        batch = await extract(**kwargs)
        return batch.model_copy(
            update={"receipt": batch.receipt.model_copy(update={"buyer_rnc": buyer})}
        )

    monkeypatch.setattr(sender.extractor, "extract", read_buyer)


@pytest.mark.parametrize("rechecked", [False, True])
@pytest.mark.parametrize("status", ["saved", "queued"])
def test_read_finishes_into_the_business_copy_that_is_still_unread(sender, monkeypatch, rechecked, status):
    from tests.tax_id_support import business_rnc
    from workflows.held_recheck import HeldRecheck

    if not rechecked:
        name_business(sender, monkeypatch)
    content = b"%PDF-" + uuid4().bytes
    existing = upload_to_business(sender, content, context_only=status == "saved")
    assert existing.status == status
    row = held.upload(sender, content=content)
    adopt.inbound(sender, row)

    if rechecked:
        # The Business gets its matching ID only after the sender's read.
        with sender.pool.connection() as db:
            buyer = db.execute(
                "select business_rnc from public.spaces where id=%s", (sender.space,)
            ).fetchone()[0]
            db.execute(
                "update public.spaces set business_rnc=%s where id=%s",
                (business_rnc(), sender.space),
            )

        async def read_buyer(**kwargs):
            batch = await extract(**kwargs)
            return batch.model_copy(
                update={"receipt": batch.receipt.model_copy(update={"buyer_rnc": buyer})}
            )

        extract = sender.extractor.extract
        monkeypatch.setattr(sender.extractor, "extract", read_buyer)
        assert held.read(sender, row) == "prepared"
        with sender.pool.connection() as db:
            db.execute(
                "update public.spaces set business_rnc=%s,business_tax_id_type='rnc' where id=%s",
                (buyer, sender.space),
            )
        assert HeldRecheck(sender.service).run()["placed"] == 1
    else:
        assert held.read(sender, row) == "prepared"
    assert file_state(sender.service, row.connection_id) == "done"
    assert file_state(sender.service, existing.connection_id) == "done"
    assert records(sender) == sender.extractor.calls == 1
    assert adopt.counts(sender) == (1, 0)


@pytest.mark.parametrize("capped", [False, True])
def test_repeat_found_after_the_provider_call_refunds_the_sender(sender, monkeypatch, capped):
    from argus.domain.business.read_budget import ReadBudgetSettings

    content = b"%PDF-" + uuid4().bytes
    existing = upload_to_business(sender, content)
    assert asyncio.run(
        read_receipt(sender.service, sender.custodian, existing.connection_id)
    ) == "prepared"
    if capped:
        sender.service.read_budget.settings = ReadBudgetSettings(per_day=1)
    name_business(sender, monkeypatch)
    # Model a saved read becoming visible just after the pre-read lookup.
    original = type(sender.service.store).saved_hash
    calls = 0

    def saved_hash(store, *args):
        nonlocal calls
        calls += 1
        return None if calls == 1 else original(store, *args)

    monkeypatch.setattr(type(sender.service.store), "saved_hash", saved_hash)
    row = held.upload(sender, content=content)
    adopt.inbound(sender, row)
    assert held.read(sender, row) == "prepared"
    assert file_state(sender.service, row.connection_id) == "done"
    assert adopt.counts(sender) == (1, 0)
    assert records(sender) == 1 and sender.extractor.calls == 2


def test_read_finish_lands_an_exact_match_even_when_the_business_is_capped(sender, monkeypatch):
    from argus.domain.business.read_budget import ReadBudgetSettings

    name_business(sender, monkeypatch)
    sender.service.read_budget.settings = ReadBudgetSettings(per_day=1)
    assert sender.service.read_budget.charge(sender.space, sender.now) is None
    row = adopt.capture(sender)
    assert held.read(sender, row) == "prepared"
    assert file_state(sender.service, row.connection_id) == "done"
    assert records(sender) == sender.extractor.calls == 1
    assert adopt.counts(sender) == (1, 1)


def test_a_busy_destination_leaves_the_saved_read_held_until_it_can_land(sender, monkeypatch):
    from workflows.held_recheck import HeldRecheck

    name_business(sender, monkeypatch)
    content = b"%PDF-" + uuid4().bytes
    existing = upload_to_business(sender, content)
    row = held.upload(sender, content=content)
    adopt.inbound(sender, row)
    holder = str(uuid4())
    connections = sender.service.hub.connections
    assert connections.lease(connection_id=existing.connection_id, holder=holder, now=sender.now)

    assert held.read(sender, row) == "prepared"
    [waiting] = sender.files.waiting_for_user(sender.owner, row.id)
    assert waiting.file.state == "held"
    assert sender.extractor.calls == 1 and adopt.counts(sender) == (0, 1)

    worker = HeldRecheck(sender.service)
    assert worker.run()["placed"] == 0
    connections.release(connection_id=existing.connection_id, holder=holder)
    assert worker.run()["placed"] == 1
    assert file_state(sender.service, row.connection_id) == "done"
    assert records(sender) == sender.extractor.calls == 1
    assert adopt.counts(sender) == (1, 0)
