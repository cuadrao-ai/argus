from __future__ import annotations

from uuid import uuid4

import pytest
from argus.domain.business.activity import queries
from argus.domain.business.authority import BusinessAuthority
from argus.domain.business.contracts.activity import ActivityFilters
from psycopg import Connection
from psycopg_pool import ConnectionPool

from tests import test_business_activity_postgres as activity
from tests import test_financial_accounts_postgres as shared

pytestmark = pytest.mark.skipif(not shared.DSN, reason="Disposable database required")

SPACE = "11111111-1111-4111-8111-111111111111"
ACTOR = "22222222-2222-4222-8222-222222222222"
EXTRACTOR_KEY = "f82b5e3b6dd2cf0d56185ff0f4742d18"
PERSON_KEY = "540c778fce1cb0ceacdd18cef36d9964"


@pytest.mark.parametrize(
    ("kind", "actor", "expected"),
    [
        ("extractor", ACTOR, EXTRACTOR_KEY),
        ("extractor", None, EXTRACTOR_KEY),
        ("member", ACTOR, PERSON_KEY),
    ],
)
def test_actor_keys_keep_historical_values(kind, actor, expected):
    with Connection.connect(shared.DSN) as db:
        db.execute("set local role service_role")
        assert db.execute(
            "select public.business_activity_actor_key(%s, %s, %s)",
            (SPACE, kind, actor),
        ).fetchone() == (expected,)


def test_key_function_is_a_pure_server_invoker_helper():
    with Connection.connect(shared.DSN) as db:
        assert db.execute(
            """
            select provolatile, proparallel, prosecdef,
                   has_function_privilege('anon', oid, 'execute'),
                   has_function_privilege('authenticated', oid, 'execute'),
                   has_function_privilege('service_role', oid, 'execute')
            from pg_proc
            where oid = 'public.business_activity_actor_key(uuid,text,uuid)'::regprocedure
            """
        ).fetchone() == ("i", "s", False, False, False, True)


def test_actor_filtered_feed_can_use_the_expression_index(people, business):
    params = {
        "space_id": business,
        "only": None,
        "hidden": [],
        "since": None,
        "until": None,
        "actors": [PERSON_KEY],
        "before_at": None,
        "before_id": None,
        "limit": 26,
    }
    with Connection.connect(shared.DSN) as db:
        activity.receipt(db, business, people["owner"], {"action": "review_draft"})
        db.execute(
            """
            insert into public.business_action_receipts
                (space_id, actor_id, actor, idempotency_key, input_hash, command, outcome, created_at)
            select space_id, actor_id, actor, 'index-fixture-' || n, input_hash, command, outcome,
                   created_at - n * interval '1 second'
            from public.business_action_receipts, generate_series(1, 512) as n
            where space_id = %s and command->>'action' = 'review_draft'
            """,
            (business,),
        )
        db.execute("analyze public.business_action_receipts")
        db.execute("set local enable_seqscan = off")
        plan = "\n".join(row[0] for row in db.execute("explain " + queries._PAGE, params))
        db.rollback()
    assert "business_action_receipts_feed_actor_idx" in plan, plan
    assert any(
        "Index Cond:" in line and PERSON_KEY in line for line in plan.splitlines()
    ), plan


people = activity.people
business = activity.business


def test_server_role_writes_and_reads_actor_filtered_activity(people, business):
    with Connection.connect(shared.DSN) as db:
        db.execute("set local role service_role")
        activity.receipt(
            db,
            business,
            people["owner"],
            {"action": "review_draft", "draft_id": str(uuid4())},
        )

        key = db.execute(
            """select public.business_activity_actor_key(space_id, actor->>'actor_kind', actor_id)
               from public.business_action_receipts
               where space_id = %s and command->>'action' = 'review_draft'""",
            (business,),
        ).fetchone()[0]
        db.commit()

    # The API authorizes via its direct Postgres pool, which can read auth.users.
    with ConnectionPool(shared.DSN) as pool:
        authority = BusinessAuthority(pool)
        viewer = activity.reader(authority, people["viewer"], business)
        first = queries.read_activity(authority, viewer, limit=25)
        actor = first.items[0].actor
        assert actor is not None and actor.id == key
        filtered = queries.read_activity(
            authority, viewer, limit=25, filters=ActivityFilters(actors=(actor.id,))
        )
        assert len(filtered.items) == 1
        assert filtered.items[0].action == "review_draft"
        assert filtered.items[0].actor == actor
