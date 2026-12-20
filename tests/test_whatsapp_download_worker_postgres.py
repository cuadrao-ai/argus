"""A signed webhook only commits work; a download belongs to the worker."""

from datetime import timedelta

import pytest
from argus.api import whatsapp

from tests.test_whatsapp_webhook_postgres import (
    RECEIPT_PNG,
    Webhook,
    actions,
    pytestmark,
    reads_finish_inside_the_request,
    users,
    webhook,
)

__all__ = ["actions", "pytestmark", "reads_finish_inside_the_request", "users", "webhook"]


@pytest.mark.asyncio
async def test_whatsapp_webhook_commits_before_fetching_media(webhook: Webhook) -> None:
    raw = webhook.signed_receipt(RECEIPT_PNG)
    assert (await webhook.post(raw)).status_code == 200
    assert not webhook.graph.requests
    assert webhook.drafts() == []
    assert webhook.replies == []

    intake = whatsapp.whatsapp_runtime().intake
    assert await intake.download_due(limit=1) == 1
    assert webhook.drafts()
    assert webhook.replies
    count = len(webhook.graph.requests)
    assert (await webhook.post(raw)).status_code == 200
    assert await intake.download_due(limit=1) == 0
    assert len(webhook.graph.requests) == count


@pytest.mark.asyncio
@pytest.mark.parametrize("count,marks_after", [(1, 1), (10, 4)])
async def test_blue_checks_precede_reactions_in_each_download_pass(
    webhook: Webhook, count: int, marks_after: int,
) -> None:
    from tests.ingestion.whatsapp_support import Media, encode, fixture

    intake = whatsapp.whatsapp_runtime().intake
    delivery = fixture("document_forwarded.json")
    messages = delivery["entry"][0]["changes"][0]["value"]["messages"]
    template = messages.pop()
    # Due rows with identical timestamps are claimed by key, not by sent_at.
    ids = sorted((f"wamid.ORDER-{i}" for i in range(count)), key=intake.keys.message)
    at = webhook.clock.now - timedelta(seconds=count)
    for i, message_id in enumerate(ids):
        media_id = str(700000000008000 + i)
        webhook.graph.media[media_id] = Media(RECEIPT_PNG + bytes([i]), "image/png")
        messages.append({
            **template,
            "id": message_id,
            "timestamp": str(int((at + timedelta(seconds=i)).timestamp())),
            "document": {
                **template["document"],
                "id": media_id,
                "filename": f"order-{i}.png",
                "mime_type": "image/png",
            },
        })

    assert (await webhook.post(encode(delivery, webhook.clock.now))).status_code == 200
    assert not webhook.replies
    actual = []
    expected = []
    for offset in range(0, count, 8):
        batch = ids[offset:offset + 8]
        assert await intake.download_due(limit=8) == len(batch)
        expected.append(("read", batch[0]))
        expected.extend(("👀", mid) for mid in batch)
        if len(batch) > 1:
            expected.append(("read", batch[-1]))
        actual = [
            ("read", e["message_id"]) if e.get("status") == "read"
            else (e["reaction"]["emoji"], e["reaction"]["message_id"])
            for e in webhook.replies
        ]
        assert actual == expected
    assert sum(kind == "read" for kind, _ in actual) == marks_after


