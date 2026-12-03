"""Pull mode: a queued read waits on its row until a worker takes it."""

import asyncio
import json
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from threading import Event as ThreadEvent
from typing import Any

import pytest
import yaml
from argus.api.documents import dispatch_preparation, documents_service
from argus.domain.ingestion.connections import DEFAULT_LEASE
from argus.domain.ingestion.documents import breaker as breaking
from argus.domain.ingestion.documents import extractor as extraction
from argus.domain.ingestion.documents import preparation
from argus.domain.ingestion.documents import worker as document_worker
from argus.domain.ingestion.documents.config import (
    CANCEL_SECONDS,
    PROVIDER_CALLS_PER_READ,
    DocumentExtractionSettings,
    DocumentJobSettings,
    call_lease,
    call_seconds,
    call_timeout_seconds,
    load_document_job_settings,
    read_seconds,
)
from argus.domain.ingestion.documents.jobs import (
    DISPATCH_WINDOW,
    MAX_ATTEMPTS,
    OUTCOME_UNKNOWN,
    READ_DEADLINE,
    PreparationJobs,
    SweepReport,
    run_attempt,
)
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    DraftProposal,
    ExtractionBatch,
    PreparationJob,
)
from argus.domain.ingestion.documents.objects import source_path
from argus.domain.ingestion.documents.service import (
    DocumentServiceError,
    DocumentsService,
)
from argus.domain.ingestion.documents.worker import DocumentWorker
from argus.domain.ingestion.sink import SubmitResult
from argus.domain.owner_scope import PERSONAL
from argus.llm import openrouter
from loguru import logger

from tests.document_extractor_support import start_request
from tests.document_reads_support import read_receipt, refused_while_another_records
from tests.ingestion import test_document_jobs_api as api
from tests.ingestion import test_document_jobs_recharge as support
from tests.ingestion.test_document_timeout_retry import OK, Provider
from tests.ingestion.test_read_budget_local_refusals import poppler

rig = support.rig
jobs_env = api.jobs_env
jobs_client = api.jobs_client
reader = api.reader
reads_finish_inside_the_request = api.reads_finish_inside_the_request

OWNER = "owner"
ROOT = Path(__file__).resolve().parents[2]
# The host's shutdown delay must exceed the drain by this much; Render allows 300 s.
HOST_SHUTDOWN_MARGIN_SECONDS, HOST_SHUTDOWN_MAX_SECONDS = 5, 300
JOB_SETTINGS = {
    "CUADRAO_DOCUMENT_JOBS_MAX_READS": "3",
    "CUADRAO_DOCUMENT_JOBS_DRAIN_SECONDS": f"{call_seconds():g}",
    # The Eliminados countdown promises the purge wherever the button shows.
    "CUADRAO_DOCUMENT_PURGE_EVERY_SECONDS": (
        f"{DocumentJobSettings.model_fields['purge_every_seconds'].default:g}"
    ),
}
# Deleted with the one read path (issue 1795): nothing may declare them again.
REMOVED_SETTINGS = (
    "CUADRAO_DOCUMENT_JOBS_ENABLED",
    "CUADRAO_DOCUMENT_JOBS_PULL_ENABLED",
    "CUADRAO_DOCUMENT_JOBS_WORKFLOW_TASK",
)




class Gauge(support.Extractor):
    """Extraction that measures reads at once and holds each until released."""

    def __init__(self) -> None:
        super().__init__()
        self.running, self.peak = 0, 0
        self.read: list[str] = []
        self.release = asyncio.Event()

    async def extract(self, **kwargs: Any) -> ExtractionBatch:
        await start_request(kwargs)
        self.read.append(kwargs["connection_id"])
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            await self.release.wait()
        finally:
            self.running -= 1
        return await super().extract(**kwargs)


def read(service: DocumentsService, connection: str) -> DocumentDraft:
    return service.get(user_id=OWNER, connection_id=connection, scope=PERSONAL)


def attempt(service: DocumentsService, connection: str) -> PreparationJob:
    job = service.store.job(user_id=OWNER, connection_id=connection)
    assert job is not None
    return job


