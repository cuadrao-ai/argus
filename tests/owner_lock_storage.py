"""Which code holds an owner lock, or an owner's stored-object lock, while it
calls storage. Every save of that owner waits for that call, so each function
that does it is named here with its reason. A function that is not named
fails the test that reaches it.

The database says which locks are held: ``pg_locks``, for the connections the
calling thread has borrowed from a pool. The function that holds a lock is the
innermost application function that was open when the lock was taken and
still is. Only real-Postgres runs are watched.
"""

from __future__ import annotations

import functools
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import CodeType, FrameType
from typing import Any

import psycopg
import pytest
from argus.domain.ingestion.documents.objects import (
    InMemorySourceObjects,
    SupabaseSourceObjects,
)
from argus.domain.profile_images.objects import (
    InMemoryProfileImageObjects,
    SupabaseProfileImageObjects,
)
from psycopg.pq import TransactionStatus
from psycopg_pool import ConnectionPool

ROOT = Path(__file__).parents[1]
APPLICATION = tuple(f"{ROOT / folder}/" for folder in ("src", "workflows"))
#: Every class that reaches storage. Each public method of one is a storage call.
STORES = (
    InMemorySourceObjects,
    SupabaseSourceObjects,
    InMemoryProfileImageObjects,
    SupabaseProfileImageObjects,
)
STORE_FILES = frozenset(sys.modules[store.__module__].__file__ for store in STORES)
OWNER, SOURCES = "financial_import:", "document_sources:"
LOCKS = {OWNER: "the owner lock", SOURCES: "the stored-object lock"}

DOCUMENTS = "src/argus/domain/ingestion/documents"
WHATSAPP = "src/argus/domain/ingestion/whatsapp"
STORE = f"{DOCUMENTS}/store_postgres.py::PostgresDocumentStore"
SERVICE = f"{DOCUMENTS}/service.py::DocumentsService"
HELD = f"{WHATSAPP}/held.py::PostgresHeldFiles"
OBJECTS, SAVES = frozenset({SOURCES}), frozenset({OWNER})
BOTH = OBJECTS | SAVES

#: Each function that holds a lock across a storage call: the locks, and the
#: call. New code does not join them: it asks storage first and locks after,
#: as the landing in ``whatsapp/landing.py`` does.
HOLDERS: dict[str, tuple[frozenset[str], str]] = {
    # The stored-object lock orders storage writes (#2707): a capture holds it
    # shared while it writes, and an erase holds it alone.
    f"{STORE}.capture": (OBJECTS, "a capture writes its bytes"),
    f"{STORE}.save_rebuilt": (OBJECTS, "a rebuilt image is written"),
    f"{STORE}.forget": (OBJECTS, "the bytes of one file are erased"),
    f"{STORE}.drop_unnamed": (OBJECTS, "bytes that no row names are erased"),
    "src/argus/domain/business/actions/document_purge.py::erase": (
        OBJECTS,
        "the bytes of a purged document are erased",
    ),
    f"{SERVICE}.discard_unpublished_held_copy": (
        OBJECTS,
        "a copy that was never published is erased",
    ),
    # WhatsApp intake that still asks storage inside its transaction.
    f"{SERVICE}._adopt_locked": (
        BOTH,
        "the one-step assignment reads the held bytes and writes the Business copy",
    ),
    f"{SERVICE}._adopt_in_one_step": (BOTH, "the same, under the sender's locks"),
    f"{SERVICE}._finish_held_read": (BOTH, "the same, when the read of a held file ends"),
    "workflows/held_recheck.py::HeldRecheck._sender": (
        BOTH,
        "the same, at the re-check of a sender's held files",
    ),
    f"{SERVICE}.reopen_held_delivery": (BOTH, "a file sent again writes its bytes"),
    f"{HELD}.settle": (BOTH, "an assignment asks whether the held bytes exist"),
    f"{HELD}.expire": (SAVES, "an expiry erases the held bytes it ends"),
    f"{WHATSAPP}/store_postgres.py::PostgresWhatsAppStore.settle": (
        SAVES,
        "a delivery erases the capture of a link that ended, or saves a private copy",
    ),
}

_HELD = (
    "select h.pid,h.name from unnest(%s::int[],%s::text[]) as h(pid,name)"
    " where exists (select 1 from pg_locks l where l.locktype='advisory'"
    " and l.granted and l.pid=h.pid and l.objsubid=1"
    " and l.classid=((hashtextextended(h.name,0) >> 32) & 4294967295)::oid"
    " and l.objid=(hashtextextended(h.name,0) & 4294967295)::oid)"
)

Open = frozenset[tuple[int, CodeType]]


@dataclass
class _Borrowed:
    """A pooled connection out of its pool: the thread that has it, and each
    lock key sent on it with the application functions open at that time."""

    thread: int
    locks: dict[str, Open] = field(default_factory=dict)


