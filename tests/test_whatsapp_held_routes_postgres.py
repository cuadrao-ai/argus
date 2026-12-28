"""Sender-scoped recovery through HTTP on a disposable database."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from argus.api.main import app
from argus.api.whatsapp import WhatsAppSenderContext, require_whatsapp_sender
from argus.domain.business.read_budget import ReadBudgetSettings
from argus.domain.ingestion.whatsapp.held import HELD_FILE_WAIT, HeldFileExpiry
from argus.domain.ingestion.whatsapp.store_postgres import PostgresWhatsAppStore
from argus.domain.owner_scope import PERSONAL
from fastapi.testclient import TestClient

from tests import test_whatsapp_adopt_postgres as adopt
from tests.ingestion.whatsapp_support import RECEIPT_PNG

actions, users, pool = adopt.actions, adopt.users, adopt.pool
desk, sender = adopt.desk, adopt.sender
reads_finish_inside_the_request = adopt.reads_finish_inside_the_request
pytestmark = adopt.pytestmark
LIST = "/api/v1/whatsapp/held-files"


@pytest.fixture
def recovery(sender, monkeypatch):
    signed_in = SimpleNamespace(person=sender.owner)
    runtime = SimpleNamespace(
        intake=SimpleNamespace(store=PostgresWhatsAppStore(sender.pool))
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        require_whatsapp_sender,
        lambda: WhatsAppSenderContext(runtime, signed_in.person, None),
    )
    monkeypatch.setattr(
        "argus.api.routers.whatsapp.documents_service", lambda: sender.service
    )
    with TestClient(app) as client:
        yield client, signed_in


def test_pending_file_never_appears_as_held_and_expires_from_placement(sender, recovery):
    client, _ = recovery
    row = adopt.held.upload(sender, reason=None)
    adopt.inbound(sender, row)
    assert (row.state, row.reason, row.held_at, row.settled_at) == ("pending", None, None, None)
    assert client.get(LIST).json()["files"] == []
    assert sender.files.waiting_count(sender.owner) == 0
    assert client.get(f"{LIST}/{row.id}/preview").status_code == 404
    assert not sender.files.expire(row.id, sender.now + HELD_FILE_WAIT + timedelta(days=1))
    sender.now += timedelta(seconds=1)
    assert adopt.held.read(sender, row) == "prepared"
    [file] = client.get(LIST).json()["files"]
    assert "reading" not in file
    assert file["id"] == row.id
    assert file["held_at"] == sender.now.isoformat().replace("+00:00", "Z")
    assert file["expires_at"] == (sender.now + HELD_FILE_WAIT).isoformat().replace("+00:00", "Z")
    assert sender.files.waiting_count(sender.owner) == 1


def test_a_file_waits_thirty_days_and_then_goes_with_its_objects(sender, recovery):
    client, _ = recovery
    row = adopt.capture(sender)
    due = row.held_at + timedelta(days=30)
    worker = HeldFileExpiry(sender.pool, sender.objects)
    for now in (row.held_at + timedelta(days=8), due - timedelta(seconds=1)):
        worker.run(now)
        assert not sender.files.expire(row.id, now)
        [file] = client.get(LIST).json()["files"]
        assert (file["id"], file["expires_at"]) == (
            row.id,
            due.isoformat().replace("+00:00", "Z"),
        )
        assert client.get(file["preview_url"]).status_code == 200
    worker.run(due)
    assert client.get(LIST).json()["files"] == []
    assert client.get(file["preview_url"]).status_code == 404
    assert not sender.objects.objects


def test_cap_retry_leaves_archivos_sin_negocio_until_it_finishes(sender, recovery):
    from argus.domain.business.read_budget import HELD_READ_REFUSAL
    from argus.domain.ingestion.email_intake.budget import next_business_day

    from workflows.read_resume import ReadResume

    client, _ = recovery
    first = adopt.held.upload(sender, reason=None)
    retry = adopt.held.upload(sender, reason=None)
    assert adopt.held.read(sender, first) == "prepared"
    assert adopt.held.read(sender, retry) == HELD_READ_REFUSAL
    assert {row["id"] for row in client.get(LIST).json()["files"]} == {first.id, retry.id}

    sender.now = next_business_day(sender.now) + timedelta(seconds=1)
    assert ReadResume(sender.service).run(sender.now) == {"due": 1, "requeued": 1}
    assert {row["id"] for row in client.get(LIST).json()["files"]} == {first.id}
    assert adopt.held.read(sender, retry) == "prepared"
    assert {row["id"] for row in client.get(LIST).json()["files"]} == {first.id, retry.id}


@pytest.mark.parametrize("at_limit", [False, True], ids=["hand-over", "business-full"])
def test_preview_only_while_held_by_sender_and_never_dispatches_a_read(
    sender, recovery, at_limit
):
    client, signed_in = recovery
    row = adopt.capture(sender)
    key = dict(user_id=sender.owner, connection_id=row.connection_id)
    before = sender.service.store.draft(**key)
    response = client.get(LIST)
    assert response.status_code == 200, response.text
    [file] = response.json()["files"]
    assert set(file) == {
        "id",
        "reason",
        "held_at",
        "expires_at",
        "media_type",
        "preview_url",
    }
    assert file["id"] == row.id and file["reason"] == row.reason
    assert file["expires_at"] == (row.held_at + HELD_FILE_WAIT).isoformat().replace(
        "+00:00", "Z"
    )
    preview = client.get(file["preview_url"])
    assert preview.status_code == 200
    assert preview.headers["cache-control"] == "private, no-store"
    assert preview.headers["content-type"] == "application/pdf"
    assert preview.content == sender.service.store.source(**key)
    assert sender.extractor.calls == 0 and sender.service.store.draft(**key) == before
    signed_in.person = sender.custodian
    assert client.get(LIST).json()["files"] == []
    assert client.get(file["preview_url"]).status_code == 404
    signed_in.person = sender.owner
    assert adopt.held.read(sender, row) == "prepared"
    if at_limit:
        sender.service.read_budget.settings = ReadBudgetSettings(per_day=1)
        assert sender.service.read_budget.charge(sender.space, sender.now) is None
    assign = client.post(f"{LIST}/{row.id}/assign", json={"business_id": sender.space})
    assert assign.status_code == 204, assign.text
    assert client.get(LIST).json()["files"] == []
    assert client.get(file["preview_url"]).status_code == 404
    # The answer does not wait for the landing, which hands the read over.
    assert adopt.counts(sender) == (int(at_limit), 1)
    [landed] = sender.files.list_for_user(sender.owner)
    assert adopt.land(sender.service, sender.owner, landed.assigned_connection_id)
    assert sender.extractor.calls == 1 and adopt.counts(sender) == (1, int(at_limit))


@pytest.mark.parametrize("readable", [True, False])
def test_unread_photo_is_rebuilt_once_for_its_previews(
    sender, recovery, monkeypatch, readable
):
    from argus.domain.ingestion.documents import rebuilt

    produce, started = rebuilt.rebuild_image, []

    def counted(content, media_type):
        started.append(media_type)
        return produce(content, media_type)

    monkeypatch.setattr(rebuilt, "rebuild_image", counted)
    client, _ = recovery
    result = asyncio.run(
        sender.service.upload(
            user_id=sender.owner,
            scope=PERSONAL,
            content=RECEIPT_PNG if readable else RECEIPT_PNG[: len(RECEIPT_PNG) // 2],
            filename="held.png",
            media_type="image/png",
            consent=False,
            on_capture=sender.files.capture(
                user_id=sender.owner,
                sender_link_id=sender.sender_link_id,
                provider_message_key=uuid4().bytes * 2,
                reason="no_eligible_business",
                now=sender.now,
            ),
        )
    )
    key = dict(user_id=sender.owner, connection_id=result.connection_id)
    draft = sender.service.store.draft(**key)
    assert sender.service.store.rebuilt(**key) is None
    [file] = client.get(LIST).json()["files"]
    assert file["media_type"] == "image/png"
    previews = [client.get(file["preview_url"]) for _ in range(3)]
    assert started == ["image/png"]
    kept = sender.service.store.draft(**key)
    if readable:
        assert [preview.status_code for preview in previews] == [200] * 3
        assert {preview.headers["content-type"] for preview in previews} == {"image/jpeg"}
        assert {("image/jpeg", preview.content) for preview in previews} == {
            sender.service.store.rebuilt(**key)
        }
        assert previews[0].content.startswith(bytes.fromhex("ffd8ff"))
        assert kept == draft
    else:
        assert [(p.status_code, p.json()["code"]) for p in previews] == [
            (422, "invalid_document")
        ] * 3
        assert (kept.status, kept.error_code) == ("needs_attention", "invalid_document")
        assert [(item["id"], item["reason"]) for item in client.get(LIST).json()["files"]] == [
            (file["id"], "read_failed")
        ]
    assert sender.extractor.calls == 0 and adopt.counts(sender) == (0, 0)


def test_refused_assignment_preserves_the_file_without_naming_revoked_business(
    sender, recovery
):
    client, _ = recovery
    row = adopt.capture(sender)
    path = f"{LIST}/{row.id}/assign"
    selection = {"business_id": sender.space}
    with sender.pool.connection() as db:
        db.execute(
            "update public.financial_source_connections set lease_until=%s, lease_holder=%s where id=%s",
            (sender.now + timedelta(minutes=1), str(uuid4()), row.connection_id),
        )
    busy = client.post(path, json=selection)
    assert (busy.status_code, busy.json()["code"]) == (409, "document_busy")
    assert client.get(LIST).json()["files"][0]["id"] == row.id
    with sender.pool.connection() as db:
        name = db.execute(
            "select name from public.spaces where id=%s", (sender.space,)
        ).fetchone()[0]
        db.execute(
            "update public.business_client_grants set revoked_at=now() where id=%s",
            (sender.grant,),
        )
    denied = client.post(path, json=selection)
    assert (denied.status_code, denied.json()["code"]) == (
        403,
        "business_permission_denied",
    )
    response = client.get(LIST)
    assert response.json()["receiving_businesses"] == []
    assert response.json()["files"][0]["id"] == row.id
    for body in (denied.text, response.text):
        assert sender.space not in body and name not in body
    assert sender.extractor.calls == 0 and adopt.counts(sender) == (0, 0)
