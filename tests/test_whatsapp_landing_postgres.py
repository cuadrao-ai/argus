"""Assign answers at once and the worker lands the file: only a disposable
local database may run these."""

from __future__ import annotations

import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import timedelta
from functools import partial
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from argus.api.documents import dispatch_preparation
from argus.domain.ingestion.documents import jobs as preparation
from argus.domain.ingestion.documents.config import DocumentJobSettings
from argus.domain.ingestion.documents.jobs import DISPATCH_WINDOW, PreparationJobs
from argus.domain.ingestion.documents.objects import (
    SourceStorageUnavailable,
    source_path,
)
from argus.domain.ingestion.documents.service import DocumentServiceError
from argus.domain.ingestion.documents.wake import CHANNEL, DocumentWake
from argus.domain.ingestion.documents.worker import DocumentWorker
from argus.domain.ingestion.whatsapp import landing
from argus.domain.ingestion.whatsapp.reactions import file_state
from argus.domain.ingestion.whatsapp.senders import assignable, postgres_senders
from argus.domain.owner_scope import BusinessSpace
from loguru import logger

from tests import test_financial_accounts_postgres as shared
from tests import test_whatsapp_adopt_postgres as adopt
from tests.business_reading_support import turn_reading
from tests.document_reads_support import read_receipt

actions, users = adopt.actions, adopt.users
desk, sender, pool = adopt.desk, adopt.sender, adopt.held.pool
reads_finish_inside_the_request = adopt.reads_finish_inside_the_request
pytestmark = adopt.pytestmark
held = adopt.held


def answer(sender, row):
    """Only the request a person waits for."""
    return sender.service.adopt(
        user_id=sender.owner, held_id=row.id, business_id=sender.space
    )


def business_file(sender, connection_id):
    return sender.service.get_with_read_pending(
        user_id=sender.custodian,
        connection_id=connection_id,
        scope=BusinessSpace(sender.space),
    )


def records(sender) -> int:
    with sender.pool.connection() as db:
        return db.execute(
            "select count(*) from public.financial_import_events where user_id=%s",
            (sender.custodian,),
        ).fetchone()[0]


def marker(sender, row) -> tuple:
    """The held row's state, and whether the worker owes it nothing more."""
    with sender.pool.connection() as db:
        state, target = db.execute(
            "select state,assigned_connection_id::text from public.whatsapp_held_files"
            " where id=%s",
            (row.id,),
        ).fetchone()
    return state, sender.files.owing(target) is None


def read_file(sender, content=None):
    row = held.upload(sender, content=content)
    adopt.inbound(sender, row)
    assert held.read(sender, row) == "prepared"
    adopt.enable(sender)
    return row


def down(*args, **kwargs):
    raise SourceStorageUnavailable("down")


class WorkerKilled(BaseException):
    """A stop that no ``except Exception`` sees, as a killed worker's is."""


def killed(*args, **kwargs):
    raise WorkerKilled("worker killed")


def upload_to_business(sender, content, *, namespace=None):
    """The documents half of a Business upload: the capture, then the dispatch
    of a read that was queued."""
    scope = BusinessSpace(sender.space)
    documents = sender.service.for_sender(sender.custodian, scope)

    async def send():
        saved = await documents.upload(
            user_id=sender.custodian,
            content=content,
            filename="again.pdf",
            media_type="application/pdf",
            scope=scope,
            namespace=namespace,
        )
        if saved.status == "queued":
            await dispatch_preparation(
                documents, sender.custodian, saved.connection_id, scope=scope
            )
        return sender.service.outcome(
            user_id=sender.custodian,
            connection_id=saved.connection_id,
            scope=scope,
            replayed=saved.replayed,
        )

    return asyncio.run(send())


def held_by_the_business_owner(sender, content):
    """The Business owner links a phone and holds these bytes, unread."""
    owner = SimpleNamespace(**{**vars(sender), "owner": sender.custodian})
    held.link_sender(owner)
    row = held.upload(owner, content=content)
    adopt.inbound(owner, row)
    return row


def reads_once_the_worker_is_done(sender, connection_id) -> int:
    """Take the read that waits for this Business file, if one does. Returns
    the provider calls made so far."""
    asyncio.run(read_receipt(sender.service, sender.custodian, connection_id))
    return sender.extractor.calls


