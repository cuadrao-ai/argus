"""Database round trips of one piece of work, each named by the statements it
carried and the product code that sent it, counted on the wire by a hop in
front of Postgres."""

from __future__ import annotations

import os
import socket
import sys
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
import pytest

from scripts.qa.hot_route_timings import DistantDatabase

SOURCE = str(Path(__file__).resolve().parents[1] / "src" / "argus") + "/"
#: Frames that carry a statement for its caller.
CARRIERS = ("domain/db_timing.py",)


class CountingDatabase(DistantDatabase):
    """Counts each connection's round trips: one for every answer that follows
    something the client sent."""

    def __init__(self, dsn: str) -> None:
        super().__init__(dsn)
        self.round_trips: dict[int, int] = defaultdict(int)
        self.asked: set[int] = set()

    async def _connect(self, client_reader, client_writer) -> None:  # noqa: ANN001
        port = client_writer.get_extra_info("peername")[1]
        read, write = client_reader.read, client_writer.write

        async def ask(size: int) -> bytes:
            data = await read(size)
            if data:
                self.asked.add(port)
            return data

        def answer(data: bytes) -> None:
            if port in self.asked:
                self.asked.discard(port)
                self.round_trips[port] += 1
            write(data)

        client_reader.read, client_writer.write = ask, answer
        await super()._connect(client_reader, client_writer)

    def trips(self, connection: Any) -> int:
        with socket.socket(fileno=os.dup(connection.fileno())) as local:
            return self.round_trips[local.getsockname()[1]]


@dataclass(frozen=True)
class RoundTrip:
    #: The statement, or the transaction boundary when none was sent.
    sent: str
    #: The product frames that sent it, innermost first, ``file:function``.
    stack: tuple[str, ...]

    @property
    def site(self) -> str:
        return " < ".join(self.stack[:3])

    def inside(self, function: str) -> bool:
        return any(frame.endswith(f":{function}") for frame in self.stack)


def _stack() -> tuple[str, ...]:
    frame, found = sys._getframe(2), []
    while frame is not None:
        name = frame.f_code.co_filename
        if name.startswith(SOURCE) and not name.endswith(CARRIERS):
            found.append(f"{name.removeprefix(SOURCE)}:{frame.f_code.co_name}")
        frame = frame.f_back
    return tuple(found)


def _boundary() -> str:
    frame = sys._getframe(2)
    while frame is not None:
        name, local = frame.f_code.co_name, frame.f_locals
        if name in ("__enter__", "__exit__") and "transaction" in frame.f_code.co_filename:
            kind = "savepoint" if getattr(local["self"], "savepoint_name", None) else "transaction"
            return f"<{kind} {'start' if name == '__enter__' else 'end'}>"
        if name in ("commit", "rollback") and "psycopg" in frame.f_code.co_filename:
            return f"<{name}>"
        frame = frame.f_back
    return "<other>"


@contextmanager
def round_trips(hop: CountingDatabase) -> Iterator[list[RoundTrip]]:
    """Every round trip any connection through ``hop`` makes meanwhile."""

    wait, execute = psycopg.Connection.wait, psycopg.Cursor.execute
    seen: list[RoundTrip] = []
    sent: list[str] = []

    def noted(self: Any, query: Any, *args: Any, **kwargs: Any) -> Any:
        text = query if isinstance(query, str) else query.as_string(self.connection)
        sent.append(" ".join(text.split()))
        return execute(self, query, *args, **kwargs)

    def counted(self: Any, gen: Any, *args: Any, **kwargs: Any) -> Any:
        before = hop.trips(self)
        try:
            return wait(self, gen, *args, **kwargs)
        finally:
            trips, site = hop.trips(self) - before, _stack()
            statement = sent.pop() if sent else _boundary()
            sent.clear()
            # An implicit BEGIN travels alone, before its statement.
            seen.extend(RoundTrip("<transaction start>", site) for _ in range(trips - 1))
            if trips:
                seen.append(RoundTrip(statement, site))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(psycopg.Connection, "wait", counted)
        patch.setattr(psycopg.Cursor, "execute", noted)
        yield seen
