from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest
from argus.api import state as api_state
from argus.api.account_access import AllowlistEntry
from argus.api.routers import auth
from argus.api.schemas import SignupRequest
from faker import Faker
from fastapi import BackgroundTasks, HTTPException, Request
from loguru import logger

fake = Faker()


@pytest.fixture
def signup_context(monkeypatch):
    monkeypatch.delenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", raising=False)
    gateway = MagicMock()
    gateway.private_alpha_entry.return_value = None
    monkeypatch.setattr(api_state, "supabase_gateway", gateway)
    auth.reset_auth_attempt_limiter_for_tests()
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/auth/signup",
            "headers": [],
            "client": ("127.0.0.1", 5000),
            "state": {"request_id": "signup-diagnostics-test"},
        }
    )
    body = SignupRequest(
        email=fake.email(),
        password=fake.password(length=16),
        captcha_token=fake.uuid4(),
        age_confirmed_at="2026-01-01T00:00:00Z",
    )
    return request, body, gateway


def test_closed_admission_reports_internal_reason_without_provider_call(signup_context):
    request, body, gateway = signup_context
    records = []
    sink = logger.add(lambda message: records.append(message.record))
    try:
        with pytest.raises(HTTPException) as caught:
            auth.signup(request, body, BackgroundTasks())
    finally:
        logger.remove(sink)

    assert caught.value.status_code == 400
    assert caught.value.detail["code"] == "auth_signup_failed"
    assert "access_denied" not in json.dumps(caught.value.detail)
    gateway.signup.assert_not_called()
    rejections = [
        record for record in records if record["message"].startswith("Signup rejected:")
    ]
    assert len(rejections) == 1
    assert rejections[0]["extra"] == {
        "request_id": request.state.request_id,
        "surface": "direct_signup",
        "reason": "access_denied",
    }
    serialized = json.dumps(rejections, default=str)
    assert body.email not in serialized
    assert body.password not in serialized
    assert body.captcha_token not in serialized


def test_the_rejection_line_names_only_the_id_the_answer_carries(signup_context, monkeypatch):
    from argus.api.main import app
    from fastapi.testclient import TestClient

    _, body, _ = signup_context
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    messages = []
    sink = logger.add(lambda message: messages.append(message.record["message"]))
    try:
        response = TestClient(app).post(
            "/api/v1/auth/signup",
            json=body.model_dump(mode="json"),
            headers={"X-Request-Id": f"r1 reason=other email={fake.email()}"},
        )
    finally:
        logger.remove(sink)

    assert response.status_code == 400
    assert [line for line in messages if line.startswith("Signup rejected:")] == [
        "Signup rejected: surface=direct_signup reason=access_denied"
        f" request_id={response.headers['X-Request-Id']}"
    ]
    assert "=" not in response.headers["X-Request-Id"]


def test_known_rejection_stage_preserves_public_error_and_redacts_input(
    signup_context
):
    request, body, gateway = signup_context
    gateway.private_alpha_entry.return_value = AllowlistEntry("user", disabled=False)
    sensitive_detail = (
        f"provider rejected {body.email} {body.password} {body.captcha_token}"
    )
    gateway.signup.side_effect = RuntimeError(sensitive_detail)
    records = []
    sink = logger.add(lambda message: records.append(message.record))
    try:
        with pytest.raises(HTTPException) as caught:
            auth.signup(request, body, BackgroundTasks())
    finally:
        logger.remove(sink)
    assert caught.value.detail == {
        "type": "https://api.argus.app/problems/auth-signup-failed",
        "title": "Signup Failed",
        "status": 400,
        "detail": "Signup failed. Please try again.",
        "code": "auth_signup_failed",
        "request_id": request.state.request_id,
    }
    rejections = [
        record for record in records if record["message"].startswith("Signup rejected:")
    ]
    assert len(rejections) == 1
    reason = "signup_failed"
    assert rejections[0]["extra"]["reason"] == reason
    assert f"reason={reason}" in rejections[0]["message"]
    serialized = json.dumps(rejections, default=str) + json.dumps(caught.value.detail)
    assert sensitive_detail not in serialized
    assert body.email not in serialized
    assert body.password not in serialized
    assert body.captcha_token not in serialized
    assert rejections[0]["exception"] is None
    gateway.signup.assert_called_once()


def test_provider_signup_email_cooldown_reaches_the_uniform_response(signup_context):
    from argus.domain.supabase_gateway import SupabaseGateway
    from supabase_auth.errors import AuthApiError

    request, body, gateway = signup_context
    gateway.private_alpha_entry.return_value = AllowlistEntry("user", disabled=False)
    real = SupabaseGateway.__new__(SupabaseGateway)
    real._auth = MagicMock()
    real._auth.return_value.sign_up.side_effect = AuthApiError(
        "email cooldown", 429, "over_email_send_rate_limit"
    )
    gateway.signup.side_effect = real.signup
    result = auth.signup(request, body, BackgroundTasks())
    assert result.status_code == 200
    assert json.loads(result.body) == {"user": None, "session": None}
    gateway.get_or_create_profile_for_auth_user.assert_not_called()