@pytest.mark.parametrize("full", [False, True])
def test_automatic_routing_commits_its_charge_before_the_landing(sender, monkeypatch, full):
    row = adopt.capture(sender)
    adopt.extract_for_business(sender, monkeypatch)
    if full:
        from argus.domain.business.read_budget import ReadBudgetSettings

        sender.service.read_budget.settings = ReadBudgetSettings(per_day=1)
        assert sender.service.read_budget.charge(sender.space, sender.now) is None

    snapshots = []
    original = landing.land

    def before_landing(service, user_id, target):
        snapshots.append((adopt.counts(sender), records(sender), sender.files.owing(target)))
        return original(service, user_id, target)

    monkeypatch.setattr(landing, "land", before_landing)
    assert held.read(sender, row) == "prepared"
    assert snapshots == [((1, int(full)), 0, sender.owner)]
    assert adopt.counts(sender) == (1, int(full))
    assert records(sender) == sender.extractor.calls == 1
    [assigned] = sender.files.list_for_user(sender.owner)
    assert original(sender.service, sender.owner, assigned.assigned_connection_id)
    assert adopt.counts(sender) == (1, int(full))
    assert records(sender) == 1


def test_a_whatsapp_read_spends_the_same_budget_as_the_web(sender, monkeypatch):
    from argus.domain.business.read_budget import ReadBudgetSettings

    sender.service.read_budget.settings = ReadBudgetSettings(per_day=1)
    row = adopt.capture(sender)
    adopt.extract_for_business(sender, monkeypatch)
    assert held.read(sender, row) == "prepared"
    assert adopt.counts(sender) == (1, 0)
    web = upload_to_business(sender, b"%PDF-" + uuid4().bytes)
    assert asyncio.run(
        read_receipt(sender.service, sender.custodian, web.connection_id)
    ) == "business_read_budget_day"
    assert sender.extractor.calls == 1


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


def test_assign_answers_with_the_file_shown_as_reading_and_nothing_else_done(sender):
    row = read_file(sender)
    calls = []
    objects = sender.service.store.objects
    for name in ("get", "put", "copy", "exists"):
        setattr(objects, name, partial(calls.append, name))

    result = answer(sender, row)

    assert (result.status, result.replayed, result.candidate_count) == ("queued", False, 0)
    assert calls == []
    assert marker(sender, row) == ("assigned", False)
    [assigned] = sender.files.list_for_user(sender.owner)
    assert (assigned.assigned_space_id, assigned.assigned_connection_id) == (
        sender.space,
        result.connection_id,
    )
    draft, reading = business_file(sender, result.connection_id)
    assert reading and (draft.status, draft.consent, draft.source_available) == (
        "queued",
        True,
        False,
    )
    assert records(sender) == 0 and adopt.counts(sender) == (0, 1)
    again = answer(sender, row)
    assert (again.connection_id, again.replayed) == (result.connection_id, True)


def test_the_landing_copies_inside_the_bucket_and_builds_the_record_once(sender):
    row = read_file(sender)
    result = answer(sender, row)
    objects = sender.service.store.objects
    moved = []
    get, put = objects.get, objects.put
    objects.get = lambda path: moved.append(path) or get(path)
    objects.put = lambda path, *rest: moved.append(path) or put(path, *rest)

    assert landing.land(sender.service, sender.owner, result.connection_id)

    assert moved == []
    owned = source_path(
        user_id=sender.custodian,
        sha256=sender.service.store.draft(
            user_id=sender.custodian, connection_id=result.connection_id
        ).sha256,
    )
    assert objects.exists(owned)
    draft, reading = business_file(sender, result.connection_id)
    assert not reading and (draft.status, draft.source_available) == ("review_ready", True)
    assert marker(sender, row) == ("assigned", True)
    assert records(sender) == 1 and adopt.counts(sender) == (1, 0)
    assert sender.extractor.calls == 1
    assert landing.land(sender.service, sender.owner, result.connection_id)
    assert records(sender) == 1 and adopt.counts(sender) == (1, 0)


