from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from argus.api import state as api_state
from argus.api.account_access import (
    AdmissionPolicy,
    AllowlistEntry,
    account_context,
    admits,
    public_account_access_enabled,
    standing,
)
from argus.api.main import app
from argus.api.schemas import OnboardingState, User
from argus.domain.store import utcnow
from argus.domain.supabase_gateway import SupabaseGateway
from fastapi.testclient import TestClient

from tests.signed_in_support import SignedInAccounts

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


def test_registered_auth_truth_ignores_editable_anonymous_metadata(
    signed_in: SignedInAccounts,
) -> None:
    gateway = MagicMock(spec=SupabaseGateway)
    profile = _profile(email="member@example.com")
    signed_in.add(
        "verified-member-token",
        user_id=USER_ID,
        email="member@example.com",
        user_metadata={"is_anonymous": True},
    )
    gateway.private_alpha_entry.return_value = AllowlistEntry("user", disabled=False)
    gateway.get_or_create_profile_for_auth_user.return_value = profile
    gateway.get_user.return_value = profile

    with (
        patch.object(api_state, "supabase_gateway", gateway),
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


ENTRIES = {
    "no row": None,
    "user": AllowlistEntry("user", disabled=False),
    "admin": AllowlistEntry("admin", disabled=False),
    "developer": AllowlistEntry("developer", disabled=False),
    "requested": AllowlistEntry("requested", disabled=False),
    "disabled user": AllowlistEntry("user", disabled=True),
    "disabled admin": AllowlistEntry("admin", disabled=True),
}
ACTIVE = {"user", "admin", "developer"}
NOT_DISABLED = set(ENTRIES) - {"disabled user", "disabled admin"}

CLOSED = AdmissionPolicy(public_signup=False, business_invites=False)
INVITES = AdmissionPolicy(public_signup=False, business_invites=True)
OPEN = AdmissionPolicy(public_signup=True, business_invites=False)
OPEN_INVITES = AdmissionPolicy(public_signup=True, business_invites=True)
ADMITTED_WITHOUT_BUSINESS = {
    CLOSED: ACTIVE,
    INVITES: ACTIVE,
    OPEN: NOT_DISABLED,
    OPEN_INVITES: NOT_DISABLED,
}
ADMITTED_WITH_BUSINESS = {**ADMITTED_WITHOUT_BUSINESS, INVITES: ACTIVE | {"no row", "requested"}}
STANDING = {
    CLOSED: set(ENTRIES),
    OPEN: set(ENTRIES),
    INVITES: ACTIVE,
    OPEN_INVITES: NOT_DISABLED,
}


@pytest.mark.parametrize("policy", list(ADMITTED_WITHOUT_BUSINESS))
@pytest.mark.parametrize("business_admits", [False, True])
@pytest.mark.parametrize("entry", list(ENTRIES))
def test_admission_follows_the_allowlist_open_signup_and_business_switches(
    policy: AdmissionPolicy, business_admits: bool, entry: str
) -> None:
    admitted = (ADMITTED_WITH_BUSINESS if business_admits else ADMITTED_WITHOUT_BUSINESS)[policy]

    assert admits(ENTRIES[entry], policy, business_admits) is (entry in admitted)


@pytest.mark.parametrize("policy", list(STANDING))
@pytest.mark.parametrize("entry", list(ENTRIES))
def test_standing_never_comes_from_a_business(policy: AdmissionPolicy, entry: str) -> None:
    assert standing(ENTRIES[entry], policy) is (entry in STANDING[policy])


@pytest.mark.parametrize(
    ("public", "invites", "expected"),
    [
        ("true", "true", AdmissionPolicy(public_signup=True, business_invites=True)),
        ("false", "true", AdmissionPolicy(public_signup=False, business_invites=True)),
        ("on", None, AdmissionPolicy(public_signup=True, business_invites=False)),
        (None, None, AdmissionPolicy(public_signup=False, business_invites=False)),
    ],
)
def test_the_policy_reads_both_switches(
    monkeypatch: pytest.MonkeyPatch,
    public: str | None,
    invites: str | None,
    expected: AdmissionPolicy,
) -> None:
    for name, value in (
        ("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", public),
        ("CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED", invites),
    ):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    assert AdmissionPolicy.from_settings() == expected


@pytest.mark.parametrize(
    ("entry", "admin"),
    [
        ("no row", False),
        ("user", False),
        ("admin", True),
        ("developer", True),
        ("requested", False),
        ("disabled admin", False),
    ],
)
def test_only_an_active_admin_or_developer_row_is_an_admin(entry: str, admin: bool) -> None:
    found = ENTRIES[entry]

    assert (found is not None and found.admin) is admin