@pytest.fixture
def confirmation_case(monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4

    import httpx
    from argus.api.main import app
    from fastapi.testclient import TestClient

    auth.reset_auth_attempt_limiter_for_tests()
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "false")
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    gateway = MagicMock()
    gateway.private_alpha_entry.return_value = AllowlistEntry("user", disabled=False)
    monkeypatch.setattr(api_state, "supabase_gateway", gateway)
    person = {
        "id": str(uuid4()), "aud": "authenticated", "email": fake.email(),
        "app_metadata": {}, "user_metadata": {}, "created_at": "2026-01-01T00:00:00Z",
        "email_confirmed_at": "2026-01-01T00:00:00Z",
    }
    case = SimpleNamespace(
        gateway=gateway, user=person, requests=[], results={},
        input={"email": person["email"], "code": "01234567", "password": fake.password(length=16)},
        client=TestClient(app, base_url="http://localhost:3000"),
    )

    async def respond(request):
        path = request.url.path
        case.requests.append((request.method, path, request.headers.get("Authorization"), json.loads(request.content or "{}")))
        queued = case.results.get(path)
        if queued:
            answer = queued.pop(0)
            if isinstance(answer, Exception):
                raise answer
            if callable(answer):
                return await answer(request)
            return httpx.Response(answer, json={"code": "provider-only-text"})
        if path.endswith("/verify"):
            return httpx.Response(200, json={
                "access_token": "verified-access", "refresh_token": "verified-refresh",
                "token_type": "bearer", "expires_in": 3600, "user": person,
            })
        if path.endswith("/token"):
            return httpx.Response(200, json={
                "access_token": "new-access", "refresh_token": "new-refresh",
                "token_type": "bearer", "expires_in": 3600, "user": person,
            })
        if "/admin/users/" in path:
            return httpx.Response(200, json=person)
        if path.endswith("/logout"):
            return httpx.Response(204)
        raise AssertionError(path)

    gateway.signup_confirmation_client.side_effect = lambda *, privileged: httpx.AsyncClient(
        base_url="http://synthetic-auth.test/auth/v1/",
        headers={"Authorization": "Bearer synthetic-service" if privileged else "Bearer synthetic-public"},
        transport=httpx.MockTransport(respond),
    )
    return case


def _confirm(case, **changes):
    return case.client.post("/api/v1/auth/signup/confirm", json={**case.input, **changes})


def test_confirmation_saves_before_issuing_the_new_session(confirmation_case):
    c = confirmation_case
    response = _confirm(c)
    assert response.status_code == 200
    assert response.json()["session"]["access_token"] == "new-access"
    assert response.cookies["sb-auth-token"] == "new-access"
    assert response.cookies["sb-refresh-token"] == "new-refresh"
    assert "server-timing" not in response.headers
    assert c.requests == [
        ("POST", "/auth/v1/verify", "Bearer synthetic-public",
         {"email": c.input["email"], "token": c.input["code"], "type": "signup"}),
        ("PUT", f"/auth/v1/admin/users/{c.user['id']}", "Bearer synthetic-service",
         {"password": c.input["password"]}),
        ("POST", "/auth/v1/token", "Bearer synthetic-service",
         {"email": c.input["email"], "password": c.input["password"]}),
    ]


@pytest.mark.parametrize("provider_status", [400, 403, 404, 422])
def test_confirmation_refused_codes_have_one_public_answer(confirmation_case, provider_status):
    c = confirmation_case
    c.results["/auth/v1/verify"] = [provider_status]
    response = _confirm(c)
    c.gateway.private_alpha_entry.return_value = None
    denied = _confirm(c)
    assert response.status_code == denied.status_code == 400
    assert response.json()["code"] == denied.json()["code"] == "otp_expired"
    assert {k: v for k, v in response.json().items() if k != "request_id"} == {
        k: v for k, v in denied.json().items() if k != "request_id"
    }
    assert len(c.requests) == 1
    assert not response.cookies and not denied.cookies


@pytest.mark.parametrize(("provider_status", "expected"), [(429, 429), (500, 503), (503, 503)])
def test_confirmation_provider_unavailable_is_not_a_refused_code(
    confirmation_case, provider_status, expected
):
    c = confirmation_case
    c.results["/auth/v1/verify"] = [provider_status]
    response = _confirm(c)
    assert response.status_code == expected
    assert response.json()["code"] == ("too_many_requests" if expected == 429 else "otp_transient")
    assert len(c.requests) == 1
    assert not response.cookies


