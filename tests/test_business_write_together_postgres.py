"""A Business write whose statements travel together (``transaction_as`` with
``together``), on its own transaction and inside a caller's, as a landing
runs the record builder: it reads what a plain write reads, and a refusal
or a failed statement undoes it and nothing else."""

import os
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager

import pytest
from argus.domain.business.authority import ActionError, BusinessAuthority
from argus.domain.business.transactions import Acting, ActionTransaction, transaction_as
from argus.domain.connection_budget import TRANSACTION
from argus.domain.db_timing import TimedConnectionPool
from argus.domain.postgres_connection import BorrowedConnection
from psycopg import Connection
from psycopg.errors import UniqueViolation

from tests import test_business_actions_postgres as shared

actions = shared.actions
users = shared.users
pytestmark = shared.pytestmark

#: A throwaway local pooler in transaction mode, as the pooler gate sets it.
POOLER = os.getenv("CUADRAO_DISPOSABLE_POOLER_URL", "").strip()
Write = Callable[[], AbstractContextManager[ActionTransaction]]
#: A table of the caller's session: a write inside its transaction fills it.
TABLE = "create temp table together(id int primary key)"


def _write(authority: BusinessAuthority, context) -> Write:  # noqa: ANN001
    acting = Acting(context.actor, context.grant_id, context.owner_id)
    return lambda: transaction_as(authority, lambda _: acting, "prepare", together=True)


@pytest.fixture
def caller(actions) -> Iterator[tuple[Connection, Write]]:  # noqa: ANN001
    """A caller's open transaction, and a write that runs inside it."""

    service, context, _ = actions
    with service.authority.pool.connection() as db, db.transaction():
        db.execute(TABLE)
        yield db, _write(BusinessAuthority(BorrowedConnection(db)), context)


def _kept(db: Connection) -> list[int]:
    return [row[0] for row in db.execute("select id from together order by id").fetchall()]


def test_it_reads_what_it_wrote_in_order(caller) -> None:  # noqa: ANN001
    db, write = caller
    with write() as tx:
        tx.rows("insert into together values (1)")
        assert tx.rows("select id from together") == [{"id": 1}]
        assert tx.rows("insert into together values (2)") == []
        asked = tx.ask("select count(*) as n from together")
        tx.rows("insert into together values (3)")
        assert tx.imports.connection is db
        assert tx.rows("select count(*) as n from together") == [{"n": 3}]
        assert asked() == [{"n": 2}]
        assert tx.rows("insert into together values (4) returning id") == [{"id": 4}]
        tx.rows("insert into together values (5)")
    assert _kept(db) == [1, 2, 3, 4, 5]


def test_a_refusal_undoes_only_the_write(caller) -> None:  # noqa: ANN001
    db, write = caller
    db.execute("insert into together values (1)")
    with pytest.raises(ActionError, match="refused"), write() as tx:
        tx.rows("insert into together values (2)")
        raise ActionError("invalid_input", "refused")
    assert _kept(db) == [1]


@pytest.mark.parametrize("read_after", [True, False])
def test_a_failed_statement_undoes_only_the_write(caller, read_after: bool) -> None:  # noqa: ANN001
    """Read after or not: the failure reaches the caller, whose transaction goes on."""

    db, write = caller
    db.execute("insert into together values (1)")
    with pytest.raises(UniqueViolation), write() as tx:
        tx.rows("insert into together values (2)")
        tx.rows("insert into together values (1)")
        if read_after:
            tx.rows("select 1")
    assert _kept(db) == [1]
    with write() as tx:
        tx.rows("insert into together values (3)")
    assert _kept(db) == [1, 3]


@pytest.mark.skipif(not POOLER, reason="CUADRAO_DISPOSABLE_POOLER_URL is not configured")
def test_it_reads_the_same_behind_a_transaction_pooler(actions) -> None:  # noqa: ANN001
    """Each write borrows another server connection through the pooler."""

    service, context, _ = actions
    with TimedConnectionPool(POOLER, TRANSACTION.business) as pool:
        write = _write(BusinessAuthority(pool), context)
        for turn in range(8):
            with write() as tx:
                tx.rows("select set_config('cuadrao.turn', %s, true)", (str(turn),))
                asked = tx.ask("select current_setting('cuadrao.turn') as turn")
                assert tx.rows("select %s::int + 1 as next", (turn,)) == [{"next": turn + 1}]
                assert asked() == [{"turn": str(turn)}]


def test_on_its_own_transaction_it_commits_or_rolls_back(actions) -> None:  # noqa: ANN001
    service, context, _ = actions
    write = _write(service.authority, context)
    key = "together-own"

    def saved() -> int:
        with service.authority.pool.connection() as db:
            return db.execute(
                "select count(*) from public.business_sources where source_key=%s", (key,)
            ).fetchone()[0]

    def source(tx: ActionTransaction) -> None:
        tx.rows(
            "insert into public.business_sources"
            " (id,space_id,kind,channel,source_key,text_content,received_at)"
            " values (gen_random_uuid(),%s,'message','web',%s,'synthetic',now())",
            (context.actor.space_id, key),
        )

    with pytest.raises(ActionError), write() as tx:
        source(tx)
        raise ActionError("invalid_input", "refused")
    assert saved() == 0
    with pytest.raises(UniqueViolation), write() as tx:
        source(tx)
        source(tx)
    assert saved() == 0
    with write() as tx:
        source(tx)
    assert saved() == 1
