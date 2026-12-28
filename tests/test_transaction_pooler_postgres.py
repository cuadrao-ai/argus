"""Through a real transaction pooler, the app's pools work where psycopg's
defaults break.

Two clients take turns, so each statement lands on a server connection the
other client used: a prepared statement is then missing or already there.
Runs only with ``CUADRAO_DISPOSABLE_POOLER_URL``: a throwaway local pooler in
transaction mode, never a hosted one. CI's database job starts the local stack
with ``SUPABASE_DB_POOLER_ENABLED=true`` and sets it, so the gate runs these.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from argus.api.request_identity import read_one_row
from argus.domain.business.transactions import SNAPSHOT
from argus.domain.connection_budget import IDENTITY_STATEMENT_TIMEOUT_MS, TRANSACTION
from argus.domain.db_timing import CappedReadPool, TimedConnectionPool
from argus.domain.ingestion.documents.store_postgres import PostgresDocumentStore
from argus.domain.ingestion.whatsapp.held import PostgresHeldFiles

POOLER = os.getenv("CUADRAO_DISPOSABLE_POOLER_URL", "").strip()
TURNS = 8
PREPARED_STATEMENT_ERRORS = {"InvalidSqlStatementName", "DuplicatePreparedStatement"}

pytestmark = pytest.mark.skipif(
    not POOLER, reason="CUADRAO_DISPOSABLE_POOLER_URL is not configured"
)


def _taking_turns(clients: list[Callable[[int], None]]) -> str | None:
    try:
        for turn in range(TURNS):
            for client in clients:
                client(turn)
    except psycopg.Error as error:
        return type(error).__name__
    return None


def test_psycopg_defaults_break_behind_the_pooler() -> None:
    with ExitStack() as stack:
        connections = [
            stack.enter_context(psycopg.connect(POOLER, autocommit=True))
            for _ in range(2)
        ]
        failure = _taking_turns(
            [
                lambda turn, one=one: one.execute("select %s::int + 1", (turn,)).fetchone()
                for one in connections
            ]
        )

    assert failure in PREPARED_STATEMENT_ERRORS


def test_the_business_pool_repeats_its_hot_statements_behind_the_pooler() -> None:
    owner = str(uuid4())

    def statements(connection: Any, turn: int) -> None:
        with connection.transaction():
            connection.execute(
                "select pg_advisory_xact_lock(hashtextextended(%s, 0))", (owner,)
            )
            connection.execute("select %s::int + 1", (turn,)).fetchone()

    with TimedConnectionPool(POOLER, TRANSACTION.business) as pool, ExitStack() as stack:
        connections = [stack.enter_context(pool.connection()) for _ in range(2)]

        assert (
            _taking_turns(
                [lambda turn, one=one: statements(one, turn) for one in connections]
            )
            is None
        )


def test_a_reads_snapshot_ends_with_its_transaction_behind_the_pooler() -> None:
    """``SNAPSHOT`` holds for the read's own transaction. The next transaction
    on that server connection, this client's or the other's, is read committed
    and may write."""

    state = (
        "select current_setting('transaction_isolation'),"
        " current_setting('transaction_read_only')"
    )

    def read_then_write(connection: Any, turn: int) -> None:
        with connection.transaction():
            connection.execute(SNAPSHOT)
            assert connection.execute(state).fetchone() == ("repeatable read", "on")
        with connection.transaction():
            assert connection.execute(state).fetchone() == ("read committed", "off")

    with TimedConnectionPool(POOLER, TRANSACTION.business) as pool, ExitStack() as stack:
        connections = [stack.enter_context(pool.connection()) for _ in range(2)]

        assert (
            _taking_turns(
                [lambda turn, one=one: read_then_write(one, turn) for one in connections]
            )
            is None
        )


@pytest.fixture
def identity_pools() -> Iterator[list[Any]]:
    pools = [
        CappedReadPool(
            POOLER, TRANSACTION.identity, statement_timeout_ms=IDENTITY_STATEMENT_TIMEOUT_MS
        )
        for _ in range(2)
    ]
    try:
        yield pools
    finally:
        for pool in pools:
            pool.close()


def test_the_identity_read_repeats_and_keeps_its_cap_behind_the_pooler(
    identity_pools: list[Any],
) -> None:
    def read(pool: Any, turn: int) -> None:
        assert read_one_row(pool, "select %s::int + 1", (turn,)) == (turn + 1,)

    assert (
        _taking_turns([lambda turn, pool=pool: read(pool, turn) for pool in identity_pools])
        is None
    )
    with pytest.raises(psycopg.errors.QueryCanceled):
        read_one_row(identity_pools[0], "select pg_sleep(5)", ())
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        read_one_row(
            identity_pools[0], "create table public.pooler_write_probe (id int)", ()
        )


def test_an_assignment_is_one_committed_transaction_behind_the_pooler() -> None:
    """``assigning`` starts and commits in statements of its own, and reads
    answers in between: every one comes from the same transaction."""

    def assign(files: PostgresHeldFiles, turn: int) -> None:
        with files.assigning(str(uuid4()), str(uuid4())) as (db, found):
            assert found() == (None, None)
            started = db.execute("select pg_current_xact_id()::text").fetchone()
            db.execute("select pg_advisory_xact_lock(%s)", (turn,))
            assert db.execute("select pg_current_xact_id()::text").fetchone() == started
        with files.pool.connection() as db:
            assert db.execute(
                "select pg_xact_status(%s::xid8)", started
            ).fetchone() == ("committed",)
            assert not db.autocommit

    with ExitStack() as stack:
        every = [
            PostgresHeldFiles(
                PostgresDocumentStore(
                    stack.enter_context(TimedConnectionPool(POOLER, TRANSACTION.business)),
                    objects=None,
                )
            )
            for _ in range(2)
        ]

        assert (
            _taking_turns([lambda turn, files=files: assign(files, turn) for files in every])
            is None
        )
