"""The guide follows the signed-in person across Businesses and sessions."""

from __future__ import annotations

import os
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import psycopg_pool
import pytest
from argus.api.business_guide import dismissed_guide_cards
from argus.api.main import app
from fastapi.testclient import TestClient
from psycopg_pool import PoolTimeout
from starlette.requests import Request

from tests import test_business_scope_switch_routes_postgres as scope
from tests import test_financial_accounts_postgres as shared
from tests.local_supabase_support import ORIGIN

API = scope.API
GRANT = scope.GRANT
DSN = shared.DSN
web = scope.web
users = shared.users

CARD = f"{API}/business/guide-cards/bandeja-intro"
ME = f"{API}/me"
INSERT = (
    "insert into public.business_guide_dismissals (user_id, card_id)"
    " values (%s, 'bandeja-intro') on conflict (user_id, card_id) do nothing"
)
SELECT = "select user_id::text, dismissed_at from public.business_guide_dismissals"

pytestmark = pytest.mark.skipif(not DSN, reason="Disposable database required")


def _dismissed(client: TestClient, headers: dict[str, str]) -> list[str]:
    response = client.get(ME, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["dismissed_guide_cards"]


@pytest.mark.skipif(
    not os.getenv("ARGUS_LOCAL_SUPABASE_URL"), reason="Local Supabase Auth required"
)
def test_guide_http_uses_the_person_across_grants_and_browser_sessions(web, monkeypatch):
    bob_on_a = {**web.bob.headers, GRANT: web.grant_a}
    assert _dismissed(web.client, bob_on_a) == []
    assert web.client.get(CARD, headers=bob_on_a).status_code in (404, 405)

    second_browser = TestClient(app, base_url="http://localhost:3000")
    unauthenticated = second_browser.post(
        f"{CARD}/dismiss", headers={**ORIGIN, "X-User-Id": web.bob.id}
    )
    assert unauthenticated.status_code == 401
    assert unauthenticated.headers["cache-control"] == "no-store"
    unknown = web.client.post(f"{API}/business/guide-cards/unknown/dismiss", headers=bob_on_a)
    assert unknown.status_code == 422
    assert unknown.headers["cache-control"] == "no-store"

    spoofed = {**bob_on_a, "X-User-Id": web.alice.id}
    dismissed = web.client.post(f"{CARD}/dismiss", headers=spoofed)
    assert dismissed.status_code == 200, dismissed.text
    assert dismissed.json() == {"dismissed": True}
    assert dismissed.headers["cache-control"] == "no-store"
    assert web.client.post(f"{CARD}/dismiss", headers=bob_on_a).json() == {
        "dismissed": True
    }

    assert _dismissed(second_browser, {**web.bob.headers, GRANT: web.grant_c}) == [
        "bandeja-intro"
    ]
    assert _dismissed(second_browser, web.alice.headers) == []
    assert _dismissed(second_browser, {**web.dave.headers, GRANT: web.grant_d}) == []
    assert _dismissed(second_browser, {**web.bob.headers, GRANT: str(uuid4())}) == [
        "bandeja-intro"
    ]

    pool = app.state.financial_accounts_pool

    def exhausted_pool():
        raise PoolTimeout("test pool is exhausted")

    for unavailable_pool in (None, pool):
        with monkeypatch.context() as patch:
            patch.setattr(app.state, "financial_accounts_pool", unavailable_pool)
            patch.setattr(pool, "connection", exhausted_pool)
            response = web.client.post(f"{CARD}/dismiss", headers=bob_on_a)
            assert response.status_code == 503
            assert response.json()["code"] == "business_guide_unavailable"
            assert response.headers["x-request-id"] == response.json()["request_id"]
            assert response.headers["cache-control"] == "no-store"
    with monkeypatch.context() as patch:
        patch.setattr(app.state, "financial_accounts_pool", None)
        assert _dismissed(web.client, bob_on_a) is None


@pytest.mark.skipif(
    not os.getenv("ARGUS_LOCAL_SUPABASE_URL"), reason="Local Supabase Auth required"
)
def test_each_guide_card_keeps_its_own_dismissal(web):
    headers = web.alice.headers
    assert _dismissed(web.client, headers) == []
    response = web.client.post(
        f"{API}/business/guide-cards/registros-intro/dismiss", headers=headers
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"dismissed": True}
    assert _dismissed(web.client, headers) == ["registros-intro"]
    web.client.post(f"{CARD}/dismiss", headers=headers)
    assert _dismissed(web.client, headers) == ["bandeja-intro", "registros-intro"]


def test_me_reads_only_the_persons_own_dismissals(users):
    owner, other = users["owner"], users["other"]
    with psycopg.connect(DSN) as db:
        db.execute("set local role service_role")
        db.execute(INSERT, (owner,))
        db.execute(
            "insert into public.business_guide_dismissals (user_id, card_id)"
            " values (%s, 'registros-intro')",
            (other,),
        )
        db.execute(
            "insert into public.business_guide_dismissals (user_id, card_id)"
            " select %s, 'retired-' || n from generate_series(1, 100) as n",
            (owner,),
        )
    counts = []
    with psycopg_pool.ConnectionPool(DSN, min_size=0, max_size=2, open=True) as pool:
        @contextmanager
        def connection():
            with pool.connection() as db:
                def execute(*args):
                    cursor = db.execute(*args)
                    counts.append(cursor.rowcount)
                    return cursor

                yield SimpleNamespace(execute=execute)

        request = Request(
            {"type": "http", "app": SimpleNamespace(state=SimpleNamespace(
                financial_accounts_pool=SimpleNamespace(connection=connection)
            ))}
        )
        assert dismissed_guide_cards(request, owner) == ["bandeja-intro"]
        assert dismissed_guide_cards(request, other) == ["registros-intro"]
        assert dismissed_guide_cards(request, users["guest"]) == []
        assert counts == [1, 1, 0]


def test_guide_row_security_and_retry_keep_the_first_dismissal(users):
    owner, other, guest = (users[label] for label in ("owner", "other", "guest"))
    with psycopg.connect(DSN) as db:
        with db.transaction(), db.cursor() as cursor:
            cursor.execute("set local role service_role")
            cursor.execute(INSERT, (owner,))
            cursor.execute(SELECT + " where user_id = %s", (owner,))
            first = cursor.fetchone()
            assert first is not None and first[0] == owner
            cursor.execute(INSERT, (owner,))
            cursor.execute(SELECT + " where user_id = %s", (owner,))
            assert cursor.fetchall() == [first]
            cursor.execute(INSERT, (other,))

        with db.transaction(), db.cursor() as cursor:
            shared._set_authenticated_claims(cursor, user_id=owner, is_anonymous=False)
            cursor.execute(SELECT)
            assert cursor.fetchall() == [first]

        for user, anonymous in ((other, False), (guest, True)):
            with db.transaction(), db.cursor() as cursor:
                shared._set_authenticated_claims(
                    cursor, user_id=user, is_anonymous=anonymous
                )
                cursor.execute(SELECT)
                visible = cursor.fetchall()
                assert [row[0] for row in visible] == ([] if anonymous else [other])

        refused = (
            (owner, False, INSERT, (owner,)),
            (owner, False, INSERT, (other,)),
            (guest, True, INSERT, (guest,)),
            (
                owner,
                False,
                "update public.business_guide_dismissals set dismissed_at=now()",
                (),
            ),
            (owner, False, "delete from public.business_guide_dismissals", ()),
            (
                owner,
                False,
                "insert into public.business_guide_dismissals (user_id, card_id, dismissed_at) values (%s, 'bandeja-intro', now())",
                (owner,),
            ),
        )
        for user, anonymous, query, params in refused:
            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege),
                db.transaction(),
                db.cursor() as cursor,
            ):
                shared._set_authenticated_claims(
                    cursor, user_id=user, is_anonymous=anonymous
                )
                cursor.execute(query, params)

        with (
            pytest.raises(psycopg.errors.InsufficientPrivilege),
            db.transaction(),
            db.cursor() as cursor,
        ):
            cursor.execute("set local role anon")
            cursor.execute(SELECT)


def test_guide_client_cannot_insert_any_dismissal(users, faker):
    owner, other = users["owner"], users["other"]
    card_id = f"guide-{faker.uuid4()}"
    # A plain insert ignores SELECT checks from ON CONFLICT or RETURNING.
    # Each person starts without this card row.
    insert = (
        "insert into public.business_guide_dismissals (user_id, card_id)"
        " values (%s, %s)"
    )
    with psycopg.connect(DSN) as db:
        for person in (owner, other):
            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege),
                db.transaction(),
                db.cursor() as cursor,
            ):
                shared._set_authenticated_claims(cursor, user_id=owner, is_anonymous=False)
                cursor.execute(insert, (person, card_id))
