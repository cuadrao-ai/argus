"""Held reads stay private and expiry preserves shared or assigned files."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest
from argus.domain.business.read_budget import (
    HELD_READ_REFUSAL,
    InMemoryHeldReadBudget,
    InMemoryReadBudget,
    ReadBudgetSettings,
)
from argus.domain.ingestion.documents.service import DocumentServiceError
from argus.domain.ingestion.whatsapp.held import (
    HELD_FILE_WAIT,
    HeldFileExpiry,
    Reason,
    held_files,
)
from argus.domain.owner_scope import PERSONAL

from tests.ingestion import test_read_budget as budgets
from tests.ingestion import test_whatsapp_idle_statements as idle_tests
from tests.ingestion.whatsapp_support import ENV

rig = budgets.rig
idle = idle_tests.idle
NOW = datetime(2026, 11, 24, 15, tzinfo=timezone.utc)


@pytest.fixture
def intake(monkeypatch):
    for key, value in {
        "INTAKE_ENABLED": "true",
        "VERIFY_TOKEN": "fake",
        "APP_SECRET": "fake",
        "ACCESS_TOKEN": "fake",
        "SENDER_KEY": "fake",
        "NUMBER_ID": "1234",
    }.items():
        monkeypatch.setenv("CUADRAO_WHATSAPP_" + key, value)
    monkeypatch.setenv("CUADRAO_INGESTION_SECRET_KEY", ENV["ARGUS_INGESTION_SECRET_KEY"])


async def capture(rig, content=None, *, reason: Reason | None = "no_match"):
    service, _, clock = rig
    outcome = await service.upload(
        user_id="owner",
        content=content or b"%PDF-" + uuid4().bytes,
        filename="receipt.pdf",
        media_type="application/pdf",
        consent=True,
        scope=PERSONAL,
    )
    return held_files(service.store).hold(
        user_id="owner",
        sender_link_id=str(uuid4()),
        provider_message_key=uuid4().bytes * 2,
        connection_id=outcome.connection_id,
        reason=reason,
        now=clock(),
    )


def test_held_day_rolls_over_in_santo_domingo():
    business = InMemoryReadBudget()
    held = InMemoryHeldReadBudget(business, per_day=1)
    now = datetime(2026, 11, 24, 3, 59, tzinfo=timezone.utc)
    assert held.charge("owner", now) is None
    assert held.charge("owner", now) == HELD_READ_REFUSAL
    assert held.charge("owner", now + timedelta(minutes=1)) is None
    assert not business._reads


@pytest.mark.parametrize("limit", ["day", "month"])
def test_hand_over_uses_original_day_and_business_rule(limit):
    business = InMemoryReadBudget(ReadBudgetSettings(per_day=1, per_month=1))
    held = InMemoryHeldReadBudget(business, per_day=3)
    old = NOW - timedelta(days=2)
    assert held.charge("owner", old) is None
    assert held.hand_over("owner", "business", NOW, charged_at=old) == "transferred"
    assert sum(held._reads.values()) == 0
    assert sum(business._reads.values()) == 1
    held.charge("owner", old)
    later = NOW if limit == "day" else NOW + timedelta(days=1)
    assert held.hand_over("owner", "business", later, charged_at=old) == "business_full"
    assert sum(held._reads.values()) == sum(business._reads.values()) == 1
    assert held.hand_over("other", "business", NOW) == "no_held_read"


def test_three_argument_transfer_uses_oldest_charge():
    business = InMemoryReadBudget()
    held = InMemoryHeldReadBudget(business)
    held.charge("owner", NOW - timedelta(days=2))
    assert held.hand_over("owner", "business", NOW) == "transferred"
    assert sum(held._reads.values()) == 0


@pytest.mark.asyncio
async def test_cap_keeps_unread_and_records_private(rig, intake, monkeypatch):
    monkeypatch.setenv("CUADRAO_WHATSAPP_HELD_READS_PER_DAY", "1")
    service, reader, _ = rig
    first, second = await capture(rig), await capture(rig)
    await service.resume(
        user_id="owner", connection_id=first.connection_id, scope=PERSONAL
    )
    with pytest.raises(DocumentServiceError, match=HELD_READ_REFUSAL):
        await service.resume(
            user_id="owner", connection_id=second.connection_id, scope=PERSONAL
        )
    assert reader.provider_calls == 1
    draft = service.get(
        user_id="owner", connection_id=second.connection_id, scope=PERSONAL
    )
    assert draft.status == "saved" and draft.error_code == HELD_READ_REFUSAL
    service.hub.sink.submit.assert_not_called()


@pytest.mark.asyncio
async def test_one_actual_provider_call_and_replay_no_record(rig, intake):
    from tests.test_whatsapp_receipt_read_postgres import Extractor

    service, _, _ = rig
    service.extractor = reader = Extractor()
    business = service.read_budget = InMemoryReadBudget()
    row = await capture(rig)
    for _ in range(2):
        result = await service.resume(
            user_id="owner", connection_id=row.connection_id, scope=PERSONAL
        )
        assert result.status == "review_ready"
    assert reader.calls == 1
    assert sum(held_files(service.store).budget()._reads.values()) == 1
    assert not business._reads
    service.hub.sink.submit.assert_not_called()


@pytest.fixture
def previews(rig, monkeypatch):
    """The sender's preview of a held image, and the images rebuilt for it."""
    from argus.api.dependencies import RequestIdMiddleware
    from argus.api.routers import whatsapp
    from argus.domain.ingestion.documents import rebuilt
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    service, _, clock = rig
    produce, started = rebuilt.rebuild_image, []

    def counted(content, media_type):
        started.append(media_type)
        return produce(content, media_type)

    monkeypatch.setattr(rebuilt, "rebuild_image", counted)
    monkeypatch.setattr(whatsapp, "documents_service", lambda: service)
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)
    app.include_router(whatsapp.link_router)
    context = Mock(person_id="owner")
    context.runtime.intake.store.eligible_businesses.return_value = ()
    app.dependency_overrides[whatsapp.require_whatsapp_sender] = lambda: context

    async def hold(content, *, origin=None, reason="no_match"):
        outcome = await service.upload(
            user_id="owner",
            content=content,
            filename="receipt.png",
            media_type="image/png",
            consent=False,
            scope=PERSONAL,
            namespace=str(uuid4()),
        )
        row = held_files(service.store).hold(
            user_id="owner",
            sender_link_id=str(uuid4()),
            provider_message_key=uuid4().bytes * 2,
            connection_id=outcome.connection_id,
            reason=reason,
            now=clock(),
        )
        if origin is not None:
            draft = drafted(service, row)
            service._update(
                "owner",
                draft,
                resolution={
                    **draft.resolution,
                    "held_image_source": origin.connection_id,
                },
            )
        return row

    client = TestClient(app)

    def preview(row):
        return client.get(preview_path(row))

    preview.app, preview.client = app, client
    return hold, preview, started


