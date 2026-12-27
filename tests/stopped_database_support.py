"""A database that stops answering while a read ends, on real Postgres.

The ending of a read borrows a pooled connection for each of its commits.
``stopped`` counts those borrows and stops chosen ones. Before a stopped
borrow another holder takes every connection the pool can give, so the borrow
times out as it does in production. With ``lost`` the borrow commits and the
answer to its commit does not arrive."""

from __future__ import annotations

import sys
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import psycopg
import pytest
from loguru import logger
from psycopg_pool import ConnectionPool, PoolTimeout

from tests.ingestion.test_document_read_endings import TROUBLE, line

#: The functions that end a take, and the release of its lease.
ENDING = ("finish_read", "finish_failure", "release")
#: Seconds the other holder waits for the pool to open one more connection.
GROWS_WITHIN = 1.0
#: Seconds a stopped borrow waits on the emptied pool.
REFUSED_AFTER = 0.2


@dataclass
class Stops:
    #: The pool borrows the endings made, stopped ones included.
    borrows: int = 0
    #: The borrows that found the pool empty or lost their answer.
    stopped: int = 0
    #: The borrows chosen to lose their answer whose own work raised first:
    #: they committed nothing, so they had no answer to lose.
    raised: int = 0


def _ending() -> bool:
    frame = sys._getframe(1)
    while frame is not None:
        code = frame.f_code
        if code.co_name in ENDING and "/src/argus/" in code.co_filename:
            return True
        frame = frame.f_back
    return False


@contextmanager
def _emptied(pool: ConnectionPool) -> Iterator[None]:
    """Another holder has every connection ``pool`` can give."""
    held = []
    try:
        try:
            while True:
                held.append(pool.getconn(GROWS_WITHIN))
        except PoolTimeout:
            pass
        yield
    finally:
        for connection in held:
            pool.putconn(connection)


@contextmanager
def stopped(
    first: int | None = None, times: int = 1, *, lost: bool = False
) -> Iterator[Stops]:
    """Count the pool borrows of every ending meanwhile. From borrow ``first``
    on, ``times`` borrows in a row stop."""
    borrow, seen, turn = ConnectionPool.connection, Stops(), threading.Lock()

    @contextmanager
    def connection(pool: ConnectionPool, timeout: float | None = None) -> Iterator[Any]:
        stop = False
        if _ending():
            with turn:
                seen.borrows += 1
                stop = first is not None and first <= seen.borrows < first + times
        if stop and not lost:
            with _emptied(pool):
                try:
                    with borrow(pool, REFUSED_AFTER) as db:
                        yield db
                except PoolTimeout:
                    seen.stopped += 1
                    raise
            return
        try:
            with borrow(pool, timeout) as db:
                yield db
        except BaseException:
            if stop:
                seen.raised += 1
            raise
        if stop:
            seen.stopped += 1
            raise psycopg.OperationalError("the answer to the commit was lost")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ConnectionPool, "connection", connection)
        yield seen


async def no_wait(seconds: float) -> None:
    """The pause between two tries of an ending, without the wait."""


@contextmanager
def heard() -> Iterator[list[str]]:
    """Every log line written meanwhile."""
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(message.record["message"]), level="INFO")
    try:
        yield lines
    finally:
        logger.remove(sink)


def said(lines: list[str], connection_id: str) -> Counter[str]:
    """How often each line was said of one file, without the lines that tell
    of the stop itself."""
    told = Counter(line(message) for message in lines if connection_id in message)
    return Counter({name: count for name, count in told.items() if name not in TROUBLE})
