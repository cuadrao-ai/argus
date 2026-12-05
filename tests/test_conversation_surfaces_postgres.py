"""Personal and Business chat histories on the real API, Auth and Postgres.

Production already holds Personal conversations written before the Business
migration, every one with ``owner_space_id`` null. They are seeded here the way
the pre-S4 code wrote them. A Business conversation is inserted directly by SQL,
which is the D1 reproduction: before S4 such a row appeared in Personal reads in
any flag state. Needs the local Supabase proof variables and
``ARGUS_DISPOSABLE_DATABASE_URL``.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from unittest.mock import patch

import psycopg
import pytest
from argus.api import state as api_state
from argus.api.business_spaces import (
    business_access,
    business_spaces,
    configure_business_access,
    configure_business_spaces,
)
from argus.api.main import app
from argus.api.routers import auth as auth_router
from argus.domain.business.access import PostgresAccessStore
from argus.domain.business.spaces import PostgresSpaceStore
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool

from tests.local_supabase_support import local_supabase_gateway
from tests.test_financial_accounts_api_postgres import ORIGIN, _login

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()
pytestmark = pytest.mark.skipif(
    not (DSN and os.getenv("ARGUS_LOCAL_SUPABASE_URL")),
    reason="local Supabase proof variables are not configured",
)
PERSONAL_TITLES = ("Rent ledger", "Groceries ledger", "Savings ledger")


@dataclass
class Person:
    id: str
    headers: dict[str, str]
    personal: list[str] = field(default_factory=list)
    business: list[str] = field(default_factory=list)
    space_id: str | None = None


@dataclass
class Rig:
    client: TestClient
    alice: Person
    bob: Person


def _insert_conversation(person: str, title: str, space_id: str | None) -> str:
    """One chat and its question, written as SQL with or without a space."""
    with psycopg.connect(DSN) as connection:
        row = connection.execute(
            "insert into public.conversations (user_id, title, title_source, language, "
            "owner_space_id) values (%s, %s, 'system_default', 'en', %s) returning id",
            (person, title, space_id),
        ).fetchone()
        assert row is not None
        conversation_id = str(row[0])
        connection.execute(
            "insert into public.messages (conversation_id, user_id, role, content) "
            "values (%s, %s, 'user', %s)",
            (conversation_id, person, f"How is my {title.lower()} doing?"),
        )
    return conversation_id


def _insert_pre_s4_conversation(person: str, title: str) -> str:
    """The pre-S4 insert names no space column at all."""
    with psycopg.connect(DSN) as connection:
        row = connection.execute(
            "insert into public.conversations (user_id, title, title_source, language) "
            "values (%s, %s, 'system_default', 'en') returning id",
            (person, title),
        ).fetchone()
        assert row is not None
        conversation_id = str(row[0])
        connection.execute(
            "insert into public.messages (conversation_id, user_id, role, content) "
            "values (%s, %s, 'user', %s)",
            (conversation_id, person, f"How is my {title.lower()} doing?"),
        )
    return conversation_id


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    auth_router.reset_auth_attempt_limiter_for_tests()
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "true")
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    monkeypatch.setenv("ARGUS_DEV_MEMORY_FALLBACK", "false")
    monkeypatch.setenv("ARGUS_BUSINESS_CHAT_ENABLED", "true")
    gateway = local_supabase_gateway()
    created: list[str] = []
    previous_spaces = business_spaces()
    previous_access = business_access()
    with ConnectionPool(DSN, min_size=0, max_size=4) as pool:
        try:
            with (
                patch.object(api_state, "supabase_gateway", gateway),
                patch.object(api_state, "DATABASE_URL", DSN),
                patch.object(api_state, "PERSISTENCE_MODE", "supabase"),
                TestClient(app, base_url="http://localhost:3000") as client,
            ):
                configure_business_spaces(PostgresSpaceStore(pool))
                configure_business_access(PostgresAccessStore(pool))
                alice_headers = {**_login(client, gateway, "chats-a", created), **ORIGIN}
                bob_headers = {**_login(client, gateway, "chats-b", created), **ORIGIN}
                alice = Person(created[0], alice_headers)
                bob = Person(created[1], bob_headers)
                for headers in (alice_headers, bob_headers):
                    assert client.get("/api/v1/me", headers=headers).status_code == 200
                alice.personal = [
                    _insert_pre_s4_conversation(alice.id, title)
                    for title in PERSONAL_TITLES
                ]
                spaces = business_spaces()
                assert spaces is not None
                alice.space_id = spaces.create(alice.id, "Mi negocio")[0].id
                alice.business.append(
                    _insert_conversation(alice.id, "Shop ledger", alice.space_id)
                )
                bob.space_id = spaces.create(bob.id, "Mi negocio")[0].id
                yield Rig(client, alice, bob)
        finally:
            configure_business_spaces(previous_spaces)
            configure_business_access(previous_access)
            for user_id in created:
                with suppress(Exception):
                    gateway.delete_auth_user(user_id)


def _deleted(conversation_ids: list[str]) -> list[bool]:
    with psycopg.connect(DSN) as connection:
        rows = dict(
            connection.execute(
                "select id::text, deleted_at is not null from public.conversations "
                "where id = any(%s::uuid[])",
                (conversation_ids,),
            ).fetchall()
        )
    return [rows[value] for value in conversation_ids]


def test_retired_routes_preserve_personal_and_business_rows(rig: Rig) -> None:
    for person in (rig.alice, rig.bob):
        for surface in ("business", "personal"):
            for method, path in (("GET", "/history"), ("GET", "/conversations"), ("DELETE", "/conversations")):
                response = rig.client.request(method, "/api/v1" + path, params={"surface": surface}, headers=person.headers)
                assert response.status_code == 404, response.text
    records = rig.alice.business + rig.alice.personal
    assert _deleted(records) == [False] * len(records)