@pytest.mark.parametrize(
    "death",
    [WorkerKilled("worker killed"), psycopg.OperationalError("connection lost")],
    ids=["worker killed", "database gone"],
)
def test_a_landing_that_dies_midway_leaves_no_half_record_and_resumes(
    sender, monkeypatch, death
):
    row = read_file(sender)
    result = answer(sender, row)
    with monkeypatch.context() as patch:

        def die(*args, **kwargs):
            raise death

        patch.setattr(type(sender.service), "_finish_read", die)
        if isinstance(death, WorkerKilled):
            with pytest.raises(WorkerKilled):
                landing.land(sender.service, sender.owner, result.connection_id)
        else:
            assert not landing.land(sender.service, sender.owner, result.connection_id)
    draft, reading = business_file(sender, result.connection_id)
    assert reading and not draft.source_available
    assert marker(sender, row) == ("assigned", False)
    assert records(sender) == 0 and adopt.counts(sender) == (0, 1)

    assert landing.land(sender.service, sender.owner, result.connection_id)
    assert business_file(sender, result.connection_id)[0].status == "review_ready"
    assert records(sender) == 1 and adopt.counts(sender) == (1, 0)


def test_two_workers_land_one_file_once(sender):
    row = read_file(sender)
    result = answer(sender, row)
    with ThreadPoolExecutor(2) as workers:
        done = list(
            workers.map(
                lambda _: landing.land(sender.service, sender.owner, result.connection_id),
                range(2),
            )
        )
    assert done == [True, True]
    assert records(sender) == 1 and adopt.counts(sender) == (1, 0)
    assert marker(sender, row) == ("assigned", True)


def test_a_pass_lands_more_files_than_one_page_lists(sender, monkeypatch):
    monkeypatch.setenv("CUADRAO_WHATSAPP_HELD_READS_PER_DAY", "5")
    rows = [read_file(sender) for _ in range(3)]
    for row in rows:
        answer(sender, row)
    assert len(landing.land_owed(sender.service, page=2)) == 3
    assert [marker(sender, row) for row in rows] == [("assigned", True)] * 3
    assert records(sender) == 3


def test_storage_that_is_down_keeps_the_landing_owed(sender, monkeypatch):
    row = read_file(sender)
    result = answer(sender, row)
    objects = sender.service.store.objects
    with monkeypatch.context() as patch:
        patch.setattr(objects, "copy", down)
        assert not landing.land(sender.service, sender.owner, result.connection_id)
    assert marker(sender, row) == ("assigned", False)
    assert business_file(sender, result.connection_id)[1]
    assert landing.land(sender.service, sender.owner, result.connection_id)
    assert business_file(sender, result.connection_id)[0].status == "review_ready"


def test_a_file_whose_bytes_are_gone_lands_as_unavailable(sender):
    row = read_file(sender)
    result = answer(sender, row)
    objects = sender.service.store.objects
    for path in list(objects.objects):
        objects.remove(path)
    assert landing.land(sender.service, sender.owner, result.connection_id)
    draft, reading = business_file(sender, result.connection_id)
    assert not reading and (draft.status, draft.error_code, draft.source_available) == (
        "needs_attention",
        "document_source_unavailable",
        False,
    )
    assert marker(sender, row) == ("assigned", True) and records(sender) == 0


def test_reading_turned_off_before_the_landing_leaves_the_file_unread(sender):
    row = read_file(sender)
    result = answer(sender, row)
    turn_reading(
        sender.service.business_receipt_consent, sender.space, sender.custodian, False
    )
    assert landing.land(sender.service, sender.owner, result.connection_id)
    draft, reading = business_file(sender, result.connection_id)
    assert not reading
    assert (draft.status, draft.consent, draft.error_code, draft.source_available) == (
        "saved",
        False,
        None,
        True,
    )
    assert marker(sender, row) == ("assigned", True)
    assert records(sender) == 0 and adopt.counts(sender) == (0, 1)


def test_the_sweep_lands_a_file_no_notification_reached(sender, monkeypatch):
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", "true")
    row = read_file(sender)
    result = answer(sender, row)
    jobs = PreparationJobs(sender.service)
    assert jobs._reconcile(
        sender.custodian, result.connection_id, sender.now, type("Report", (), {})()
    ) is None
    assert business_file(sender, result.connection_id)[0].status == "review_ready"
    assert marker(sender, row) == ("assigned", True) and records(sender) == 1


def test_the_sweep_lands_a_file_however_long_it_waited(sender):
    """No worker ran, and no notification is kept for one that starts later."""
    row = read_file(sender)
    result = answer(sender, row)
    sender.now += DISPATCH_WINDOW + timedelta(hours=2)
    PreparationJobs(sender.service).sweep()
    draft, reading = business_file(sender, result.connection_id)
    assert not reading and (draft.status, draft.error_code) == ("review_ready", None)
    assert marker(sender, row) == ("assigned", True)
    assert records(sender) == 1 and adopt.counts(sender) == (1, 0)