def settings(**changes: Any) -> DocumentJobSettings:
    return DocumentJobSettings(
        **{"max_reads": 3, "sweep_seconds": 3600, "drain_seconds": 5, **changes}
    )


async def until(predicate: Callable[[], bool], seconds: float = 5.0) -> None:
    deadline = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < deadline, "condition not reached"
        await asyncio.sleep(0.005)


@pytest.fixture
def pull(rig):
    service, _, clock, extractor, _ = rig
    return service, PreparationJobs(service), clock, extractor


@pytest.fixture
def worker_env(monkeypatch):
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", "true")
    monkeypatch.setattr(document_worker, "POLL_SECONDS", 0.01)


async def waiting(service: DocumentsService, jobs: PreparationJobs, count: int = 1):
    connections = []
    for _ in range(count):
        connection = await service.upload(
            user_id=OWNER,
            content=f"%PDF-{len(connections)}-{id(connections)}".encode(),
            filename="receipt.pdf",
            media_type="application/pdf",
            consent=True,
            scope=PERSONAL,
        )
        jobs.start(user_id=OWNER, connection_id=connection.connection_id)
        connections.append(connection.connection_id)
        service.hub.clock.now += timedelta(seconds=1)
    return connections


@pytest.mark.asyncio
async def test_a_read_queued_past_the_old_window_runs_with_no_attempt_burned(pull):
    service, jobs, clock, extractor = pull
    [connection] = await waiting(service, jobs)

    for _ in range(MAX_ATTEMPTS + 1):
        clock.now += DISPATCH_WINDOW + timedelta(seconds=1)
        assert jobs.sweep() == SweepReport(), "a waiting read is left alone"

    assert read(service, connection).status == "queued"
    assert attempt(service, connection).attempt == 1

    taken = service.store.pull(now=clock(), cap=3)
    assert taken == (connection, attempt(service, connection).attempt_id)
    assert await run_attempt(service, *taken) == "prepared"
    assert read(service, connection).status == "review_ready"
    assert attempt(service, connection).attempt == 1
    assert extractor.calls == 1


@pytest.mark.asyncio
async def test_a_read_that_cannot_start_waits_saved_and_a_started_one_stays_queued(
    pull, monkeypatch
):
    service, jobs, _, _ = pull
    [started] = await waiting(service, jobs)
    unstarted = (
        await service.upload(
            user_id=OWNER,
            content=b"%PDF-unstarted",
            filename="receipt.pdf",
            media_type="application/pdf",
            consent=True,
            scope=PERSONAL,
        )
    ).connection_id

    def refused(*_: Any, **__: Any) -> None:
        raise DocumentServiceError("business_preparation_binding_conflict")

    monkeypatch.setattr(PreparationJobs, "start", refused)
    for connection in (started, unstarted, unstarted):
        with pytest.raises(DocumentServiceError, match="binding_conflict"):
            await dispatch_preparation(service, OWNER, connection, scope=PERSONAL)

    assert read(service, started).status == "queued", "its recorded attempt reads it"
    released = read(service, unstarted)
    assert (released.status, released.consent, released.error_code) == (
        "saved",
        False,
        "business_preparation_binding_conflict",
    )


@pytest.mark.asyncio
async def test_a_refused_read_never_releases_an_attempt_recorded_after_its_read(pull):
    service, _, _, extractor = pull
    connection = (
        await service.upload(
            user_id=OWNER,
            content=b"%PDF-raced",
            filename="receipt.pdf",
            media_type="application/pdf",
            consent=True,
            scope=PERSONAL,
        )
    ).connection_id

    await refused_while_another_records(service, OWNER, connection)

    raced = read(service, connection)
    assert (raced.status, raced.consent, raced.error_code) == ("queued", True, None)
    assert attempt(service, connection).draft_version == raced.version
    assert await read_receipt(service, OWNER, connection) == "prepared"
    assert extractor.calls == 1


