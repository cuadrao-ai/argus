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
