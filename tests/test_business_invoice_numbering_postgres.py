"""Issued numbers never return to the pool; failed local transactions do."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from argus.domain.business import ledger
from argus.domain.business.authority import ActionError
from argus.domain.business.invoicing.numbering import (
    add_range,
    list_ranges,
    reserve_number,
)
from psycopg.errors import InsufficientPrivilege
from psycopg.rows import dict_row

from tests import test_financial_accounts_postgres as shared
from tests.tax_id_support import business_rnc
from tests.test_business_invoice_numbering import grant
from tests.test_business_spaces_migration_postgres import space

users = shared.users
pytestmark = pytest.mark.skipif(not shared.DSN, reason="Disposable database required")


@contextmanager
def transaction(*, rollback=False):
    with (
        psycopg.connect(shared.DSN) as conn,
        conn.transaction(force_rollback=rollback),
        conn.cursor(row_factory=dict_row) as db,
    ):
        yield db


@pytest.fixture
def desks(users):
    issuer = business_rnc()
    with psycopg.connect(shared.DSN) as conn:
        a = UUID(space(conn, users["owner"]))
        b = UUID(space(conn, users["other"]))
    try:
        yield a, b, issuer
    finally:
        with transaction() as db:
            # The watermark deliberately survives deletion in the product.
            keys = db.execute(
                "delete from argus_private.business_invoice_ranges where space_id in (%s,%s)"
                " returning issuer_key",
                (a, b),
            ).fetchall()
            db.execute(
                "delete from argus_private.business_invoice_series where issuer_key=any(%s)",
                ([r["issuer_key"] for r in keys],),
            )


def test_only_eligible_numbers_are_offered_and_rollback_spends_nothing(
    desks, monkeypatch
):
    a, b, issuer = desks
    day = ledger.today()
    cutoff = day + timedelta(days=1)
    later = cutoff + timedelta(days=1)
    with transaction() as db:
        high = add_range(db, a, issuer, grant(first=51, last=52, expires_on=later))
        low = add_range(db, a, issuer, grant(first=40, last=42, expires_on=cutoff))
        consumer = add_range(db, a, issuer, grant("E32", 40, 41, expires_on=None))
        assert list_ranges(db, b, issuer) == ()
        assert list_ranges(db, a, business_rnc()) == ()
        assert list_ranges(db, a, issuer) == (
            low,
            high.model_copy(update={"next_number": None}),
            consumer,
        )
        assert low.remaining == 3 and low.next_number == low.first_number

    with transaction(rollback=True) as db:
        assert reserve_number(db, a, issuer, "E31", cutoff) == (low.first_number, cutoff)
    with transaction() as db:
        assert reserve_number(db, a, issuer, "E31", cutoff) == (low.first_number, cutoff)
        assert reserve_number(db, a, issuer, "E32", day) == (consumer.first_number, None)
        first, _, other_type = list_ranges(db, a, issuer)
        assert first.remaining == 2 and other_type.remaining == 1
    monkeypatch.setattr(ledger, "today", lambda: later)
    with transaction() as db:
        first, _, _ = list_ranges(db, a, issuer)
        assert first.remaining == 0 and first.next_number is None
        assert reserve_number(db, a, issuer, "E31", later) == (high.first_number, later)


def test_namespace_is_global_but_a_different_space_cannot_take_a_grant(desks):
    a, b, issuer = desks
    day = ledger.today()
    with transaction() as db:
        first = add_range(db, a, issuer, grant("E32", 1, 1, expires_on=None))
        with pytest.raises(ActionError, match="invoice_range_invalid"):
            add_range(db, b, issuer, grant("E32", 1, 3, expires_on=None))
        second = add_range(db, b, issuer, grant("E32", 6, 8, expires_on=None))
        assert second.next_number is None and second.remaining == 3
        with pytest.raises(ActionError, match="invoice_range_unavailable"):
            reserve_number(db, b, issuer, "E32", day)
        assert reserve_number(db, a, issuer, "E32", day)[0] == first.first_number
        assert reserve_number(db, b, issuer, "E32", day)[0] == second.first_number
        assert list_ranges(db, a, issuer)[0].remaining == 0
        assert len(list_ranges(db, a, issuer)) == 1
        # Simulate the range disappearing with its Business: the issuer's
        # watermark still bars registration of previously allocated numbers.
        db.execute(
            "delete from argus_private.business_invoice_ranges where id=%s", (first.id,)
        )
        with pytest.raises(ActionError, match="invoice_range_invalid"):
            add_range(db, b, issuer, grant("E32", 1, 1, expires_on=None))


def test_concurrent_sends_receive_each_number_exactly_once(desks):
    a, _, issuer = desks
    day = ledger.today()
    with transaction() as db:
        add_range(db, a, issuer, grant("E32", 1, 20, expires_on=None))

    def send(_):
        with transaction() as db:
            return reserve_number(db, a, issuer, "E32", day)[0]

    with ThreadPoolExecutor(max_workers=6) as workers:
        assert sorted(workers.map(send, range(20))) == [
            f"E32{i:010d}" for i in range(1, 21)
        ]
    with transaction() as db:
        with pytest.raises(ActionError, match="invoice_range_unavailable"):
            reserve_number(db, a, issuer, "E32", day)
        (result,) = list_ranges(db, a, issuer)
        assert (result.next_number, result.remaining) == (None, 0)


@pytest.mark.parametrize("table", ["business_invoice_series", "business_invoice_ranges"])
@pytest.mark.parametrize("role", ["anon", "authenticated"])
def test_clients_get_no_direct_reads_or_writes_and_rls_denies_even_with_select(
    desks, table, role
):
    a, _, issuer = desks
    relation = "argus_private." + table
    with transaction() as db:
        add_range(db, a, issuer, grant("E32", expires_on=None))
        assert db.execute(
            "select relrowsecurity as enabled from pg_class where oid=%s::regclass",
            (relation,),
        ).fetchone()["enabled"]
        assert not db.execute(
            "select has_any_column_privilege(%s,%s,'SELECT,INSERT,UPDATE') or"
            " has_table_privilege(%s,%s,'DELETE') as allowed",
            (role, relation, role, relation),
        ).fetchone()["allowed"]
    with pytest.raises(InsufficientPrivilege), transaction(rollback=True) as db:
        db.execute(f"set local role {role}")
        db.execute(f"select * from {relation}")
    with transaction(rollback=True) as db:
        db.execute(f"grant usage on schema argus_private to {role}")
        db.execute(f"grant select on {relation} to {role}")
        db.execute(f"set local role {role}")
        assert db.execute(f"select * from {relation}").fetchall() == []