@pytest.mark.asyncio
async def test_a_worker_that_starts_lands_what_waited_while_none_ran(sender, monkeypatch):
    row = await asyncio.to_thread(read_file, sender)
    result = await asyncio.to_thread(answer, sender, row)
    sender.now += DISPATCH_WINDOW + timedelta(hours=2)
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", "false")
    worker = DocumentWorker(
        sender.service,
        DocumentJobSettings(idle_poll_seconds=1, sweep_seconds=3600),
        land=partial(landing.land_owed, sender.service),
    )
    stop = asyncio.Event()
    running = asyncio.create_task(worker.run(stop))
    try:

        async def landed():
            while marker(sender, row) != ("assigned", True):
                await asyncio.sleep(0.02)

        await asyncio.wait_for(landed(), 5)
        assert business_file(sender, result.connection_id)[0].status == "review_ready"
        assert records(sender) == 1
    finally:
        stop.set()
        await asyncio.wait_for(running, 7)


def test_storage_down_past_the_window_keeps_the_landing_owed_until_it_returns(
    sender, monkeypatch
):
    row = read_file(sender)
    result = answer(sender, row)
    jobs = PreparationJobs(sender.service)
    with monkeypatch.context() as patch:
        patch.setattr(sender.service.store.objects, "copy", down)
        for _ in range(3):
            sender.now += DISPATCH_WINDOW + timedelta(seconds=1)
            jobs.sweep()
            draft, reading = business_file(sender, result.connection_id)
            assert reading and (draft.status, draft.error_code) == ("queued", None)
            assert marker(sender, row) == ("assigned", False)
    sender.now += timedelta(minutes=1)
    jobs.sweep()
    draft, reading = business_file(sender, result.connection_id)
    assert not reading and (draft.status, draft.source_available) == ("review_ready", True)
    assert marker(sender, row) == ("assigned", True)
    assert records(sender) == 1 and adopt.counts(sender) == (1, 0)


def test_a_sweep_lists_waiting_files_once_and_stops_at_storage_that_is_down(
    sender, monkeypatch
):
    monkeypatch.setenv("CUADRAO_WHATSAPP_HELD_READS_PER_DAY", "5")
    rows = [read_file(sender) for _ in range(3)]
    for row in rows:
        answer(sender, row)
    asked, tried, logged = Counter(), [], []
    files, store = type(sender.files), sender.service.store

    def counting(name, real):
        def counted(self, *args, **kwargs):
            asked[name] += 1
            return real(self, *args, **kwargs)

        return counted

    for name in ("unlanded", "owing"):
        monkeypatch.setattr(files, name, counting(name, getattr(files, name)))
    read_draft = store.draft

    def sweep_read(**key):
        asked["draft"] += 1
        return read_draft(**key)

    def refuse(source, destination):
        tried.append(destination)
        raise SourceStorageUnavailable("down")

    monkeypatch.setattr(store, "draft", sweep_read)
    monkeypatch.setattr(store.objects, "copy", refuse)
    sender.now += DISPATCH_WINDOW + timedelta(seconds=1)
    sink = logger.add(lambda line: logged.append(line.record["message"]), level="WARNING")
    try:
        PreparationJobs(sender.service).sweep()
    finally:
        logger.remove(sink)

    assert asked == {"unlanded": 1, "draft": 1}
    assert len(tried) == 1, "the pass ends at the first file storage refuses"
    assert sum("whatsapp_landing_waits" in line for line in logged) == 1
    assert [marker(sender, row) for row in rows] == [("assigned", False)] * 3
    assert len(landing.land_owed(sender.service)) == 3 and len(tried) == 2


def test_a_pass_that_raises_runs_once_a_sweep_and_ends_no_waiting_file(sender, monkeypatch):
    monkeypatch.setenv("CUADRAO_WHATSAPP_HELD_READS_PER_DAY", "5")
    rows = [read_file(sender) for _ in range(3)]
    results = [answer(sender, row) for row in rows]
    passes = []

    def broken(service):
        passes.append(service)
        raise psycopg.OperationalError("connection lost")

    monkeypatch.setattr(preparation, "land_owed", broken)
    sender.now += DISPATCH_WINDOW + timedelta(seconds=1)
    PreparationJobs(sender.service).sweep()

    assert len(passes) == 1
    assert [marker(sender, row) for row in rows] == [("assigned", False)] * 3
    assert {
        business_file(sender, result.connection_id)[0].status for result in results
    } == {"queued"}


