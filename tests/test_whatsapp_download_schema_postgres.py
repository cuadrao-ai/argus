"""Settling or erasing an inbound message drops its download credentials."""

from uuid import uuid4

import pytest
from argus.domain.ingestion.secrets import SecretBox
from psycopg.errors import CheckViolation

from tests import test_whatsapp_intake_postgres as intake
from tests.test_business_spaces_migration_postgres import connection, owned_space

pool = intake.pool
pytestmark = intake.pytestmark
users = intake.users


def _owed(db, owner, digest):  # noqa: ANN001
    key = uuid4().bytes + uuid4().bytes
    sealed = SecretBox(bytes(32)).seal(
        "synthetic download", source="whatsapp_download", connection_id=key.hex()
    )
    db.execute(
        "insert into public.whatsapp_inbound_messages"
        "(provider_message_key,sender_hash,destination_owner_id,status,claim_until,"
        "received_at,updated_at,download_envelope,download_due_at,download_attempts) "
        "values(%s,%s,%s,'received',now(),now(),now(),%s,now(),1)",
        (key, digest, owner, sealed),
    )
    return key, sealed


@pytest.mark.parametrize("status", ["failed", "rejected"])
def test_a_settlement_from_the_old_writer_erases_the_download(pool, users, status):
    with pool.connection() as db, db.transaction(force_rollback=True):
        key, _ = _owed(db, users["owner"], uuid4().bytes * 2)
        row = db.execute(
            "update public.whatsapp_inbound_messages set status=%s,claim_until=null "
            "where provider_message_key=%s "
            "returning download_envelope,download_due_at,download_attempts",
            (status, key),
        ).fetchone()
        assert row == (None, None, 1)


def test_releasing_a_retry_keeps_the_download(pool, users):
    with pool.connection() as db, db.transaction(force_rollback=True):
        key, sealed = _owed(db, users["owner"], uuid4().bytes * 2)
        row = db.execute(
            "update public.whatsapp_inbound_messages set status='received',claim_until=null,"
            "download_due_at=now()+interval '1 minute' where provider_message_key=%s "
            "returning download_envelope,download_due_at > now()",
            (key,),
        ).fetchone()
        assert row == (sealed, True)


@pytest.mark.parametrize(
    "change",
    [
        "download_envelope=null",
        "download_due_at=null",
        "download_attempts=-1",
        "download_attempts=101",
        "download_envelope=decode('02', 'hex')",
        "destination_owner_id=null",
    ],
)
def test_incomplete_or_invalid_download_state_is_refused(pool, users, change):
    with pool.connection() as db, db.transaction(force_rollback=True):
        key, _ = _owed(db, users["owner"], uuid4().bytes * 2)
        with pytest.raises(CheckViolation), db.transaction():
            db.execute(
                f"update public.whatsapp_inbound_messages set {change} "
                "where provider_message_key=%s",
                (key,),
            )


def test_sender_erasure_deletes_owed_downloads_but_retains_masked_link(pool, users):
    with pool.connection() as db, db.transaction(force_rollback=True):
        owner, sender = users["owner"], users["other"]
        receipt = connection(db, owner, owned_space(db, owner))
        digest = uuid4().bytes * 2
        link = db.execute(
            "insert into public.whatsapp_sender_links"
            "(destination_owner_id,wa_id_hash,last4,reply_language,status,linked_at) "
            "values(%s,%s,'1234','es-419','active',now()) returning id",
            (sender, digest),
        ).fetchone()[0]
        db.execute(
            "insert into public.whatsapp_inbound_messages"
            "(provider_message_key,sender_hash,destination_owner_id,status,connection_id,"
            "sender_link_id,received_at,updated_at) values(%s,%s,%s,'captured',%s,%s,now(),now())",
            (uuid4().bytes * 2, digest, sender, receipt, link),
        )
        owed, _ = _owed(db, sender, digest)
        unrelated, _ = _owed(db, owner, digest)
        db.execute("delete from auth.users where id=%s", (sender,))
        assert db.execute(
            "select provider_message_key from public.whatsapp_inbound_messages "
            "where provider_message_key = any(%s)",
            ([owed, unrelated],),
        ).fetchall() == [(unrelated,)]
        assert db.execute(
            "select destination_owner_id,wa_id_hash,status,last4 "
            "from public.whatsapp_sender_links where id=%s",
            (link,),
        ).fetchone() == (None, None, "revoked", "1234")
