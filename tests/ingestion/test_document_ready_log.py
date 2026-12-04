"""Each read logs one ``document_ready`` line when it can no longer continue on
its own: how long it waited in the queue, how long its file took to prepare,
how long the provider took, how long the save took, and the total from the
upload, under the id its upload and read lines carry (#2633). Nothing here
reaches a provider: the call is scripted, and the clock moves only when a
step here moves it."""

from __future__ import annotations

import asyncio

import pytest
from argus.domain.ingestion.documents.config import READ_DEADLINE_SECONDS
from argus.domain.ingestion.documents.failures import READ_DEADLINE_PASSED
from argus.domain.ingestion.documents.jobs import MAX_ATTEMPTS, run_attempt
from argus.domain.ingestion.documents.objects import SourceStorageUnavailable
from argus.domain.ingestion.documents.service import DocumentServiceError
from loguru import logger

from scripts.ops import tap_to_ready_report as tap
from tests.ingestion import test_document_read_retries as retries

rig = retries.rig
GAPS = (
    "saved_to_pulled",
    "pulled_to_provider_start",
    "provider_ms",
    "provider_end_to_ready",
)
FIELDS = {"connection_id", "outcome", "attempt", *GAPS, "saved_to_ready"}


@pytest.fixture
def events():
    seen: list[dict] = []
    sink = logger.add(lambda message: seen.append(message.record), level="INFO")
    yield seen
    logger.remove(sink)


def _ready(events: list[dict]) -> list[dict]:
    return [
        record for record in events if record["message"].startswith("document_ready ")
    ]