@pytest.mark.parametrize("limit", [50, 1], ids=["one list", "a list the waiting file fills"])
def test_the_window_still_ends_a_capture_whose_bytes_never_arrived(
    sender, monkeypatch, limit
):
    row = read_file(sender)
    result = answer(sender, row)
    objects = sender.service.store.objects
    scope = BusinessSpace(sender.space)
    sender.now += timedelta(seconds=1)
    with monkeypatch.context() as patch:
        patch.setattr(objects, "put", down)
        with pytest.raises(DocumentServiceError, match="document_storage_unavailable"):
            asyncio.run(
                sender.service.upload(
                    user_id=sender.custodian,
                    content=b"%PDF-" + uuid4().bytes,
                    filename="lost.pdf",
                    media_type="application/pdf",
                    scope=scope,
                )
            )
    with sender.pool.connection() as db:
        [(lost,)] = db.execute(
            "select connection_id::text from public.financial_document_extractions"
            " where user_id=%s and connection_id<>%s",
            (sender.custodian, result.connection_id),
        ).fetchall()
    monkeypatch.setattr(objects, "copy", down)
    sender.now += DISPATCH_WINDOW + timedelta(seconds=1)
    PreparationJobs(sender.service).sweep(limit=limit)

    ended = sender.service.get(user_id=sender.custodian, connection_id=lost, scope=scope)
    assert (ended.status, ended.error_code) == (
        "needs_attention",
        "document_source_unavailable",
    )
    assert business_file(sender, result.connection_id)[0].status == "queued"
    assert marker(sender, row) == ("assigned", False)


def test_a_landing_finds_the_bytes_under_the_owner_when_the_held_copy_is_gone(sender):
    """A landing that copied and then died, and whose held copy went after."""
    row = read_file(sender)
    result = answer(sender, row)
    objects = sender.service.store.objects
    sha256 = business_file(sender, result.connection_id)[0].sha256
    kept = source_path(user_id=sender.owner, sha256=sha256)
    assert objects.copy(kept, source_path(user_id=sender.custodian, sha256=sha256)) == "created"
    objects.remove(kept)

    assert landing.land(sender.service, sender.owner, result.connection_id)

    draft, reading = business_file(sender, result.connection_id)
    assert not reading and (draft.status, draft.source_available) == ("review_ready", True)
    assert marker(sender, row) == ("assigned", True) and records(sender) == 1


def no_record_fits(failures):
    def broken(*args, **kwargs):
        failures.append(args)
        raise ValueError("no record fits")

    return broken


@pytest.mark.parametrize("comes_back", ["the same bytes upload again", "a retry"])
def test_a_landing_that_fails_for_good_settles_once_and_keeps_its_bytes(
    sender, monkeypatch, comes_back
):
    content = b"%PDF-" + uuid4().bytes
    row = read_file(sender, content)
    result = answer(sender, row)
    failures = []
    monkeypatch.setattr(type(sender.service), "_rebind_batch", no_record_fits(failures))
    assert landing.land_owed(sender.service) == {result.connection_id}
    assert landing.land_owed(sender.service) == set()
    assert len(failures) == 1

    draft, reading = business_file(sender, result.connection_id)
    assert not reading
    assert (draft.status, draft.consent, draft.error_code, draft.source_available) == (
        "saved",
        False,
        "document_delivery_failed",
        True,
    )
    assert marker(sender, row) == ("assigned", True) and records(sender) == 0
    assert sender.service.store.download_source(
        user_id=sender.custodian, connection_id=result.connection_id
    ) == (draft.media_type, content)

    if comes_back == "a retry":
        again = sender.service.queue(
            user_id=sender.custodian,
            connection_id=result.connection_id,
            consent=True,
            scope=BusinessSpace(sender.space),
        )
        assert (again.connection_id, again.replayed, again.status) == (
            result.connection_id,
            False,
            "queued",
        )
    else:
        again = upload_to_business(sender, content)
        assert (again.connection_id, again.replayed, again.status) == (
            result.connection_id,
            True,
            "saved",
        )
    assert len(failures) == 1 and records(sender) == 0


