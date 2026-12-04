from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest
from argus.api import state as api_state
from argus.api.account_access import registered_account_context
from argus.api.routers import profile
from argus.domain.apple_sign_in.identity import (
    AppleIdentityUnavailable,
    LinkedAppleIdentity,
)
from fastapi import HTTPException
from starlette.requests import Request

from tests.apple_sign_in_support import SUBJECT


class _IdentityPool:
    """The identity pool: each borrow is one read-only, statement-capped
    transaction (``CappedReadPool``, proven against Postgres elsewhere)."""

    def __init__(self) -> None:
        self.borrowed = MagicMock()
        self.returned = False

    @contextmanager
    def connection(self, timeout=None):  # noqa: ANN001
        yield self.borrowed
        self.returned = True


def _identity_pool(monkeypatch):
    pool = _IdentityPool()
    readers = MagicMock(return_value=MagicMock(pool=pool))
    monkeypatch.setattr(profile, "history_reader_for_database_url", readers)
    return pool, readers


@pytest.fixture
def owner(monkeypatch):
    user = api_state.store.get_or_create_dev_user()
    request = Request({"type": "http"})
    request.state.request_id = "synthetic-profile-read"
    monkeypatch.setattr(api_state, "supabase_gateway", None)
    monkeypatch.setattr(
        api_state, "DATABASE_URL", "postgresql://synthetic.invalid/unused"
    )
    monkeypatch.setattr(
        profile, "account_context", lambda _: registered_account_context(user.id)
    )
    return user, request


def test_registered_me_projects_identity_beside_user(owner, monkeypatch):
    user, request = owner
    read = MagicMock(return_value=LinkedAppleIdentity(SUBJECT))
    monkeypatch.setattr(profile, "_apple_identity", read, raising=False)
    result = profile.get_me(request, user).model_dump()
    assert result["apple_identity"] == {"subject": SUBJECT}
    assert "apple_identity" not in result["user"]
    read.assert_called_once_with(request, user.id)


def test_registered_me_projects_confirmed_absence(owner, monkeypatch):
    user, request = owner
    monkeypatch.setattr(profile, "_apple_identity", lambda *_: None, raising=False)
    assert profile.get_me(request, user).model_dump()["apple_identity"] is None


@pytest.mark.parametrize(
    "error",
    [
        AppleIdentityUnavailable("malformed"),
        AppleIdentityUnavailable("conflicting"),
        OSError("unreachable"),
    ],
)
def test_identity_read_failure_is_not_absence(owner, monkeypatch, error):
    user, request = owner
    _identity_pool(monkeypatch)
    monkeypatch.setattr(
        profile, "linked_apple_identity", MagicMock(side_effect=error), raising=False
    )
    with pytest.raises(HTTPException) as raised:
        profile.get_me(request, user)
    assert raised.value.status_code == 503
    assert raised.value.detail["code"] == "apple_identity_unavailable"
    assert SUBJECT not in str(raised.value.detail)


def test_missing_database_is_only_absent_for_explicit_memory_mock(owner, monkeypatch):
    user, request = owner
    monkeypatch.setattr(api_state, "DATABASE_URL", "")
    assert profile.get_me(request, user).model_dump()["apple_identity"] is None
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    with pytest.raises(HTTPException) as raised:
        profile.get_me(request, user)
    assert raised.value.status_code == 503


def test_identity_read_borrows_the_capped_read_only_identity_pool(owner, monkeypatch):
    user, request = owner
    pool, readers = _identity_pool(monkeypatch)
    read = MagicMock(return_value=LinkedAppleIdentity(SUBJECT))
    monkeypatch.setattr(profile, "linked_apple_identity", read)
    assert profile.get_me(request, user).apple_identity.subject == SUBJECT
    readers.assert_called_once_with(api_state.DATABASE_URL)
    read.assert_called_once_with(pool.borrowed, user.id)
    assert pool.returned


def test_me_openapi_documents_identity_unavailable():
    from argus.api.main import app

    response = app.openapi()["paths"]["/api/v1/me"]["get"]["responses"]["503"]
    assert "apple_identity_unavailable" in response["description"]


@pytest.mark.parametrize("subject", [SUBJECT, None])
def test_profile_patch_preserves_current_identity_envelope(owner, monkeypatch, subject):
    from argus.api.schemas import ProfilePatch

    user, request = owner
    identity = LinkedAppleIdentity(subject) if subject else None
    read = MagicMock(return_value=identity)
    monkeypatch.setattr(profile, "_apple_identity", read)
    result = profile.patch_me(ProfilePatch(currency_override="USD"), request, user)
    assert result.user.currency == "USD"
    assert result.apple_identity == (
        profile.AppleIdentity(subject=subject) if subject else None
    )
    read.assert_called_once_with(request, user.id)


def test_profile_patch_identity_failure_has_no_profile_side_effect(owner, monkeypatch):
    from argus.api.schemas import ProfilePatch

    user, request = owner
    before = api_state.store.users.get(user.id)
    read = MagicMock(side_effect=HTTPException(status_code=503))
    monkeypatch.setattr(profile, "_apple_identity", read)
    with pytest.raises(HTTPException) as raised:
        profile.patch_me(ProfilePatch(currency_override="EUR"), request, user)
    assert raised.value.status_code == 503
    assert api_state.store.users.get(user.id) == before