@pytest.mark.asyncio
async def test_a_failed_release_keeps_the_original_error_and_chains_the_release(
    pull, monkeypatch
):
    service, jobs, _, _ = pull
    [connection] = await waiting(service, jobs)

    def not_started(*_: Any, **__: Any) -> None:
        raise ValueError("read could not start")

    def release_broke(*_: Any, **__: Any) -> None:
        raise RuntimeError("release broke")

    monkeypatch.setattr(PreparationJobs, "start", not_started)
    monkeypatch.setattr(DocumentsService, "release_queued", release_broke)
    with pytest.raises(ValueError, match="read could not start") as raised:
        await dispatch_preparation(service, OWNER, connection, scope=PERSONAL)
    assert isinstance(raised.value.__cause__, RuntimeError)
    assert str(raised.value.__cause__) == "release broke"


@pytest.mark.asyncio
async def test_pull_counts_every_read_against_the_cap(pull):
    service, jobs, clock, _ = pull
    pulled, leased, next_up = await waiting(service, jobs, 3)
    assert service.store.pull(now=clock(), cap=1) == (
        pulled,
        attempt(service, pulled).attempt_id,
    )
    assert service.store.pull(now=clock(), cap=1) is None
    assert service.hub.connections.lease(
        connection_id=leased, holder="api-process", now=clock()
    )

    assert service.store.pull(now=clock(), cap=2) is None
    assert service.store.pull(now=clock(), cap=3) == (
        next_up,
        attempt(service, next_up).attempt_id,
    )


@pytest.mark.asyncio
async def test_attempts_lost_after_a_pull_stop_at_the_bound(pull):
    service, jobs, clock, extractor = pull
    [connection] = await waiting(service, jobs)

    for number in range(1, MAX_ATTEMPTS + 1):
        assert attempt(service, connection).attempt == number
        assert service.store.pull(now=clock(), cap=3) is not None
        assert jobs.sweep() == SweepReport(), "a pulled read is in flight"
        clock.now += DISPATCH_WINDOW + timedelta(seconds=1)
        report = jobs.sweep()

    assert report.exhausted == [connection]
    draft = read(service, connection)
    assert (draft.status, draft.error_code) == (
        "needs_attention",
        "document_preparation_interrupted",
    )
    assert service.store.pull(now=clock(), cap=3) is None
    assert extractor.calls == 0


@pytest.mark.asyncio
async def test_a_claimed_read_that_died_before_the_provider_is_read_again_once(pull):
    service, jobs, clock, extractor = pull
    [connection] = await waiting(service, jobs)
    original, kills = service.store.source, [support.WorkerKilled()]

    def source(**kwargs: Any) -> bytes | None:
        if kills:
            raise kills.pop()
        return original(**kwargs)

    service.store.source = source  # type: ignore[method-assign]
    taken = service.store.pull(now=clock(), cap=3)
    with pytest.raises(support.WorkerKilled):
        await run_attempt(service, *taken)
    assert attempt(service, connection).claimed

    assert jobs.sweep().redispatched == [connection]
    retried = attempt(service, connection)
    assert (retried.attempt, retried.dispatched_at) == (2, None)
    assert await run_attempt(service, *service.store.pull(now=clock(), cap=3)) == (
        "prepared"
    )
    assert extractor.calls == 1


@pytest.mark.asyncio
async def test_a_claimed_read_that_died_after_the_provider_is_read_once_more(pull):
    service, jobs, clock, extractor = pull
    [connection] = await waiting(service, jobs)
    original, kills = extractor.extract, [support.WorkerKilled(), support.WorkerKilled()]

    async def killed(**kwargs: Any) -> ExtractionBatch:
        await start_request(kwargs)
        if kills:
            extractor.calls += 1
            raise kills.pop()
        return await original(**kwargs)

    extractor.extract = killed
    with pytest.raises(support.WorkerKilled):
        await run_attempt(service, *service.store.pull(now=clock(), cap=3))

    assert jobs.sweep().rerun == [connection]
    assert read(service, connection).status == "queued", "the rerun waits for a worker"
    with pytest.raises(support.WorkerKilled):
        await run_attempt(service, *service.store.pull(now=clock(), cap=3))
    assert extractor.calls == 2

    assert jobs.sweep().outcome_unknown == [connection]
    assert read(service, connection).error_code == OUTCOME_UNKNOWN
    assert service.store.pull(now=clock(), cap=3) is None
    assert extractor.calls == 2, "one paid rerun, then the owner decides"

    service.queue(user_id=OWNER, connection_id=connection, consent=True, scope=PERSONAL)
    jobs.start(user_id=OWNER, connection_id=connection)
    assert await run_attempt(service, *service.store.pull(now=clock(), cap=3)) == (
        "prepared"
    )
    assert extractor.calls == 3
    assert service.hub.sink.submit.call_count == 1