def test_storage_down_while_a_failed_landing_settles_keeps_it_owed(sender, monkeypatch):
    row = read_file(sender)
    result = answer(sender, row)
    failures = []
    monkeypatch.setattr(type(sender.service), "_rebind_batch", no_record_fits(failures))
    with monkeypatch.context() as patch:
        patch.setattr(sender.service.store.objects, "exists", down)
        assert not landing.land(sender.service, sender.owner, result.connection_id)
    draft, reading = business_file(sender, result.connection_id)
    assert reading and (draft.status, draft.source_available) == ("queued", False)
    assert marker(sender, row) == ("assigned", False)

    assert landing.land(sender.service, sender.owner, result.connection_id)
    draft, reading = business_file(sender, result.connection_id)
    assert not reading
    assert (draft.status, draft.error_code, draft.source_available) == (
        "saved",
        "document_delivery_failed",
        True,
    )
    assert marker(sender, row) == ("assigned", True) and len(failures) == 2


def test_a_landing_whose_held_file_went_keeps_the_bytes_under_the_owner(sender):
    """A landing that copied and then waited, and whose held file went after."""
    row = read_file(sender)
    result = answer(sender, row)
    objects = sender.service.store.objects
    sha256 = business_file(sender, result.connection_id)[0].sha256
    owned = source_path(user_id=sender.custodian, sha256=sha256)
    assert objects.copy(source_path(user_id=sender.owner, sha256=sha256), owned) == "created"
    sender.service.hub.connections.disconnect(
        user_id=sender.owner, connection_id=row.connection_id, now=sender.now
    )

    assert landing.land(sender.service, sender.owner, result.connection_id)

    draft, reading = business_file(sender, result.connection_id)
    assert not reading
    assert (draft.status, draft.error_code, draft.source_available) == (
        "saved",
        "document_delivery_failed",
        True,
    )
    assert marker(sender, row) == ("assigned", True) and records(sender) == 0

def test_the_same_bytes_uploaded_while_a_landing_waits_use_the_saved_read(sender):
    content = b"%PDF-" + uuid4().bytes
    row = read_file(sender, content)
    result = answer(sender, row)

    again = upload_to_business(sender, content)

    assert (again.connection_id, again.replayed, again.status) == (
        result.connection_id,
        True,
        "review_ready",
    )
    assert marker(sender, row) == ("assigned", True)
    assert reads_once_the_worker_is_done(sender, result.connection_id) == 1
    assert records(sender) == 1 and adopt.counts(sender) == (1, 0)


def test_an_upload_that_cannot_land_the_waiting_file_changes_nothing(sender, monkeypatch):
    content = b"%PDF-" + uuid4().bytes
    row = read_file(sender, content)
    result = answer(sender, row)
    with monkeypatch.context() as patch:
        patch.setattr(sender.service.store.objects, "copy", down)
        with pytest.raises(DocumentServiceError, match="document_busy") as refused:
            upload_to_business(sender, content)
    assert refused.value.retryable
    assert marker(sender, row) == ("assigned", False)
    assert sender.service.store.job(
        user_id=sender.custodian, connection_id=result.connection_id
    ) is None

    assert landing.land(sender.service, sender.owner, result.connection_id)
    assert reads_once_the_worker_is_done(sender, result.connection_id) == 1
    assert records(sender) == 1 and adopt.counts(sender) == (1, 0)


@pytest.mark.parametrize("read_first", [False, True], ids=["unread", "read"])
def test_bytes_the_business_already_holds_get_no_other_read_from_an_assignment(
    sender, read_first
):
    content = b"%PDF-" + uuid4().bytes
    row = read_file(sender, content)
    first = upload_to_business(sender, content)
    assert first.status == "queued" and not first.replayed
    reads = reads_once_the_worker_is_done(sender, first.connection_id) if read_first else 1

    result = answer(sender, row)

    assert (result.connection_id, result.replayed) == (first.connection_id, True)
    assert marker(sender, row) == ("assigned", True)
    assert business_file(sender, first.connection_id)[0].status == "review_ready"
    assert reads_once_the_worker_is_done(sender, first.connection_id) == reads
    assert records(sender) == 1


