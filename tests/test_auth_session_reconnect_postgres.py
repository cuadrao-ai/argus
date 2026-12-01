"""On real PostgreSQL, through the real shared pool: the session check
survives the server closing the connection the pool holds, and a query that
fails on a live connection is still not run twice."""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import jwt
import psycopg
import pytest
from faker import Faker
from loguru import logger

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not DSN, reason="ARGUS_DISPOSABLE_DATABASE_URL is not configured"
)


@pytest.fixture
def pool() -> Iterator[Any]:
    from argus.api import auth_sessions
    from argus.domain import postgres_history_reader

    postgres_history_reader.history_reader_for_database_url.cache_clear()
    auth_sessions._auth_session_verifier.cache_clear()
    reader = postgres_history_reader.history_reader_for_database_url(DSN)
    try:
        yield reader.pool
    finally:
        reader.pool.close()
        postgres_history_reader.history_reader_for_database_url.cache_clear()
        auth_sessions._auth_session_verifier.cache_clear()


@pytest.fixture
def live_session(faker: Faker) -> Iterator[tuple[str, str]]:
    user_id, session_id = uuid4(), uuid4()
    with psycopg.connect(DSN, autocommit=True) as admin:
        admin.execute(
            "insert into auth.users(id, email) values (%s, %s)",
            (user_id, faker.email(domain="example.test")),
        )
        admin.execute(
            "insert into auth.sessions(id, user_id) values (%s, %s)",
            (session_id, user_id),
        )
    token = jwt.encode(
        {"session_id": str(session_id), "sub": str(user_id)},
        "test-secret",
        algorithm="HS256",
    )
    try:
        yield token, str(user_id)
    finally:
        with psycopg.connect(DSN, autocommit=True) as admin:
            admin.execute("delete from auth.users where id = %s", (user_id,))


@pytest.fixture
def warnings() -> Iterator[list[str]]:
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="WARNING")
    try:
        yield lines
    finally:
        logger.remove(sink)


class _CountingPool:
    def __init__(self, pool: Any) -> None:
        self._pool = pool
        self.checkouts = 0

    def connection(self, *, timeout: float) -> Any:
        self.checkouts += 1
        return self._pool.connection(timeout=timeout)


def _backend_pid(pool: Any) -> int:
    with pool.connection(timeout=2.0) as connection:
        return connection.execute("select pg_backend_pid()").fetchone()[0]


def _end_backend(pid: int) -> None:
    with psycopg.connect(DSN, autocommit=True) as admin:
        ended = admin.execute("select pg_terminate_backend(%s, 5000)", (pid,)).fetchone()
    assert ended == (True,)


def test_session_check_survives_the_server_closing_the_pooled_connection(
    pool: Any, live_session: tuple[str, str], warnings: list[str]
) -> None:
    from argus.api.auth_sessions import auth_session_is_active

    token, user_id = live_session
    assert auth_session_is_active(database_url=DSN, token=token, user_id=user_id)
    held_backend = _backend_pid(pool)
    assert warnings == []

    _end_backend(held_backend)

    assert auth_session_is_active(database_url=DSN, token=token, user_id=user_id)
    assert len(warnings) == 1
    assert user_id not in warnings[0]
    assert token not in warnings[0]
    assert _backend_pid(pool) != held_backend


@pytest.mark.parametrize(
    ("query", "error"),
    [
        ("select 1 / 0", psycopg.errors.DivisionByZero),
        # Past the pool's 2 second statement timeout. The connection stays live.
        ("select pg_sleep(5)", psycopg.errors.QueryCanceled),
    ],
)
def test_a_query_that_fails_on_a_live_connection_runs_once(
    pool: Any, warnings: list[str], query: str, error: type[Exception]
) -> None:
    from argus.api.auth_sessions import read_one_row

    counting = _CountingPool(pool)

    with pytest.raises(error):
        read_one_row(counting, query, ())

    assert counting.checkouts == 1
    assert warnings == []
