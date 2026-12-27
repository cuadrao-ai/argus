"""A database that cannot answer never fails a receipt, and an answer the
provider gave is paid for once. The write that follows the answer is tried
again until the database takes it. A take the database stopped before the
answer settles nothing, and the sweep takes the read again. Nothing here
reaches a provider or a database: both are scripted."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import psycopg
import pytest
from argus.domain.ingestion.documents import extractor as extraction
from argus.domain.ingestion.documents import failures
from argus.domain.ingestion.documents.config import ANSWER_RETRY_SECONDS, call_lease
from argus.domain.ingestion.documents.failures import classify
from psycopg_pool import PoolTimeout

from tests.ingestion.test_document_read_retries import (
    FAILED,
    OK,
    Rig,
    rig,  # noqa: F401
    status,
)

# What ``run_attempt`` answers for a take that an error of ours ended.
STOPPED = "document_extraction_failed"


def busy(
    real: Callable[..., Any],
    times: int | None = None,
    error: type[Exception] = PoolTimeout,
) -> Callable[..., Any]:
    """``real`` behind a database that cannot answer its first ``times``
    calls, or any call when no number is given."""
    left = times

    def write(**kwargs: Any) -> Any:
        nonlocal left
        if left is None:
            raise error("the database cannot answer")
        if left:
            left -= 1
            raise error("the database cannot answer")
        return real(**kwargs)

    return write


@pytest.fixture
def pauses(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> list[float]:  # noqa: F811
    """The pause between two tries passes on the test's clock."""
    waited: list[float] = []

    async def pause(seconds: float) -> None:
        waited.append(seconds)
        rig.clock.pass_(seconds)

    monkeypatch.setattr(failures, "pause", pause)
    return waited


@pytest.mark.parametrize(
    "error",
    [
        PoolTimeout("no free connection"),
        psycopg.OperationalError("the connection is lost"),
        psycopg.errors.QueryCanceled("the statement ran too long"),
    ],
    ids=["no free connection", "lost connection", "cancelled statement"],
)
def test_a_database_that_cannot_answer_is_its_own_kind_of_failure(
    error: Exception,
) -> None:
    assert classify(error).kind == "database"


@pytest.mark.asyncio
async def test_an_answer_the_database_cannot_take_yet_is_saved_and_paid_once(
    rig: Rig,  # noqa: F811
    pauses: list[float],
) -> None:
    provider = rig.answers(OK)
    connection = await rig.queued()
    rig.monkeypatch.setattr(rig.store, "save", busy(rig.store.save, 3))

    assert await rig.take() == "prepared"

    assert rig.draft(connection).status == "review_ready"
    assert provider.calls == rig.budget.charged == 1
    assert rig.job(connection).provider_calls == 1
    assert rig.saves == 1 and pauses == [ANSWER_RETRY_SECONDS] * 3


@pytest.mark.asyncio
async def test_an_answer_the_database_never_takes_fails_no_receipt(
    rig: Rig,  # noqa: F811
    pauses: list[float],
) -> None:
    """The take tries until its lease has ended. It settles nothing, so the
    person keeps seeing the read, and the sweep runs the read again once."""
    provider = rig.answers(OK)
    connection = await rig.queued()
    saves = rig.store.save
    rig.monkeypatch.setattr(rig.store, "save", busy(saves))

    assert await rig.take() == STOPPED

    assert sum(pauses) == pytest.approx(call_lease().total_seconds())
    assert rig.draft(connection).status == "preparing" and rig.leyendo(connection)
    rig.monkeypatch.setattr(rig.store, "save", saves)
    assert rig.jobs.sweep().rerun == [connection]
    assert await rig.take() == "prepared"
    assert provider.calls == 2 and rig.saves == 1


@pytest.mark.asyncio
async def test_a_database_that_stops_after_the_save_saves_the_answer_once(
    rig: Rig,  # noqa: F811
    pauses: list[float],
) -> None:
    provider = rig.answers(OK)
    connection = await rig.queued()
    leases = rig.service.hub.connections
    rig.monkeypatch.setattr(
        leases, "renew", busy(leases.renew, 2, psycopg.OperationalError)
    )

    assert await rig.take() == "prepared"

    assert rig.draft(connection).status == "review_ready"
    assert provider.calls == rig.budget.charged == 1
    assert rig.saves == 1 and pauses == [ANSWER_RETRY_SECONDS] * 2


@pytest.mark.asyncio
async def test_a_saved_answer_the_take_cannot_finish_costs_no_second_call(
    rig: Rig,  # noqa: F811
    pauses: list[float],
) -> None:
    provider = rig.answers(OK)
    connection = await rig.queued()
    leases = rig.service.hub.connections
    renews = leases.renew
    rig.monkeypatch.setattr(leases, "renew", busy(renews, None, psycopg.OperationalError))

    assert await rig.take() == STOPPED

    assert rig.draft(connection).status == "preparing" and rig.leyendo(connection)
    rig.monkeypatch.setattr(leases, "renew", renews)
    assert rig.jobs.sweep().redispatched == [connection]
    assert await rig.take() == "prepared"
    assert rig.draft(connection).status == "review_ready"
    assert provider.calls == rig.budget.charged == 1 and rig.saves == 1


@pytest.mark.asyncio
async def test_a_refusal_the_database_cannot_take_yet_is_settled_and_paid_once(
    rig: Rig,  # noqa: F811
    pauses: list[float],
) -> None:
    provider = rig.answers(status(400))
    connection = await rig.queued()
    updates = rig.store.update

    async def answer_then_a_busy_database(**kwargs: object) -> object:
        try:
            return await provider(**kwargs)
        finally:
            rig.monkeypatch.setattr(rig.store, "update", busy(updates, 2))

    rig.monkeypatch.setattr(
        extraction, "invoke_openrouter_json_schema", answer_then_a_busy_database
    )

    assert await rig.take() == FAILED

    draft = rig.draft(connection)
    assert (draft.status, draft.error_code) == ("needs_attention", FAILED)
    assert rig.jobs.sweep().rerun == [] and rig.pull() is None
    assert provider.calls == rig.budget.charged == 1
    assert pauses == [ANSWER_RETRY_SECONDS] * 2


@pytest.mark.asyncio
async def test_a_database_that_stops_before_the_call_fails_no_receipt(
    rig: Rig,  # noqa: F811
) -> None:
    provider = rig.answers(OK)
    connection = await rig.queued()
    rig.monkeypatch.setattr(
        rig.store, "mark_provider_call", busy(rig.store.mark_provider_call, 1)
    )

    assert await rig.take() == STOPPED

    assert provider.calls == rig.budget.charged == 0
    assert rig.draft(connection).status == "preparing" and rig.leyendo(connection)
    assert rig.jobs.sweep().redispatched == [connection]
    assert await rig.take() == "prepared"
    assert provider.calls == rig.budget.charged == 1