def test_another_senders_assignment_of_the_same_bytes_waits_for_the_landing(sender):
    content = b"%PDF-" + uuid4().bytes
    row = read_file(sender, content)
    result = answer(sender, row)
    theirs = held_by_the_business_owner(sender, content)
    again = dict(user_id=sender.custodian, held_id=theirs.id, business_id=sender.space)

    with pytest.raises(DocumentServiceError, match="document_busy") as refused:
        sender.service.adopt(**again)

    assert refused.value.retryable
    assert marker(sender, row) == ("assigned", False)
    assert sender.service.store.job(
        user_id=sender.custodian, connection_id=result.connection_id
    ) is None
    assert landing.land(sender.service, sender.owner, result.connection_id)
    assert adopt.counts(sender) == (1, 0)
    duplicate = sender.service.adopt(**again)
    assert (duplicate.connection_id, duplicate.replayed) == (result.connection_id, True)
    assert reads_once_the_worker_is_done(sender, result.connection_id) == 1 and records(sender) == 1


def test_an_unread_file_gets_its_first_read_queued_by_the_landing(sender):
    row = adopt.capture(sender)
    adopt.enable(sender)
    result = answer(sender, row)
    store = sender.service.store
    assert store.job(user_id=sender.custodian, connection_id=result.connection_id) is None
    assert landing.land(sender.service, sender.owner, result.connection_id)
    draft, reading = business_file(sender, result.connection_id)
    assert reading and (draft.status, draft.source_available) == ("queued", True)
    assert (
        store.job(user_id=sender.custodian, connection_id=result.connection_id) is not None
    )
    assert sender.extractor.calls == 0 and adopt.counts(sender) == (0, 0)


CHANGES = ["nothing", "reading_off", "no_rnc", "revoked"]


def changed(sender, change):
    adopt.enable(sender)
    if change == "reading_off":
        turn_reading(
            sender.service.business_receipt_consent, sender.space, sender.custodian, False
        )
    with sender.pool.connection() as db:
        if change == "no_rnc":
            db.execute(
                "update public.spaces set business_rnc=null where id=%s", (sender.space,)
            )
        if change == "revoked":
            db.execute(
                "update public.business_client_grants set revoked_at=now() where id=%s",
                (sender.grant,),
            )


@pytest.mark.parametrize("change", CHANGES)
def test_an_assignment_is_proved_only_for_a_business_that_takes_the_files(sender, change):
    changed(sender, change)
    with sender.pool.connection() as db:
        proof = assignable(db, sender.owner, sender.space)
    assert (proof is not None) == (change == "nothing")
    if proof is not None:
        assert proof.owner_id == sender.custodian and proof.consent_id


@pytest.mark.parametrize("change", CHANGES)
def test_the_picker_lists_only_a_business_that_takes_the_files(sender, change):
    changed(sender, change)
    with sender.pool.connection() as db:
        listed = [
            grant.space_id
            for grant in postgres_senders(db).eligible_businesses(sender.owner)
        ]
    assert listed == ([sender.space] if change == "nothing" else [])


@pytest.mark.parametrize("refused", [False, True], ids=["assigned", "refused"])
def test_the_assignment_tells_the_worker_only_when_it_commits(sender, refused):
    row = read_file(sender)
    if refused:
        turn_reading(
            sender.service.business_receipt_consent, sender.space, sender.custodian, False
        )
    with psycopg.connect(shared.DSN, autocommit=True) as listener:
        listener.execute(f"listen {CHANNEL}")
        if refused:
            with pytest.raises(DocumentServiceError, match="business_permission_denied"):
                answer(sender, row)
        else:
            answer(sender, row)
        heard = list(listener.notifies(timeout=0.5, stop_after=1))
    assert len(heard) == (0 if refused else 1)
    assert all(notice.payload == "" for notice in heard)


@pytest.mark.asyncio
async def test_a_notification_lands_the_file_and_an_idle_worker_looks_only_at_its_start(
    sender, monkeypatch
):
    passes = []

    def land_pass() -> int:
        passes.append(1)
        return landing.land_owed(sender.service)

    worker = DocumentWorker(
        sender.service,
        DocumentJobSettings(idle_poll_seconds=1, sweep_seconds=3600),
        wake=DocumentWake(shared.DSN),
        land=land_pass,
    )
    stop = asyncio.Event()
    running = asyncio.create_task(worker.run(stop))
    try:
        await asyncio.sleep(2.5)
        assert passes == [1]
        row = await asyncio.to_thread(read_file, sender)
        result = await asyncio.to_thread(answer, sender, row)

        async def landed():
            while marker(sender, row) != ("assigned", True):
                await asyncio.sleep(0.02)

        await asyncio.wait_for(landed(), 5)
        assert business_file(sender, result.connection_id)[0].status == "review_ready"
        assert records(sender) == 1
    finally:
        stop.set()
        await asyncio.wait_for(running, 7)


