"""The pull worker on real Postgres: one taker per attempt, one cap for all."""

import asyncio
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from argus.domain.db_timing import connect_document_listener
from argus.domain.ingestion.connections_postgres import PostgresConnectionRepository
from argus.domain.ingestion.documents import wake as document_wake
from argus.domain.ingestion.documents import worker as document_worker
from argus.domain.ingestion.documents.config import DocumentJobSettings
from argus.domain.ingestion.documents.jobs import (
    DISPATCH_WINDOW,
    PreparationJobs,
    run_attempt,
)
from argus.domain.ingestion.documents.models import ExtractionBatch
from argus.domain.ingestion.documents.service import DocumentsService
from argus.domain.ingestion.documents.store_postgres import PostgresDocumentStore
from argus.domain.ingestion.documents.wake import DocumentWake
from argus.domain.ingestion.documents.worker import DocumentWorker
from argus.domain.owner_scope import PERSONAL
from psycopg import OperationalError
from psycopg_pool import ConnectionPool

from tests import test_document_jobs_postgres as support
from tests import test_financial_accounts_postgres as shared
from tests.document_extractor_support import start_request
from tests.document_sources_support import source_objects
from workflows.document_job import postgres_documents_service

users = shared.users
pytestmark = pytest.mark.skipif(
    not shared.DSN, reason="ARGUS_DISPOSABLE_DATABASE_URL is not configured"
)


class Gauge(support.Extractor):
    """Measures reads at once. Each read holds long enough to overlap the next."""

    def __init__(self) -> None:
        super().__init__()
        self.running, self.peak = 0, 0
        self.read: list[str] = []

    async def extract(self, **kwargs: Any) -> ExtractionBatch:
        await start_request(kwargs)
        self.read.append(kwargs["connection_id"])
        self.running += 1
        self.peak = max(self.peak, self.running)
        await asyncio.sleep(0.05)
        self.running -= 1
        return await super().extract(**kwargs)


@pytest.fixture
def pool() -> Iterator[ConnectionPool]:
    with ConnectionPool(shared.DSN, min_size=4, max_size=4) as opened:
        opened.wait()
        yield opened


@pytest.fixture
def other_pool() -> Iterator[ConnectionPool]:
    with ConnectionPool(shared.DSN, min_size=4, max_size=4) as opened:
        opened.wait()
        yield opened


@pytest.fixture
def prior_documents(
    request: pytest.FixtureRequest, pool: ConnectionPool
) -> Iterator[tuple[DocumentsService, str, str, str] | None]:
    if not getattr(request, "param", False):
        yield None
        return
    with pool.connection() as connection:
        people = shared._create_users(connection, ("previous", False))
    owner = people["previous"]
    api = support.instance(pool, support.Clock(), support.Extractor())

    async def seed() -> tuple[str, str]:
        pending, settled = await waiting(api.service, owner, 2)
        api.jobs.start(user_id=owner, connection_id=settled)
        [attempt] = api.attempts(settled)
        assert await run_attempt(api.service, settled, attempt) == "prepared"
        return pending, settled

    try:
        pending, settled = asyncio.run(seed())
        yield api.service, owner, pending, settled
    finally:
        with pool.connection() as connection:
            shared._delete_users(connection, people)


@pytest.fixture(autouse=True)
def isolated_queue(
    pool: ConnectionPool, prior_documents: tuple[DocumentsService, str, str, str] | None
) -> None:
    clear_waiting_queue(pool)


def clear_waiting_queue(pool: ConnectionPool) -> None:
    with pool.connection() as connection:
        unfinished = connection.execute(
            "select d.user_id::text,d.connection_id::text "
            "from public.financial_document_extractions d "
            "join public.financial_source_connections c on c.id=d.connection_id "
            "and c.user_id=d.user_id where c.source='statement' "
            "and c.status <> 'disconnected' and (d.draft->>'status' in "
            "('queued','preparing') or (d.draft->>'status'='needs_attention' "
            "and (d.preparation_job->>'retry')::boolean))"
        ).fetchall()
    store = PostgresDocumentStore(pool, source_objects())
    for owner, connection_id in unfinished:
        store.forget(user_id=owner, connection_id=connection_id)


