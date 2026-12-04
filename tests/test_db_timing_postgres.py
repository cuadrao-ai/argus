from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import Timer
from typing import Any

import pytest
from argus.api import business_database
from argus.api.app_setup import add_core_middleware_and_handlers
from argus.domain import postgres_history_reader
from argus.domain.connection_budget import PoolBudget
from argus.domain.db_timing import TimedConnectionPool
from fastapi import FastAPI
from fastapi.testclient import TestClient
from loguru import logger

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()
pytestmark = pytest.mark.skipif(
    not DSN, reason="ARGUS_DISPOSABLE_DATABASE_URL is not configured"
)
HOLD_SECONDS = 0.15
SLOW_STATEMENT_SECONDS = 0.05


@pytest.fixture
def pool() -> Iterator[TimedConnectionPool]:
    with TimedConnectionPool(DSN, PoolBudget("test", 0, 1, timeout=30.0)) as opened:
        yield opened


def _business_pool() -> Any:
    return business_database.business_pool(DSN)


def _history_pool() -> Any:
    postgres_history_reader.history_reader_for_database_url.cache_clear()
    return postgres_history_reader.history_reader_for_database_url(DSN).pool


@pytest.fixture(params=[_business_pool, _history_pool], ids=["business", "history"])
def app_pool(request: pytest.FixtureRequest) -> Iterator[Any]:
    opened = request.param()
    try:
        yield opened
    finally:
        opened.close()
        business_database.close_business_pool()
        postgres_history_reader.history_reader_for_database_url.cache_clear()


def _client(work: Callable[[], None]) -> TestClient:
    app = FastAPI()
    add_core_middleware_and_handlers(app)

    @app.get("/trabajo")
    def trabajo() -> dict[str, bool]:
        work()
        return {"ok": True}

    return TestClient(app)


@contextmanager
def _access_lines() -> Iterator[list[str]]:
    found: list[str] = []
    sink = logger.add(
        lambda message: found.append(str(message.record["message"])),
        format="{message}",
        filter=lambda record: record["message"].startswith("request method="),
    )
    try:
        yield found
    finally:
        logger.remove(sink)


def _timing(response: Any) -> dict[str, float]:
    return {
        name: float(spent)
        for name, spent in (
            entry.split(";dur=") for entry in response.headers["server-timing"].split(", ")
        )
    }


def _logged(line: str) -> dict[str, int]:
    return {name: int(value) for name, value in re.findall(r"(db_\w+)=(\d+)", line)}


def _run(pool: Any, statements: int) -> None:
    with pool.connection() as connection:
        for _ in range(statements):
            connection.execute("select 1").fetchone()


def test_a_request_reports_its_statements_and_the_time_inside_them(
    pool: TimedConnectionPool,
) -> None:
    def work() -> None:
        with pool.connection() as connection:
            connection.execute("select pg_sleep(%s)", (SLOW_STATEMENT_SECONDS,))
            with connection.cursor() as cursor:
                cursor.execute("select 1")
                cursor.executemany("select %s", [(1,), (2,)])

    with _access_lines() as lines:
        response = _client(work).get("/trabajo")

    timing = _timing(response)
    assert response.status_code == 200
    assert list(timing) == ["auth", "db-wait", "db-connect", "db-query", "app"]
    assert SLOW_STATEMENT_SECONDS * 1000 <= timing["db-query"] <= timing["app"]
    assert len(lines) == 1
    logged = _logged(lines[0])
    assert list(logged) == ["db_wait_ms", "db_connect_ms", "db_query_ms", "db_queries"]
    assert logged["db_queries"] == 3
    assert logged["db_query_ms"] >= SLOW_STATEMENT_SECONDS * 1000


def test_a_commit_counts_as_time_but_not_as_a_statement(
    pool: TimedConnectionPool,
) -> None:
    def work() -> None:
        with pool.connection() as connection, connection.transaction():
            connection.execute("set constraints all deferred")

    with _access_lines() as lines:
        _client(work).get("/trabajo")

    assert _logged(lines[0])["db_queries"] == 1


def test_a_request_behind_a_held_connection_reports_the_wait(
    pool: TimedConnectionPool,
) -> None:
    _run(pool, 1)
    held = pool.getconn()
    release = Timer(HOLD_SECONDS, pool.putconn, [held])
    release.start()
    try:
        response = _client(lambda: _run(pool, 1)).get("/trabajo")
    finally:
        release.join()

    timing = _timing(response)
    assert HOLD_SECONDS * 1000 * 0.8 <= timing["db-wait"] <= timing["app"]
    assert "db-connect" not in timing


def test_only_the_request_that_waited_for_a_new_connection_reports_the_connect(
    pool: TimedConnectionPool,
) -> None:
    client = _client(lambda: _run(pool, 1))

    first = _timing(client.get("/trabajo"))
    second = _timing(client.get("/trabajo"))

    assert first["db-connect"] > 0
    assert first["db-wait"] + first["db-connect"] <= first["app"]
    assert "db-connect" not in second
    assert second.keys() == {"auth", "db-wait", "db-query", "app"}


def test_work_outside_a_request_is_not_charged_to_a_request(
    pool: TimedConnectionPool,
) -> None:
    client = _client(lambda: _run(pool, 1))
    _run(pool, 3)

    with _access_lines() as lines:
        client.get("/trabajo")
        _run(pool, 2)
        client.get("/trabajo")

    assert [_logged(line)["db_queries"] for line in lines] == [1, 1]


def test_the_app_pools_report_their_use(app_pool: Any) -> None:
    with _access_lines() as lines:
        response = _client(lambda: _run(app_pool, 2)).get("/trabajo")

    assert _timing(response)["db-query"] > 0
    assert _logged(lines[0])["db_queries"] == 2