def preview_path(row):
    return f"/whatsapp/held-files/{row.id}/preview"


def drafted(service, row):
    return service.store.draft(user_id="owner", connection_id=row.connection_id)


@pytest.mark.asyncio
async def test_a_held_image_is_rebuilt_once_for_every_preview(rig, previews):
    from tests.ingestion.whatsapp_support import RECEIPT_PNG

    service, reader, _ = rig
    hold, preview, started = previews
    row = await hold(RECEIPT_PNG)
    before = drafted(service, row)
    shown = [preview(row) for _ in range(3)]
    assert [answer.status_code for answer in shown] == [200] * 3, shown[0].text
    assert {answer.headers["content-type"] for answer in shown} == {"image/jpeg"}
    assert len({answer.content for answer in shown}) == 1
    assert shown[0].content.startswith(b"\xff\xd8")
    assert started == ["image/png"]
    assert drafted(service, row) == before
    assert reader.provider_calls == 0


@pytest.mark.asyncio
async def test_a_resent_image_previews_the_first_files_copy(rig, previews):
    from tests.ingestion.whatsapp_support import RECEIPT_PNG

    service, _, _ = rig
    hold, preview, started = previews
    first = await hold(RECEIPT_PNG)
    resent = await hold(RECEIPT_PNG, origin=first)
    shown = [preview(row) for row in (resent, first, resent)]
    assert [answer.status_code for answer in shown] == [200] * 3, shown[0].text
    assert len({answer.content for answer in shown}) == 1
    assert started == ["image/png"]
    # A copy named by the resend would keep its path past the resend's expiry.
    assert (
        service.store.rebuilt(user_id="owner", connection_id=resent.connection_id) is None
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", ["cut-short", "cpu-time"])
async def test_a_held_image_that_cannot_be_rebuilt_is_judged_once(
    rig, previews, monkeypatch, cause
):
    from argus.domain.ingestion.documents import rebuilt

    from tests.ingestion.whatsapp_support import RECEIPT_PNG

    service, _, _ = rig
    hold, preview, started = previews
    if cause == "cut-short":
        row = await hold(RECEIPT_PNG[: len(RECEIPT_PNG) // 2])
    else:
        row = await hold(RECEIPT_PNG)
        used_up = "import os, signal; os.kill(os.getpid(), signal.SIGXCPU)"
        monkeypatch.setattr(rebuilt, "_IMAGE_REBUILD", used_up)
    refused = [preview(row) for _ in range(3)]
    assert [answer.status_code for answer in refused] == [422] * 3
    assert {answer.json()["detail"]["code"] for answer in refused} == {"invalid_document"}
    assert started == ["image/png"]
    kept = drafted(service, row)
    assert (kept.status, kept.error_code) == ("needs_attention", "invalid_document")
    [waiting] = held_files(service.store).waiting_for_user("owner")
    assert (waiting.held.id, waiting.held.reason) == (row.id, "read_failed")


@pytest.mark.asyncio
async def test_a_resent_image_that_cannot_be_rebuilt_says_so_too(rig, previews):
    from tests.ingestion.whatsapp_support import RECEIPT_PNG

    service, _, _ = rig
    hold, preview, started = previews
    cut_short = RECEIPT_PNG[: len(RECEIPT_PNG) // 2]
    first = await hold(cut_short, reason="held_read_cap")
    resent = await hold(cut_short, origin=first, reason="held_read_cap")
    assert [preview(resent).status_code for _ in range(2)] == [422, 422]
    assert started == ["image/png"]
    for row in (first, resent):
        kept = drafted(service, row)
        assert (kept.status, kept.error_code) == ("needs_attention", "invalid_document")
    waiting = held_files(service.store).waiting_for_user("owner")
    assert {item.held.reason for item in waiting} == {"read_failed"}


@pytest.mark.asyncio
async def test_a_refused_held_preview_never_takes_a_turn(rig, previews, monkeypatch):
    from argus.api.routers import whatsapp

    from tests.ingestion.whatsapp_support import RECEIPT_PNG

    hold, preview, _ = previews
    row = await hold(RECEIPT_PNG)
    # The surface is off: the check the route already had refuses first.
    del preview.app.dependency_overrides[whatsapp.require_whatsapp_sender]
    monkeypatch.setattr(
        whatsapp,
        "opening_turn",
        lambda person: pytest.fail("a refused request took a turn"),
        raising=False,
    )
    assert preview(row).status_code == 404


@pytest.mark.asyncio
async def test_previewing_many_held_images_leaves_other_requests_their_threads(
    rig, previews, monkeypatch
):
    import asyncio

    from tests.ingestion.whatsapp_support import RECEIPT_PNG
    from tests.opening_turns_support import open_many_beside

    hold, preview, _ = previews
    row = await hold(RECEIPT_PNG)
    preview.app.get("/unrelated")(lambda: "answered")
    beside, opened = await asyncio.to_thread(
        open_many_beside, preview.app, monkeypatch, [preview_path(row)], "/unrelated"
    )
    assert beside.status_code == 200, beside.text
    assert {answer.status_code for answer in opened} == {200}


@pytest.mark.asyncio
async def test_a_held_images_first_preview_never_downloads_what_it_just_built(
    rig, previews, monkeypatch
):
    from tests.ingestion.whatsapp_support import RECEIPT_PNG

    service, _, _ = rig
    hold, preview, _ = previews
    row = await hold(RECEIPT_PNG)
    objects = service.store.objects
    get, asked = objects.get, []

    def counted(path):
        asked.append(path.split("/")[0])
        return get(path)

    monkeypatch.setattr(objects, "get", counted)
    first, again = preview(row), preview(row)
    assert first.content == again.content and first.status_code == 200
    assert asked == ["sealed", "rebuilt"]


@pytest.mark.asyncio
async def test_on_day_eight_a_file_still_waits_and_shows_its_thirty_day_date(
    rig, previews
):
    from tests.ingestion.whatsapp_support import RECEIPT_PNG

    service, _, clock = rig
    hold, preview, _ = previews
    row = await hold(RECEIPT_PNG)
    clock.now += timedelta(days=8)
    [file] = preview.client.get("/whatsapp/held-files").json()["files"]
    due = row.held_at + timedelta(days=30)
    assert (file["id"], file["expires_at"]) == (
        row.id,
        due.isoformat().replace("+00:00", "Z"),
    )
    assert not held_files(service.store).expire(row.id, clock())


@pytest.mark.asyncio
async def test_a_file_waits_thirty_days_and_then_goes_with_its_objects(rig, previews):
    from tests.ingestion.whatsapp_support import RECEIPT_PNG

    service, _, _ = rig
    hold, preview, _ = previews
    row = await hold(RECEIPT_PNG)
    assert preview(row).status_code == 200
    files, objects = held_files(service.store), service.store.objects.objects
    kept, due = dict(objects), row.held_at + timedelta(days=30)
    assert sorted(path.split("/")[0] for path in kept) == ["rebuilt", "sealed"]
    assert not files.expire(row.id, due - timedelta(seconds=1))
    assert objects == kept and files.waiting_count("owner") == 1
    assert files.expire(row.id, due)
    assert not objects and files.waiting_count("owner") == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("day", [6, 29])
async def test_a_file_assigned_late_keeps_its_read_and_moves_its_charge(rig, intake, day):
    from tests.test_whatsapp_receipt_read_postgres import Extractor

    service, _, clock = rig
    service.extractor = reader = Extractor()
    business = service.read_budget = InMemoryReadBudget()
    row, charged_at = await capture(rig), clock()
    key = {"user_id": "owner", "connection_id": row.connection_id}
    await service.resume(**key, scope=PERSONAL)
    files, batch = held_files(service.store), service.store.get(**key)
    clock.now += timedelta(days=day)
    assert not files.expire(row.id, clock())
    assert files.settle(
        user_id="owner",
        held_id=row.id,
        business_id="business",
        connection_id="assigned",
        now=clock(),
    )
    held = files.budget()
    assert (
        held.hand_over("owner", "business", clock(), charged_at=charged_at)
        == "transferred"
    )
    assert sum(held._reads.values()) == 0 and sum(business._reads.values()) == 1
    assert service.store.get(**key) == batch and reader.calls == 1


@pytest.mark.asyncio
async def test_expiry_old_new_second_run(rig):
    service, _, clock = rig
    old = await capture(rig)
    clock.now += HELD_FILE_WAIT + timedelta(seconds=1)
    new = await capture(rig)
    files = held_files(service.store)
    assert files.expire(old.id, clock())
    assert not files.expire(old.id, clock())
    assert not files.expire(new.id, clock())
    assert service.store.draft(user_id="owner", connection_id=old.connection_id) is None
    assert service.store.source(user_id="owner", connection_id=new.connection_id)


@pytest.mark.asyncio
async def test_failure_keeps_draft_assignment_wins_retry(rig, monkeypatch):
    service, _, clock = rig
    row = await capture(rig)
    files = held_files(service.store)
    clock.now += HELD_FILE_WAIT + timedelta(seconds=1)
    with monkeypatch.context() as patch:
        patch.setattr(
            service.store.objects, "remove", Mock(side_effect=RuntimeError("temporary"))
        )
        with pytest.raises(RuntimeError):
            files.expire(row.id, clock())
    assert service.store.draft(user_id="owner", connection_id=row.connection_id)
    assert files.settle(
        user_id="owner",
        held_id=row.id,
        business_id="business",
        connection_id="assigned",
        now=clock(),
    )
    assert not files.expire(row.id, clock())
    assert not files.expire(row.id, clock())
    assert service.store.source(user_id="owner", connection_id=row.connection_id)


@pytest.mark.asyncio
async def test_same_bytes_reuse_draft_and_newer_message_defers_expiry(rig):
    service, _, clock = rig
    first = await capture(rig, b"%PDF-identical")
    clock.now += HELD_FILE_WAIT + timedelta(seconds=1)
    second = await capture(rig, b"%PDF-identical")
    assert first.connection_id == second.connection_id
    files = held_files(service.store)
    assert not files.expire(first.id, clock())
    assert not files.expire(first.id, second.held_at + timedelta(days=30, seconds=-1))
    clock.now += HELD_FILE_WAIT + timedelta(seconds=1)
    assert files.expire(first.id, clock())
    assert all(r.state == "expired" for r in files.list_for_user("owner"))


@pytest.mark.asyncio
async def test_shared_original_rebuilt_preserve_both_drafts(rig):
    service, _, clock = rig
    row = await capture(rig, b"%PDF-shared")
    other = service.hub.connections.create(
        user_id="owner",
        source="statement",
        external_ref=str(uuid4()),
        label=None,
        now=clock(),
        scope=PERSONAL,
    )
    draft = service.store.draft(user_id="owner", connection_id=row.connection_id)
    service.store.capture(
        user_id="owner",
        draft=draft.model_copy(update={"connection_id": other.id, "resolution": {}}),
        content=b"%PDF-shared",
    )
    for target in (row.connection_id, other.id):
        service.store.save_rebuilt(
            user_id="owner",
            connection_id=target,
            content=b"rebuilt",
            media_type="image/jpeg",
        )
    before = dict(service.store.objects.objects)
    clock.now += HELD_FILE_WAIT + timedelta(seconds=1)
    assert not held_files(service.store).expire(row.id, clock())
    assert service.store.objects.objects == before
    assert all(
        service.store.draft(user_id="owner", connection_id=t)
        for t in (row.connection_id, other.id)
    )


@pytest.mark.asyncio
async def test_partial_erasure_cannot_assign_and_retry_finishes(rig, monkeypatch):
    service, _, clock = rig
    row = await capture(rig)
    service.store.save_rebuilt(
        user_id="owner",
        connection_id=row.connection_id,
        content=b"rebuilt",
        media_type="image/jpeg",
    )
    files = held_files(service.store)
    remove = service.store.objects.remove
    calls = []

    def partial(path):
        calls.append(path)
        if len(calls) == 2:
            raise RuntimeError("partial")
        remove(path)

    clock.now += HELD_FILE_WAIT + timedelta(seconds=1)
    with monkeypatch.context() as patch:
        patch.setattr(service.store.objects, "remove", partial)
        with pytest.raises(RuntimeError):
            files.expire(row.id, clock())
    assert service.store.draft(user_id="owner", connection_id=row.connection_id)
    assert not files.settle(
        user_id="owner",
        held_id=row.id,
        business_id="business",
        connection_id="assigned",
        now=clock(),
    )
    assert files.expire(row.id, clock())
    assert not service.store.objects.objects


def test_intake_off_expiry_issues_no_query(monkeypatch):
    monkeypatch.setenv("CUADRAO_WHATSAPP_INTAKE_ENABLED", "false")
    pool = Mock()
    HeldFileExpiry(pool, Mock()).run(datetime.now(timezone.utc))
    pool.connection.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("before", [True, False])
@pytest.mark.parametrize(
    "intake_on,outbound", [(False, False), (True, False), (True, True)]
)
async def test_measured_worker_idle_hour(monkeypatch, idle, before, intake_on, outbound):
    import asyncio
    import signal
    from contextlib import nullcontext
    from types import SimpleNamespace

    import httpx
    from argus.domain.ingestion.documents.objects import InMemorySourceObjects
    from argus.domain.ingestion.whatsapp import document_step
    from loguru import logger

    from tests.ingestion.test_whatsapp_idle_statements import (
        Clock,
        EmptyPool,
        idle_counts,
    )
    from workflows import document_job, document_worker, read_resume

    idle(intake=intake_on, outbound=outbound)
    monkeypatch.setattr(
        document_step,
        "httpx",
        SimpleNamespace(
            AsyncClient=lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(Mock(side_effect=AssertionError)),
                trust_env=False,
            )
        ),
    )
    clock, pool = Clock(monkeypatch), EmptyPool()
    handlers = {}
    monkeypatch.setattr(clock.loop, "add_signal_handler", handlers.__setitem__)
    monkeypatch.setattr(
        document_worker, "require_database_url", lambda: "postgresql://synthetic.invalid/fake"
    )
    monkeypatch.setattr(
        document_worker, "TimedConnectionPool", lambda *a, **k: nullcontext(pool)
    )
    monkeypatch.setattr(document_worker, "storage_source_objects", InMemorySourceObjects)
    monkeypatch.setattr(document_job, "_clock", clock.now)
    if before:
        monkeypatch.setattr(
            document_worker,
            "HeldFileExpiry",
            lambda *a, **k: SimpleNamespace(run=lambda now: {}),
        )
        from argus.domain.business.read_budget import READ_BUDGET_REFUSALS

        monkeypatch.setattr(
            read_resume,
            "READ_BUDGET_REFUSALS",
            READ_BUDGET_REFUSALS - {HELD_READ_REFUSAL},
        )
    worker = asyncio.create_task(document_worker.serve())
    try:
        _, counts = await idle_counts(clock, pool)
    finally:
        handlers[signal.SIGTERM]()
        await worker
    logger.info(
        "Held worker before={} intake={} outbound={} counts={}",
        before,
        intake_on,
        outbound,
        counts,
    )
    whatsapp = sum(n for sql, n in pool.statements.items() if "whatsapp" in sql)
    # The minute re-check and the initial owed-landing list add one query each time due.
    expected = 1 + 4 + 60 + 120 * int(outbound) if intake_on else 0
    assert whatsapp == expected + 7 * int(intake_on and not before)
    from argus.domain.ingestion.documents.pull_postgres import PULL

    assert pool.statements[PULL] == 65
    assert sum(pool.statements.values()) == 259 + expected + int(intake_on and not before)
