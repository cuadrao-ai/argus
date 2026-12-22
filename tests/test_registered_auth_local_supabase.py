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


@pytest.mark.parametrize("legacy", ["taken", "", None])
def test_signup_ignores_legacy_username_without_changing_saved_username(monkeypatch, legacy):
    auth_router.reset_auth_attempt_limiter_for_tests()
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "false")
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    gateway = _gateway()
    suffix = secrets.token_hex(6)
    existing_email = f"username-owner-{suffix}@example.test"
    fresh_email = f"username-fresh-{suffix}@example.test"
    username = f"legacy{suffix}"
    existing_user_id: str | None = None
    try:
        created = gateway.client.auth.admin.create_user(
            {
                "email": existing_email,
                "password": f"Existing-{secrets.token_urlsafe(18)}",
                "email_confirm": True,
                "user_metadata": {"username": username},
            }
        )
        assert created.user is not None
        existing_user_id = str(created.user.id)
        gateway.get_or_create_profile_for_auth_user(created.user.model_dump(mode="json"))
        gateway.client.table("private_alpha_allowlist").insert({"email": fresh_email}).execute()
        payload = {
            "age_confirmed_at": "2026-01-01T00:00:00Z",
            "email": fresh_email,
            "password": f"Fresh-{secrets.token_urlsafe(18)}",
            "captcha_token": "local-captcha-proof",
            "language": "en",
        }
        if legacy is not None:
            payload["username"] = username.upper() if legacy == "taken" else legacy
        with (
            patch.object(api_state, "supabase_gateway", gateway),
            patch.object(api_state, "DATABASE_URL", LOCAL_DATABASE_URL),
            TestClient(app, base_url="http://localhost:3000") as client,
        ):
            response = client.post("/api/v1/auth/signup", json=payload)
            assert response.status_code == 200, response.json()
            assert response.json()["user"] is None
            read = client.get("/api/v1/me")
            assert read.status_code == 200, read.text
            assert read.json()["user"]["username"] is None
        assert gateway.get_user(user_id=existing_user_id).username == username
        with psycopg.connect(LOCAL_DATABASE_URL) as connection:
            row = connection.execute(
                "select username from public.profiles where lower(email)=%s",
                (fresh_email,),
            ).fetchone()
            assert row == (None,)
    finally:
        with suppress(Exception):
            gateway.client.table("private_alpha_allowlist").delete().eq("email", fresh_email).execute()
        with psycopg.connect(LOCAL_DATABASE_URL) as connection:
            fresh = connection.execute(
                "select id::text from auth.users where lower(email)=%s", (fresh_email,)
            ).fetchall()
        for user_id in [row[0] for row in fresh] + ([existing_user_id] if existing_user_id else []):
            with suppress(Exception):
                gateway.delete_auth_user(user_id)