def test_the_pool_gets_every_connection_back_as_it_lent_it(sender, monkeypatch):
    """The assignment and the landing begin and end their own transactions."""
    row = read_file(sender)
    with pytest.raises(DocumentServiceError, match="business_permission_denied"):
        sender.service.adopt(
            user_id=sender.owner, held_id=row.id, business_id=str(uuid4())
        )
    result = answer(sender, row)
    with monkeypatch.context() as patch:
        patch.setattr(type(sender.service), "_finish_read", killed)
        with pytest.raises(WorkerKilled):
            landing.land(sender.service, sender.owner, result.connection_id)
    assert landing.land(sender.service, sender.owner, result.connection_id)

    with ExitStack() as held_open:
        every = [
            held_open.enter_context(sender.pool.connection())
            for _ in range(sender.pool.max_size)
        ]
        assert [
            (db.autocommit, db.info.transaction_status.name) for db in every
        ] == [(False, "IDLE")] * len(every)
    assert records(sender) == 1


def _disconnect(sender, connection_id):
    sender.service.hub.connections.disconnect(
        user_id=sender.custodian, connection_id=connection_id, now=sender.now
    )


def _change(statement):
    def changed(sender, connection_id):
        with sender.pool.connection() as db:
            db.execute(statement, (connection_id,))

    return changed


STAGED_NO_MORE = {
    "its bytes arrived": _change(
        "update public.financial_document_extractions set"
        " draft=draft||'{\"source_available\":true}' where connection_id=%s"
    ),
    "it was settled": _change(
        "update public.financial_document_extractions set"
        " draft=draft||'{\"status\":\"needs_attention\"}' where connection_id=%s"
    ),
    "a read was asked for it": _change(
        "update public.financial_document_extractions set"
        " preparation_job='{}' where connection_id=%s"
    ),
    "it was disconnected": _disconnect,
    "no assigned file points at it": _change(
        "update public.whatsapp_held_files set"
        " assigned_connection_id=gen_random_uuid() where assigned_connection_id=%s"
    ),
}


@pytest.mark.parametrize("change", STAGED_NO_MORE)
def test_only_the_file_an_assignment_staged_owes_a_landing(sender, change):
    row = read_file(sender)
    result = answer(sender, row)
    assert marker(sender, row) == ("assigned", False)
    assert (sender.owner, result.connection_id) in {
        found[:2] for found in sender.files.unlanded(1000)
    }
    STAGED_NO_MORE[change](sender, result.connection_id)

    assert sender.files.owing(result.connection_id) is None
    assert result.connection_id not in {
        found[1] for found in sender.files.unlanded(1000)
    }
    assert landing.land_owed(sender.service) == set()
    assert landing.land(sender.service, sender.owner, result.connection_id)
    assert records(sender) == 0 and adopt.counts(sender) == (0, 1)


def test_held_reads_ignore_a_column_they_do_not_know(sender):
    """A later migration adds its column before this code knows of it."""
    with psycopg.connect(shared.DSN, autocommit=True) as db:
        db.execute(
            "alter table public.whatsapp_held_files"
            " add column added_later text not null default 'unknown'"
        )
    try:
        row = read_file(sender)
        again = sender.files.hold(
            user_id=sender.owner,
            sender_link_id=row.sender_link_id,
            provider_message_key=row.provider_message_key,
            connection_id=row.connection_id,
            reason="no_match",
            now=sender.now,
        )
        assert again.id == row.id
        assert [file.id for file in sender.files.list_for_user(sender.owner)] == [row.id]
        [waiting] = sender.files.waiting_for_user(sender.owner)
        assert waiting.held.id == row.id
        with sender.files.assignment(sender.owner, row.id) as (_, locked):
            assert locked.id == row.id
        result = answer(sender, row)
        assert landing.land(sender.service, sender.owner, result.connection_id)
        assert business_file(sender, result.connection_id)[0].status == "review_ready"
        assert marker(sender, row) == ("assigned", True)
    finally:
        with psycopg.connect(shared.DSN, autocommit=True) as db:
            db.execute("alter table public.whatsapp_held_files drop column added_later")
