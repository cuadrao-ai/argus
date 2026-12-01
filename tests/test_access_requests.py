from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml
from argus.api import state as api_state
from argus.api.main import app
from argus.domain.supabase_gateway import SupabaseGateway
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app)


@pytest.fixture(autouse=True)
def _reset_access_request_limiter() -> None:
    from argus.api.routers import auth

    auth.reset_auth_attempt_limiter_for_tests()


@pytest.fixture
def access_gateway(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    gateway = MagicMock()
    gateway.request_private_alpha_access.return_value = None
    monkeypatch.setattr(api_state, "supabase_gateway", gateway)
    return gateway


@pytest.mark.parametrize(
    ("stored_role", "expected"),
    [
        ("admin", "admin"),
        ("developer", "developer"),
        ("user", "user"),
        ("requested", None),
        ("unexpected-role", None),
    ],
)
def test_private_alpha_role_lookup_fails_closed_for_non_access_roles(
    stored_role: str,
    expected: str | None,
) -> None:
    query = MagicMock()
    query.select.return_value = query
    query.eq.return_value = query
    query.limit.return_value = query
    query.execute.return_value.data = [
        {
            "email": "person@example.com",
            "role": stored_role,
            "disabled_at": None,
        }
    ]
    gateway = SupabaseGateway(client=MagicMock())
    gateway.client.table.return_value = query

    assert gateway.private_alpha_role_for_email("person@example.com") == expected
    entry = gateway.private_alpha_entry("person@example.com")
    assert entry is not None and entry.active is (expected is not None)


def test_gateway_records_only_a_missing_requested_row() -> None:
    query = MagicMock()
    query.upsert.return_value = query
    query.execute.return_value.data = []
    gateway = SupabaseGateway(client=MagicMock())
    gateway.client.table.return_value = query

    gateway.request_private_alpha_access(
        email=" PERSON@Example.COM ",
        language="es-419",
    )

    gateway.client.table.assert_called_once_with("private_alpha_allowlist")
    query.upsert.assert_called_once_with(
        {
            "email": "person@example.com",
            "role": "requested",
            "language": "es-419",
        },
        on_conflict="email",
        ignore_duplicates=True,
    )


def test_public_access_request_normalizes_and_returns_non_enumerating_202(
    access_gateway: MagicMock,
) -> None:
    response = client.post(
        "/api/v1/auth/access-requests",
        json={"email": " Person@Example.COM ", "language": "es-419"},
    )

    assert response.status_code == 202
    assert response.json() == {"accepted": True}
    access_gateway.request_private_alpha_access.assert_called_once_with(
        email="person@example.com",
        language="es-419",
    )


@pytest.mark.parametrize(
    "existing_state",
    ["requested", "user", "admin", "developer", "disabled"],
)
def test_public_access_request_response_never_reveals_existing_state(
    access_gateway: MagicMock,
    existing_state: str,
) -> None:
    access_gateway.request_private_alpha_access.return_value = existing_state

    response = client.post(
        "/api/v1/auth/access-requests",
        json={"email": "person@example.com", "language": "en"},
    )

    assert response.status_code == 202
    assert response.json() == {"accepted": True}


def test_public_access_request_rejects_untrusted_origin_before_persistence(
    access_gateway: MagicMock,
) -> None:
    response = client.post(
        "/api/v1/auth/access-requests",
        json={"email": "person@example.com", "language": "en"},
        headers={"Origin": "https://attacker.example"},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "csrf_origin_rejected"
    access_gateway.request_private_alpha_access.assert_not_called()


def test_public_access_request_uses_bounded_auth_attempt_limiter(
    access_gateway: MagicMock,
) -> None:
    from argus.api.routers import auth

    headers = {"CF-Connecting-IP": "203.0.113.19"}
    payload = {"email": "person@example.com", "language": "en"}
    for _ in range(auth.AUTH_ACCESS_REQUEST_ATTEMPT_LIMIT):
        response = client.post(
            "/api/v1/auth/access-requests",
            json=payload,
            headers=headers,
        )
        assert response.status_code == 202

    blocked = client.post(
        "/api/v1/auth/access-requests",
        json=payload,
        headers=headers,
    )

    assert blocked.status_code == 429
    assert blocked.json()["code"] == "too_many_requests"
    assert blocked.headers["Retry-After"]
    assert (
        access_gateway.request_private_alpha_access.call_count
        == auth.AUTH_ACCESS_REQUEST_ATTEMPT_LIMIT
    )


def test_public_access_request_missing_gateway_is_problem_details_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api_state, "supabase_gateway", None)

    response = client.post(
        "/api/v1/auth/access-requests",
        json={"email": "person@example.com", "language": "en"},
    )

    assert response.status_code == 503
    assert response.json()["code"] == "access_request_unavailable"
    assert response.json()["detail"] == (
        "Cuadrao could not record this access request. Please try again."
    )


def test_public_access_request_persistence_failure_is_problem_details_503(
    access_gateway: MagicMock,
) -> None:
    access_gateway.request_private_alpha_access.side_effect = RuntimeError(
        "persistence unavailable"
    )

    response = client.post(
        "/api/v1/auth/access-requests",
        json={"email": "person@example.com", "language": "en"},
    )

    assert response.status_code == 503
    assert response.json()["code"] == "access_request_unavailable"
    assert response.json()["detail"] == (
        "Cuadrao could not record this access request. Please try again."
    )


def test_public_access_request_rejects_invalid_language_before_persistence(
    access_gateway: MagicMock,
) -> None:
    response = client.post(
        "/api/v1/auth/access-requests",
        json={"email": "person@example.com", "language": "fr"},
    )

    assert response.status_code == 422
    access_gateway.request_private_alpha_access.assert_not_called()


def test_public_access_request_requires_language(
    access_gateway: MagicMock,
) -> None:
    response = client.post(
        "/api/v1/auth/access-requests",
        json={"email": "person@example.com"},
    )

    assert response.status_code == 422
    access_gateway.request_private_alpha_access.assert_not_called()


def test_access_request_environment_contract_is_value_free() -> None:
    render = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))
    api = next(
        service for service in render["services"] if service["name"] == "cuadrao-api"
    )
    api_env = {entry["key"]: entry for entry in api["envVars"]}

    assert api_env["CUADRAO_APPROVAL_EMAIL_SMTP_PASSWORD"] == {
        "key": "CUADRAO_APPROVAL_EMAIL_SMTP_PASSWORD",
        "sync": False,
    }
    # Production copies the origin from the live ARGUS_APP_ORIGIN (staging_env_manifest.json).
    assert api_env["CUADRAO_APP_ORIGIN"] == {"key": "CUADRAO_APP_ORIGIN", "sync": False}
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert (
        "CUADRAO_APPROVAL_EMAIL_SMTP_PASSWORD="
        "your_resend_smtp_password_here" in env_example
    )
    assert "CUADRAO_APP_ORIGIN=http://localhost:3000" in env_example


def test_retired_approval_endpoint_is_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CUADRAO_OPS_TOKEN", "ops-token")

    response = client.post(
        "/internal/access-requests/approve",
        headers={"Authorization": "Bearer ops-token"},
        json={"email": "person@example.com"},
    )

    assert response.status_code == 404