@pytest.mark.asyncio
@pytest.mark.parametrize("accepted,same_second", ((0, False), (1, False), (9, False), (7, True)))
async def test_acknowledges_newest_settled_file_even_if_rejected(
    webhook: Webhook, accepted: int, same_second: bool
) -> None:
    from tests.ingestion.whatsapp_support import Media, fixture

    intake = whatsapp.whatsapp_runtime().intake
    delivery = fixture("document_forwarded.json")
    messages = delivery["entry"][0]["changes"][0]["value"]["messages"]
    template = messages.pop()
    at = webhook.clock.now - timedelta(seconds=30)
    for i in range(accepted + 1):
        media_id = str(700000000003000 + i)
        accepted_type = i < accepted
        if accepted_type:
            webhook.graph.media[media_id] = Media(RECEIPT_PNG + bytes([i]), "image/png")
        messages.append(
            {
                **template,
                "id": f"wamid.BLUE-{i}",
                "timestamp": str(int((at + timedelta(seconds=0 if same_second else i)).timestamp())),
                "document": {
                    **template["document"],
                    "id": media_id,
                    "filename": f"synthetic-{i}.{'png' if accepted_type else 'zip'}",
                    "mime_type": "image/png" if accepted_type else "application/zip",
                },
            }
        )

    from json import dumps

    raw = dumps(delivery).encode()
    assert (await webhook.post(raw)).status_code == 200
    assert not webhook.graph.requests and not webhook.replies
    newest = messages[-1]["id"]
    assert webhook.store.inbound(intake.keys.message(newest)).status == "rejected"

    def acknowledged():
        return [msg["message_id"] for msg in webhook.replies if msg.get("status") == "read"]

    remaining = {msg["id"] for msg in messages}
    expected = []
    while remaining:
        assert await intake.download_due(limit=8) == min(8, len(remaining))
        with webhook.pool.connection() as db:
            settled = {
                mid for mid, owed in zip(
                    sorted(remaining),
                    db.execute(
                        "select m.download_envelope is not null"
                        " from unnest(%s::bytea[]) with ordinality as incoming(key,idx)"
                        " join public.whatsapp_inbound_messages m"
                        " on m.provider_message_key=incoming.key order by incoming.idx",
                        ([intake.keys.message(mid) for mid in sorted(remaining)],),
                    ).fetchall(),
                    strict=True,
                )
                if not owed[0]
            }
        assert settled
        reacting = settled - {newest}
        first = min(reacting, key=intake.keys.message) if reacting else None
        last = max(settled, key=lambda mid: int(mid.rsplit("-", 1)[1]))
        if first is not None:
            expected.append(first)
        if last != first:
            expected.append(last)
        assert acknowledged() == expected
        remaining -= settled

    assert newest in acknowledged()
    assert await intake.download_due(limit=8) == 0
    assert len(webhook.graph.requests) == 2 * accepted
    assert all(event.get("reaction", {}).get("message_id") != newest for event in webhook.replies)


@pytest.mark.asyncio
async def test_a_short_pass_marks_once_and_the_next_pass_can_mark_again(
    webhook: Webhook, monkeypatch: pytest.MonkeyPatch
) -> None:
    from argus.domain.ingestion.whatsapp import intake as intake_module

    from tests.ingestion.whatsapp_support import encode, fixture

    intake = whatsapp.whatsapp_runtime().intake
    delivery = fixture(
        "document_forwarded.json", id="wamid.SHORT-PASS-1",
        document={"id": "700000000000391", "filename": "one.zip", "mime_type": "application/zip"},
    )
    messages = delivery["entry"][0]["changes"][0]["value"]["messages"]
    messages.append({**messages[0], "id": "wamid.SHORT-PASS-2"})
    assert (await webhook.post(encode(delivery, webhook.clock.now))).status_code == 200
    elapsed = 0
    work = intake._download

    async def exhaust_pass(*args, **kwargs):
        nonlocal elapsed
        await work(*args, **kwargs)
        elapsed += 40

    monkeypatch.setattr(intake_module, "monotonic", lambda: elapsed)
    monkeypatch.setattr(intake, "_download", exhaust_pass)

    assert await intake.download_due(limit=8, budget_seconds=30) == 1
    assert [event["status"] for event in webhook.replies] == ["read"]
    assert await intake.download_due(limit=8, budget_seconds=30) == 1
    assert [event["status"] for event in webhook.replies] == ["read", "read"]
    assert {event["message_id"] for event in webhook.replies} == {
        "wamid.SHORT-PASS-1", "wamid.SHORT-PASS-2",
    }
    assert not webhook.graph.requests


@pytest.mark.asyncio
async def test_admission_rejection_does_not_acknowledge_a_revoked_sender(webhook: Webhook) -> None:
    from tests.ingestion.whatsapp_support import encode, fixture

    intake = whatsapp.whatsapp_runtime().intake
    delivery = fixture(
        "document_forwarded.json", id="wamid.REVOKED-BLUE",
        document={"id": "700000000000374", "filename": "synthetic.zip", "mime_type": "application/zip"},
    )
    key = intake.keys.message("wamid.REVOKED-BLUE")
    assert (await webhook.post(encode(delivery, webhook.clock.now))).status_code == 200
    assert webhook.store.inbound(key).download_saved
    webhook.store.revoke(destination_owner_id=webhook.owner, now=webhook.clock.now)
    assert await intake.download_due(limit=1) == 1
    assert not webhook.graph.requests and not webhook.replies
    assert await intake.download_due(limit=1) == 0
    assert webhook.store.inbound(key).status == "rejected"
    assert not webhook.store.inbound(key).download_saved


