from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from argus.api import state as api_state
from argus.api.account_access import (
    account_context,
    public_account_access_enabled,
)
from argus.api.main import app
from argus.api.schemas import OnboardingState, User
from argus.domain.store import utcnow
from argus.domain.supabase_gateway import SupabaseGateway
from fastapi.testclient import TestClient

client = TestClient(app)
USER_ID = "00000000-0000-0000-0000-000000000031"


def _profile(*, email: str | None) -> User:
    now = utcnow()
    return User(
        id=USER_ID,
        email=email,
        username=None,
        display_name=None,
        language="en",
        locale="en-US",
        is_admin=False,
        onboarding=OnboardingState(),
        created_at=now,
        updated_at=now,
    )


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch: pytest.MonkeyPatch):
    for name in (
        "CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED",
        "NEXT_PUBLIC_MOCK_AUTH",
        "CUADRAO_MOCK_AUTH",
    ):
        monkeypatch.delenv(name, raising=False)


def test_public_access_defaults_off() -> None:
    assert public_account_access_enabled() is False


def test_registered_auth_truth_ignores_editable_anonymous_metadata() -> None:
    gateway = MagicMock(spec=SupabaseGateway)
    profile = _profile(email="member@example.com")
    gateway.get_auth_user_from_token.return_value = {
        "id": USER_ID,
        "email": "member@example.com",
        "is_anonymous": False,
        "user_metadata": {"is_anonymous": True},
    }
    gateway.private_alpha_email_allowed.return_value = True
    gateway.get_or_create_profile_for_auth_user.return_value = profile
    gateway.get_user.return_value = profile

    with (
        patch.object(api_state, "supabase_gateway", gateway),
        patch("argus.api.dependencies.auth_session_is_active", return_value=True),
        patch("argus.api.routers.profile._apple_identity", return_value=None) as identity,
    ):
        response = client.get(
            "/api/v1/me",
            headers={"Authorization": "Bearer verified-member-token"},
        )

    identity.assert_called_once()
    assert identity.call_args.args[1] == USER_ID
    assert response.status_code == 200
    assert response.json()["account_kind"] == "registered"
    assert "guest" not in response.json()
    capabilities = response.json()["capabilities"]
    assert capabilities["can_use_grounded_discovery"] is True
    assert all(capabilities.values())


def test_account_context_requires_current_user_to_establish_verified_truth() -> None:
    request = MagicMock()
    request.state = MagicMock(spec=[])

    with pytest.raises(RuntimeError, match="not established"):
        account_context(request)
