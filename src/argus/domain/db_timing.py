from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any

from psycopg import AsyncConnection, Connection, Cursor, OperationalError
from psycopg.conninfo import conninfo_to_dict
from psycopg_pool import ConnectionPool

from argus.domain.connection_budget import (
    DOCUMENT_LISTENER_CONNECT_TIMEOUT,
    DOCUMENT_LISTENER_NAME,
    KEEPALIVES,
    TRANSACTION_POOLER_PORT,
    PoolBudget,
)

DB_WAIT = "db-wait"
DB_CONNECT = "db-connect"
DB_QUERY = "db-query"
DB_STEPS = (DB_WAIT, DB_CONNECT, DB_QUERY)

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
def recording() -> Iterator[RequestTimings]:
    timings = RequestTimings()
    token = _current.set(timings)
    try:
        yield timings
    finally:
        _current.reset(token)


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


# A transaction pooler lends each transaction a different server connection,
# so a statement psycopg prepared on one is missing or taken on the next.
_POOLER_SAFE: dict[str, Any] = {"prepare_threshold": None, **KEEPALIVES}


def connect(conninfo: str, **kwargs: Any) -> Connection[Any]:
    """One connection outside every pool, safe behind a transaction pooler."""

    return Connection.connect(conninfo, **{**kwargs, **_POOLER_SAFE})


async def connect_document_listener(conninfo: str) -> AsyncConnection[Any]:
    """The one pinned connection, deliberately outside the worker's SQL pool."""

    port = str(conninfo_to_dict(conninfo).get("port") or "")
    if not port.isdecimal() or int(port) == TRANSACTION_POOLER_PORT:
        raise ValueError("The document listener needs a direct or session database port.")
    return await AsyncConnection.connect(
        conninfo,
        autocommit=True,
        application_name=DOCUMENT_LISTENER_NAME,
        connect_timeout=DOCUMENT_LISTENER_CONNECT_TIMEOUT,
        **_POOLER_SAFE,
    )


class TimedConnectionPool(ConnectionPool[Any]):
    """A pool sized by its budget and safe behind a transaction pooler, whose
    borrows and statements add to the timings of the request that made them."""

    def __init__(
        self,
        conninfo: str,
        budget: PoolBudget,
        *,
        kwargs: dict[str, Any] | None = None,
        open: bool = True,
    ) -> None:
        connection = {**(kwargs or {}), **_POOLER_SAFE}
        if budget.connect_timeout is not None:
            connection["connect_timeout"] = budget.connect_timeout
        super().__init__(
            conninfo,
            connection_class=_TimedConnection,
            kwargs=connection,
            min_size=budget.min_size,
            max_size=budget.max_size,
            timeout=budget.timeout,
            max_lifetime=budget.max_lifetime,
            max_idle=budget.max_idle,
            name=budget.name,
            open=open,
        )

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


class ConnectionLost(OperationalError):
    """The server closed a borrowed connection, and the pool dropped it."""


class CappedReadPool(TimedConnectionPool):
    """Every borrow is one read-only transaction whose statements stop after a cap.

    The cap is set inside the transaction: a transaction pooler drops startup
    options and lends each transaction another server connection. The
    transaction start, the cap and the block's statements go out together, so
    a block that reads its rows after it ends costs one round trip."""

    def __init__(
        self, conninfo: str, budget: PoolBudget, *, statement_timeout_ms: int
    ) -> None:
        super().__init__(conninfo, budget, kwargs={"autocommit": True})
        self._cap = str(statement_timeout_ms)

    @contextmanager
    def connection(self, timeout: float | None = None) -> Iterator[Any]:
        with super().connection(timeout) as connection:
            # A plain cursor: these statements are the pool's, not the request's.
            plumbing = Cursor(connection)
            try:
                with connection.pipeline():
                    plumbing.execute("begin read only")
                    plumbing.execute(
                        "select set_config('statement_timeout', %s, true)", (self._cap,)
                    )
                    yield connection
                    plumbing.execute("commit")
            except BaseException as error:
                if not connection.broken:
                    connection.rollback()
                    raise
                if isinstance(error, OperationalError):
                    raise ConnectionLost(str(error)) from error
                raise