@pytest.mark.parametrize(("responses", "expected", "writes"), [([500], 200, 2), ([503, 500], 503, 2), ([400], 503, 1)])
def test_password_write_retry_is_bounded_and_never_returns_the_first_session(
    confirmation_case, responses, expected, writes
):
    c = confirmation_case
    path = f"/auth/v1/admin/users/{c.user['id']}"
    c.results[path] = responses
    records = []
    sink = logger.add(lambda message: records.append(message.record))
    try:
        response = _confirm(c)
    finally:
        logger.remove(sink)
    assert response.status_code == expected
    assert sum(req[1] == path for req in c.requests) == writes
    if expected == 503:
        assert c.requests[-1][:3] == ("POST", "/auth/v1/logout", "Bearer verified-access")
        assert not response.cookies
        assert not any(req[1].endswith("/token") for req in c.requests)
        errors = [record for record in records if record["level"].name == "ERROR"]
        assert len(errors) == 1
        assert errors[0]["extra"] == {"user_id": c.user["id"]}
        serialized = json.dumps(errors, default=str)
        assert c.input["password"] not in serialized
        assert c.input["code"] not in serialized
        assert c.input["email"] not in serialized
    else:
        assert response.cookies["sb-auth-token"] == "new-access"


def test_confirmation_signin_failure_returns_no_session(confirmation_case):
    c = confirmation_case
    c.results["/auth/v1/token"] = [503]
    response = _confirm(c)
    assert response.status_code == 503
    assert response.json()["code"] == "otp_transient"
    assert not response.cookies
    assert len(c.requests) == 3


@pytest.mark.parametrize("password", ["", "é" * 37, "x" * 73])
def test_confirmation_invalid_password_never_consumes_code(confirmation_case, password):
    c = confirmation_case
    response = _confirm(c, password=password)
    assert response.status_code == 422
    assert c.input["code"] not in response.text
    if password:
        assert password not in response.text
    assert c.requests == []


def test_confirmation_has_its_own_eight_attempt_budget(confirmation_case):
    c = confirmation_case
    c.results["/auth/v1/verify"] = [403] * 8
    for _ in range(8):
        assert _confirm(c).status_code == 400
    response = _confirm(c)
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) > 0
    assert len(c.requests) == 8


def test_confirmation_rejects_foreign_origin_before_authentication(confirmation_case):
    c = confirmation_case
    response = c.client.post(
        "/api/v1/auth/signup/confirm", json=c.input,
        headers={"Origin": "https://untrusted.example.test"},
    )
    assert response.status_code == 403
    assert c.requests == []


def test_confirmation_accepts_exactly_72_password_bytes(confirmation_case):
    c = confirmation_case
    assert _confirm(c, password="é" * 36).status_code == 200
    assert c.requests[1][3] == {"password": "é" * 36}


@pytest.mark.parametrize("step", ["verify", "write", "login"])
def test_confirmation_network_timeout(confirmation_case, step):
    import httpx

    c = confirmation_case
    path = {
        "verify": "/auth/v1/verify",
        "write": f"/auth/v1/admin/users/{c.user['id']}",
        "login": "/auth/v1/token",
    }[step]
    c.results[path] = [httpx.ReadTimeout("synthetic timeout")]
    response = _confirm(c)
    assert response.status_code == (200 if step == "write" else 503)
    assert sum(req[1] == path for req in c.requests) == (2 if step == "write" else 1)
    if step != "write":
        assert not response.cookies


@pytest.mark.parametrize("step", ["verify", "write"])
def test_confirmation_has_one_deadline_and_no_late_password_write(
    confirmation_case, monkeypatch, step
):
    import asyncio

    from argus.domain import signup_confirmation

    c = confirmation_case
    monkeypatch.setattr(auth, "CONFIRMATION_TIMEOUT_SECONDS", 0.25)
    monkeypatch.setattr(signup_confirmation, "_CLEANUP_RESERVE_SECONDS", 0.1)
    path = "/auth/v1/verify" if step == "verify" else f"/auth/v1/admin/users/{c.user['id']}"
    completed = []

    async def slow(request):
        await asyncio.sleep(1)
        completed.append(request.url.path)
        raise AssertionError("late provider step")

    c.results[path] = [slow]
    response = _confirm(c)
    assert response.status_code == 503
    assert response.json()["code"] == "otp_transient"
    assert not response.cookies
    assert not completed
    assert [request[1] for request in c.requests] == (
        ["/auth/v1/verify"] if step == "verify" else [
            "/auth/v1/verify", path, "/auth/v1/logout",
        ]
    )


def test_confirmation_no_credentials_in_validation_or_access_logs(confirmation_case):
    c = confirmation_case
    records = []
    sink = logger.add(lambda message: records.append(message.record))
    try:
        response = _confirm(c, user_id=c.user["id"])
    finally:
        logger.remove(sink)
    assert response.status_code == 422
    assert c.requests == []
    serialized = json.dumps(records, default=str) + response.text
    assert c.input["email"] not in serialized
    assert c.input["code"] not in serialized
    assert c.input["password"] not in serialized