def puller(service: DocumentsService, *mine: str) -> PreparationJobs:
    """Pull-mode jobs whose sweep sees only this test's rows."""

    service.store.pending = lambda *, now, limit: [  # type: ignore[method-assign]
        (service.store.owner(connection_id=connection), connection) for connection in mine
    ]
    return PreparationJobs(service)


async def waiting(service: DocumentsService, owner: str, count: int) -> list[str]:
    jobs = PreparationJobs(service)
    connections = []
    for _ in range(count):
        connection = await support.capture(service, owner)
        jobs.start(user_id=owner, connection_id=connection)
        connections.append(connection)
        service.hub.clock.now += timedelta(seconds=1)
    return connections


def observations(pool: ConnectionPool, owner: str, connection_id: str) -> int:
    with pool.connection() as connection:
        return connection.execute(
            "select count(distinct event_id) from public.financial_import_observations "
            "where user_id=%s and connection_id=%s",
            (owner, connection_id),
        ).fetchone()[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "prior_documents", [False, True], ids=["empty-queue", "prior-pending-read"], indirect=True
)
async def test_racing_pullers_take_each_attempt_once_and_stop_at_the_cap(
    pool: ConnectionPool,
    other_pool: ConnectionPool,
    users: dict[str, str],
    prior_documents: tuple[DocumentsService, str, str, str] | None,
) -> None:
    clock = support.Clock()
    api = support.instance(pool, clock, support.Extractor())
    owners = [users["owner"], users["other"]] * 3
    connections = []
    for owner in owners:
        connections.extend(await waiting(api.service, owner, 1))
    owners_by_connection = dict(zip(connections, owners, strict=True))
    stores = [
        PostgresDocumentStore(racing, source_objects()) for racing in (pool, other_pool)
    ]
    barrier = threading.Barrier(8)

    def race(store: PostgresDocumentStore) -> tuple[str, str] | None:
        barrier.wait(10)
        return store.pull(now=clock(), cap=3)

    with ThreadPoolExecutor(8) as racers:
        results = list(racers.map(race, stores * 4))

    taken = [result for result in results if result is not None]
    assert sorted(connection for connection, _ in taken) == sorted(connections[:3])
    assert all(
        api.service.store.job(
            user_id=owners_by_connection[connection], connection_id=connection
        ).attempt_id
        == attempt_id
        for connection, attempt_id in taken
    )
    if prior_documents is not None:
        previous, owner, pending, settled = prior_documents
        assert previous.store.draft(user_id=owner, connection_id=pending) is None
        assert previous.hub.connections.get(
            user_id=owner, connection_id=pending, scope=PERSONAL
        ).id == pending
        assert previous.get(
            user_id=owner, connection_id=settled, scope=PERSONAL
        ).status == "review_ready"
        assert previous.store.source(user_id=owner, connection_id=settled) is not None


