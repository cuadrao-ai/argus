"""What the database sends back while one piece of work runs, counted on the
wire by a hop in front of Postgres, so no connection escapes: statements,
rows, the bytes of the values in those rows by column, and every byte of
every message. Files fetched from the source bucket are counted beside them."""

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
from typing import Any
from urllib.parse import urlsplit

import psycopg
import pytest
from argus.domain.ingestion.documents import objects

from scripts.qa.hot_route_timings import DistantDatabase
from tests import test_financial_accounts_postgres as shared

ROOT = str(Path(__file__).resolve().parents[1]) + "/"
PRODUCT = ("src/argus/", "workflows/")
#: A statement a test sends for itself is not the product's.
TESTS = ("tests/", "scripts/")
#: Requests that come before the startup message. The database answers each
#: request to encrypt with one byte.
_ENCRYPTION = (80877103, 80877104)
_CANCEL = 80877102
_PROTOCOL_3 = 3
#: The type byte of every message a database sends.
_ANSWERS = frozenset(b"RKSZTDCEINAt123nsGHWdcVv")
LOST = "the hop lost its place in what the database answers"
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
    #: Bytes of the values in those rows, with no framing.
    values: int = 0
    #: Bytes of every message the database sent once the connection was open.
    wire: int = 0
    #: A statement's value bytes, by the column they came in.
    columns: dict[str, int] = field(default_factory=dict)

    @property
    def counts(self) -> tuple[int, int, int]:
        return self.statements, self.rows, self.values


@dataclass
class Read(Counted):
    """What one piece of work was sent."""

    #: Connections opened meanwhile. Their opening is not in ``wire``.
    opened: int = 0
    files: int = 0
    file_bytes: int = 0
    #: Each statement's share, by its shape. ``""`` holds what no statement owns.
    by_statement: dict[str, Counted] = field(default_factory=dict)

    def of(self, statement: str | None) -> Counted:
        found = self.by_statement.get(statement or "")
        if found is None:
            found = self.by_statement[statement or ""] = Counted()
        return found

    def heaviest(self, count: int) -> list[tuple[str, Counted]]:
        named = [item for item in self.by_statement.items() if item[0]]
        return sorted(named, key=lambda item: -item[1].wire)[:count]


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
        #: Answers owed, oldest first: a statement to execute, or with ``True``
        #: the point where the database says it is ready again.
        self._owed: deque[tuple[str | None, bool]] = deque()
        #: The piece of an answer in hand: its bytes so far, how many it has
        #: and what reads it. The ``_skip`` bytes after it are not kept.
        self._held, self._want, self._then = b"", 5, self._message
        self._skip = 0
        #: The columns of the rows that follow.
        self._fields: tuple[str, ...] = ()
        #: Who counts the message in hand: the read and its statement's share.
        self._into: tuple[Read, Counted] | None = None
        #: The row in hand: values to come, its bytes to come, the next column.
        self._cells = self._left = self._column = 0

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
            self._owed.append((self._bound, False))
        elif kind == b"Q":
            self._owed.append((shape(body[:-1].decode("utf-8", "replace")), True))
        elif kind == b"S":
            self._owed.append((None, True))

    def answered(self, data: bytes) -> None:
        at = 0
        while at < len(data):
            if self._refusals:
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
        statement, ready_point = self._owed[0] if self._owed else (None, True)
        ended = kind in (b"C", b"I", b"s", b"E")
        self._into = None
        if self._ready:
            read: Read = self.hop.read
            self._into = read, read.of(statement)
            for counted in self._into:
                counted.wire += size + 1
                counted.statements += int(ended)
        if kind == b"D":
            self._left, self._want, self._then = size - 4, 2, self._row
        elif kind == b"T":
            self._want, self._then = size - 4, self._described
        else:
            self._skip = size - 4
        if kind in (b"C", b"I", b"E"):
            self._fields = ()
        if kind == b"E":
            # The database skips what follows a failure up to the next sync.
            while self._owed and not self._owed[0][1]:
                self._owed.popleft()
        elif ended and not ready_point:
            self._owed.popleft()
        elif kind == b"Z":
            while self._owed and not self._owed.popleft()[1]:
                pass
            if not self._ready:
                self._ready = True
                self.hop.read.opened += 1

    def _described(self, body: bytes) -> None:
        names, at = [], 2
        for _ in range(int.from_bytes(body[:2], "big")):
            end = body.index(b"\0", at)
            names.append(body[at:end].decode("utf-8", "replace"))
            # After a name come its table, column, type, size, modifier and format.
            at = end + 19
        self._fields = tuple(names)
        self._want, self._then = 5, self._message

    def _row(self, count: bytes) -> None:
        self._cells, self._left, self._column = int.from_bytes(count, "big"), self._left - 2, 0
        for counted in self._into or ():
            counted.rows += 1
        self._cell()

    def _cell(self) -> None:
        if self._left < 0 or (self._left and not self._cells):
            raise ValueError(LOST)
        if self._cells:
            self._want, self._then = 4, self._value
        else:
            self._want, self._then = 5, self._message

    def _value(self, length: bytes) -> None:
        # A null has the length -1 and no bytes.
        size = max(int.from_bytes(length, "big", signed=True), 0)
        self._cells, self._left, self._skip = self._cells - 1, self._left - 4 - size, size
        if self._into is not None and size:
            read, share = self._into
            named = self._column < len(self._fields)
            name = self._fields[self._column] if named else f"#{self._column}"
            read.values += size
            share.values += size
            share.columns[name] = share.columns.get(name, 0) + size
        self._column += 1
        self._cell()