@pytest.mark.asyncio
async def test_a_saved_read_replays_through_the_queue_with_no_provider_call(pull):
    service, jobs, clock, extractor = pull
    [connection] = await waiting(service, jobs)
    service.hub.sink.submit.side_effect = [
        RuntimeError("delivery down"),
        SubmitResult(1, 0, 0),
    ]
    taken = service.store.pull(now=clock(), cap=3)
    assert await run_attempt(service, *taken) == "document_delivery_failed"
    assert read(service, connection).status == "needs_attention"
    assert extractor.calls == 1

    service.queue(user_id=OWNER, connection_id=connection, consent=True, scope=PERSONAL)
    jobs.start(user_id=OWNER, connection_id=connection)

    assert read(service, connection).status == "queued", "the wait shows as a read"
    assert await run_attempt(service, *service.store.pull(now=clock(), cap=3)) == (
        "prepared"
    )
    assert read(service, connection).status == "review_ready"
    assert extractor.calls == 1


@pytest.mark.asyncio
async def test_an_edit_while_waiting_gets_a_fresh_attempt_from_the_sweep(pull):
    service, jobs, clock, extractor = pull
    [connection] = await waiting(service, jobs)
    stale = attempt(service, connection).attempt_id
    service.update_proposal(
        user_id=OWNER,
        scope=PERSONAL,
        connection_id=connection,
        version=read(service, connection).version,
        proposal=DraftProposal(requested_plan="Trip"),
    )
    assert service.store.pull(now=clock(), cap=3) is None, "that attempt cannot claim"

    assert jobs.sweep().redispatched == [connection]
    fresh = attempt(service, connection)
    assert (fresh.attempt, fresh.dispatched_at) == (1, None)
    assert fresh.attempt_id != stale
    assert service.store.pull(now=clock(), cap=3) == (connection, fresh.attempt_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("delay_first_source", [False, True], ids=["normal", "slow-first"])
async def test_a_worker_reads_oldest_first_and_never_passes_the_cap(
    rig, worker_env, monkeypatch, delay_first_source: bool
) -> None:
    service, _, clock, _, _ = rig
    gauge = service.extractor = Gauge()
    jobs = PreparationJobs(service)
    connections = await waiting(service, jobs, 5)
    pulled: list[str] = []
    original_pull = service.store.pull

    def pull(**kwargs: Any) -> tuple[str, str] | None:
        taken = original_pull(**kwargs)
        if taken is not None:
            pulled.append(taken[0])
        return taken

    monkeypatch.setattr(service.store, "pull", pull)
    # Source reads run on threads, so extraction can start out of pull order.
    first_source = ThreadEvent()
    original_source = service.store.source

    def source(**kwargs: Any) -> bytes | None:
        if delay_first_source and kwargs["connection_id"] == connections[0]:
            assert first_source.wait(5), "the second read did not reach extraction"
        return original_source(**kwargs)

    monkeypatch.setattr(service.store, "source", source)
    stop = asyncio.Event()
    running = asyncio.create_task(
        DocumentWorker(service, settings(max_reads=2)).run(stop)
    )

    try:
        if delay_first_source:
            await until(lambda: gauge.read == [connections[1]])
            first_source.set()
        await until(lambda: gauge.running == 2)
        await asyncio.sleep(0.05)
        assert pulled == connections[:2]
        assert sorted(gauge.read) == sorted(connections[:2])

        gauge.release.set()
        await until(lambda: len(gauge.read) == 5)
        await until(
            lambda: all(read(service, c).status == "review_ready" for c in connections)
        )
    finally:
        first_source.set()
        gauge.release.set()
        stop.set()
        await asyncio.wait_for(running, 5)

    assert gauge.peak == 2
    assert pulled == connections
    assert sorted(gauge.read) == sorted(connections)


@pytest.mark.asyncio
async def test_stop_takes_no_new_read_and_lets_reads_in_flight_finish(
    rig, worker_env
) -> None:
    service, _, clock, _, _ = rig
    gauge = service.extractor = Gauge()
    jobs = PreparationJobs(service)
    first, second = await waiting(service, jobs, 2)
    stop = asyncio.Event()
    running = asyncio.create_task(
        DocumentWorker(service, settings(max_reads=1)).run(stop)
    )
    await until(lambda: gauge.running == 1)

    stop.set()
    await asyncio.sleep(0.05)
    assert not running.done(), "the drain waits for the read in flight"
    gauge.release.set()
    await running

    assert read(service, first).status == "review_ready"
    assert read(service, second).status == "queued"
    assert attempt(service, second).dispatched_at is None
    assert gauge.read == [first]


@pytest.mark.asyncio
async def test_stop_ends_the_pulls_even_with_slots_free(rig, worker_env) -> None:
    service, _, clock, _, _ = rig
    gauge = service.extractor = Gauge()
    gauge.release.set()
    jobs = PreparationJobs(service)
    first, second, third = await waiting(service, jobs, 3)
    stop = asyncio.Event()
    original = service.store.pull

    def pull(**kwargs: Any) -> tuple[str, str] | None:
        stop.set()
        return original(**kwargs)

    service.store.pull = pull  # type: ignore[method-assign]
    await DocumentWorker(service, settings()).run(stop)

    assert gauge.read == [first]
    assert attempt(service, second).dispatched_at is None
    assert attempt(service, third).dispatched_at is None


@pytest.mark.asyncio
async def test_a_read_past_the_drain_bound_is_read_once_more(rig, worker_env) -> None:
    service, _, clock, _, _ = rig
    gauge = service.extractor = Gauge()
    jobs = PreparationJobs(service)
    [connection] = await waiting(service, jobs)
    stop = asyncio.Event()
    worker = DocumentWorker(service, settings(drain_seconds=0.01))
    running = asyncio.create_task(worker.run(stop))
    await until(lambda: gauge.running == 1)

    stop.set()
    await asyncio.wait_for(running, 5)

    assert jobs.sweep().rerun == [connection]
    assert read(service, connection).status == "queued", "the rerun waits for a worker"
    assert gauge.read == [connection], "the cancelled worker never read it again"


@pytest.fixture
def retrying(rig, worker_env, monkeypatch):
    """The real extractor over a scripted provider whose first call times out
    and whose second call waits to be released, so the worker runs a retry."""
    service = rig[0]
    monkeypatch.setenv("ARGUS_VISION_MODEL", "test/vision")
    monkeypatch.setenv("CUADRAO_OPENROUTER_API_KEY_DEV", "offline-test-key")
    monkeypatch.setattr(preparation, "_run", poppler("Pages: 1\nEncrypted: no\n"))
    service.extractor = extraction.DocumentExtractor(
        DocumentExtractionSettings(enabled=True)
    )
    provider = Provider(asyncio.TimeoutError, OK, gated=True)
    monkeypatch.setattr(extraction, "invoke_openrouter_json_schema", provider)
    return service, provider


async def stopped_during_the_retry(
    service: DocumentsService, provider: Provider, drain_seconds: float
) -> tuple[str, asyncio.Task[None], PreparationJobs]:
    jobs = PreparationJobs(service)
    [connection] = await waiting(service, jobs)
    stop = asyncio.Event()
    worker = DocumentWorker(service, settings(drain_seconds=drain_seconds))
    running = asyncio.create_task(worker.run(stop))
    await asyncio.wait_for(provider.started.wait(), 5)
    provider.release()
    await asyncio.wait_for(provider.started.wait(), 5)
    assert provider.calls == 2, "the retry is in flight"
    stop.set()
    return connection, running, jobs


@pytest.mark.asyncio
async def test_a_stop_during_the_retry_lets_the_second_call_finish(retrying) -> None:
    service, provider = retrying
    connection, running, _ = await stopped_during_the_retry(service, provider, 5)
    await asyncio.sleep(0.05)
    assert not running.done(), "the drain waits for the second call"

    provider.release()
    await asyncio.wait_for(running, 5)

    assert read(service, connection).status == "review_ready"
    assert provider.calls == 2


@pytest.mark.asyncio
async def test_a_retry_cancelled_by_the_drain_is_read_once_more(retrying) -> None:
    service, provider = retrying
    connection, running, jobs = await stopped_during_the_retry(service, provider, 0.01)
    await asyncio.wait_for(running, 5)

    assert jobs.sweep().rerun == [connection]
    assert read(service, connection).status == "queued", "the rerun waits for a worker"
    assert provider.calls == 2, "the cancelled worker never called a third time"


@pytest.mark.asyncio
async def test_with_extraction_off_a_waiting_read_neither_runs_nor_fails(
    pull, monkeypatch
) -> None:
    service, jobs, clock, extractor = pull
    monkeypatch.delenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", raising=False)
    monkeypatch.delenv("ARGUS_DOCUMENT_EXTRACTION_ENABLED", raising=False)
    monkeypatch.setattr(document_worker, "POLL_SECONDS", 0.01)
    [connection] = await waiting(service, jobs)
    stop = asyncio.Event()

    running = asyncio.create_task(DocumentWorker(service, settings()).run(stop))
    await asyncio.sleep(0.05)
    stop.set()
    await running

    assert read(service, connection).status == "queued"
    assert attempt(service, connection).dispatched_at is None
    assert extractor.calls == 0


@pytest.mark.asyncio
async def test_a_pull_failure_leaves_the_worker_running(rig, worker_env) -> None:
    service, _, clock, _, _ = rig
    gauge = service.extractor = Gauge()
    jobs = PreparationJobs(service)
    [connection] = await waiting(service, jobs)
    original, failures = service.store.pull, [ConnectionError("database down")]

    def pull(**kwargs: Any) -> tuple[str, str] | None:
        if failures:
            raise failures.pop()
        return original(**kwargs)

    service.store.pull = pull  # type: ignore[method-assign]
    stop = asyncio.Event()
    running = asyncio.create_task(DocumentWorker(service, settings()).run(stop))
    await until(lambda: gauge.running == 1)
    gauge.release.set()
    await until(lambda: read(service, connection).status == "review_ready")
    stop.set()
    await running


def test_an_api_upload_is_read_through_the_workers_pull(jobs_client, monkeypatch):
    provider = api.Provider("succeed")
    api.install(monkeypatch, provider)
    connection = api.upload(jobs_client)

    api.wait_for(
        lambda: api.document(jobs_client, connection)["status"] == "review_ready"
    )
    job = api.job(connection)
    assert (job.attempt, provider.calls) == (1, 1)
    assert job.dispatched_at is not None, "a pull took the attempt"


def test_the_owner_retry_in_the_api_goes_through_the_queue_too(
    jobs_client, monkeypatch
):
    provider = api.Provider("succeed")
    api.install(monkeypatch, provider)
    connection = api.upload(jobs_client)
    api.wait_for(
        lambda: api.document(jobs_client, connection)["status"] == "review_ready"
    )
    service = documents_service()
    owner = service.store.owner(connection_id=connection)
    draft = service.store.draft(user_id=owner, connection_id=connection)
    service._update(owner, draft, status="needs_attention", error_code="anything")

    assert api.retry_with_consent(jobs_client, connection).status_code == 200

    api.wait_for(
        lambda: api.document(jobs_client, connection)["status"] == "review_ready"
    )
    assert (api.job(connection).attempt, provider.calls) == (1, 1), "replayed, unpaid"


def test_reads_at_once_default_to_three(monkeypatch):
    for name in JOB_SETTINGS:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.replace("CUADRAO_", "ARGUS_"), raising=False)
    loaded = load_document_job_settings()
    assert (loaded.max_reads, loaded.drain_seconds) == (3, call_seconds())


