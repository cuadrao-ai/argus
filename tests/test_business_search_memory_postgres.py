"""Over HTTP on the real app, Auth and Postgres: Business search memory is
per member and per Business. The owner and a grantee working in the same
Business each keep their own recents; a client cannot read or write recent
or historical open rows, and a member's rows go with the member."""

from __future__ import annotations

import json

import psycopg
import pytest
from psycopg import Connection

from tests import test_financial_accounts_postgres as shared
from tests.test_business_fiscal_routes_postgres import pytestmark, world  # noqa: F401
from tests.test_business_scope_switch_routes_postgres import API, _as

TABLES = ("business_search_recents", "business_search_opens")


def _call(app, method: str, path: str, headers: dict, body: dict | None = None):  # noqa: ANN001, ANN202
    return app.client.request(
        method, f"{API}/business/search{path}", json=body, headers=headers
    )


def _recents(app, headers: dict) -> list[str]:  # noqa: ANN001
    listed = _call(app, "GET", "/recents", headers)
    assert listed.status_code == 200, listed.text
    return [item["q"] for item in listed.json()["items"]]


def test_each_member_keeps_their_own_recents(world) -> None:  # noqa: ANN001, F811
    alice, bob = world.alice.headers, _as(world.bob, world.grant)
    mine = _call(world, "POST", "/recents", alice, {"q": "colmado"})
    assert mine.status_code == 201, mine.text
    assert _call(world, "POST", "/recents", bob, {"q": "taller"}).status_code == 201
    assert _recents(world, alice) == ["colmado"]
    assert _recents(world, bob) == ["taller"]
    refused = _call(world, "DELETE", f"/recents/{mine.json()['id']}", bob)
    assert refused.status_code == 404, refused.text
    assert _call(world, "DELETE", "/recents", bob).status_code == 204
    assert (_recents(world, alice), _recents(world, bob)) == (["colmado"], [])

    for n in range(11):
        assert (
            _call(world, "POST", "/recents", alice, {"q": f"gasto {n}"}).status_code
            == 201
        )
    assert _recents(world, alice) == [f"gasto {n}" for n in reversed(range(11))][:10]


@pytest.mark.parametrize("table", TABLES)
def test_a_client_role_reads_and_writes_none_of_it(world, table: str) -> None:  # noqa: ANN001, F811
    assert (
        _call(world, "POST", "/recents", world.alice.headers, {"q": "x"}).status_code
        == 201
    )
    claims = json.dumps({"sub": world.alice.id, "role": "authenticated"})
    for role in ("anon", "authenticated"):
        for statement in (
            f"select count(*) from public.{table}",
            f"delete from public.{table}",
        ):
            with (
                Connection.connect(shared.DSN) as db,
                db.transaction(force_rollback=True),
            ):
                db.execute(f"set local role {role}")
                db.execute("select set_config('request.jwt.claims', %s, true)", (claims,))
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    db.execute(statement)


def test_a_members_memory_goes_with_the_member(world) -> None:  # noqa: ANN001, F811
    bob = _as(world.bob, world.grant)
    assert _call(world, "POST", "/recents", bob, {"q": "taller"}).status_code == 201
    from psycopg_pool import ConnectionPool

    from tests.test_business_account_deletion_postgres import command
    from tests.test_business_custody_graph_postgres import FakeObjects

    with ConnectionPool(shared.DSN, min_size=0, max_size=4) as pool:
        assert command({"pool": pool, "objects": FakeObjects()}).delete_account(user_id=world.bob.id).status == "done"
    with Connection.connect(shared.DSN) as db:
        for table in TABLES:
            count = db.execute(
                f"select count(*) from public.{table} where user_id=%s", (world.bob.id,)
            ).fetchone()
            assert count == (0,), table


def test_a_read_only_grant_keeps_its_own_memory(world) -> None:  # noqa: ANN001, F811
    with Connection.connect(shared.DSN) as db:
        db.execute(
            "update public.business_client_grants set business_role='viewer'"
            " where id=%s",
            (world.grant,),
        )
    bob = _as(world.bob, world.grant)
    saved = _call(world, "POST", "/recents", bob, {"q": "taller"})
    assert saved.status_code == 201, saved.text
    assert (
        _call(world, "DELETE", f"/recents/{saved.json()['id']}", bob).status_code == 204
    )
    assert _call(world, "DELETE", "/recents", bob).status_code == 204
    # Folding may lengthen a query; it is still one recent.
    long = _call(world, "POST", "/recents", bob, {"q": "\ufb03" * 200})
    assert long.status_code == 201, long.text
