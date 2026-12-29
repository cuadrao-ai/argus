"""What the database sends while one piece of work runs, counted on the wire
by a hop in front of Postgres, with the files fetched from the source bucket."""

from __future__ import annotations

import inspect
import re
import sys
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from types import FrameType
from typing import Any, NamedTuple
from urllib.parse import urlsplit

import psycopg
import pytest
from argus.domain.ingestion.documents import objects

from scripts.qa.hot_route_timings import DistantDatabase
from tests import test_financial_accounts_postgres as shared
from tests.round_trip_support import _ENCRYPTION, _PROTOCOL_3

ROOT = str(Path(__file__).resolve().parents[1]) + "/"
PRODUCT = ("src/argus/", "workflows/")
HARNESS = ("tests/", "scripts/")
_CANCEL = 80877102
#: The type byte of every message a database sends.
_ANSWERS = frozenset(b"RKSZTDCEINAt123nsGHWdcVv")
#: A message's type byte and its length.
_HEADER = 5
LOST = "the hop lost its place in what the database answers"
LISTED_SHARE = 0.02
LISTED_BYTES = 1024
_PLACEHOLDER = re.compile(r"\$\d+|%\(\w+\)[sbt]|%[sbt]")


def shape(statement: str) -> str:
    """A statement with its parameters left out: the same for the text a
    cursor is given and the text the database is sent."""

    return _PLACEHOLDER.sub("?", " ".join(statement.split())).replace("%%", "%")


@dataclass
class Counted:
    #: Commands the database completed or refused, transaction boundaries too.
    statements: int = 0
    rows: int = 0
    value_bytes: int = 0
    #: Bytes of every message the database sent once the connection was open.
    wire_bytes: int = 0

    @property
    def counts(self) -> tuple[int, int, int]:
        return self.statements, self.rows, self.value_bytes


@dataclass
class Share(Counted):
    """One statement's part of a read."""

    value_bytes_by_column: dict[str, int] = field(default_factory=dict)


@dataclass
class Read(Counted):
    connections_opened: int = 0
    files: int = 0
    file_bytes: int = 0
    by_statement: dict[str, Share] = field(default_factory=dict)
    unowned: Share = field(default_factory=Share)

    def of(self, statement: str | None) -> Share:
        if not statement:
            return self.unowned
        return self.by_statement.setdefault(statement, Share())

    def listed(self) -> list[tuple[str, Share]]:
        """The statements that sent ``LISTED_SHARE`` of these bytes and at least
        ``LISTED_BYTES``, heaviest first, or the heaviest one when none did."""

        ranked = sorted(self.by_statement.items(), key=lambda item: -item[1].wire_bytes)
        floor = max(LISTED_BYTES, LISTED_SHARE * self.wire_bytes)
        return [item for item in ranked if item[1].wire_bytes >= floor] or ranked[:1]


class Owed(NamedTuple):
    """An answer the database owes."""

    statement: str | None
    #: The database says it is ready again after this answer.
    ready_point: bool


