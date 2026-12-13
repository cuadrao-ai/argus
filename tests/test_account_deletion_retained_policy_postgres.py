from __future__ import annotations

import json
import os
from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from faker import Faker

from tests.account_deletion_fixtures import account  # noqa: F401
from tests.account_deletion_fixtures import lane as lane
from tests.account_deletion_retained_rows import (
    add_retained_member,
    seed_grant,
    seed_retained_group,
)

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not DSN,
    reason="ARGUS_DISPOSABLE_DATABASE_URL is not configured",
)

psycopg = pytest.importorskip("psycopg")

fake = Faker()

HOUSEHOLD_TABLES = (
    "public.household_account_grants",
    "public.household_command_receipts",
    "public.household_deletion_events",
    "public.household_invitations",
    "public.household_members",
    "public.household_plan_archived_activities",
    "public.household_plan_archived_allocations",
    "public.household_plan_archived_claims",
    "public.household_plan_bindings",
    "public.household_plan_participants",
    "public.household_plan_receipts",
    "public.households",
)
MEMBER_READ_TABLES = (
    "public.households",
    "public.household_members",
    "public.household_account_grants",
)


@pytest.fixture
def db() -> Iterator:
    with psycopg.connect(DSN) as connection:
        yield connection
        connection.rollback()


def _user(db) -> UUID:
    user_id = uuid4()
    db.execute(
        "insert into auth.users (id,email,is_anonymous) values (%s,%s,false)",
        (user_id, fake.unique.email(domain="example.test")),
    )
    return user_id


def _household(db, member: UUID) -> UUID:
    household_id = uuid4()
    db.execute(
        "insert into public.households (id,admin_user_id,created_by) values (%s,%s,%s)",
        (household_id, member, member),
    )
    db.execute(
        "insert into public.household_members (household_id,user_id) values (%s,%s)",
        (household_id, member),
    )
    return household_id


def _as_client(db, user_id: UUID) -> None:
    db.execute("set local role authenticated")
    db.execute(
        "select set_config('request.jwt.claims', %s, true)",
        (json.dumps({"sub": str(user_id), "role": "authenticated"}),),
    )


def test_the_household_helper_no_longer_exists(db) -> None:
    row = db.execute(
        "select to_regprocedure('public.is_active_household_member(uuid, uuid)')"
    ).fetchone()
    assert row[0] is None


def test_only_the_invitation_admin_policy_remains_on_household_tables(db) -> None:
    rows = db.execute(
        "select policyname from pg_policies"
        " where schemaname || '.' || tablename = any(%s)",
        (list(HOUSEHOLD_TABLES),),
    ).fetchall()
    assert rows == [("household_invitations_admin_select",)]


def test_every_household_table_keeps_row_security_on(db) -> None:
    rows = db.execute(
        "select format('%%s.%%s', n.nspname, c.relname) from pg_class c"
        " join pg_namespace n on n.oid = c.relnamespace"
        " where format('%%s.%%s', n.nspname, c.relname) = any(%s)"
        " and c.relrowsecurity",
        (list(HOUSEHOLD_TABLES),),
    ).fetchall()
    assert sorted(row[0] for row in rows) == sorted(HOUSEHOLD_TABLES)


@pytest.mark.parametrize("table", MEMBER_READ_TABLES)
def test_a_client_cannot_read_another_users_household_rows(db, table: str) -> None:
    owner = _user(db)
    outsider = _user(db)
    _household(db, owner)
    _as_client(db, outsider)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.execute(f"select count(*) from {table}")


@pytest.mark.parametrize("table", MEMBER_READ_TABLES)
def test_row_security_denies_household_rows_even_with_a_table_grant(
    db, table: str
) -> None:
    owner = _user(db)
    outsider = _user(db)
    _household(db, owner)
    db.execute(f"grant select on {table} to authenticated")
    _as_client(db, outsider)
    assert db.execute(f"select count(*) from {table}").fetchone()[0] == 0


def test_retained_grant_does_not_allow_client_to_read_the_account(lane):  # noqa: F811
    _, records, (owner, member, _) = lane
    aid = account(records, owner)
    with records._pool.connection() as db:
        scope, owner_member = seed_retained_group(db, owner)
        member_id = add_retained_member(db, scope, member)
        seed_grant(db, scope, aid, owner, owner_member, member_id)
    with records._pool.connection() as db, db.transaction(force_rollback=True):
        db.execute("set local role authenticated")
        db.execute(
            "select set_config('request.jwt.claims',%s,true)",
            (
                json.dumps(
                    {"sub": member, "role": "authenticated", "is_anonymous": False}
                ),
            ),
        )
        assert db.execute(
            "select count(*) from public.financial_accounts where id=%s", (aid,)
        ).fetchone() == (0,)
