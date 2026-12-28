"""How a Business read opens, on a database that keeps every statement it is
sent: one read-only snapshot and no owner lock. A request's read trusts the
request's proof. Any other read proves its authority inside the snapshot,
with no row lock. Only a read on a lent transaction is that write."""

from __future__ import annotations

from contextlib import nullcontext
from uuid import uuid4

import pytest
from argus.domain.business.authority import (
    ActionContext,
    ActionError,
    BusinessAuthority,
    request_authority,
)
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.roles import BusinessRole
from argus.domain.business.transactions import reading, shared_reading
from argus.domain.postgres_connection import BorrowedConnection

SNAPSHOT = "set transaction isolation level repeatable read, read only"


class Database:
    """Answers the live grant, while it is live, and keeps every statement."""

    def __init__(self, *, expires: bool = False) -> None:
        self.statements: list[str] = []
        self.keys: list[str] = []
        self.live = True
        self.actor = TrustedActor(actor_id=uuid4(), actor_kind="member", space_id=uuid4())
        self.grant = {
            "id": uuid4(),
            "owner_id": str(uuid4()),
            "name": "Colmado Ensayo",
            "current_owner_id": str(uuid4()),
            "business_role": BusinessRole.OWNER.value,
            "country": "DO",
            "business_rnc": None,
            "issuer_id": uuid4(),
            "expires": expires,
        }
        self.context = ActionContext(
            self.actor,
            self.grant["id"],
            self.grant["owner_id"],
            self.grant["name"],
            self.grant["current_owner_id"],
            BusinessRole.OWNER,
        )

    def connection(self):  # noqa: ANN201
        return nullcontext(self)

    def transaction(self):  # noqa: ANN201
        return nullcontext()

    def cursor(self, **_):  # noqa: ANN003, ANN201
        return nullcontext(self)

    def execute(self, statement: str, params: tuple = ()):  # noqa: ANN201
        self.statements.append(" ".join(statement.split()))
        self.keys += [value for value in params if isinstance(value, str)]
        granted = self.live and "from public.business_client_grants g" in statement
        self._found = [self.grant] if granted else []
        return self

    def fetchone(self):  # noqa: ANN201
        return self._found[0] if self._found else None

    @property
    def proofs(self) -> list[str]:
        return [s for s in self.statements if "from public.business_client_grants g" in s]

    @property
    def locks(self) -> list[str]:
        return [s for s in self.statements if "pg_advisory" in s]

    @property
    def row_locks(self) -> list[str]:
        return [s for s in self.statements if " for share" in s or " for update" in s]


def test_a_request_read_is_one_snapshot_with_no_lock() -> None:
    database = Database()
    authority = BusinessAuthority(database)
    with request_authority():
        authority.resolve_actor(database.actor, grant_id=database.grant["id"])
        proved = len(database.statements)
        with reading(authority, database.context) as tx:
            assert tx.read_only
        assert database.statements[proved:] == [SNAPSHOT]
    assert database.locks == []
    assert f"financial_import:{database.context.owner_id}" not in database.keys


def test_a_read_outside_a_request_proves_its_authority_in_the_snapshot() -> None:
    database = Database()
    with reading(BusinessAuthority(database), database.context) as tx:
        assert tx.read_only
        assert tx.authorization.context == database.context
    assert database.statements[0] == SNAPSHOT
    assert database.statements[1:] == database.proofs
    assert len(database.proofs) == 1
    assert database.locks == [] and database.row_locks == []


def test_a_read_under_a_grant_with_an_end_time_proves_it_again_when_it_ends() -> None:
    database = Database(expires=True)
    authority = BusinessAuthority(database)
    with request_authority():
        authority.resolve_actor(database.actor, grant_id=database.grant["id"])
        proved = len(database.statements)
        with reading(authority, database.context):
            assert database.statements[proved] == SNAPSHOT
            assert len(database.statements) == proved + 2
        assert len(database.statements) == proved + 3
    assert database.locks == []
    assert database.statements[-1] == database.statements[-2]


def test_a_grant_that_ended_inside_a_read_refuses_its_answer() -> None:
    database = Database(expires=True)
    with pytest.raises(ActionError, match="business_record_not_found"):
        with reading(BusinessAuthority(database), database.context):
            database.live = False


def test_a_read_no_live_grant_allows_is_refused() -> None:
    database = Database()
    database.live = False
    with pytest.raises(ActionError, match="business_record_not_found"):
        with reading(BusinessAuthority(database), database.context):
            pytest.fail("the read opened")
    assert database.locks == [] and database.row_locks == []


def test_reads_inside_a_shared_reading_join_its_snapshot() -> None:
    database = Database()
    authority = BusinessAuthority(database)
    with shared_reading(authority, database.context) as outer:
        with reading(authority, database.context) as inner:
            assert inner is outer
    assert database.statements.count(SNAPSHOT) == 1
    assert database.locks == []


def test_a_read_on_a_lent_transaction_is_that_write() -> None:
    """A service bound to its caller's transaction reads inside that write,
    under the lock and the row-locked proof every write takes."""

    database = Database()
    lent = BusinessAuthority(BorrowedConnection(database))
    with reading(lent, database.context) as tx:
        assert not tx.read_only
    assert SNAPSHOT not in database.statements
    assert len(database.locks) == 1
    assert f"financial_import:{database.context.owner_id}" in database.keys
    assert len(database.row_locks) == 2
