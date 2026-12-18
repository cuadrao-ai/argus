"""A batched transaction answers each statement where it runs and holds back
only what needs no answer: savepoint marks and sent statements (#2952)."""

from collections.abc import Iterator

import psycopg
import pytest
from argus.domain.postgres_batch import AfterFlush, batched, flush, send
from faker import Faker
from psycopg.rows import dict_row

from scripts.qa.whatsapp_assign_timings import CountingDatabase
from tests import test_financial_accounts_postgres as shared

pytestmark = pytest.mark.skipif(
    not shared.DSN, reason="Disposable local database is not configured"
)
LOCK = "select pg_advisory_xact_lock(hashtextextended(%s, 0))"


@pytest.fixture
def hop() -> Iterator[CountingDatabase]:
    counting = CountingDatabase(shared.DSN)
    try:
        yield counting
    finally:
        counting.close()


@pytest.fixture
def db(hop: CountingDatabase) -> Iterator[psycopg.Connection]:
    with psycopg.connect(hop.dsn) as connection, connection.transaction():
        connection.execute("create temp table batch_rows(id int primary key) on commit drop")
        yield connection


def rows(db: psycopg.Connection) -> list[int]:
    return [row[0] for row in db.execute("select id from batch_rows order by id")]


def test_statements_answer_where_they_run(db: psycopg.Connection) -> None:
    with batched(db):
        assert db.execute("insert into batch_rows values (1), (2)").rowcount == 2
        with db.cursor(row_factory=dict_row) as cursor:
            cursor.execute("select count(*) as found from batch_rows")
            assert cursor.description is not None
            assert cursor.fetchone() == {"found": 2}
        with pytest.raises(psycopg.errors.UndefinedTable), db.transaction():
            db.execute("select 1 from batch_rows_missing")
        assert rows(db) == [1, 2]
    assert rows(db) == [1, 2]


def test_a_failed_savepoint_block_undoes_only_itself(db: psycopg.Connection) -> None:
    with batched(db):
        with db.transaction():
            db.execute("insert into batch_rows values (1)")
            with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
                db.execute("insert into batch_rows values (2)")
                db.execute("insert into batch_rows values (1)")
            db.execute("insert into batch_rows values (3)")
        with pytest.raises(RuntimeError), db.transaction():
            db.execute("insert into batch_rows values (4)")
            raise RuntimeError("the caller's own failure")
        with db.transaction(force_rollback=True):
            db.execute("insert into batch_rows values (5)")
        assert rows(db) == [1, 3]
    assert rows(db) == [1, 3]


def test_marks_and_sent_statements_cost_no_round_trip(
    db: psycopg.Connection, hop: CountingDatabase
) -> None:
    key = Faker().uuid4()

    def statements() -> None:
        send(db, LOCK, (key,))
        with db.transaction(), db.transaction():
            db.execute("insert into batch_rows values (1) on conflict do nothing")
        with db.transaction():
            assert rows(db) == [1]

    before = hop.trips(db)
    statements()
    apart = hop.trips(db) - before
    with batched(db):
        before = hop.trips(db)
        statements()
        together = hop.trips(db) - before
    # A lock and six marks around two statements, then two statements alone.
    assert (apart, together) == (9, 2)


def test_a_sent_lock_is_held_before_a_call_outside_the_database(
    db: psycopg.Connection, hop: CountingDatabase
) -> None:
    key = Faker().uuid4()

    class Bucket:
        def copy(self) -> bool:
            with psycopg.connect(hop.dsn, autocommit=True) as other:
                return other.execute(
                    "select pg_try_advisory_lock(hashtextextended(%s, 0))", (key,)
                ).fetchone()[0]

    with batched(db):
        send(db, LOCK, (key,))
        assert AfterFlush(Bucket(), db).copy() is False
        before = hop.trips(db)
        flush(db)
        assert hop.trips(db) == before


def test_a_block_inside_a_batch_joins_it(db: psycopg.Connection) -> None:
    with batched(db), batched(db), db.transaction():
        db.execute("insert into batch_rows values (1)")
    with db.transaction():
        db.execute("insert into batch_rows values (2)")
    assert rows(db) == [1, 2]


def test_a_batch_needs_an_open_transaction(hop: CountingDatabase) -> None:
    with psycopg.connect(hop.dsn) as connection:
        with pytest.raises(RuntimeError), batched(connection):
            pass
        send(connection, "select 1")