class Talk:
    """One connection's two streams, read message by message however their
    bytes arrive. What the app asked names the statement each answer is for."""

    def __init__(self, hop: Any) -> None:
        self.hop = hop
        self._unsent = b""
        self._started = self._ready = False
        self._refusals = 0
        self._named: dict[bytes, str] = {}
        self._bound = ""
        self._owed: deque[Owed] = deque()
        self._held, self._skip = b"", 0
        self._expect(_HEADER, self._message)
        self._columns: tuple[str, ...] = ()
        self._into: tuple[Read, Share] | None = None
        self._cells_left = self._row_bytes_left = self._column_index = 0

    def _expect(self, size: int, then: Callable[[bytes], None]) -> None:
        """The next ``size`` bytes the database sends go to ``then``."""

        self._want, self._then = size, then

    def asked(self, data: bytes) -> None:
        unsent, at = self._unsent + data, 0
        while True:
            # A startup message has no type byte before its length.
            typed = at + (1 if self._started else 0)
            if len(unsent) < typed + 4:
                break
            end = typed + int.from_bytes(unsent[typed : typed + 4], "big")
            if end < typed + 4:
                raise ValueError("the hop cannot read what this connection asks")
            if len(unsent) < end:
                break
            self._sent(unsent[at:end])
            at = end
        self._unsent = unsent[at:]

    def _sent(self, message: bytes) -> None:
        if not self._started:
            code = int.from_bytes(message[4:8], "big")
            if code in _ENCRYPTION:
                self._refusals += 1
            elif code >> 16 == _PROTOCOL_3:
                self._started = True
            elif code != _CANCEL:
                raise ValueError("the hop cannot read what this connection asks")
            return
        kind, body = message[:1], message[5:]
        if kind == b"P":
            name, statement, _ = body.split(b"\0", 2)
            self._named[name] = shape(statement.decode("utf-8", "replace"))
        elif kind == b"B":
            _, name, _ = body.split(b"\0", 2)
            self._bound = self._named.get(name, "")
        elif kind == b"E":
            self._owed.append(Owed(self._bound, False))
        elif kind == b"Q":
            self._owed.append(Owed(shape(body[:-1].decode("utf-8", "replace")), True))
        elif kind == b"S":
            self._owed.append(Owed(None, True))

    def answered(self, data: bytes) -> None:
        at = 0
        while at < len(data):
            if self._refusals:
                # The database answers a request to encrypt with one byte.
                if data[at : at + 1] != b"N":
                    raise ValueError("the hop cannot read an encrypted connection")
                self._refusals -= 1
                at += 1
            elif self._skip:
                passed = min(self._skip, len(data) - at)
                self._skip -= passed
                at += passed
            else:
                taken = data[at : at + self._want - len(self._held)]
                self._held += taken
                at += len(taken)
                if len(self._held) == self._want:
                    piece, self._held = self._held, b""
                    self._then(piece)

    def _message(self, head: bytes) -> None:
        kind, size = head[:1], int.from_bytes(head[1:], "big")
        # A row and a description of rows start with a count of two bytes.
        if head[0] not in _ANSWERS or size < (6 if kind in (b"D", b"T") else 4):
            raise ValueError(LOST)
        owed = self._owed[0] if self._owed else Owed(None, True)
        ended = kind in (b"C", b"I", b"s", b"E")
        self._into = None
        if self._ready:
            read: Read = self.hop.read
            self._into = read, read.of(owed.statement)
            for counted in self._into:
                counted.wire_bytes += size + 1
                counted.statements += int(ended)
        if kind == b"D":
            self._row_bytes_left = size - 4
            self._expect(2, self._row)
        elif kind == b"T":
            self._expect(size - 4, self._described)
        else:
            self._skip = size - 4
        if kind in (b"C", b"I", b"E"):
            self._columns = ()
        if kind == b"E":
            # The database skips what follows a failure up to the next sync.
            while self._owed and not self._owed[0].ready_point:
                self._owed.popleft()
        elif ended and not owed.ready_point:
            self._owed.popleft()
        elif kind == b"Z":
            while self._owed and not self._owed.popleft().ready_point:
                pass
            if not self._ready:
                self._ready = True
                self.hop.read.connections_opened += 1

    def _described(self, body: bytes) -> None:
        names, at = [], 2
        for _ in range(int.from_bytes(body[:2], "big")):
            end = body.index(b"\0", at)
            names.append(body[at:end].decode("utf-8", "replace"))
            # After a name come its table, column, type, size, modifier and format.
            at = end + 19
        self._columns = tuple(names)
        self._expect(_HEADER, self._message)

    def _row(self, count: bytes) -> None:
        self._cells_left, self._column_index = int.from_bytes(count, "big"), 0
        self._row_bytes_left -= 2
        for counted in self._into or ():
            counted.rows += 1
        self._cell()

    def _cell(self) -> None:
        if self._row_bytes_left < 0 or (self._row_bytes_left and not self._cells_left):
            raise ValueError(LOST)
        if self._cells_left:
            self._expect(4, self._value)
        else:
            self._expect(_HEADER, self._message)

    def _value(self, length: bytes) -> None:
        # A null has the length -1 and no bytes.
        size = max(int.from_bytes(length, "big", signed=True), 0)
        self._cells_left -= 1
        self._row_bytes_left -= 4 + size
        self._skip = size
        if self._into is not None and size:
            read, share = self._into
            described = self._column_index < len(self._columns)
            name = self._columns[self._column_index] if described else f"#{self._column_index}"
            read.value_bytes += size
            share.value_bytes += size
            by_column = share.value_bytes_by_column
            by_column[name] = by_column.get(name, 0) + size
        self._column_index += 1
        self._cell()


_talk: ContextVar[Talk] = ContextVar("talk")


class MeteredDatabase(DistantDatabase):
    def __init__(self, dsn: str) -> None:
        super().__init__(dsn)
        self.port = urlsplit(self.dsn).port
        self.read = Read()
        self.parse_error: str | None = None
        #: The product line that first sent each statement, by its shape.
        self.first_sites: dict[str, str] = {}
        #: Product lines that sent a statement on a connection outside the hop.
        self.bypassed_at: set[str] = set()

    async def _connect(self, client_reader, client_writer) -> None:
        # Both pipes of this connection run in tasks that copy this context.
        _talk.set(Talk(self))
        await super()._connect(client_reader, client_writer)

    async def _pipe(self, reader, writer, *, held: bool) -> None:
        talk, read = _talk.get(), reader.read
        hear: Callable[[bytes], None] | None = talk.answered if held else talk.asked

        async def metered(size: int) -> bytes:
            nonlocal hear
            data = await read(size)
            if hear is not None:
                try:
                    hear(data)
                except Exception as error:
                    hear, self.parse_error = None, self.parse_error or repr(error)
            return data

        reader.read = metered
        await super()._pipe(reader, writer, held=held)

    def carries(self, connection: psycopg.Connection[Any]) -> bool:
        return connection.closed or connection.info.port == self.port

    @contextmanager
    def window(self) -> Iterator[Read]:
        """What every connection is sent meanwhile."""

        read = self.read = Read()
        try:
            yield read
        finally:
            self.read = Read()


