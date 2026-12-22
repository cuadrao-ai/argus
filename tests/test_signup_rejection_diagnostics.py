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
