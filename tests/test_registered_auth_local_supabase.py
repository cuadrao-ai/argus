"""Disposable-stack proof for registered accounts."""

from __future__ import annotations

import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from threading import Barrier, Event
from typing import Any
from unittest.mock import patch

import httpx
import jwt
import psycopg
import pytest
from argus.api import state as api_state
from argus.api.main import app
from argus.api.routers import auth as auth_router
from argus.domain.username_signup import serialized_username_signup
from fastapi.testclient import TestClient

from tests.local_supabase_support import local_supabase_gateway as _gateway

LOCAL_URL = os.getenv("ARGUS_LOCAL_SUPABASE_URL", "").strip()
LOCAL_ANON_KEY = os.getenv("ARGUS_LOCAL_SUPABASE_ANON_KEY", "").strip()
LOCAL_SERVICE_KEY = os.getenv("ARGUS_LOCAL_SUPABASE_SERVICE_ROLE_KEY", "").strip()
LOCAL_DATABASE_URL = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()
pytestmark = pytest.mark.skipif(
    not all((LOCAL_URL, LOCAL_ANON_KEY, LOCAL_SERVICE_KEY, LOCAL_DATABASE_URL)),
    reason="local Supabase Auth proof is not configured",
)


def test_signup_taken_username_creates_no_auth_user_or_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_router.reset_auth_attempt_limiter_for_tests()
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "false")
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    gateway = _gateway()
    suffix = secrets.token_hex(6)
    existing_email = f"username-owner-{suffix}@example.test"
    fresh_email = f"username-conflict-{suffix}@example.test"
    username = f"portfolio{suffix}"
    existing_user_id: str | None = None
    try:
        created_existing = gateway.client.auth.admin.create_user(
            {
                "email": existing_email,
                "password": f"Existing-{secrets.token_urlsafe(18)}",
                "email_confirm": True,
                "user_metadata": {"username": username},
            }
        )
        assert created_existing.user is not None
        existing_user_id = str(created_existing.user.id)
        gateway.get_or_create_profile_for_auth_user(
            created_existing.user.model_dump(mode="json")
        )
        gateway.client.table("private_alpha_allowlist").insert(
            {"email": fresh_email}
        ).execute()

        with (
            patch.object(api_state, "supabase_gateway", gateway),
            patch.object(api_state, "DATABASE_URL", LOCAL_DATABASE_URL),
            TestClient(app, base_url="http://localhost:3000") as client,
        ):
            response = client.post(
                "/api/v1/auth/signup",
                json={
                    "age_confirmed_at": "2026-01-01T00:00:00Z",
                    "email": fresh_email,
                    "password": f"Fresh-{secrets.token_urlsafe(18)}",
                    "captcha_token": "local-captcha-proof",
                    "username": username.upper(),
                    "language": "en",
                },
            )

        assert response.status_code == 400, response.json()
        assert response.json()["code"] == "auth_signup_failed"
        with psycopg.connect(LOCAL_DATABASE_URL) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "select count(*) from auth.users where lower(email) = %s",
                    (fresh_email,),
                )
                assert cursor.fetchone()[0] == 0
                cursor.execute(
                    "select count(*) from public.profiles where lower(email) = %s",
                    (fresh_email,),
                )
                assert cursor.fetchone()[0] == 0
    finally:
        with suppress(Exception):
            gateway.client.table("private_alpha_allowlist").delete().eq(
                "email", fresh_email
            ).execute()
        if existing_user_id:
            with suppress(Exception):
                gateway.delete_auth_user(existing_user_id)


def test_username_availability_treats_pattern_characters_as_literals() -> None:
    gateway = _gateway()
    suffix = secrets.token_hex(6)
    email = f"username-literal-{suffix}@example.test"
    username_pairs = [
        (f"underscore_{suffix}", f"underscoreX{suffix}"),
        (f"percent%{suffix}", f"percentX{suffix}"),
        (f"star*{suffix}", f"starX{suffix}"),
    ]
    user_id: str | None = None
    try:
        created = gateway.client.auth.admin.create_user(
            {
                "email": email,
                "password": f"Literal-{secrets.token_urlsafe(18)}",
                "email_confirm": True,
                "user_metadata": {"username": username_pairs[0][1]},
            }
        )
        assert created.user is not None
        user_id = str(created.user.id)
        gateway.get_or_create_profile_for_auth_user(created.user.model_dump(mode="json"))

        for literal_username, pattern_match_username in username_pairs:
            gateway.client.table("profiles").update(
                {"username": pattern_match_username}
            ).eq("id", user_id).execute()
            with serialized_username_signup(
                LOCAL_DATABASE_URL,
                f"username-probe-{suffix}@example.test",
                literal_username,
            ) as available:
                assert available.username_available is True
            gateway.client.table("profiles").update({"username": literal_username}).eq(
                "id", user_id
            ).execute()
            with serialized_username_signup(
                LOCAL_DATABASE_URL,
                f"username-probe-{suffix}@example.test",
                literal_username,
            ) as available:
                assert available.username_available is False
        with serialized_username_signup(
            LOCAL_DATABASE_URL,
            email,
            username_pairs[-1][0],
        ) as existing_email_prevalidation:
            assert existing_email_prevalidation.auth_user_exists is True
            assert existing_email_prevalidation.username_available is False
    finally:
        if user_id:
            with suppress(Exception):
                gateway.delete_auth_user(user_id)


