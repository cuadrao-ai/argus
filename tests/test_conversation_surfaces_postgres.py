"""Retired routes stay unmatched with real local Auth and Postgres."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from unittest.mock import patch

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

from tests.local_supabase_support import ORIGIN, local_supabase_gateway, login_local_user

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()
pytestmark = pytest.mark.skipif(
    not (DSN and os.getenv("ARGUS_LOCAL_SUPABASE_URL")),
    reason="local Supabase proof variables are not configured",
)


@dataclass
class Person:
    id: str
    headers: dict[str, str]
    space_id: str | None = None


@dataclass
class Rig:
    client: TestClient
    alice: Person
    bob: Person


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    auth_router.reset_auth_attempt_limiter_for_tests()
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "true")
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    monkeypatch.setenv("ARGUS_DEV_MEMORY_FALLBACK", "false")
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
                alice_headers = {**login_local_user(client, gateway, "chats-a", created), **ORIGIN}
                bob_headers = {**login_local_user(client, gateway, "chats-b", created), **ORIGIN}
                alice = Person(created[0], alice_headers)
                bob = Person(created[1], bob_headers)
                for headers in (alice_headers, bob_headers):
                    assert client.get("/api/v1/me", headers=headers).status_code == 200
                spaces = business_spaces()
                assert spaces is not None
                alice.space_id = spaces.create(alice.id, "Mi negocio")[0].id
                bob.space_id = spaces.create(bob.id, "Mi negocio")[0].id
                yield Rig(client, alice, bob)
        finally:
            configure_business_spaces(previous_spaces)
            configure_business_access(previous_access)
            for user_id in created:
                with suppress(Exception):
                    gateway.delete_auth_user(user_id)


def test_retired_routes_return_not_found(rig: Rig) -> None:
    for person in (rig.alice, rig.bob):
        for surface in ("business", "personal"):
            for method, path in (("GET", "/history"), ("GET", "/conversations"), ("DELETE", "/conversations")):
                response = rig.client.request(method, "/api/v1" + path, params={"surface": surface}, headers=person.headers)
                assert response.status_code == 404, response.text