def test_the_reader_timeout_lets_an_answer_at_the_output_cap_finish():
    profile = openrouter.openrouter_profile_for_task("document_extraction")
    assert profile.max_tokens == 16000, "the output cap is locked (#2660)"
    slowest_tokens_a_second = 100
    assert profile.max_tokens / slowest_tokens_a_second < profile.timeout_seconds
    assert profile.timeout_seconds == call_timeout_seconds() == 180


@pytest.mark.parametrize(
    "timeout", [None, 250], ids=["the profile's timeout", "a longer timeout"]
)
def test_every_wait_for_a_read_outlasts_its_provider_call(monkeypatch, timeout):
    if timeout is not None:
        monkeypatch.setenv(
            "CUADRAO_OPENROUTER_DOCUMENT_EXTRACTION_TIMEOUT_SECONDS", str(timeout)
        )
    call = call_timeout_seconds()
    assert call == (timeout or 180)
    assert call < call_seconds() < read_seconds()
    assert read_seconds() == PROVIDER_CALLS_PER_READ * call + (call_seconds() - call)
    waits = {
        "the lease each provider call renews": call_lease().total_seconds(),
        "a stopping worker's drain": DocumentJobSettings().drain_seconds,
        "the window the breaker counts failures in": breaking.window().total_seconds(),
        "the read deadline": READ_DEADLINE.total_seconds(),
    }
    assert {name for name, seconds in waits.items() if seconds < call_seconds()} == set()
    assert call_lease() >= DEFAULT_LEASE, "a lease is never shorter than any other"


