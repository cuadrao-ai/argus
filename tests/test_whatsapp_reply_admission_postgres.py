"""Reply admission stays batched and preserves the existing grouping rules."""

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from argus.domain.ingestion.secrets import SecretBox
from argus.domain.ingestion.whatsapp.downloads import DownloadCodec
from argus.domain.ingestion.whatsapp.identity import WhatsAppKeys
from argus.domain.ingestion.whatsapp.intake import WhatsAppIntake
from argus.domain.ingestion.whatsapp.payload import Delivery, MediaMessage
from argus.domain.ingestion.whatsapp.reply_groups import PendingFailure, ReplyGroupCodec
from argus.domain.ingestion.whatsapp.reply_groups_postgres import (
    PostgresReplyGroups,
    ReplyEnrollment,
)
from argus.domain.ingestion.whatsapp.store import InboundRecord, SenderLink
from argus.domain.ingestion.whatsapp.store_postgres import PostgresWhatsAppStore
from psycopg import Connection

from tests.test_financial_accounts_postgres import DSN
from tests.test_whatsapp_intake_postgres import pool, users  # noqa: F401


def _pending(
    sender: bytes, owner: str, now: datetime, offset: int, kind: str = "files"
) -> PendingFailure:
    arrival = now + timedelta(seconds=offset)
    return PendingFailure(
        sender,
        owner,
        now,
        arrival,
        {"at": arrival.isoformat(), "key": (uuid4().bytes * 2).hex(), "kind": kind},
    )


@pytest.mark.parametrize("count", (1, 10))
def test_batch_reply_admission_uses_three_statements(count):
    db = Mock(spec=Connection)
    db.execute.return_value.fetchall.return_value = []
    sender, owner, link = uuid4().bytes * 2, str(uuid4()), str(uuid4())
    now = datetime.now(timezone.utc)
    files = [
        ReplyEnrollment(_pending(sender, owner, now, 0), link, now, False)
        for _ in range(count)
    ]
    PostgresReplyGroups.enroll_claimed(db, files)
    assert db.execute.call_count == 3


def test_mixed_forward_keeps_the_first_three_failed_file_samples():
    keys, box = WhatsAppKeys("synthetic-sender-key"), SecretBox(b"x" * 32)
    owner, link_id = str(uuid4()), str(uuid4())
    now = datetime.now(timezone.utc)
    phone = "15550000001"
    sender = keys.sender(phone)
    link = SenderLink(owner, "0001", now, "es-419", link_id)
    mime_types = ("image/png", "application/zip", "video/mp4", "text/csv", "audio/mpeg")
    files = tuple(
        MediaMessage(
            f"file-{i}",
            phone,
            now + timedelta(seconds=i),
            f"media-{i}",
            mime,
            f"synthetic-{i}.{'png' if i == 0 else 'txt'}",
        )
        for i, mime in enumerate(mime_types)
    )
    message_keys = [keys.message(file.id) for file in files]
    rows = {
        key: InboundRecord(key, sender, "received", None, None, None, None, now, now)
        for key in message_keys
    }

    db = Mock(spec=Connection)
    db.execute.return_value.fetchall.return_value = []
    store = Mock(spec=PostgresWhatsAppStore)
    store.reply_groups = Mock(enroll_claimed=PostgresReplyGroups.enroll_claimed)
    store.accepting.return_value = nullcontext((db, rows, {sender: link}, {}))
    intake = WhatsAppIntake(
        store=store,
        keys=keys,
        media=Mock(),
        destination=Mock(),
        clock=lambda: now,
        max_bytes=1024,
        reply_codec=ReplyGroupCodec(box, keys),
        download_codec=DownloadCodec(box),
    )

    assert not intake._accept_delivery(Delivery(files, 0, 0, 0))
    assert db.execute.call_count == 3
    group_write = db.execute.call_args.args[1]
    assert group_write[4] == [5]
    assert group_write[-1] == message_keys
    [samples] = group_write[5]
    assert [(sample["key"], sample["failure"]) for sample in samples.obj] == [
        (key.hex(), True) for key in message_keys[1:4]
    ]


@pytest.mark.skipif(
    not DSN,
    reason="ARGUS_DISPOSABLE_DATABASE_URL is not configured",
)
@pytest.mark.parametrize("still_reading", [True, False])
def test_batch_reply_admission_quiet_deadline_and_samples(pool, users, still_reading):  # noqa: F811
    sender, owner, now = uuid4().bytes * 2, users["owner"], datetime.now(timezone.utc)
    with pool.connection() as db, db.transaction(force_rollback=True):
        link_id = db.execute(
            "insert into public.whatsapp_sender_links"
            " (destination_owner_id,wa_id_hash,last4,reply_language,status,linked_at)"
            " values(%s,%s,'1234','es-419','active',%s) returning id::text",
            (owner, sender, now),
        ).fetchone()[0]
        files = [_pending(sender, owner, now, offset) for offset in (0, 110, 170, 350)]
        guidance = _pending(sender, owner, now, 171, kind="guidance")
        all_messages = [*files, guidance]
        db.execute(
            "insert into public.whatsapp_inbound_messages"
            " (provider_message_key,sender_hash,status,received_at,updated_at)"
            " select key,%s,'received',arrival,arrival"
            " from unnest(%s::bytea[],%s::timestamptz[]) as f(key,arrival)",
            (
                sender,
                [bytes.fromhex(f.sample["key"]) for f in all_messages],
                [f.sent_at for f in all_messages],
            ),
        )
        with patch.object(db, "execute", wraps=db.execute) as execute:
            PostgresReplyGroups.enroll_claimed(
                db, [ReplyEnrollment(files[0], link_id, files[0].sent_at, False)]
            )
            assert execute.call_count == 3
        if not still_reading:
            db.execute(
                "update public.whatsapp_inbound_messages set status='failed',"
                " destination_owner_id=%s,error_code='whatsapp_media_invalid'"
                " where provider_message_key=%s",
                (owner, bytes.fromhex(files[0].sample["key"])),
            )
            PostgresReplyGroups.enqueue_on(db, files[0])
        with patch.object(db, "execute", wraps=db.execute) as execute:
            PostgresReplyGroups.enroll_claimed(
                db,
                [ReplyEnrollment(f, link_id, f.sent_at, False) for f in all_messages[1:]],
            )
            assert execute.call_count == 3
        groups = db.execute(
            "select kind,member_count,samples,send_after from public.whatsapp_reply_groups"
            " where sender_hash=%s order by last_arrival",
            (sender,),
        ).fetchall()

        def group(index: int, size: int, last: int, failed: bool = False) -> tuple:
            first, final = all_messages[index], all_messages[last]
            return (
                first.sample["kind"],
                size,
                [{**first.sample, "failure": failed}],
                final.sent_at + timedelta(minutes=1),
            )

        expected = [group(4, 1, 4), group(3, 1, 3)]
        if still_reading:
            expected.insert(0, group(0, 3, 2))
        else:
            expected[:0] = [group(0, 1, 0, failed=True), group(1, 2, 2)]
        assert groups == expected
        counts = db.execute(
            "select array_agg(member_count order by member_count) "
            "from (select count(*) member_count from public.whatsapp_inbound_messages "
            "where sender_hash=%s and reply_group_id is not null group by reply_group_id) grouped",
            (sender,),
        ).fetchone()[0]
        assert counts == sorted(row[1] for row in expected)
