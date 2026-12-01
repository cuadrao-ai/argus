from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any

from fastapi import Request
from psycopg import Connection, Cursor
from psycopg_pool import ConnectionPool

AUTH = "auth"
AUTH_RENEW = "auth-renew"
AUTH_VERIFY = "auth-verify"
AUTH_DB = "auth-db"
AUTH_STEPS = (AUTH_RENEW, AUTH_VERIFY, AUTH_DB)
DB_WAIT = "db-wait"
DB_CONNECT = "db-connect"
DB_QUERY = "db-query"
DB_STEPS = (DB_WAIT, DB_CONNECT, DB_QUERY)
APP = "app"
_STATE_KEY = "server_timings"

# Milliseconds one request spent in each named step.
Timings = dict[str, float]


@dataclass
class RequestTimings:
    steps: Timings = field(default_factory=dict)
    statements: int = 0

    def add(self, name: str, started: float, until: float) -> None:
        self.steps[name] = self.steps.get(name, 0.0) + (until - started) * 1000


# Unset outside a request, so workers and scripts record nothing.
_current: ContextVar[RequestTimings | None] = ContextVar("request_timings", default=None)


@contextmanager
def request_timings(scope: dict[str, Any]) -> Iterator[RequestTimings]:
    timings = RequestTimings()
    scope.setdefault("state", {})[_STATE_KEY] = timings.steps
    token = _current.set(timings)
    try:
        yield timings
    finally:
        _current.reset(token)


@contextmanager
def timed(request: Request, name: str) -> Iterator[None]:
    timings = getattr(request.state, _STATE_KEY, None)
    started = perf_counter()
    try:
        yield
    finally:
        if isinstance(timings, dict):
            spent = (perf_counter() - started) * 1000
            timings[name] = timings.get(name, 0.0) + spent


def spent_in_auth(timings: Timings) -> float:
    return timings.get(AUTH, 0.0)


def server_timing_header(timings: Timings, until_headers_ms: float, *, steps: bool = True) -> str:
    """``steps=False`` keeps only the totals, so a refused sign-in does not show how far its check got."""
    auth = spent_in_auth(timings)
    ran = {name: timings[name] for name in (*AUTH_STEPS, *DB_STEPS) if steps and name in timings}
    entries = {AUTH: auth, **ran, APP: max(0.0, until_headers_ms - auth)}
    return ", ".join(f"{name};dur={spent:.1f}" for name, spent in entries.items())


class _CountedCursor(Cursor[Any]):
    def execute(self, *args: Any, **kwargs: Any) -> Any:
        _count_statement()
        return super().execute(*args, **kwargs)

    def executemany(self, *args: Any, **kwargs: Any) -> None:
        _count_statement()
        super().executemany(*args, **kwargs)


def _count_statement() -> None:
    timings = _current.get()
    if timings is not None:
        timings.statements += 1


class _TimedConnection(Connection[Any]):
    # When this connection was being opened, on the perf_counter clock.
    opened: tuple[float, float] = (0.0, 0.0)

    @classmethod
    def connect(cls, conninfo: str = "", **kwargs: Any) -> Any:
        started = perf_counter()
        connection = super().connect(conninfo, cursor_factory=_CountedCursor, **kwargs)
        connection.opened = (started, perf_counter())
        return connection

    def wait(self, gen: Any, *args: Any, **kwargs: Any) -> Any:
        """Every round trip to the database passes here: statements, BEGIN, COMMIT and savepoints."""
        timings = _current.get()
        if timings is None:
            return super().wait(gen, *args, **kwargs)
        started = perf_counter()
        try:
            return super().wait(gen, *args, **kwargs)
        finally:
            timings.add(DB_QUERY, started, perf_counter())


class TimedConnectionPool(ConnectionPool[Any]):
    """A pool whose borrows and statements add to the timings of the request that made them."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, connection_class=_TimedConnection, **kwargs)

    def getconn(self, timeout: float | None = None) -> Any:
        timings = _current.get()
        if timings is None:
            return super().getconn(timeout)
        started = perf_counter()
        opened = (started, started)
        try:
            connection = super().getconn(timeout)
            opened = connection.opened
            return connection
        finally:
            until = perf_counter()
            # The part of this wait in which the connection it received was being opened.
            connect_from = min(until, max(started, opened[0]))
            connect_until = max(connect_from, min(until, opened[1]))
            timings.add(DB_WAIT, started, until - (connect_until - connect_from))
            if connect_until > connect_from:
                timings.add(DB_CONNECT, connect_from, connect_until)