def test_the_worker_shutdown_fits_the_host_window():
    shutdown = call_seconds() + CANCEL_SECONDS
    assert shutdown == 180 + 30 + 5 == 215
    assert shutdown + HOST_SHUTDOWN_MARGIN_SECONDS <= HOST_SHUTDOWN_MAX_SECONDS


def test_job_settings_match_on_staging_and_production_and_the_switches_are_gone():
    manifest = json.loads((ROOT / "scripts/ops/staging_env_manifest.json").read_text())
    services = {
        service["name"]: service
        for service in yaml.safe_load((ROOT / "render.yaml").read_text())["services"]
    }
    example = (ROOT / ".env.example").read_text()
    entries = {e["name"]: e for e in manifest["services"]["documents_worker"]["entries"]}
    api_names = {e["name"] for e in manifest["services"]["api"]["entries"]}
    staging = {e["key"]: e for e in services["cuadrao-documents-worker-staging"]["envVars"]}
    production = {e["key"]: e for e in services["cuadrao-documents-worker"]["envVars"]}

    for name, value in JOB_SETTINGS.items():
        assert entries[name]["production"] == {"value": value}
        assert staging[name]["value"] == value
        assert production[name]["value"] == value
        assert f"{name}={value}\n" in example
        assert name not in api_names
        for api_service in ("cuadrao-api", "cuadrao-api-staging"):
            assert name not in {e["key"] for e in services[api_service]["envVars"]}
    declared = json.dumps(manifest) + example
    declared += json.dumps(services)
    for name in REMOVED_SETTINGS:
        assert name not in declared, f"{name} was deleted with the one read path"
    workers = [service for service in services.values() if service["type"] == "worker"]
    assert {service["name"] for service in workers} == {
        "cuadrao-documents-worker",
        "cuadrao-documents-worker-staging",
    }
    shutdown = call_seconds() + CANCEL_SECONDS + HOST_SHUTDOWN_MARGIN_SECONDS
    for worker in workers:
        assert worker["startCommand"] == "poetry run python -m workflows.document_worker"
        assert shutdown <= worker["maxShutdownDelaySeconds"] <= HOST_SHUTDOWN_MAX_SECONDS


