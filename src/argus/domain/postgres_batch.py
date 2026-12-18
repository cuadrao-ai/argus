"""One transaction's statements in as few round trips as its code allows.

Inside ``batched`` a statement answers where it runs, as outside it: its rows,
its row count and its error are there when ``execute`` returns. Only what
needs no answer waits. A savepoint's marks and a statement passed to ``send``
are held back and travel with the next statement, in order, so they cost no
round trip of their own. The database runs them in the order the code issued
them. If a held statement fails, the statement that carries it raises its
error, or ``flush`` does, and at the latest the end of the batch.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from psycopg import Connection, Cursor, sql
from psycopg.pq import TransactionStatus


class _Batch:
    def __init__(self, connection: Connection[Any], pipeline: Any) -> None:
        self.connection, self.pipeline = connection, pipeline
        self.plain = connection.cursor_factory
        self.depth = 0
        #: A statement passed to ``send`` has not reached the database yet.
        self.unsent = False

    def answer(self) -> None:
        self.unsent = False
        self.pipeline.sync()

    def mark(self, statement: sql.Composed) -> None:
        # A savepoint mark is not one of the caller's statements: no factory.
        Cursor(self.connection).execute(statement)

    @contextmanager
    def savepoint(
        self, savepoint_name: str | None = None, force_rollback: bool = False
    ) -> Iterator[None]:
        self.depth += 1
        name = sql.Identifier(savepoint_name or f"_batched_{self.depth}")
        self.mark(sql.SQL("savepoint {}").format(name))
        kept = not force_rollback
        try:
            yield
        except BaseException:
            kept = False
            raise
        finally:
            self.depth -= 1
            if not self.connection.closed:
                if not kept:
                    self.mark(sql.SQL("rollback to {}").format(name))
                self.mark(sql.SQL("release {}").format(name))


@lru_cache(maxsize=None)
def _answering(plain: type[Cursor[Any]]) -> type[Cursor[Any]]:
    class Answering(plain):  # type: ignore[misc, valid-type]
        def execute(self, *args: Any, **kwargs: Any) -> Any:
            super().execute(*args, **kwargs)
            _batches[id(self.connection)].answer()
            return self

        def executemany(self, *args: Any, **kwargs: Any) -> None:
            super().executemany(*args, **kwargs)
            _batches[id(self.connection)].answer()

    return Answering


#: The open batch of each connection that is in one, by the connection's id.
_batches: dict[int, _Batch] = {}


@contextmanager
def batched(connection: Connection[Any]) -> Iterator[None]:
    """Run the block as one batch inside the caller's open transaction. A
    block already inside a batch of the same connection joins it."""

    if id(connection) in _batches:
        yield
        return
    if connection.info.transaction_status != TransactionStatus.INTRANS:
        raise RuntimeError("batched needs an open transaction")
    with connection.pipeline() as pipeline:
        batch = _batches[id(connection)] = _Batch(connection, pipeline)
        connection.cursor_factory = _answering(batch.plain)
        connection.transaction = batch.savepoint  # type: ignore[method-assign]
        try:
            yield
        finally:
            del connection.transaction
            connection.cursor_factory = batch.plain
            del _batches[id(connection)]


def send(connection: Connection[Any], statement: Any, params: Any = None) -> None:
    """Run a statement whose answer nobody reads, such as taking a lock. In a
    batch it waits for the next statement; anywhere else it runs now."""

    batch = _batches.get(id(connection))
    if batch is None:
        connection.execute(statement, params)
    else:
        batch.unsent = True
        batch.plain(connection).execute(statement, params)


def flush(connection: Connection[Any]) -> None:
    """Before a step outside the database that depends on what ``send``
    was given, such as a lock: it has run, or its error is raised here."""

    batch = _batches.get(id(connection))
    if batch is not None and batch.unsent:
        batch.answer()


class AfterFlush:
    """Stands in for a client of something outside the database, such as the
    object store. Before each of its calls every statement given to ``send``
    has run, so the call happens under the locks the transaction asked for."""

    def __init__(self, target: Any, connection: Connection[Any]) -> None:
        self._target, self._connection = target, connection

    def __getattr__(self, name: str) -> Any:
        found = getattr(self._target, name)
        if not callable(found):
            return found

        def call(*args: Any, **kwargs: Any) -> Any:
            flush(self._connection)
            return found(*args, **kwargs)

        return call