@pytest.mark.asyncio
async def test_two_workers_share_one_cap_and_read_each_receipt_once(
    pool: ConnectionPool,
    other_pool: ConnectionPool,
    users: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ARGUS_DOCUMENT_EXTRACTION_ENABLED", "true")
    monkeypatch.setattr(document_worker, "POLL_SECONDS", 0.01)

    async def no_sweep(*_: Any) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(document_worker, "sweep_forever", no_sweep)
    clock, gauge, owner = support.Clock(), Gauge(), users["owner"]
    first = support.instance(pool, clock, gauge)
    second = support.instance(other_pool, clock, gauge)
    connections = await waiting(first.service, owner, 9)
    settings = DocumentJobSettings(max_reads=3)
    stop = asyncio.Event()
    workers = [
        asyncio.create_task(DocumentWorker(api.service, settings).run(stop))
        for api in (first, second)
    ]

    def settled() -> bool:
        return all(
            first.service.get(
                user_id=owner, connection_id=connection, scope=PERSONAL
            ).status
            == "review_ready"
            for connection in connections
        )

    deadline = time.monotonic() + 30
    while not settled():
        assert time.monotonic() < deadline, "reads did not finish"
        await asyncio.sleep(0.02)
    stop.set()
    await asyncio.gather(*workers)

    assert gauge.peak == 3, "measured across both workers"
    assert sorted(gauge.read) == sorted(connections)


@pytest.mark.asyncio
async def test_a_read_that_runs_outside_the_pull_counts_against_the_cap(
    pool: ConnectionPool, users: dict[str, str]
) -> None:
    clock = support.Clock()
    api = support.instance(pool, clock, support.Extractor())
    store = api.service.store
    elsewhere, next_up = await waiting(api.service, users["owner"], 2)
    assert api.service.hub.connections.lease(
        connection_id=elsewhere, holder="api-process", now=clock()
    )

    assert store.pull(now=clock(), cap=1) is None
    taken = store.pull(now=clock(), cap=2)
    assert taken is not None
    assert taken[0] == next_up


@pytest.mark.asyncio
async def test_pull_takes_only_a_live_current_attempt(
    pool: ConnectionPool, users: dict[str, str]
) -> None:
    clock, owner = support.Clock(), users["owner"]
    api = support.instance(pool, clock, support.Extractor())
    store, service = api.service.store, api.service
    gone, edited, current = await waiting(service, owner, 3)
    PostgresConnectionRepository(pool).disconnect(
        user_id=owner, connection_id=gone, now=clock()
    )
    draft = store.draft(user_id=owner, connection_id=edited)
    service._update(owner, draft, consent=True)

    taken = store.pull(now=clock(), cap=3)

    job = store.job(user_id=owner, connection_id=current)
    assert taken == (current, job.attempt_id)
    assert job.dispatched_at == clock()
    assert store.pull(now=clock(), cap=3) is None


@pytest.mark.asyncio
async def test_a_kill_before_the_marker_reads_once_and_records_once(
    pool: ConnectionPool, users: dict[str, str]
) -> None:
    clock, extractor, owner = support.Clock(), support.Extractor(), users["owner"]
    service = postgres_documents_service(pool, source_objects(), extractor)
    service.hub.clock = clock
    gated = support.GatedStore(pool, blocked=1)
    service.store = gated
    [connection] = await waiting(service, owner, 1)
    jobs = puller(service, connection)
    dead = asyncio.create_task(
        run_attempt(service, *service.store.pull(now=clock(), cap=3))
    )
    while gated.entered == 0:
        await asyncio.sleep(0.01)

    assert service.store.pull(now=clock(), cap=1) is None, "the dead read holds a slot"
    clock.now += DISPATCH_WINDOW + timedelta(seconds=1)
    assert jobs.sweep().redispatched == [connection]

    assert await run_attempt(service, *gated.pull(now=clock(), cap=3)) == "prepared"
    gated.release.set()
    assert await dead == "document_lease_lost"

    assert extractor.calls == 1
    assert observations(pool, owner, connection) == 1


@pytest.mark.asyncio
async def test_a_kill_after_the_marker_is_read_once_more_and_records_once(
    pool: ConnectionPool, users: dict[str, str]
) -> None:
    clock, extractor, owner = support.Clock(), support.Extractor(hang=True), users["owner"]
    service = postgres_documents_service(pool, source_objects(), extractor)
    service.hub.clock = clock
    [connection] = await waiting(service, owner, 1)
    jobs = puller(service, connection)
    dead = asyncio.create_task(
        run_attempt(service, *service.store.pull(now=clock(), cap=3))
    )
    while extractor.calls == 0:
        await asyncio.sleep(0.01)

    clock.now += DISPATCH_WINDOW + timedelta(seconds=1)
    assert jobs.sweep().rerun == [connection]
    draft = service.get(user_id=owner, connection_id=connection, scope=PERSONAL)
    assert (draft.status, draft.error_code) == ("queued", None)

    assert await run_attempt(service, *service.store.pull(now=clock(), cap=3)) == (
        "prepared"
    )
    extractor.release.set()
    assert await dead == "document_lease_lost"

    assert extractor.calls == 2
    assert observations(pool, owner, connection) == 1
    assert jobs.sweep().rerun == []



class ReadGate:
    """Pause one real repository operation without holding a database connection."""

    def __init__(self) -> None:
        self.entered, self.release = threading.Event(), threading.Event()
        self.timed_out = False

    def wait(self) -> None:
        self.entered.set()
        self.timed_out = not self.release.wait(5)


def pause_read(
    service: DocumentsService, group: str, patch: pytest.MonkeyPatch
) -> ReadGate:
    gate = ReadGate()
    repo = service.hub.connections
    target, name, after = {
        "open": (repo, "lease", True),
        "paid": (service.store, "mark_provider_call", False),
        "finish": (service.store, "save", False),
        "release": (repo, "release", False),
    }[group]
    operation = getattr(target, name)

    def paused(**kwargs: Any) -> Any:
        if after:
            result = operation(**kwargs)
            if result:
                gate.wait()
            return result
        gate.wait()
        return operation(**kwargs)

    patch.setattr(target, name, paused)
    return gate


async def reached(gate: ReadGate) -> None:
    assert await asyncio.to_thread(gate.entered.wait, 8), "the read reached its group"
    assert not gate.timed_out, "another task must run while the repository is waiting"


@pytest.mark.asyncio
@pytest.mark.parametrize("group", ["open", "paid", "finish", "release"])
async def test_stop_waits_for_the_read_group_before_releasing(
    pool: ConnectionPool,
    other_pool: ConnectionPool,
    users: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    group: str,
) -> None:
    clock, extractor, owner = support.Clock(), support.Extractor(), users["owner"]
    service = postgres_documents_service(pool, source_objects(), extractor)
    recovery = postgres_documents_service(other_pool, source_objects(), extractor)
    service.hub.clock = recovery.hub.clock = clock
    [connection] = await waiting(service, owner, 1)
    jobs = puller(recovery, connection)
    attempt = service.store.pull(now=clock(), cap=1)
    assert attempt is not None
    repo = recovery.hub.connections
    with monkeypatch.context() as patch:
        gate = pause_read(service, group, patch)
        running = asyncio.create_task(run_attempt(service, *attempt))
        try:
            await reached(gate)
            holder = repo.get_any_scope(user_id=owner, connection_id=connection).lease_holder
            assert holder is not None
            running.cancel()
            await asyncio.sleep(0.05)
            assert not running.done(), "a cancelled read is still responsible for its thread"
            assert repo.get_any_scope(user_id=owner, connection_id=connection).lease_holder == holder
            running.cancel()  # A repeated stop may not release the still-running thread either.
            await asyncio.sleep(0.05)
            assert not running.done()
        finally:
            gate.release.set()
            await asyncio.gather(running, return_exceptions=True)
    assert running.cancelled()
    assert repo.get_any_scope(user_id=owner, connection_id=connection).lease_holder is None
    if recovery.get(user_id=owner, connection_id=connection, scope=PERSONAL).status != "review_ready":
        clock.now += DISPATCH_WINDOW + timedelta(seconds=1)
        await asyncio.to_thread(jobs.sweep)
        retried = recovery.store.pull(now=clock(), cap=1)
        assert retried is not None
        assert await run_attempt(recovery, *retried) == "prepared"
    assert recovery.get(user_id=owner, connection_id=connection, scope=PERSONAL).status == "review_ready"
    assert observations(pool, owner, connection) == 1
    assert extractor.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("group", ["open", "paid", "finish", "release"])
async def test_a_read_group_cannot_write_after_another_worker_takes_its_lease(
    pool: ConnectionPool,
    other_pool: ConnectionPool,
    users: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    group: str,
) -> None:
    clock, extractor, owner = support.Clock(), support.Extractor(), users["owner"]
    service = postgres_documents_service(pool, source_objects(), extractor)
    recovery = postgres_documents_service(other_pool, source_objects(), extractor)
    service.hub.clock = recovery.hub.clock = clock
    [connection] = await waiting(service, owner, 1)
    jobs = puller(recovery, connection)
    attempt = service.store.pull(now=clock(), cap=1)
    assert attempt is not None
    repo = recovery.hub.connections
    with monkeypatch.context() as patch:
        gate = pause_read(service, group, patch)
        running = asyncio.create_task(run_attempt(service, *attempt))
        try:
            await reached(gate)
            clock.now += DISPATCH_WINDOW + timedelta(seconds=1)
            if group == "release":
                assert repo.lease(connection_id=connection, holder="next-worker", now=clock())
            else:
                report = await asyncio.to_thread(jobs.sweep)
                assert connection in (report.redispatched + report.rerun)
                taken = recovery.store.pull(now=clock(), cap=1)
                assert taken is not None and taken != attempt
                assert await run_attempt(recovery, *taken) == "prepared"
        finally:
            gate.release.set()
            [old] = await asyncio.gather(running, return_exceptions=True)
    if group == "release":
        assert old == "prepared"
        assert repo.get_any_scope(user_id=owner, connection_id=connection).lease_holder == "next-worker"
        repo.release(connection_id=connection, holder="next-worker")
    else:
        assert old in {"document_attempt_superseded", "document_lease_lost"}
    assert recovery.get(user_id=owner, connection_id=connection, scope=PERSONAL).status == "review_ready"
    assert observations(pool, owner, connection) == 1
    assert extractor.calls == (2 if group == "finish" else 1)


@pytest.mark.asyncio
async def test_two_workers_on_one_attempt_send_and_deliver_it_once(
    pool: ConnectionPool,
    other_pool: ConnectionPool,
    users: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock, extractor, owner = support.Clock(), support.Extractor(), users["owner"]
    first = postgres_documents_service(pool, source_objects(), extractor)
    second = postgres_documents_service(other_pool, source_objects(), extractor)
    first.hub.clock = second.hub.clock = clock
    [connection] = await waiting(first, owner, 1)
    attempt = first.store.pull(now=clock(), cap=1)
    assert attempt is not None
    with monkeypatch.context() as patch:
        gate = pause_read(first, "open", patch)
        running = asyncio.create_task(run_attempt(first, *attempt))
        try:
            await reached(gate)
            assert await run_attempt(second, *attempt) == "document_busy"
            assert extractor.calls == 0
        finally:
            gate.release.set()
            [result] = await asyncio.gather(running, return_exceptions=True)
    assert result == "prepared"
    assert extractor.calls == 1
    assert observations(pool, owner, connection) == 1

@pytest.mark.asyncio
async def test_worker_loop_shutdown_keeps_the_lease_until_its_thread_finishes(
    pool: ConnectionPool,
    users: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock, extractor, owner = support.Clock(), support.Extractor(), users["owner"]
    service = postgres_documents_service(pool, source_objects(), extractor)
    service.hub.clock = clock
    [connection] = await waiting(service, owner, 1)
    drained = threading.Event()
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", "true")
    monkeypatch.setattr(document_worker, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(document_worker, "CANCEL_SECONDS", 0.02)

    with monkeypatch.context() as patch:
        gate = pause_read(service, "finish", patch)

        def process() -> None:
            async def main() -> None:
                stop = asyncio.Event()
                worker = DocumentWorker(service, DocumentJobSettings(drain_seconds=0.01))
                running = asyncio.create_task(worker.run(stop))
                assert await asyncio.to_thread(gate.entered.wait, 8)
                stop.set()
                await running
                drained.set()

            # The worker process closes its loop after the bounded drain.
            asyncio.run(main())

        running = asyncio.create_task(asyncio.to_thread(process))
        try:
            assert await asyncio.to_thread(drained.wait, 8)
            await asyncio.sleep(0.1)  # Let asyncio.run cancel the remaining tasks.
            assert not gate.timed_out
            row = service.hub.connections.get_any_scope(user_id=owner, connection_id=connection)
            assert row.lease_holder is not None, "loop shutdown cannot abandon a live write"
        finally:
            gate.release.set()
            await running
    assert service.get(user_id=owner, connection_id=connection, scope=PERSONAL).status == "review_ready"
    assert service.hub.connections.get_any_scope(user_id=owner, connection_id=connection).lease_holder is None
    assert extractor.calls == 1
    assert observations(pool, owner, connection) == 1


def test_the_worker_command_starts_and_stops_on_sigterm() -> None:
    env = {
        **os.environ,
        "CUADRAO_DOCUMENT_EXTRACTION_ENABLED": "false",
        "ARGUS_WORKFLOW_DATABASE_URL": shared.DSN,
        "SUPABASE_URL": os.environ.get("ARGUS_LOCAL_SUPABASE_URL", "http://127.0.0.1:9"),
        "SUPABASE_SERVICE_ROLE_KEY": "not-a-key",
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "workflows.document_worker"],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    watchdog = threading.Timer(60, process.kill)
    watchdog.start()
    try:
        for line in process.stdout:
            if "Document worker started" in line:
                break
        process.send_signal(signal.SIGTERM)
        assert process.wait(30) == 0
    finally:
        watchdog.cancel()
        process.kill()


async def listener_pid(pool, *, different_from=None) -> int:
    for _ in range(200):
        with pool.connection() as observer:
            (pids,) = observer.execute(
                "select array(select pid from pg_stat_activity"
                " where application_name='cuadrao-documents-listener'"
                " and query='LISTEN cuadrao_document_jobs' and state='idle')"
            ).fetchone()
        newer = [pid for pid in pids if pid != different_from]
        if newer:
            assert len(pids) == 1
            return newer[0]
        await asyncio.sleep(0.01)
    pytest.fail("The dedicated session did not listen.")


@pytest.mark.asyncio
@pytest.mark.parametrize("commit", [True, False], ids=["commit_wakes", "rollback_backstop"])
async def test_committed_notice_wakes_the_reader_and_the_old_poll_still_works(
    pool, users, monkeypatch, commit,
):
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", "true")
    monkeypatch.setattr(document_worker, "POLL_SECONDS", 5 if commit else 1)
    gauge = Gauge()
    api = support.instance(pool, support.Clock(), gauge)
    worker = DocumentWorker(
        api.service, DocumentJobSettings(idle_poll_seconds=5), wake=DocumentWake(shared.DSN)
    )
    napping = asyncio.Event()
    nap = worker._nap

    async def record_nap(stop, seconds):
        napping.set()
        await nap(stop, seconds)

    monkeypatch.setattr(worker, "_nap", record_nap)
    stop = asyncio.Event()
    running = asyncio.create_task(worker.run(stop))
    try:
        await asyncio.wait_for(napping.wait(), 3)
        await listener_pid(pool)
        with pool.connection() as sender:
            [connection] = await waiting(api.service, users["owner"], 1)
            sender.execute("select pg_notify('cuadrao_document_jobs','')")
            await asyncio.sleep(0.05)
            assert gauge.read == []
            if commit:
                sender.commit()
            else:
                sender.rollback()
                await asyncio.sleep(0.15)
                assert gauge.read == []

        async def read_started():
            while not gauge.read:
                await asyncio.sleep(0.01)

        await asyncio.wait_for(read_started(), 1 if commit else 3)
        assert gauge.read == [connection]
    finally:
        stop.set()
        await asyncio.wait_for(running, 7)
    with pool.connection() as observer:
        assert observer.execute(
            "select count(*) from pg_stat_activity"
            " where application_name='cuadrao-documents-listener'"
        ).fetchone() == (0,)


@pytest.mark.asyncio
async def test_the_next_poll_reopens_a_lost_document_listener(pool, monkeypatch):
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", "true")
    monkeypatch.setattr(document_worker, "POLL_SECONDS", 0.1)
    api = support.instance(pool, support.Clock(), Gauge())
    worker = DocumentWorker(
        api.service, DocumentJobSettings(idle_poll_seconds=1), wake=DocumentWake(shared.DSN)
    )
    stop = asyncio.Event()
    running = asyncio.create_task(worker.run(stop))
    try:
        first = await listener_pid(pool)
        with pool.connection() as observer:
            assert observer.execute("select pg_terminate_backend(%s)", (first,)).fetchone() == (True,)
        assert await listener_pid(pool, different_from=first) != first
    finally:
        stop.set()
        await asyncio.wait_for(running, 3)


STOP_SECONDS = 3


async def wait_dropping_one_cancel() -> None:
    """psycopg's socket waits on Python 3.10 can return through one cancel."""
    try:
        await asyncio.Event().wait()
    except asyncio.CancelledError:
        pass
    await asyncio.Event().wait()


class ListensDroppingOneCancel:
    def __init__(self, connection) -> None:
        self.connection = connection

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> None:
        await self.connection.__aexit__(*exc)

    async def execute(self, query: str) -> None:
        await self.connection.execute(query)

    async def notifies(self):
        try:
            async for notice in self.connection.notifies():
                yield notice
        except asyncio.CancelledError:
            pass
        async for notice in self.connection.notifies():
            yield notice


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["connecting", "listening", "reconnecting"])
async def test_a_stop_ends_the_worker_promptly_in_every_listener_phase(pool, monkeypatch, phase):
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", "false")
    monkeypatch.setattr(document_worker, "POLL_SECONDS", 0.1)
    attempts: list[str] = []
    connecting = asyncio.Event()

    async def connect(url: str):
        attempts.append(url)
        if phase == "listening":
            return ListensDroppingOneCancel(await connect_document_listener(url))
        if phase == "reconnecting" and len(attempts) == 1:
            raise OperationalError("the listener's database is down")
        connecting.set()
        await wait_dropping_one_cancel()

    monkeypatch.setattr(document_wake, "connect_document_listener", connect)
    api = support.instance(pool, support.Clock(), Gauge())
    worker = DocumentWorker(
        api.service, DocumentJobSettings(idle_poll_seconds=1), wake=DocumentWake(shared.DSN)
    )
    stop = asyncio.Event()
    running = asyncio.create_task(worker.run(stop))
    try:
        if phase == "listening":
            await listener_pid(pool)
        else:
            await asyncio.wait_for(connecting.wait(), 3)
        assert len(attempts) == (2 if phase == "reconnecting" else 1)
        stop.set()
        started = time.monotonic()
        await asyncio.wait({running}, timeout=STOP_SECONDS)
        assert running.done(), f"the worker still waits on its listener while {phase}"
        assert time.monotonic() - started < STOP_SECONDS
    finally:
        stop.set()
        while not running.done():
            running.cancel()
            await asyncio.wait({running}, timeout=0.1)
    with pool.connection() as observer:
        assert observer.execute(
            "select count(*) from pg_stat_activity"
            " where application_name='cuadrao-documents-listener'"
        ).fetchone() == (0,)


@pytest.mark.asyncio
async def test_shutdown_waits_on_a_listener_that_never_stops_only_for_its_bound(monkeypatch):
    released, ended = asyncio.Event(), asyncio.Event()

    async def never_stops(url: str):
        try:
            while not released.is_set():
                try:
                    await released.wait()
                except asyncio.CancelledError:
                    pass
            raise OperationalError("released")
        finally:
            ended.set()

    monkeypatch.setattr(document_wake, "connect_document_listener", never_stops)
    wake = DocumentWake(shared.DSN)
    wake.arm()
    await asyncio.sleep(0)
    started = time.monotonic()
    closing = asyncio.create_task(wake.close())
    await asyncio.wait({closing}, timeout=5)
    waited = time.monotonic() - started
    released.set()
    await asyncio.wait_for(ended.wait(), 1)
    await closing
    assert document_wake.CLOSE_SECONDS <= waited < document_wake.CLOSE_SECONDS + 0.5