@pytest.fixture
def sweep_rig(pull):
    return OWNER, *pull


class SweepCases:
    """The same sweep contract runs against both store implementations."""

    async def queued(self, service, owner, faker):
        result = await service.upload(
            user_id=owner,
            content=f"%PDF-{faker.uuid4()}".encode(),
            filename=f"{faker.word()}.pdf",
            media_type="application/pdf",
            consent=True,
            scope=PERSONAL,
        )
        return result.connection_id

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "stalled", ["preparing", "expired", "expired_without_asked_at"]
    )
    async def test_sweep_reaches_a_dead_read_behind_sixty_waiting_reads(
        self, sweep_rig, faker, stalled
    ):
        owner, service, jobs, clock, extractor = sweep_rig
        store = service.store
        waiting = []
        for index in range(60):
            connection = await self.queued(service, owner, faker)
            jobs.start(user_id=owner, connection_id=connection)
            if index % 2:
                job = store.job(user_id=owner, connection_id=connection)
                assert store.advance(
                    user_id=owner,
                    connection_id=connection,
                    now=clock(),
                    expected_attempt_id=job.attempt_id,
                    job=job.model_copy(update={"not_before": clock() + READ_DEADLINE}),
                )
            waiting.append(connection)
            clock.now += timedelta(seconds=1)
        connection = await self.queued(service, owner, faker)
        key = dict(user_id=owner, connection_id=connection)
        jobs.start(**key)
        draft = store.draft(**key)
        if stalled == "preparing":
            service._update(owner, draft, status="preparing")
            clock.now += DISPATCH_WINDOW
            expected = OUTCOME_UNKNOWN
        else:
            job = store.job(**key)
            old = clock() - READ_DEADLINE
            assert store.advance(
                **key,
                now=clock(),
                expected_attempt_id=job.attempt_id,
                job=job.model_copy(
                    update={
                        "asked_at": old if stalled == "expired" else None,
                        "draft_version": draft.version + 1,
                    }
                ),
                draft=service.revise(draft).model_copy(
                    update={
                        "updated_at": clock() if stalled == "expired" else old,
                    }
                ),
            )
            expected = "document_read_deadline_passed"

        report = jobs.sweep()

        assert report.errors == 0
        assert (report.outcome_unknown if stalled == "preparing" else report.expired) == [
            connection
        ]
        settled = store.draft(**key)
        assert (settled.status, settled.error_code) == ("needs_attention", expected)
        assert all(
            store.draft(user_id=owner, connection_id=row).status == "queued"
            for row in waiting
        )
        assert extractor.calls == 0

    @pytest.mark.asyncio
    @pytest.mark.parametrize("attempt_state", ["none", "current", "stale", "dispatched"])
    async def test_unavailable_source_waits_one_window_then_settles_with_a_log(
        self, sweep_rig, faker, attempt_state
    ):
        owner, service, jobs, clock, extractor = sweep_rig
        store = service.store
        connection = await self.queued(service, owner, faker)
        key = dict(user_id=owner, connection_id=connection)
        original = store.draft(**key)
        if attempt_state in {"stale", "dispatched"}:
            jobs.start(**key)
        if attempt_state == "dispatched":
            assert store.pull(now=clock(), cap=3) is not None
        store.objects.remove(source_path(user_id=owner, sha256=original.sha256))
        with pytest.raises(DocumentServiceError, match="document_source_unavailable"):
            service.source_bytes(**key, scope=PERSONAL)
        if attempt_state == "current":
            jobs.start(**key)
        missing = store.draft(**key)
        assert not missing.source_available
        logs = []
        sink = logger.add(lambda message: logs.append(str(message)), level="WARNING")
        try:
            clock.now = missing.updated_at + DISPATCH_WINDOW - timedelta(microseconds=1)
            assert store.pull(now=clock(), cap=3) is None
            jobs.sweep()
            assert store.draft(**key).status == "queued"
            assert not logs
            clock.now += timedelta(microseconds=1)
            jobs.sweep()
            settled = store.draft(**key)
            assert (settled.status, settled.error_code) == (
                "needs_attention",
                "document_source_unavailable",
            )
            assert any(
                "document_read_failed" in line
                and connection in line
                and "document_source_unavailable" in line
                for line in logs
            )
            assert store.pull(now=clock(), cap=3) is None
            assert store.pending(now=clock(), limit=50) == []
            assert extractor.calls == 0
        finally:
            logger.remove(sink)


class TestSweepWindow(SweepCases):
    pass
