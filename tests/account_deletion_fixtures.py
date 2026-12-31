"""Disposable identities and retained-data teardown for erasure tests."""

import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg
import pytest
from argus.domain.account_deletion.connections import DeletionConnections
from argus.domain.owner_scope import PERSONAL
from argus.domain.recording.postgres_repository import PostgresFinancialAccountRepository
from argus.domain.recording.records import OpeningWrite
from argus.domain.recording.repository import NewAccount
from psycopg_pool import ConnectionPool

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not DSN, reason="Disposable PostgreSQL required")
NOW = datetime.now(timezone.utc)


def database_now() -> datetime:
    with psycopg.connect(DSN) as db:
        return db.execute("select clock_timestamp()").fetchone()[0]


def key():
    return str(uuid4())


@pytest.fixture
def lane():
    users = [key() for _ in range(3)]
    pool = ConnectionPool(DSN, min_size=1, max_size=5)
    records = PostgresFinancialAccountRepository(pool)
    with pool.connection() as c:
        for uid in users:
            c.execute(
                "insert into auth.users(id,email,is_anonymous) values(%s,%s,false)",
                (uid, f"erasure-{uid}@example.test"),
            )
    try:
        yield DeletionConnections(pool), records, users
    finally:
        with pool.connection() as c, c.transaction():
            hids = [
                r[0]
                for r in c.execute(
                    "select id from households where created_by=any(%s::uuid[])", (users,)
                ).fetchall()
            ]
            clear_retained_rows(c, users, hids)
            c.execute(
                "delete from household_command_receipts where actor_id=any(%s::uuid[])",
                (users,),
            )
            c.execute(
                "delete from household_account_grants where household_id=any(%s::uuid[])",
                (hids,),
            )
            c.execute(
                "delete from household_invitations where household_id=any(%s::uuid[])",
                (hids,),
            )
            c.execute(
                "delete from public.household_deletion_events where household_id=any(%s::uuid[])",
                (hids,),
            )
            c.execute(
                "delete from household_members where household_id=any(%s::uuid[])",
                (hids,),
            )
            c.execute("delete from households where id=any(%s::uuid[])", (hids,))
            c.execute("delete from auth.users where id=any(%s::uuid[])", (users,))
        pool.close()


def account(records, owner, amount=1000, currency="DOP", share=10000, kind="checking"):
    return records.create(
        user_id=owner,
        idempotency_key=key(),
        identity_hash=key(),
        account=NewAccount(
            type=kind, currency=currency, nickname=key(), ownership_share_bps=share
        ),
        opening=OpeningWrite(
            amount_minor=amount * 100,
            as_of=NOW - timedelta(days=3),
            time_zone="UTC",
            reason=None,
        )
        if amount is not None
        else None,
        scope=PERSONAL,
    ).stored.account.id


def seed_transfer(db, repository, actor, recipient, source, target, amount, *, note=None):
    from argus.domain.recording import canonical_groups
    from argus.domain.recording.money_plan import plan
    from argus.domain.recording.money_postgres import persist
    from argus.domain.recording.money_schemas import MoneyRequest

    req = MoneyRequest(
        kind="transfer",
        amount=amount,
        occurred_at=NOW,
        time_zone="UTC",
        note=note,
        source_account_id=source,
        destination_account_id=target,
    )
    canonical = canonical_groups.load(repository, db, {actor, recipient}, scope=PERSONAL)
    result = plan(canonical.records, req, None, NOW, actor_id=actor)
    owners = {record.account.id: record.account.user_id for record in canonical.records}
    persist(db, actor, result, owners)


def clear_retained_rows(c, users, hids=()):
    ids = list(users)
    bindings = [
        r[0]
        for r in c.execute(
            "select id from public.household_plan_bindings where owner_user_id=any(%s::uuid[]) or household_id=any(%s::uuid[])",
            (ids, list(hids)),
        ).fetchall()
    ]
    c.execute(
        "delete from public.household_plan_receipts where actor_id=any(%s::uuid[]) or binding_id=any(%s::uuid[])",
        (ids, bindings),
    )
    for table in (
        "household_plan_archived_claims",
        "household_plan_archived_allocations",
        "household_plan_archived_activities",
    ):
        c.execute(
            f"delete from public.{table} where binding_id=any(%s::uuid[])", (bindings,)
        )
    c.execute(
        "delete from public.financial_plan_links where user_id=any(%s::uuid[]) or activity_owner_id=any(%s::uuid[]) or binding_id=any(%s::uuid[])",
        (ids, ids, bindings),
    )
    c.execute(
        "delete from public.financial_goal_allocation_revisions where goal_owner_id=any(%s::uuid[]) or account_owner_id=any(%s::uuid[])",
        (ids, ids),
    )
    c.execute(
        "delete from public.financial_goal_allocations where goal_owner_id=any(%s::uuid[]) or account_owner_id=any(%s::uuid[])",
        (ids, ids),
    )
    c.execute(
        "delete from public.financial_plan_responsibilities where owner_id=any(%s::uuid[])",
        (ids,),
    )
    c.execute(
        "delete from public.household_plan_participants where binding_id=any(%s::uuid[])",
        (bindings,),
    )
    c.execute(
        "delete from public.household_plan_bindings where id=any(%s::uuid[])", (bindings,)
    )
    c.execute(
        "delete from public.financial_plan_definition_revisions where owner_id=any(%s::uuid[])",
        (ids,),
    )
    unexpected = c.execute(
        "select 1 from public.financial_activity_memberships where user_id=any(%s::uuid[]) and not(record_owner_id=any(%s::uuid[]))",
        (ids, ids),
    ).fetchone()
    assert not unexpected, "Synthetic cleanup must not remove another identity's history"
    c.execute(
        "delete from public.financial_activity_memberships where user_id=any(%s::uuid[])",
        (ids,),
    )