def _handed(frame: FrameType, query: Any) -> bool:
    code = frame.f_code
    count = code.co_argcount + code.co_kwonlyargcount
    count += bool(code.co_flags & inspect.CO_VARARGS) + bool(code.co_flags & inspect.CO_VARKEYWORDS)
    for name in code.co_varnames[:count]:
        value = frame.f_locals.get(name)
        if isinstance(value, tuple):
            value = next((item for item in value if item is query), None)
        elif isinstance(value, dict):
            value = next((item for item in value.values() if item is query), None)
        if value is query:
            return True
    return False


def sender(query: Any, folders: tuple[str, ...]) -> str:
    """The innermost line under ``folders`` that wrote ``query``. A function
    that was handed the statement only carries it for its caller."""

    frame = sys._getframe(1)
    while frame is not None:
        local = frame.f_code.co_filename.removeprefix(ROOT)
        if local.startswith(folders) and not _handed(frame, query):
            return f"{local}:{frame.f_lineno}"
        frame = frame.f_back
    return ""


@pytest.fixture
def meter(monkeypatch: pytest.MonkeyPatch) -> Iterator[MeteredDatabase]:
    """The app, its worker and the seeds reach Postgres through a hop that
    meters. Request it before the app starts."""

    hop = MeteredDatabase(shared.DSN)
    monkeypatch.setattr(shared, "DSN", hop.dsn)
    monkeypatch.setenv("ARGUS_DISPOSABLE_DATABASE_URL", hop.dsn)
    execute = psycopg.Cursor.execute

    def placed(self: Any, query: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(query, bytes):
            text = query.decode("utf-8", "replace")
        else:
            text = query if isinstance(query, str) else query.as_string(self.connection)
        site = sender(query, (*PRODUCT, *HARNESS))
        if site.startswith(PRODUCT):
            hop.first_sites.setdefault(shape(text), site)
            if not hop.carries(self.connection):
                hop.bypassed_at.add(site)
        return execute(self, query, *args, **kwargs)

    def fetched(get: Callable[[Any, str], bytes | None]) -> Callable[[Any, str], bytes | None]:
        def counted(self: Any, path: str) -> bytes | None:
            content = get(self, path)
            hop.read.files += 1
            hop.read.file_bytes += len(content or b"")
            return content

        return counted

    monkeypatch.setattr(psycopg.Cursor, "execute", placed)
    for bucket in (objects.SupabaseSourceObjects, objects.InMemorySourceObjects):
        monkeypatch.setattr(bucket, "get", fetched(bucket.get))
    try:
        yield hop
    finally:
        hop.close()


@dataclass
class Row:
    name: str
    read: Read
    #: Bytes of the answer the app sent, when the call was a request.
    answer_bytes: int | None = None
    #: Statements the app's access line counted for the call.
    logged_statements: int | None = None
    note: str = ""


WIDEST_COLUMNS = 5
HEADER = (
    f"{'call':60} {'stmts':>5} {'rows':>6} {'values B':>10} {'wire B':>10}"
    f" {'conns':>5} {'files':>5} {'file B':>8} {'answer B':>9} {'app':>4}"
)


def _or_dash(value: int | None, width: int) -> str:
    return f"{'-' if value is None else value:>{width}}"


def table(rows: list[Row], first_sites: dict[str, str]) -> list[str]:
    """One line a call, then the statements it lists, each with its widest columns."""

    lines = [HEADER]
    for row in rows:
        read = row.read
        lines.append(
            f"{row.name[:60]:60} {read.statements:5d} {read.rows:6d} {read.value_bytes:10d}"
            f" {read.wire_bytes:10d} {read.connections_opened:5d} {read.files:5d}"
            f" {read.file_bytes:8d} {_or_dash(row.answer_bytes, 9)}"
            f" {_or_dash(row.logged_statements, 4)} {row.note}".rstrip()
        )
        for statement, share in read.listed():
            lines.append(
                f"  > {share.statements:4d}x {share.rows:6d} rows {share.value_bytes:10d} B"
                f" {share.wire_bytes:10d} wire  {first_sites.get(statement) or '?'}"
                f"  {statement[:150]}"
            )
            widest = sorted(share.value_bytes_by_column.items(), key=lambda column: -column[1])
            if widest:
                named = ", ".join(f"{name} {size} B" for name, size in widest[:WIDEST_COLUMNS])
                lines.append(f"      {named}")
    return lines


def growth(small: list[Row], large: list[Row], added: int) -> list[str]:
    before = {row.name: row.read for row in small}
    lines = [
        f"{'call':60} {'values B':>10} {'-> values B':>11} {'wire B':>10}"
        f" {'-> wire B':>10} {'B a receipt':>11}"
    ]
    for row in large:
        was = before.get(row.name)
        if was is not None:
            lines.append(
                f"{row.name[:60]:60} {was.value_bytes:10d} {row.read.value_bytes:11d}"
                f" {was.wire_bytes:10d} {row.read.wire_bytes:10d}"
                f" {(row.read.wire_bytes - was.wire_bytes) / added:11.0f}"
            )
    return lines
