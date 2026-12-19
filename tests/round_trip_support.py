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


#: Requests to encrypt that come before the startup message.
_ENCRYPTION = (80877103, 80877104)
_PROTOCOL_3 = 3


class _Asked:
    """The round trips in one connection's frontend stream: every simple
    query and every sync, and a flush that has statements to answer. A flush
    after a sync asks for nothing more."""

    def __init__(self) -> None:
        self._unread = b""
        self._started = False
        self._unanswered = False

    def count(self, data: bytes) -> int:
        self._unread += data
        found = 0
        while True:
            # A startup message has no type byte before its length.
            typed = 1 if self._started else 0
            if len(self._unread) < typed + 4:
                return found
            end = typed + int.from_bytes(self._unread[typed : typed + 4], "big")
            if len(self._unread) < end:
                return found
            message, self._unread = self._unread[:end], self._unread[end:]
            if self._started:
                kind = message[:1]
                found += kind in (b"Q", b"S") or (kind == b"H" and self._unanswered)
                self._unanswered = kind not in (b"Q", b"S", b"H")
                continue
            code = int.from_bytes(message[4:8], "big")
            if code in _ENCRYPTION:
                continue
            if code >> 16 != _PROTOCOL_3:
                raise ValueError("the hop cannot count this connection")
            self._started = True


class CountingDatabase(DistantDatabase):
    """Counts each connection's round trips from the messages it sends
    (``_Asked``), however their bytes arrive."""

    def __init__(self, dsn: str) -> None:
        super().__init__(dsn)
        self.round_trips: dict[int, int] = defaultdict(int)

    async def _connect(self, client_reader, client_writer) -> None:  # noqa: ANN001
        port = client_writer.get_extra_info("peername")[1]
        read, asked = client_reader.read, _Asked()

        async def counted(size: int) -> bytes:
            data = await read(size)
            self.round_trips[port] += asked.count(data)
            return data

        client_reader.read = counted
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
    #: By connection, the statements sent since its last answer.
    sent: dict[int, list[str]] = defaultdict(list)

    def noted(self: Any, query: Any, *args: Any, **kwargs: Any) -> Any:
        text = query if isinstance(query, str) else query.as_string(self.connection)
        sent[id(self.connection)].append(" ".join(text.split()))
        return execute(self, query, *args, **kwargs)

    def counted(self: Any, gen: Any, *args: Any, **kwargs: Any) -> Any:
        before = hop.trips(self)
        try:
            return wait(self, gen, *args, **kwargs)
        finally:
            trips, site = hop.trips(self) - before, _stack()
            if trips:
                # A pipeline carries every statement since the last answer.
                carried = "\n".join(sent.pop(id(self), ())) or _boundary()
                # An implicit BEGIN travels alone, before its statement.
                seen.extend(RoundTrip("<transaction start>", site) for _ in range(trips - 1))
                seen.append(RoundTrip(carried, site))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(psycopg.Connection, "wait", counted)
        patch.setattr(psycopg.Cursor, "execute", noted)
        yield seen