def test_concurrent_signup_with_same_legacy_field_no_longer_serializes(monkeypatch):
    auth_router.reset_auth_attempt_limiter_for_tests()
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "false")
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    gateway = _gateway()
    suffix = secrets.token_hex(6)
    first_email = f"username-race-first-{suffix}@example.test"
    second_email = f"username-race-second-{suffix}@example.test"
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
            "password": f"Signup-{secrets.token_urlsafe(18)}",
            "captcha_token": "local-captcha-proof",
            "username": f"legacy{suffix}",
            "language": "en",
        }
        with (
            patch.object(api_state, "supabase_gateway", gateway),
            patch.object(api_state, "DATABASE_URL", LOCAL_DATABASE_URL),
            TestClient(app, base_url="http://localhost:3000") as first_client,
            TestClient(app, base_url="http://localhost:3000") as second_client,
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            first = executor.submit(first_client.post, "/api/v1/auth/signup", json={**payload, "email": first_email})
            assert first_provider_complete.wait(timeout=10)
            second = executor.submit(second_client.post, "/api/v1/auth/signup", json={**payload, "email": second_email})
            try:
                assert second_provider_called.wait(timeout=5)
            finally:
                release_first_signup.set()
            for result in (first, second):
                response = result.result(timeout=10)
                assert response.status_code == 200, response.json()
                assert response.json()["user"] is None
            for client in (first_client, second_client):
                response = client.get("/api/v1/me")
                assert response.status_code == 200, response.text
                assert response.json()["user"]["username"] is None
    finally:
        release_first_signup.set()
        with suppress(Exception):
            gateway.client.table("private_alpha_allowlist").delete().in_(
                "email", [first_email, second_email]
            ).execute()
        with psycopg.connect(LOCAL_DATABASE_URL) as connection:
            user_ids = connection.execute(
                "select id::text from auth.users where lower(email)=any(%s)",
                ([first_email, second_email],),
            ).fetchall()
        for (user_id,) in user_ids:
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


@pytest.mark.parametrize("attempt", ["repeat", "same_password", "first"])
def test_signup_confirmation_uses_the_password_from_the_current_attempt(
    monkeypatch: pytest.MonkeyPatch, attempt: str
) -> None:
    auth_router.reset_auth_attempt_limiter_for_tests()
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "true")
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    gateway = _gateway()
    email = f"signup-confirmation-{secrets.token_hex(6)}@example.test"
    current_password = f"Current-{secrets.token_urlsafe(18)}"
    previous_password = current_password if attempt == "same_password" else f"Previous-{secrets.token_urlsafe(18)}"
    user_id: str | None = None
    prior_sessions = []
    try:
        if attempt != "first":
            created = gateway.client.auth.admin.create_user(
                {"email": email, "password": previous_password, "email_confirm": False}
            )
            assert created.user is not None
            user_id = str(created.user.id)
            assert created.user.email_confirmed_at is None
        link = gateway.client.auth.admin.generate_link(
            {"type": "signup", "email": email, "password": current_password}
        )
        if user_id is not None:
            assert str(link.user.id) == user_id
        user_id = str(link.user.id)
        code = link.properties.email_otp
        assert code
        if attempt == "repeat":
            factory = gateway.signup_confirmation_factory
            assert factory is not None

            async def open_prior_session(response):
                if response.request.url.path.endswith("/verify") and response.is_success:
                    await response.aread()
                    prior_sessions.append(response.json())
                    async with httpx.AsyncClient(
                        base_url=LOCAL_URL, headers={"apikey": LOCAL_ANON_KEY}, timeout=10
                    ) as local:
                        earlier = await local.post(
                            "/auth/v1/token", params={"grant_type": "password"},
                            json={"email": email, "password": previous_password},
                        )
                        assert earlier.status_code == 200
                        prior_sessions.append(earlier.json())

            def capture(privileged):
                client = factory(privileged)
                if not privileged:
                    client.event_hooks["response"].append(open_prior_session)
                return client

            gateway.signup_confirmation_factory = capture
        with (
            patch.object(api_state, "supabase_gateway", gateway),
            patch.object(api_state, "DATABASE_URL", LOCAL_DATABASE_URL),
            TestClient(app, base_url="http://localhost:3000") as browser,
            httpx.Client(base_url=LOCAL_URL, headers={"apikey": LOCAL_ANON_KEY}, timeout=10) as local,
        ):
            confirmed = browser.post(
                "/api/v1/auth/signup/confirm",
                json={"email": email, "code": code, "password": current_password},
            )
            assert confirmed.status_code == 200
            assert confirmed.json()["user"]["id"] == user_id
            assert browser.cookies["sb-auth-token"]
            assert browser.cookies["sb-refresh-token"]
            assert browser.get("/api/v1/auth/session").status_code == 200
            current = local.post(
                "/auth/v1/token", params={"grant_type": "password"},
                json={"email": email, "password": current_password},
            )
            assert current.status_code == 200
            if attempt == "repeat":
                previous = local.post(
                    "/auth/v1/token", params={"grant_type": "password"},
                    json={"email": email, "password": previous_password},
                )
                assert (current.status_code, previous.status_code) == (200, 400)
                assert len(prior_sessions) == 2
                for session in prior_sessions:
                    refresh = local.post(
                        "/auth/v1/token", params={"grant_type": "refresh_token"},
                        json={"refresh_token": session["refresh_token"]},
                    )
                    assert refresh.status_code == 400
                    ended = browser.get(
                        "/api/v1/auth/session",
                        headers={"Authorization": f"Bearer {session['access_token']}"},
                    )
                    assert ended.status_code == 401
            used = browser.post(
                "/api/v1/auth/signup/confirm",
                json={"email": email, "code": code, "password": previous_password},
            )
            assert used.status_code == 400
            assert used.json()["code"] == "otp_expired"
    finally:
        if user_id is not None:
            gateway.delete_auth_user(user_id)


@pytest.mark.parametrize("kind", ["magiclink", "recovery", "wrong", "expired", "missing"])
def test_other_or_invalid_codes_cannot_change_a_password(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    auth_router.reset_auth_attempt_limiter_for_tests()
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "true")
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    gateway = _gateway()
    email = f"signup-other-code-{secrets.token_hex(6)}@example.test"
    original = f"Original-{secrets.token_urlsafe(18)}"
    replacement = f"Replacement-{secrets.token_urlsafe(18)}"
    user_id = None
    code = "00000000"
    try:
        if kind != "missing":
            if kind in ("magiclink", "recovery"):
                created = gateway.client.auth.admin.create_user(
                    {"email": email, "password": original, "email_confirm": True}
                )
                assert created.user is not None
                user_id = str(created.user.id)
                link = gateway.client.auth.admin.generate_link({"type": kind, "email": email})
            else:
                link = gateway.client.auth.admin.generate_link(
                    {"type": "signup", "email": email, "password": original}
                )
                user_id = str(link.user.id)
            code = link.properties.email_otp
            if kind == "wrong":
                code = "0" * len(code) if code != "0" * len(code) else "1" * len(code)
            if kind == "expired":
                with psycopg.connect(LOCAL_DATABASE_URL) as db:
                    db.execute(
                        "update auth.users set confirmation_sent_at=now()-interval '61 seconds' where id=%s",
                        (user_id,),
                    )
        with (
            patch.object(api_state, "supabase_gateway", gateway),
            patch.object(api_state, "DATABASE_URL", LOCAL_DATABASE_URL),
            TestClient(app, base_url="http://localhost:3000") as browser,
            httpx.Client(base_url=LOCAL_URL, headers={"apikey": LOCAL_ANON_KEY}, timeout=10) as local,
        ):
            refused = browser.post(
                "/api/v1/auth/signup/confirm",
                json={"email": email, "code": code, "password": replacement},
            )
            assert refused.status_code == 400
            assert refused.json()["code"] == "otp_expired"
            assert not refused.cookies
            if kind in ("wrong", "expired"):
                assert user_id is not None
                confirmed = gateway.client.auth.admin.update_user_by_id(
                    user_id, {"email_confirm": True}
                )
                assert confirmed.user is not None
                assert confirmed.user.email_confirmed_at is not None
            current = local.post(
                "/auth/v1/token", params={"grant_type": "password"},
                json={"email": email, "password": replacement},
            )
            assert current.status_code == 400
            if kind != "missing":
                previous = local.post(
                    "/auth/v1/token", params={"grant_type": "password"},
                    json={"email": email, "password": original},
                )
                assert previous.status_code == 200
    finally:
        if user_id is not None:
            gateway.delete_auth_user(user_id)
