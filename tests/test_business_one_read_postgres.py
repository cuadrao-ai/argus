"""Over HTTP, on the real app, Auth and Postgres, under production's switches:
a Business read answers the same whether the request reads each fact once in
shared transactions or every part reads for itself, stays within its statement
ceiling, never borrows a second connection while it shares a read, reads
nothing of email while email receiving is off beyond where a file came from,
and never waits for the Business owner lock."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from time import sleep

import psycopg
import pytest
from argus.api import app_setup
from argus.api.main import app
from argus.domain.business import authority, transactions
from argus.domain.db_timing import TimedConnectionPool
from argus.domain.request_reads import request_reads

from tests import test_business_request_statements_postgres as statements
from tests.business_list_mix import SCALING_KINDS, seed
from tests.business_production_switches import (  # noqa: F401
    production_env,
    production_rig,
)
from tests.business_statement_scaling import reads
from tests.test_business_owner_lock_postgres import owner_lock_held
from tests.test_business_request_statements_postgres import send
from tests.test_business_scope_switch_routes_postgres import API

pytestmark = statements.pytestmark
people = statements.people
listos_rig = statements.listos_rig
rig = statements.rig

#: The most statements each read may send under production's switches. Before
#: each fact was read once: overview 57, receipts 44, month-close 80, setup 18,
#: receipt-activity 43, receipt 39, workspace 14. The month close still asks
#: the DGII register once for each supplier, so its ceiling holds this seed's.
CEILINGS = {
    "GET /business/overview": 45,
    "GET /business/receipts inbox": 38,
    "GET /business/receipts all": 38,
    "POST /business/reports/query": 25,
    "POST /business/reports/export/preview": 41,
    "GET /business/workspace": 13,
    "GET /business/spaces": 5,
    "GET /business/captures": 7,
    "GET /business/month-close": 55,
    "GET /business/setup": 15,
    "GET /business/receipt-activity": 37,
    "GET /business/notifications": 3,
    "GET /business/receipts/{id}": 36,
    "GET /business/drafts/{id}/dossier": 55,
}
#: Email receiving is off in production: these routes refuse and read nothing.
OFF = ("GET /business/email", "GET /business/email/deliveries")
#: Tables only email receiving reads. Where a saved file came from stays
#: readable while receiving is off, so deliveries and parts are not here, and
#: the list version counts address events in its one statement.
EMAIL_ONLY = ("business_email_senders", "business_email_routes", "business_email_daily_usage")
#: The read of which saved files an email brought.
MEMBERSHIP = "select d.id::text, d.received_at, d.original_document_id::text"


def answer(body: dict) -> dict:
    """The answer without the instant the request read it at."""

    return {key: value for key, value in body.items() if key != "captured_at"}


@contextmanager
def every_part_reads_for_itself():
    """The request keeps no fact, shares no read transaction and proves its
    authority in every transaction, as before each fact had one owner."""

    @contextmanager
    def alone(authority_, context):  # noqa: ANN001, ANN202
        with transactions.reading(authority_, context) as tx:
            yield tx

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app_setup, "request_reads", lambda keep: request_reads(keep=False))
        patch.setattr(transactions, "shared_reading", alone)
        patch.setattr(authority, "_still_proven", lambda actor, grant_id: None)
        yield


@contextmanager
def watched():
    """The statements a request sends, and whether it borrowed a connection
    from the Business pool while it shared a read transaction."""

    sent: list[str] = []
    nested: list[str] = []
    execute = psycopg.Cursor.execute
    getconn = TimedConnectionPool.getconn
    pool = app.state.financial_accounts_pool

    def traced(cursor, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        sent.append(" ".join(str(args[0]).split()))
        return execute(cursor, *args, **kwargs)

    def borrowed(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        if self is pool and transactions._shared.get() is not None:
            nested.append(sent[-1] if sent else "")
        return getconn(self, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(psycopg.Cursor, "execute", traced)
        patch.setattr(TimedConnectionPool, "getconn", borrowed)
        yield sent, nested


def test_reads_answer_the_same_reading_each_fact_once(production_rig) -> None:  # noqa: ANN001, F811
    rig = production_rig
    owner = rig.alice.headers
    kinds = seed(rig, rig.alice, len(SCALING_KINDS), workers=3, kinds=SCALING_KINDS)
    most: dict[str, int] = {}
    for name, method, path, kwargs in reads(rig, kinds):
        route = name.split(" [")[0]
        with watched() as (sent, nested):
            once = send(rig, method, path, headers=owner, **kwargs)
        if route in OFF:
            assert (once.status, once.statements) == (404, 0), name
            continue
        assert once.status == 200, (name, once.body)
        assert not nested, (name, nested)
        assert not [s for s in sent if any(table in s for table in EMAIL_ONLY)], name
        assert sum(MEMBERSHIP in s for s in sent) <= 1, name
        with every_part_reads_for_itself():
            alone = send(rig, method, path, headers=owner, **kwargs)
        assert alone.status == 200, (name, alone.body)
        assert answer(once.body) == answer(alone.body), name
        assert once.statements <= alone.statements, name
        most[route] = max(most.get(route, 0), once.statements)
    assert most == {route: min(most[route], ceiling) for route, ceiling in CEILINGS.items()}


def test_no_read_waits_for_the_owner_lock(production_rig) -> None:  # noqa: ANN001, F811
    """Every screen read, a receipt's detail and its dossier answer while
    another session holds the Business owner lock alone, as a write does."""

    rig = production_rig
    kinds = seed(rig, rig.alice, len(SCALING_KINDS), workers=3, kinds=SCALING_KINDS)
    waited: list[str] = []
    with ThreadPoolExecutor(1) as requests:
        for name, method, path, kwargs in reads(rig, kinds):
            if name in OFF:
                continue
            with owner_lock_held(rig.alice.id) as waiting:
                asked = requests.submit(
                    rig.client.request,
                    method,
                    f"{API}{path}",
                    headers=rig.alice.headers,
                    **kwargs,
                )
                while not asked.done() and not waiting():
                    sleep(0.01)
                if not asked.done():
                    waited.append(name)
            assert asked.result(60).status_code == 200, name
    assert waited == []