_talk: ContextVar[Talk] = ContextVar("talk")


class MeteredDatabase(DistantDatabase):
    """Meters what each connection through it is answered (``Talk``)."""

    def __init__(self, dsn: str) -> None:
        super().__init__(dsn)
        self.port = urlsplit(self.dsn).port
        self.read = Read()
        #: Why a connection could not be read, when one could not.
        self.lost: str | None = None
        #: The product line that first sent each statement, by its shape.
        self.sites: dict[str, str] = {}
        #: Product lines that sent a statement on a connection that does not
        #: pass here.
        self.strays: set[str] = set()

    async def _connect(self, client_reader, client_writer) -> None:  # noqa: ANN001
        # Both pipes of this connection run in tasks that copy this context.
        _talk.set(Talk(self))
        await super()._connect(client_reader, client_writer)

    async def _pipe(self, reader, writer, *, held: bool) -> None:  # noqa: ANN001
        talk, read = _talk.get(), reader.read
        hear: Callable[[bytes], None] | None = talk.answered if held else talk.asked

        async def metered(size: int) -> bytes:
            nonlocal hear
            data = await read(size)
            if hear is not None:
                try:
                    hear(data)
                except Exception as error:  # noqa: BLE001
                    hear, self.lost = None, self.lost or repr(error)
            return data

        reader.read = metered
        await super()._pipe(reader, writer, held=held)

    def carries(self, connection: psycopg.Connection[Any]) -> bool:
        try:
            return connection.info.port == self.port
        except psycopg.Error:
            # A closed connection sends nothing, so nothing escapes on it.
            return True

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
        site = sender(query, (*PRODUCT, *TESTS))
        if site.startswith(PRODUCT):
            hop.sites.setdefault(shape(text), site)
            if not hop.carries(self.connection):
                hop.strays.add(site)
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
    #: Bytes of the answer the app sent for it, when it was a request.
    answer: int | None = None
    #: Statements the app's access line counted for it.
    app: int | None = None
    note: str = ""


#: Columns named under each statement, widest first.
COLUMNS = 5
HEADER = (
    f"{'call':60} {'stmts':>5} {'rows':>6} {'values B':>10} {'wire B':>10}"
    f" {'conns':>5} {'files':>5} {'file B':>8} {'answer B':>9} {'app':>4}"
)


def _or_dash(value: int | None, width: int) -> str:
    return f"{'-' if value is None else value:>{width}}"


def table(rows: list[Row], sites: dict[str, str], heaviest: int = 5) -> list[str]:
    """One line a call, then the statements that sent it the most bytes: how
    often each ran, its rows, value bytes and wire bytes, where it is sent,
    and its widest columns."""

    lines = [HEADER]
    for row in rows:
        read = row.read
        lines.append(
            f"{row.name[:60]:60} {read.statements:5d} {read.rows:6d} {read.values:10d}"
            f" {read.wire:10d} {read.opened:5d} {read.files:5d} {read.file_bytes:8d}"
            f" {_or_dash(row.answer, 9)} {_or_dash(row.app, 4)} {row.note}".rstrip()
        )
        for statement, counted in read.heaviest(heaviest):
            lines.append(
                f"  > {counted.statements:4d}x {counted.rows:6d} rows {counted.values:10d} B"
                f" {counted.wire:10d} wire  {sites.get(statement) or '?'}  {statement[:150]}"
            )
            widest = sorted(counted.columns.items(), key=lambda column: -column[1])[:COLUMNS]
            if widest:
                lines.append("      " + ", ".join(f"{name} {size} B" for name, size in widest))
    return lines


def growth(small: list[Row], large: list[Row], added: int) -> list[str]:
    """Each call at both sizes, and the wire bytes one more receipt adds."""

    before = {row.name: row.read for row in small}
    lines = [
        f"{'call':60} {'values B':>10} {'-> values B':>11} {'wire B':>10}"
        f" {'-> wire B':>10} {'B a receipt':>11}"
    ]
    for row in large:
        was = before.get(row.name)
        if was is not None:
            lines.append(
                f"{row.name[:60]:60} {was.values:10d} {row.read.values:11d} {was.wire:10d}"
                f" {row.read.wire:10d} {(row.read.wire - was.wire) / added:11.0f}"
            )
    return lines