class Watch:
    """Every hold of a lock across a storage call that ``HOLDERS`` does not name."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self.unnamed: list[str] = []
        # The watch's own question is no statement of the code under test.
        self._ask = psycopg.Cursor.execute
        self._borrowed: dict[psycopg.Connection, _Borrowed] = {}
        self._asking = threading.Lock()
        self._side: psycopg.Connection | None = None

    def borrowed(self, connection: psycopg.Connection) -> None:
        self._borrowed[connection] = _Borrowed(threading.get_ident())

    def returned(self, connection: psycopg.Connection) -> None:
        self._borrowed.pop(connection, None)

    def sent(self, cursor: psycopg.Cursor, params: Any) -> None:
        if not isinstance(params, (list, tuple)):
            return
        keys = [
            value
            for value in params
            if isinstance(value, str) and value.startswith((OWNER, SOURCES))
        ]
        borrowed = self._borrowed.get(cursor.connection) if keys else None
        if borrowed is None:
            return
        opened = frozenset(
            (id(frame), frame.f_code) for frame in _application(sys._getframe(1))
        )
        for key in keys:
            borrowed.locks[key] = opened

    def storage_called(self) -> None:
        me = threading.get_ident()
        mine = {
            connection.info.backend_pid: borrowed
            for connection, borrowed in list(self._borrowed.items())
            if borrowed.thread == me
            and borrowed.locks
            and not connection.closed
            and connection.info.transaction_status != TransactionStatus.IDLE
        }
        if not mine:
            return
        stack = list(_application(sys._getframe(1)))
        for pid, key in self._held(mine):
            opened = mine[pid].locks[key]
            holder = next(
                (frame for frame in stack if (id(frame), frame.f_code) in opened), None
            )
            if holder is None:
                # A test holds it, not the application.
                continue
            lock = OWNER if key.startswith(OWNER) else SOURCES
            place = _name(holder.f_code)
            if place not in HOLDERS or lock not in HOLDERS[place][0]:
                caller = next(
                    frame for frame in stack if frame.f_code.co_filename not in STORE_FILES
                )
                self.unnamed.append(
                    f"{place} holds {LOCKS[lock]} while {_name(caller.f_code)} calls storage"
                )

    def _held(self, mine: dict[int, _Borrowed]) -> list[tuple[int, str]]:
        """Each lock the database says one of these connections holds now."""
        asked = [(pid, key) for pid, borrowed in mine.items() for key in borrowed.locks]
        with self._asking:
            if self._side is None or self._side.closed:
                self._side = psycopg.connect(self.dsn, autocommit=True)
            found = self._ask(
                self._side.cursor(),
                _HELD,
                ([pid for pid, _ in asked], [key for _, key in asked]),
            )
            return found.fetchall()

    def close(self) -> None:
        if self._side is not None:
            self._side.close()


def _application(frame: FrameType | None) -> Iterator[FrameType]:
    """The application's frames from ``frame`` outwards."""
    while frame is not None:
        if frame.f_code.co_filename.startswith(APPLICATION):
            yield frame
        frame = frame.f_back


def _name(code: CodeType) -> str:
    path = Path(code.co_filename).relative_to(ROOT).as_posix()
    return f"{path}::{code.co_qualname.replace('.<locals>', '')}"


def _watched(call: Any, watch: Watch) -> Any:
    @functools.wraps(call)
    def called(*args: Any, **kwargs: Any) -> Any:
        watch.storage_called()
        return call(*args, **kwargs)

    return called


@contextmanager
def watching(dsn: str) -> Iterator[Watch]:
    """Watch every pool, statement and storage call of this process."""
    watch = Watch(dsn)
    getconn, putconn = ConnectionPool.getconn, ConnectionPool.putconn
    execute = psycopg.Cursor.execute

    def borrow(pool: ConnectionPool, *args: Any, **kwargs: Any) -> Any:
        connection = getconn(pool, *args, **kwargs)
        watch.borrowed(connection)
        return connection

    def give_back(pool: ConnectionPool, connection: Any) -> None:
        watch.returned(connection)
        putconn(pool, connection)

    def send(cursor: Any, query: Any, params: Any = None, **kwargs: Any) -> Any:
        watch.sent(cursor, params)
        return execute(cursor, query, params, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ConnectionPool, "getconn", borrow)
        patch.setattr(ConnectionPool, "putconn", give_back)
        patch.setattr(psycopg.Cursor, "execute", send)
        for store in STORES:
            for name, call in list(vars(store).items()):
                if callable(call) and not name.startswith("_"):
                    patch.setattr(store, name, _watched(call, watch))
        try:
            yield watch
        finally:
            watch.close()