def _spend(rig, owner: object, name: str, seconds: float) -> None:
    """``owner.name`` takes ``seconds`` of the rig's clock each time it runs."""
    real = getattr(owner, name)

    def slow(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        rig.clock.pass_(seconds)
        return real(*args, **kwargs)

    rig.monkeypatch.setattr(owner, name, slow)


def _assert_line(record: dict, **expected: object) -> None:
    logged = record["extra"]
    assert set(logged) == FIELDS | ({"code"} if "code" in expected else set())
    for name, value in expected.items():
        assert logged[name] == value, name
    for name, value in logged.items():
        assert f"{name}={value}" in record["message"], "the host shows only the message"


@pytest.mark.asyncio
async def test_a_read_logs_where_its_time_went_and_the_parts_add_up(rig, events):
    provider = rig.answers(retries.OK, held=True)
    connection = await rig.queued()
    _spend(rig, rig.service.extractor, "prepare", 1.5)
    _spend(rig, rig.store, "save", 0.25)

    rig.clock.pass_(3)
    reading = asyncio.create_task(run_attempt(rig.service, *rig.pull()))
    await asyncio.wait_for(provider.out.wait(), timeout=5)
    rig.clock.pass_(5)
    provider.release.set()
    assert await reading == "prepared"

    [ready] = _ready(events)
    _assert_line(
        ready,
        connection_id=connection,
        outcome="read",
        attempt=1,
        saved_to_pulled=3000,
        pulled_to_provider_start=1500,
        provider_ms=5000,
        provider_end_to_ready=250,
        saved_to_ready=9750,
    )
    assert sum(ready["extra"][gap] for gap in GAPS) == ready["extra"]["saved_to_ready"]
    [read] = [r for r in events if r["message"].startswith("document_read_succeeded ")]
    assert read["extra"]["duration_ms"] == ready["extra"]["provider_ms"]


@pytest.mark.asyncio
async def test_a_read_that_fails_for_now_is_ready_once_and_its_wait_is_queue_time(
    rig, events
):
    rig.answers(retries.status(503), retries.OK)
    connection = await rig.queued()

    assert await rig.take() == retries.FAILED
    assert _ready(events) == [], "the person still sees it being read"
    waited = rig.wait_out(connection)
    assert await rig.take() == "prepared"

    [ready] = _ready(events)
    logged = ready["extra"]
    assert (logged["connection_id"], logged["outcome"], logged["attempt"]) == (
        connection,
        "read",
        1,
    )
    assert logged["saved_to_pulled"] == int(waited * 1000)
    assert sum(logged[gap] for gap in GAPS) == logged["saved_to_ready"]


@pytest.mark.asyncio
async def test_a_read_that_ends_on_a_failure_is_ready_with_its_code(rig, events):
    rig.answers(retries.status(400))
    connection = await rig.queued()
    rig.clock.pass_(2)

    assert await rig.take() == retries.FAILED

    [ready] = _ready(events)
    _assert_line(
        ready,
        connection_id=connection,
        outcome="failed",
        code=retries.FAILED,
        attempt=1,
        saved_to_pulled=2000,
    )
    assert sum(ready["extra"][gap] for gap in GAPS) == ready["extra"]["saved_to_ready"]


@pytest.mark.asyncio
async def test_a_read_the_sweep_ends_is_ready_with_no_provider_time(rig, events):
    connection = await rig.queued()
    rig.clock.pass_(READ_DEADLINE_SECONDS)

    assert rig.jobs.sweep().expired == [connection]

    [ready] = _ready(events)
    _assert_line(
        ready,
        connection_id=connection,
        outcome="failed",
        code=READ_DEADLINE_PASSED,
        attempt=1,
        saved_to_pulled=None,
        pulled_to_provider_start=None,
        provider_ms=None,
        provider_end_to_ready=None,
        saved_to_ready=READ_DEADLINE_SECONDS * 1000,
    )


# Every code a take can fail on that the queue takes again: ``run_attempt``
# marks the job, and the sweep starts a new attempt of the same read.
RETRYABLE = (
    "document_busy",
    "document_delivery_failed",
    "document_lease_lost",
    "document_storage_unavailable",
    "document_version_conflict",
)


def _fails(rig, owner: object, name: str, error, times: int | None) -> None:
    """``owner.name`` raises ``error()`` its first ``times`` runs, or every run."""
    real, left = getattr(owner, name), [times]

    def failing(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        if left[0] != 0:
            left[0] = None if left[0] is None else left[0] - 1
            raise error()
        return real(*args, **kwargs)

    rig.monkeypatch.setattr(owner, name, failing)


async def _retried_until_the_sweep_stops(rig, connection: str, events) -> list:
    """Take and sweep until the sweep takes the read no more; the ready lines
    seen before the read ended."""
    early = []
    while True:
        await rig.take()
        report = rig.jobs.sweep()
        if connection not in report.redispatched:
            return early
        early += _ready(events)


@pytest.mark.asyncio
async def test_a_storage_failure_the_queue_takes_again_is_ready_once_when_read(
    rig, events
):
    rig.answers(retries.OK)
    _fails(rig, rig.store, "source", SourceStorageUnavailable, times=1)
    connection = await rig.queued()
    rig.clock.pass_(2)

    assert await rig.take() == "document_storage_unavailable"
    assert rig.job(connection).retry is True
    assert _ready(events) == [], "the queue takes the read again"
    rig.clock.pass_(1)
    assert rig.jobs.sweep().redispatched == [connection]
    assert await rig.take() == "prepared"

    [ready] = _ready(events)
    _assert_line(
        ready, connection_id=connection, outcome="read", attempt=2, saved_to_pulled=3000
    )
    assert sum(ready["extra"][gap] for gap in GAPS) == ready["extra"]["saved_to_ready"]


@pytest.mark.asyncio
async def test_a_storage_failure_that_runs_out_of_attempts_is_ready_once_failed(
    rig, events
):
    rig.answers(retries.OK)
    _fails(rig, rig.store, "source", SourceStorageUnavailable, times=None)
    connection = await rig.queued()

    assert await _retried_until_the_sweep_stops(rig, connection, events) == []

    [ready] = _ready(events)
    _assert_line(
        ready,
        connection_id=connection,
        outcome="failed",
        code="document_storage_unavailable",
        attempt=MAX_ATTEMPTS,
    )
    assert rig.draft(connection).status == "needs_attention"


@pytest.mark.asyncio
@pytest.mark.parametrize("code", RETRYABLE)
@pytest.mark.parametrize("recovers", [True, False], ids=["recovers", "runs out"])
async def test_a_retryable_failure_is_ready_only_when_the_read_ends(
    rig, events, code: str, recovers: bool
):
    rig.answers(retries.OK)
    _fails(
        rig,
        rig.service,
        "_read_source",
        lambda: DocumentServiceError(code, retryable=True),
        times=1 if recovers else None,
    )
    connection = await rig.queued()

    assert await _retried_until_the_sweep_stops(rig, connection, events) == []

    [ready] = _ready(events)
    logged = ready["extra"]
    if recovers:
        assert (logged["outcome"], logged["attempt"]) == ("read", 2)
    else:
        assert (logged["outcome"], logged["code"], logged["attempt"]) == (
            "failed",
            code,
            MAX_ATTEMPTS,
        )


@pytest.mark.asyncio
async def test_a_read_the_budget_refused_is_ready_when_its_resumed_read_ends(
    rig, events
):
    rig.answers(retries.OK)
    refusals = ["business_read_budget_day"]
    charge = rig.budget.charge
    rig.monkeypatch.setattr(
        rig.budget,
        "charge",
        lambda business_id, now: refusals.pop() if refusals else charge(business_id, now),
    )
    connection = await rig.queued()

    assert await rig.take() == "business_read_budget_day"
    draft = rig.draft(connection)
    assert (draft.status, draft.error_code) == ("saved", "business_read_budget_day")
    assert _ready(events) == [], "the read starts again when the day turns"

    # What ``ReadResume`` does once the budget's day has turned.
    rig.service.queue(
        user_id=rig.owner,
        connection_id=connection,
        consent=True,
        scope=rig.scope,
        expected_version=draft.version,
    )
    rig.jobs.start(user_id=rig.owner, connection_id=connection)
    assert await rig.take() == "prepared"

    [ready] = _ready(events)
    assert ready["extra"]["outcome"] == "read"


def _shown(events: list[dict], saved: dict) -> list[str]:
    logged = [saved] + [
        {"timestamp": record["time"].isoformat(), "message": record["message"]}
        for record in events
    ]
    return tap.report(logged).splitlines()


@pytest.mark.asyncio
async def test_the_report_counts_a_retried_read_as_waiting_until_it_is_ready(
    rig, events
):
    rig.answers(retries.OK)
    _fails(rig, rig.store, "source", SourceStorageUnavailable, times=1)
    connection = await rig.queued()
    saved = {
        "timestamp": rig.clock().isoformat(),
        "message": f"document_saved connection_id={connection} duplicate=False queued=True",
    }

    await rig.take()
    shown = _shown(events, saved)
    assert shown[1:3] == [
        "ready 0: read 0, failed 0",
        "waiting 1: new uploads with a queued read and no ready line",
    ]

    rig.jobs.sweep()
    assert await rig.take() == "prepared"
    shown = _shown(events, saved)
    assert shown[1:3] == [
        "ready 1: read 1, failed 0",
        "waiting 0: new uploads with a queued read and no ready line",
    ]
