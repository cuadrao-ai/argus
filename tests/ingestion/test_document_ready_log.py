"""Each read logs one ``document_ready`` line when the person can see its
result: how long it waited in the queue, how long its file took to prepare,
how long the provider took, how long the save took, and the total from the
upload, under the id its upload and read lines carry (#2633). Nothing here
reaches a provider: the call is scripted, and the clock moves only when a
step here moves it."""

from __future__ import annotations

import asyncio

import pytest
from argus.domain.ingestion.documents.config import READ_DEADLINE_SECONDS
from argus.domain.ingestion.documents.failures import READ_DEADLINE_PASSED
from argus.domain.ingestion.documents.jobs import run_attempt
from loguru import logger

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