def test_concurrent_same_username_signup_calls_auth_only_for_winner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_router.reset_auth_attempt_limiter_for_tests()
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "false")
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    gateway = _gateway()
    suffix = secrets.token_hex(6)
    first_email = f"username-race-first-{suffix}@example.test"
    second_email = f"username-race-second-{suffix}@example.test"
    username = f"serialized{suffix}"
    password = f"Serialized-{secrets.token_urlsafe(18)}"
    first_provider_complete = Event()
    release_first_signup = Event()
    second_provider_called = Event()
    original_signup = gateway.signup

    def paused_signup(**kwargs: Any) -> dict[str, Any]:
        result = original_signup(**kwargs)
        if kwargs["email"] == first_email:
            first_provider_complete.set()
            if not release_first_signup.wait(timeout=10):
                raise RuntimeError("concurrent signup test did not release first request")
        elif kwargs["email"] == second_email:
            second_provider_called.set()
        return result

    gateway.signup = paused_signup  # type: ignore[method-assign]
    try:
        gateway.client.table("private_alpha_allowlist").insert(
            [{"email": first_email}, {"email": second_email}]
        ).execute()
        payload = {
            "age_confirmed_at": "2026-01-01T00:00:00Z",
            "password": password,
            "captcha_token": "local-captcha-proof",
            "username": username,
            "language": "en",
        }
        with (
            patch.object(api_state, "supabase_gateway", gateway),
            patch.object(api_state, "DATABASE_URL", LOCAL_DATABASE_URL),
            TestClient(app, base_url="http://localhost:3000") as first_client,
            TestClient(app, base_url="http://localhost:3000") as second_client,
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            first = executor.submit(
                first_client.post,
                "/api/v1/auth/signup",
                json={**payload, "email": first_email},
            )
            assert first_provider_complete.wait(timeout=10)
            second = executor.submit(
                second_client.post,
                "/api/v1/auth/signup",
                json={**payload, "email": second_email},
            )
            try:
                assert not second_provider_called.wait(timeout=0.5)
            finally:
                release_first_signup.set()
            first_response = first.result(timeout=10)
            second_response = second.result(timeout=10)

        assert first_response.status_code == 200, first_response.json()
        assert second_response.status_code == 400, second_response.json()
        assert second_response.json()["code"] == "auth_signup_failed"
        assert gateway.get_user(user_id=str(first_response.json()["user"]["id"]))
        with psycopg.connect(LOCAL_DATABASE_URL) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "select count(*) from auth.users where lower(email) = %s",
                    (second_email,),
                )
                assert cursor.fetchone()[0] == 0
    finally:
        release_first_signup.set()
        with suppress(Exception):
            gateway.client.table("private_alpha_allowlist").delete().in_(
                "email", [first_email, second_email]
            ).execute()
        with psycopg.connect(LOCAL_DATABASE_URL) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "select id::text from auth.users where lower(email) = any(%s)",
                    ([first_email, second_email],),
                )
                user_ids = [row[0] for row in cursor.fetchall()]
        for user_id in user_ids:
            with suppress(Exception):
                gateway.delete_auth_user(user_id)


def test_concurrent_logins_keep_identities_and_leave_refresh_to_the_client() -> None:
    gateway = _gateway()
    suffix = secrets.token_hex(6)
    password = f"Isolation-{secrets.token_urlsafe(18)}"
    user_ids: dict[str, str] = {}
    try:
        for index in range(6):
            email = f"session-isolation-{index}-{suffix}@example.test"
            created = gateway.client.auth.admin.create_user(
                {"email": email, "password": password, "email_confirm": True}
            )
            user_ids[email] = created.user.id

        def login(email: str) -> dict[str, Any]:
            return gateway.login(
                email=email, password=password, captcha_token="local-captcha-proof"
            )

        earlier = login(next(iter(user_ids)))
        start = Barrier(len(user_ids))

        def concurrent_login(email: str) -> tuple[str, dict[str, Any]]:
            start.wait(timeout=10)
            return email, login(email)

        with ThreadPoolExecutor(max_workers=len(user_ids)) as pool:
            results = dict(pool.map(concurrent_login, user_ids))

        subjects = {
            email: jwt.decode(
                result["session"]["access_token"], options={"verify_signature": False}
            )["sub"]
            for email, result in results.items()
        }
        assert subjects == user_ids

        refreshed = httpx.post(
            f"{LOCAL_URL}/auth/v1/token",
            params={"grant_type": "refresh_token"},
            json={"refresh_token": earlier["session"]["refresh_token"]},
            headers={"apikey": LOCAL_ANON_KEY},
            timeout=30,
        )
        assert refreshed.status_code == 200
        assert refreshed.json()["user"]["id"] == user_ids[next(iter(user_ids))]
    finally:
        for user_id in user_ids.values():
            with suppress(Exception):
                gateway.client.auth.admin.delete_user(user_id)


def test_password_login_restores_session_and_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "true")
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    auth_router.reset_auth_attempt_limiter_for_tests()
    gateway = _gateway()
    email = f"session-{secrets.token_hex(6)}@example.test"
    password = secrets.token_urlsafe(24)
    created = gateway.client.auth.admin.create_user(
        {"email": email, "password": password, "email_confirm": True}
    )
    assert created.user is not None
    user_id = str(created.user.id)
    try:
        with (
            patch.object(api_state, "supabase_gateway", gateway),
            patch.object(api_state, "DATABASE_URL", LOCAL_DATABASE_URL),
            TestClient(app, base_url="http://localhost:3000") as browser,
        ):
            signed_in = browser.post(
                "/api/v1/auth/login",
                json={"email": email, "password": password, "captcha_token": "local-captcha-proof"},
            )
            assert signed_in.status_code == 200
            assert signed_in.json()["user"]["id"] == user_id
            assert browser.cookies["sb-refresh-token"]
            for path in ("/api/v1/auth/session", "/api/v1/me"):
                response = browser.get(path)
                assert response.status_code == 200, response.text
                assert response.json()["user"]["id"] == user_id
                assert response.json()["user"]["email"] == email
    finally:
        gateway.delete_auth_user(user_id)
