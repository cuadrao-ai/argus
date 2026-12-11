"""Synthetic signed-in identities for beta invite tests."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from argus.api import state as api_state
from argus.api.account_access import AllowlistEntry
from argus.api.main import app
from argus.api.schemas import OnboardingState, User
from argus.domain.store import utcnow
from argus.domain.supabase_gateway import SupabaseGateway
from fastapi.testclient import TestClient
from httpx import Response

from tests.household.financial_fixtures import TEST_CODE_SECRET as TEST_CODE_SECRET
from tests.signed_in_support import SignedInAccounts

ALICE = "registered-alice"
BOB = "registered-bob"
TOKENS = (ALICE, BOB)


def _profile(user_id: str, email: str | None) -> User:
    now = utcnow()
    return User(
        id=user_id,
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
def invite_code_secret(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Codes fail closed without a secret (#789); every household test has one.

    The invite lookup limiter is process-local, so each test starts empty.
    """
    from argus.api import invite_limits

    monkeypatch.setenv("CUADRAO_INVITE_CODE_SECRET", TEST_CODE_SECRET)
    monkeypatch.delenv("CUADRAO_INVITE_CODE_SECRET_PREVIOUS", raising=False)
    invite_limits.reset()
    yield
    invite_limits.reset()


@pytest.fixture
def identities() -> dict[str, dict[str, Any]]:
    users = {}
    for token in TOKENS:
        users[token] = {
            "id": str(uuid4()),
            "email": f"{token}@example.test",
            "is_anonymous": False,
        }
    return users


@pytest.fixture
def gateway(
    identities: dict[str, dict[str, Any]], signed_in: SignedInAccounts
) -> MagicMock:
    for token, identity in identities.items():
        signed_in.add(token, user_id=identity["id"], email=identity["email"])

    def profile(auth_user: dict[str, Any]) -> User:
        return _profile(auth_user["id"], auth_user.get("email"))

    mock = MagicMock(spec=SupabaseGateway)
    mock.get_or_create_profile_for_auth_user.side_effect = profile
    mock.private_alpha_entry.return_value = AllowlistEntry("user", disabled=False)
    return mock


@pytest.fixture
def surface_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "true")
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")


@pytest.fixture
def client(surface_env: None, gateway: MagicMock) -> Iterator[TestClient]:
    assert api_state.PERSISTENCE_MODE == "memory"
    with (
        patch.object(api_state, "supabase_gateway", gateway),
        TestClient(app) as test_client,
    ):
        yield test_client


class InviteApi:
    def __init__(self, client: TestClient, token: str, user_id: str) -> None:
        self._client = client
        self.user_id = user_id
        self._headers = {"Authorization": f"Bearer {token}"}

    def write(
        self,
        path: str,
        body: dict[str, Any],
        *,
        key: str | None = None,
        ip: str | None = None,
    ) -> Response:
        headers = self._headers | {"Idempotency-Key": key or str(uuid4())}
        if ip is not None:
            headers["CF-Connecting-IP"] = ip
        return self._client.post("/api/v1" + path, json=body, headers=headers)

    def get(self, path: str) -> Response:
        return self._client.get("/api/v1" + path, headers=self._headers)


@pytest.fixture
def alice(client: TestClient, identities: dict[str, dict[str, Any]]) -> InviteApi:
    return InviteApi(client, ALICE, identities[ALICE]["id"])


@pytest.fixture
def bob(client: TestClient, identities: dict[str, dict[str, Any]]) -> InviteApi:
    return InviteApi(client, BOB, identities[BOB]["id"])