@pytest.mark.asyncio
@pytest.mark.parametrize("pre_enrolled", (0, 3, 5))
async def test_a_mixed_forward_retains_rejected_names_without_fetching_them(
    webhook: Webhook, pre_enrolled: int,
) -> None:
    import base64

    from argus.domain.ingestion.whatsapp.payload import parse_delivery

    from tests.ingestion.whatsapp_support import PHONE_NUMBER_ID, Media, encode, fixture

    intake = whatsapp.whatsapp_runtime().intake
    assert intake.reply_codec is not None
    first = "wamid.MIXED-FORWARD-0"
    media_id = "700000000000191"
    delivery = fixture("document_forwarded.json", id=first)
    messages = delivery["entry"][0]["changes"][0]["value"]["messages"]
    accepted = messages[0]
    accepted["document"].update(
        id=media_id, filename="synthetic-purchase.png", mime_type="image/png"
    )
    webhook.graph.media[media_id] = Media(RECEIPT_PNG, "image/png")
    rejected = []
    for i in range(1, 5):
        message_id, filename = f"wamid.MIXED-FORWARD-{i}", f"synthetic-{i}.zip"
        rejected.append((message_id, filename))
        messages.append(
            {
                **accepted,
                "id": message_id,
                "document": {
                    **accepted["document"],
                    "id": str(int(media_id) + i),
                    "filename": filename,
                    "mime_type": "application/zip",
                },
            }
        )

    raw = encode(delivery, webhook.clock.now)
    sender = intake.keys.sender(accepted["from"])
    prior_id = None
    if pre_enrolled:
        link = intake.store.sender_link(sender_hash=sender)
        incoming = parse_delivery(raw, phone_number_id=PHONE_NUMBER_ID).messages
        assert link is not None
        intake.store.reply_groups.start_envelope(
            [intake.reply_codec.pending(file, link) for file in incoming[:pre_enrolled]],
            webhook.clock.now,
        )
        with webhook.pool.connection() as db:
            [(prior_id,)] = db.execute(
                "select id from public.whatsapp_reply_groups where sender_hash=%s",
                (sender,),
            ).fetchall()
    assert (await webhook.post(raw)).status_code == 200
    assert not webhook.graph.requests
    assert await intake.download_due(limit=5) == 5
    assert len(webhook.graph.requests) == 2
    assert webhook.store.inbound(intake.keys.message(first)).status == "captured"

    with webhook.pool.connection() as db:
        [(group_id, count, samples, member_count)] = db.execute(
            "select g.id,g.member_count,g.samples,"
            " (select count(*) from public.whatsapp_inbound_messages m where m.reply_group_id=g.id)"
            " from public.whatsapp_reply_groups g where g.sender_hash=%s",
            (sender,),
        ).fetchall()
    assert count == member_count == 5
    if prior_id is not None:
        assert group_id == prior_id
    assert [
        (
            intake.reply_codec.opened(
                sample["key"], base64.b64decode(sample["sealed"]), sender
            )["label"],
            sample["failure"],
        )
        for sample in samples
    ] == [(filename, True) for _, filename in rejected[:3]]
    assert [
        webhook.store.inbound(intake.keys.message(message_id)).status
        for message_id, _ in rejected
    ] == ["rejected"] * 4


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["fetch", "publish"])
async def test_final_unexpected_download_failure_keeps_its_reply_sample(
    webhook: Webhook, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    from argus.domain.ingestion.whatsapp.store_postgres import MAX_DOWNLOAD_ATTEMPTS

    intake = whatsapp.whatsapp_runtime().intake
    raw = webhook.signed_receipt(RECEIPT_PNG)
    assert (await webhook.post(raw)).status_code == 200
    with webhook.pool.connection() as db:
        db.execute(
            "update public.whatsapp_inbound_messages set download_attempts=%s "
            "where provider_message_key=%s",
            (MAX_DOWNLOAD_ATTEMPTS - 1, webhook.key),
        )

    def unavailable(*args, **kwargs):
        raise RuntimeError("synthetic_download_failure")

    async def unfetched(_):
        unavailable()

    if stage == "fetch":
        monkeypatch.setattr(intake.media, "fetch", unfetched)
    else:
        monkeypatch.setattr(intake.destination, "prepare", unavailable)
    with pytest.raises(RuntimeError, match="synthetic_download_failure"):
        await intake.download_due(limit=1)
    row = webhook.store.inbound(webhook.key)
    assert (row.status, row.destination_owner_id) == ("failed", webhook.owner)
    with webhook.pool.connection() as db:
        samples, = db.execute(
            "select g.samples from public.whatsapp_reply_groups g "
            "join public.whatsapp_inbound_messages m on m.reply_group_id=g.id "
            "where m.provider_message_key=%s",
            (webhook.key,),
        ).fetchone()
    assert [(sample["key"], sample["failure"]) for sample in samples] == [(webhook.key.hex(), True)]
    assert await intake.download_due(limit=1) == 0


@pytest.mark.asyncio
async def test_whatsapp_worker_expires_old_owed_media_without_fetch(
    webhook: Webhook,
) -> None:
    raw = webhook.signed_receipt(RECEIPT_PNG)
    assert (await webhook.post(raw)).status_code == 200
    assert not webhook.graph.requests
    webhook.clock.now += timedelta(hours=25)
    intake = whatsapp.whatsapp_runtime().intake
    assert await intake.download_due(limit=1) == 1
    assert not webhook.graph.requests
    assert webhook.store.inbound(webhook.key).status == "failed"
    assert (await webhook.post(raw)).status_code == 200
    assert await intake.download_due(limit=1) == 0


@pytest.mark.asyncio
async def test_a_worker_in_flight_owns_the_fetch_during_redelivery(
    webhook: Webhook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    intake = whatsapp.whatsapp_runtime().intake
    raw = webhook.signed_receipt(RECEIPT_PNG)
    entered, release = asyncio.Event(), asyncio.Event()
    fetch = intake.media.fetch

    async def wait_to_fetch(media_id: str):
        entered.set()
        await release.wait()
        return await fetch(media_id)

    monkeypatch.setattr(intake.media, "fetch", wait_to_fetch)
    assert (await webhook.post(raw)).status_code == 200
    worker = asyncio.create_task(intake.download_due(limit=1))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        assert (await webhook.post(raw)).status_code == 200
        assert await intake.download_due(limit=1) == 0
        assert webhook.drafts() == webhook.replies == []
    finally:
        release.set()
        assert await asyncio.wait_for(worker, 5) == 1
    assert len(webhook.drafts()) == 1
    assert len(webhook.graph.requests) == 2
    assert await intake.download_due(limit=1) == 0


@pytest.mark.asyncio
async def test_a_revoked_link_stops_the_owed_fetch(webhook: Webhook) -> None:
    intake = whatsapp.whatsapp_runtime().intake
    assert (await webhook.post(webhook.signed_receipt(RECEIPT_PNG))).status_code == 200
    with webhook.pool.connection() as db:
        db.execute(
            "update public.whatsapp_sender_links set status='revoked',revoked_at=%s "
            "where destination_owner_id=%s",
            (webhook.clock.now, webhook.owner),
        )
    assert await intake.download_due(limit=1) == 1
    outcome = webhook.store.inbound(webhook.key)
    assert (outcome.status, outcome.error_code) == ("failed", "sender_link_revoked")
    assert not webhook.graph.requests
    assert not webhook.drafts()


@pytest.mark.asyncio
@pytest.mark.parametrize("attempts", [1, 99])
async def test_temporary_failure_waits_and_attempt_cap_is_final(
    webhook: Webhook,
    monkeypatch: pytest.MonkeyPatch,
    attempts: int,
) -> None:
    from argus.domain.ingestion.whatsapp.media import MediaUnavailable

    intake = whatsapp.whatsapp_runtime().intake
    calls = 0

    async def unavailable(_):
        nonlocal calls
        calls += 1
        raise MediaUnavailable("whatsapp_media_unavailable")

    monkeypatch.setattr(intake.media, "fetch", unavailable)
    raw = webhook.signed_receipt(RECEIPT_PNG)
    assert (await webhook.post(raw)).status_code == 200
    with webhook.pool.connection() as db:
        db.execute(
            "update public.whatsapp_inbound_messages set download_attempts=%s "
            "where provider_message_key=%s",
            (attempts, webhook.key),
        )
    assert await intake.download_due(limit=1) == 1
    assert await intake.download_due(limit=1) == 0
    assert calls == 1
    with webhook.pool.connection() as db:
        status, sealed, due, count = db.execute(
            "select status,download_envelope is not null,download_due_at,download_attempts "
            "from public.whatsapp_inbound_messages where provider_message_key=%s",
            (webhook.key,),
        ).fetchone()
    assert count == attempts + 1
    if attempts == 99:
        assert (status, sealed, due) == ("failed", False, None)
    else:
        assert status == "received" and sealed and due > webhook.clock.now
    assert (await webhook.post(raw)).status_code == 200
    assert await intake.download_due(limit=1) == 0
    assert calls == 1


@pytest.mark.asyncio
async def test_disabling_intake_keeps_owed_work_until_it_can_be_expired(
    webhook: Webhook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    intake = whatsapp.whatsapp_runtime().intake
    assert (await webhook.post(webhook.signed_receipt(RECEIPT_PNG))).status_code == 200
    webhook.clock.now += timedelta(hours=25)
    with monkeypatch.context() as patch:
        patch.setenv("CUADRAO_WHATSAPP_INTAKE_ENABLED", "false")
        assert await intake.download_due(limit=1) == 0
        assert webhook.store.inbound(webhook.key).status == "received"
    assert await intake.download_due(limit=1) == 1
    assert webhook.store.inbound(webhook.key).status == "failed"
    assert not webhook.graph.requests


@pytest.mark.asyncio
async def test_delivery_commit_failure_leaves_no_owed_work(
    webhook: Webhook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from argus.domain.ingestion.whatsapp.store_postgres import PostgresWhatsAppStore

    publish = PostgresWhatsAppStore.publish_delivery

    def fail_after_publish(*args, **kwargs):
        publish(*args, **kwargs)
        raise RuntimeError("synthetic commit failure")

    raw = webhook.signed_receipt(RECEIPT_PNG)
    intake = whatsapp.whatsapp_runtime().intake
    with monkeypatch.context() as patch:
        patch.setattr(
            PostgresWhatsAppStore, "publish_delivery", staticmethod(fail_after_publish)
        )
        assert (await webhook.post(raw)).status_code == 503
    assert webhook.store.inbound(webhook.key) is None
    assert await intake.download_due(limit=1) == 0
    assert (await webhook.post(raw)).status_code == 200
    assert await intake.download_due(limit=1) == 1
    assert len(webhook.drafts()) == 1


@pytest.mark.asyncio
async def test_a_link_code_only_admits_files_after_it_in_the_delivery(
    webhook: Webhook,
) -> None:
    from tests.ingestion.whatsapp_cases import image
    from tests.ingestion.whatsapp_link_support import NOTICE
    from tests.ingestion.whatsapp_support import Media, encode, fixture

    intake = whatsapp.whatsapp_runtime().intake
    sender = "15550000162"
    issued = intake.issue_code(
        destination_owner_id=webhook.owner,
        reply_language="es-419",
        disclosure=NOTICE,
    )
    before, link, after = "wamid.BEFORE", "wamid.LINK", "wamid.AFTER"
    delivery = image("700000000000162", before)

    def messages(payload):
        return payload["entry"][0]["changes"][0]["value"]["messages"]

    code = fixture(
        "text_link_code.json", id=link, sender=sender, text=f"CUADRAO {issued.code}"
    )
    messages(delivery).extend(messages(code) + messages(image("700000000000163", after)))
    for message in messages(delivery):
        message["from"] = sender
    webhook.graph.media["700000000000163"] = Media(RECEIPT_PNG, "image/png")
    raw = encode(delivery, webhook.clock.now)
    assert (await webhook.post(raw)).status_code == 200

    def state(message):
        return webhook.store.inbound(intake.keys.message(message)).status

    assert [state(key) for key in (before, link, after)] == [
        "rejected",
        "linked",
        "received",
    ]
    assert len(webhook.replies) == 1
    assert not webhook.graph.requests
    assert await intake.download_due(limit=2) == 1
    assert [state(key) for key in (before, after)] == ["rejected", "captured"]
    assert len(webhook.graph.requests) == 2


@pytest.mark.asyncio
async def test_worker_logs_only_safe_message_and_sender_references(
    webhook: Webhook,
) -> None:
    from loguru import logger

    from tests.ingestion.whatsapp_cases import image
    from tests.ingestion.whatsapp_support import Media, encode

    filename, caption, media_id, message_id = (
        "private-filename-fixture.png",
        "private-caption-fixture",
        "700000000000167",
        "wamid.PRIVATE-FIXTURE",
    )
    payload = image(media_id, message_id)
    message = payload["entry"][0]["changes"][0]["value"]["messages"][0]
    message["image"]["filename"] = filename
    message["image"]["caption"] = caption
    webhook.graph.media[media_id] = Media(RECEIPT_PNG, "image/png")
    assert (await webhook.post(encode(payload, webhook.clock.now))).status_code == 200
    seen = []
    sink = logger.add(
        lambda entry: seen.append(str(entry.record)),
        filter=lambda record: record["name"].startswith(
            "argus.domain.ingestion.whatsapp"
        ),
    )
    try:
        assert await whatsapp.whatsapp_runtime().intake.download_due(limit=1) == 1
    finally:
        logger.remove(sink)
    entries = "\n".join(seen)
    assert "message_ref" in entries and "sender_ref" in entries
    assert not any(
        secret in entries
        for secret in (filename, caption, media_id, message_id, message["from"])
    )


@pytest.mark.asyncio
async def test_webhook_then_worker_commit_wake_the_document_puller(
    webhook: Webhook,
) -> None:
    import asyncio

    from argus.domain.ingestion.documents.wake import CHANNEL
    from psycopg import AsyncConnection

    from tests.test_financial_accounts_postgres import DSN

    raw = webhook.signed_receipt(RECEIPT_PNG)
    intake = whatsapp.whatsapp_runtime().intake
    async with await AsyncConnection.connect(DSN, autocommit=True) as db:
        await db.execute("LISTEN cuadrao_document_jobs")
        notices = db.notifies()
        try:
            assert (await webhook.post(raw)).status_code == 200
            wanted_download = await asyncio.wait_for(anext(notices), 3)
            assert (wanted_download.channel, wanted_download.payload) == (CHANNEL, "")
            assert webhook.drafts() == []
            assert await intake.download_due(limit=1) == 1
            queued_read = await asyncio.wait_for(anext(notices), 3)
            assert (queued_read.channel, queued_read.payload) == (CHANNEL, "")
            (_, draft, job, _) = webhook.drafts()[0]
            assert draft["status"] == "queued" and job["attempt_id"]
        finally:
            await notices.aclose()


@pytest.mark.asyncio
async def test_a_predeploy_group_member_is_not_counted_again_on_redelivery(
    webhook: Webhook,
) -> None:
    from argus.domain.ingestion.whatsapp.payload import parse_delivery

    runtime = whatsapp.whatsapp_runtime()
    intake = runtime.intake
    raw = webhook.signed_receipt(RECEIPT_PNG)
    [message] = parse_delivery(
        raw, phone_number_id=runtime.settings.phone_number_id
    ).messages
    link = intake.store.sender_link(sender_hash=intake.keys.sender(message.sender))
    assert link is not None
    intake.store.reply_groups.start_envelope(
        [intake.reply_codec.pending(message, link)],
        webhook.clock.now,
    )

    def membership():
        with webhook.pool.connection() as db:
            return db.execute(
                "select g.id,g.member_count from public.whatsapp_reply_groups g "
                "join public.whatsapp_inbound_messages m on m.reply_group_id=g.id "
                "where m.provider_message_key=%s",
                (webhook.key,),
            ).fetchone()

    before = membership()
    assert before is not None and before[1] == 1
    assert (await webhook.post(raw)).status_code == 200
    assert membership() == before
    assert await intake.download_due(limit=1) == 1
    assert membership() == before
