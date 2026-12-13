"""Real local Auth and Postgres proof for the active Business account API."""

from __future__ import annotations

import os
from contextlib import suppress
from unittest.mock import patch

import pytest
from argus.api import state as api_state
from argus.api.main import app
from argus.api.routers import auth as auth_router
from fastapi.testclient import TestClient

from tests.business_cleanup import delete_spaces
from tests.local_supabase_support import local_supabase_gateway, login_local_user

LOCAL_SUPABASE_URL = os.getenv("ARGUS_LOCAL_SUPABASE_URL", "").strip()
LOCAL_ANON_KEY = os.getenv("ARGUS_LOCAL_SUPABASE_ANON_KEY", "").strip()
LOCAL_SERVICE_ROLE_KEY = os.getenv("ARGUS_LOCAL_SUPABASE_SERVICE_ROLE_KEY", "").strip()
LOCAL_DATABASE_URL = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not (
        LOCAL_SUPABASE_URL
        and LOCAL_ANON_KEY
        and LOCAL_SERVICE_ROLE_KEY
        and LOCAL_DATABASE_URL
    ),
    reason="local Supabase proof variables are not configured",
)

psycopg = pytest.importorskip("psycopg")


def test_real_sessions_replay_business_account_without_exposing_it_to_another_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_router.reset_auth_attempt_limiter_for_tests()
    monkeypatch.setenv("CUADRAO_FINANCIAL_ACCOUNTS_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_INGESTION_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "true")
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    gateway = local_supabase_gateway()
    users: list[str] = []
    try:
        with (
            patch.object(api_state, "supabase_gateway", gateway),
            patch.object(api_state, "DATABASE_URL", LOCAL_DATABASE_URL),
            patch.object(api_state, "PERSISTENCE_MODE", "supabase"),
            TestClient(app, base_url="http://localhost:3000") as client,
        ):
            alice = login_local_user(client, gateway, "alice", users)
            bob = login_local_user(client, gateway, "bob", users)
            base = "/api/v1/business"
            for auth in (alice, bob):
                response = client.post(base + "/space", json={}, headers=auth)
                assert response.status_code in (200, 201), response.text

            body = {"type": "checking", "currency": "DOP", "nickname": "Caja"}
            headers = {**alice, "Idempotency-Key": "real-create"}
            created = client.post(base + "/accounts", json=body, headers=headers)
            assert created.status_code == 201, created.text
            account = created.json()
            replay = client.post(base + "/accounts", json=body, headers=headers)
            assert replay.status_code == 200, replay.text
            assert replay.json() == account
            conflict = client.post(
                base + "/accounts", json={**body, "nickname": "Otra"}, headers=headers
            )
            assert (conflict.status_code, conflict.json()["code"]) == (
                409,
                "idempotency_conflict",
            )
            owner = client.get(base + "/workspace", headers=alice)
            other = client.get(base + "/workspace", headers=bob)
            assert (owner.status_code, other.status_code) == (200, 200)
            assert [row["id"] for row in owner.json()["accounts"]] == [account["id"]]
            assert other.json()["accounts"] == []

        with psycopg.connect(LOCAL_DATABASE_URL) as connection:
            rows = connection.execute(
                "select id::text from public.financial_accounts where user_id = %s",
                (users[0],),
            ).fetchall()
            assert rows == [(account["id"],)]
    finally:
        with psycopg.connect(LOCAL_DATABASE_URL) as connection:
            delete_spaces(connection, "created_by = any(%s::uuid[])", (users,))
        for user_id in users:
            with suppress(Exception):
                gateway.delete_auth_user(user_id)
