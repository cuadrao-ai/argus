from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from argus.api import state as api_state
from argus.api.account_access import AllowlistEntry
from argus.api.main import app
from argus.domain.supabase_gateway import SupabaseGateway
from faker import Faker
from fastapi.testclient import TestClient
from supabase_auth.errors import AuthApiError

client = TestClient(app)
fake = Faker()
APP_ORIGIN = "https://app.example.test"


@pytest.fixture(autouse=True)
def _signup_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    from argus.api.routers import auth

    auth.reset_auth_attempt_limiter_for_tests()
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_APP_ORIGIN", APP_ORIGIN)


@pytest.fixture
def gateway(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    gateway = MagicMock(spec=SupabaseGateway)
    gateway.private_alpha_entry.return_value = AllowlistEntry("user", disabled=False)
    monkeypatch.setattr(api_state, "supabase_gateway", gateway)
    return gateway


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    messages: list[dict[str, object]] = []

    def capture(**message: object) -> str:
        messages.append(message)
        return "accepted"

    monkeypatch.setattr("argus.domain.resend_email.send_resend_email", capture)
    return messages


def _provider_user(email: str, *, existing: bool) -> dict[str, object]:
    identities = [] if existing else [{"id": fake.uuid4()}]
    return {
        "session": None,
        "user": {"id": fake.uuid4(), "email": email, "identities": identities},
    }


def _signup(email: str, language: str = "es-419", **extra: object):
    return client.post(
        "/api/v1/auth/signup",
        json={
            "age_confirmed_at": "2026-01-01T00:00:00Z",
            "email": email,
            "password": fake.password(length=12),
            "captcha_token": "captcha-proof",
            "language": language,
            **extra,
        },
        headers={"CF-Connecting-IP": fake.ipv4_public(), "X-Request-Id": "signup-answer-test"},
    )


@pytest.mark.parametrize(
    ("language", "subject"),
    [
        ("es-419", "Ya tienes una cuenta en Cuadrao"),
        ("en", "You already have a Cuadrao account"),
    ],
)
def test_existing_owner_gets_sign_in_email_and_response_stays_identical(
    gateway: MagicMock,
    sent: list[dict[str, object]],
    language: str,
    subject: str,
) -> None:
    fresh_email, existing_email = fake.unique.email(), fake.unique.email()
    fresh_provider = _provider_user(fresh_email, existing=False)
    duplicate_provider = _provider_user(existing_email, existing=True)
    gateway.signup.side_effect = [fresh_provider, duplicate_provider]

    fresh = _signup(fresh_email, language)
    duplicate = _signup(existing_email, language)

    assert fresh.status_code == duplicate.status_code == 200
    assert fresh.json() == duplicate.json() == {"user": None, "session": None}
    assert fresh.headers == duplicate.headers
    assert "server-timing" not in fresh.headers
    assert [message["recipient"] for message in sent] == [existing_email.lower()]
    assert sent[0]["subject"] == subject
    assert f"{APP_ORIGIN}/?auth=login" in str(sent[0]["plain_text"])
    assert f"{APP_ORIGIN}/?auth=login" in str(sent[0]["html"])
    assert "—" not in str(sent[0]["plain_text"])


def test_failed_notice_leaves_the_duplicate_response_unchanged(
    gateway: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(**_: object) -> str:
        raise RuntimeError("Resend SMTP delivery was not accepted.")

    monkeypatch.setattr("argus.domain.resend_email.send_resend_email", refuse)
    existing_email = fake.unique.email()
    duplicate_provider = _provider_user(existing_email, existing=True)
    gateway.signup.return_value = duplicate_provider

    response = _signup(existing_email)

    assert response.status_code == 200
    assert response.json() == {"user": None, "session": None}


def test_denied_and_failed_signups_send_no_notice(
    gateway: MagicMock,
    sent: list[dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "true")
    gateway.private_alpha_entry.return_value = AllowlistEntry("user", disabled=True)
    denied = _signup(fake.unique.email())

    gateway.private_alpha_entry.return_value = None
    gateway.signup.side_effect = RuntimeError("provider down")
    failed = _signup(fake.unique.email())

    assert denied.status_code == failed.status_code == 400
    assert sent == []


def test_notice_is_queued_after_the_response_not_sent_inline(
    gateway: MagicMock,
    sent: list[dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from argus.domain.existing_account_email import send_existing_account_notice
    from starlette.background import BackgroundTasks

    queued: list[tuple[object, dict[str, object]]] = []
    monkeypatch.setattr(
        BackgroundTasks,
        "add_task",
        lambda self, func, *args, **kwargs: queued.append((func, kwargs)),
    )
    existing_email = fake.unique.email()
    gateway.signup.return_value = _provider_user(existing_email, existing=True)

    response = _signup(existing_email)

    assert response.status_code == 200
    assert sent == []
    assert queued == [
        (
            send_existing_account_notice,
            {"recipient": existing_email, "language": "es-419"},
        )
    ]


@pytest.mark.parametrize("username", [None, "", "already-taken", {"old": "field"}])
def test_retired_signup_field_is_ignored(gateway, sent, username):
    email = fake.unique.email()
    gateway.signup.return_value = _provider_user(email, existing=False)
    plain = _signup(email)
    legacy = _signup(email, username=username)
    assert plain.status_code == legacy.status_code == 200
    assert plain.content == legacy.content
    assert plain.headers == legacy.headers
    assert "username" not in gateway.signup.call_args.kwargs
    assert sent == []


def test_signup_resend_has_the_same_response_for_each_confirmation_state(gateway, sent):
    fresh_email = fake.unique.email()
    existing_email = fake.unique.email()
    unconfirmed_email = fake.unique.email()
    duplicate = _provider_user(existing_email, existing=True)
    gateway.signup.side_effect = [
        _provider_user(fresh_email, existing=False),
        AuthApiError("rate limited", 429, "over_email_send_rate_limit"),
        duplicate, duplicate,
        AuthApiError("rate limited", 429, "over_email_send_rate_limit"),
        AuthApiError("rate limited", 429, "over_email_send_rate_limit"),
    ]
    responses = [
        _signup(email)
        for email in (fresh_email, fresh_email, existing_email, existing_email,
                      unconfirmed_email, unconfirmed_email)
    ]
    for response in responses:
        assert response.status_code == 200
        assert response.content == responses[0].content
        assert response.json() == {"user": None, "session": None}
        assert response.headers == responses[0].headers
        assert "server-timing" not in response.headers
    gateway.get_or_create_profile_for_auth_user.assert_called_once()
    gateway.record_age_confirmation.assert_called_once()
    assert sent[0]["recipient"] == existing_email.lower()


def test_signup_preserves_immediate_session_and_cookie_contract(gateway, sent):
    email = fake.unique.email()
    session = {"access_token": "issued-access", "refresh_token": "issued-refresh",
               "expires_in": 3600}
    gateway.signup.return_value = {**_provider_user(email, existing=False), "session": session}
    response = _signup(email)
    assert response.status_code == 200
    assert response.json() == {"user": None, "session": session}
    assert response.cookies["sb-auth-token"] == "issued-access"
    assert response.cookies["sb-refresh-token"] == "issued-refresh"
    assert sent == []


@pytest.mark.parametrize(("raw", "expected"), [
    ("a" * 60, "a" * 60), ("a" * 61, "a" * 60),
    ("  " + "a" * 60 + " ", "a" * 60), (" 	 ", None),
    ("🙂" * 61, "🙂" * 60),
    ("a" * 59 + " b", "a" * 59),
])
def test_signup_trims_and_cuts_the_display_name_without_refusing(gateway, sent, raw, expected):
    email = fake.unique.email()
    gateway.signup.return_value = _provider_user(email, existing=False)
    response = _signup(email, display_name=raw)
    assert response.status_code == 200
    assert gateway.signup.call_args.kwargs["display_name"] == expected


def test_confirmation_send_refusal_logs_reason_without_changing_response(gateway, sent):
    import json

    from loguru import logger

    email = fake.unique.email()
    name = fake.name()
    sensitive_text = f"provider refused for {email}: {name}"
    gateway.signup.side_effect = [
        _provider_user(email, existing=False),
        AuthApiError(sensitive_text, 429, "over_email_send_rate_limit"),
    ]
    records = []
    sink = logger.add(lambda message: records.append(message.record))
    try:
        normal = _signup(email, display_name=name)
        refused = _signup(email, display_name=name)
    finally:
        logger.remove(sink)
    assert refused.status_code == normal.status_code == 200
    assert refused.content == normal.content
    assert refused.headers == normal.headers
    warnings = [record for record in records if record["level"].name == "WARNING" and
                record["extra"].get("reason") == "over_email_send_rate_limit"]
    assert len(warnings) == 1
    assert warnings[0]["extra"] == {
        "surface": "direct_signup",
        "reason": "over_email_send_rate_limit",
        "request_id": "signup-answer-test",
    }
    serialized = json.dumps(warnings, default=str)
    assert email not in serialized
    assert name not in serialized
    assert sensitive_text not in serialized
    assert warnings[0]["exception"] is None
    assert sent == []
