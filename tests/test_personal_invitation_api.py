"""Personal invitation switch applies before auth, reads, or delivery."""
from __future__ import annotations

from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from argus.api import state
from argus.api.main import app
from fastapi.testclient import TestClient

PATH = "/api/v1/personal-invitations"
client = TestClient(app)


@pytest.mark.parametrize("on,public,expected", [(False, False, 404), (True, True, 404), (True, False, 200)])
def test_public_landing_capability_is_only_the_effective_switch(monkeypatch, on, public, expected):
    monkeypatch.setenv("CUADRAO_PERSONAL_INVITATIONS_ENABLED", str(on).lower())
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", str(public).lower())
    answer = client.get(f"{PATH}/available")
    assert answer.status_code == expected
    if expected == 200:
        assert answer.json() == {"enabled": True}


@pytest.mark.parametrize("public", [False, True])
def test_off_is_not_found_before_auth_or_invalid_payload(monkeypatch, signed_in, public):
    monkeypatch.setenv("CUADRAO_PERSONAL_INVITATIONS_ENABLED", str(public).lower())
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", str(public).lower())
    assert client.get(PATH).status_code == 404
    assert client.post(PATH, json={"email": "bad"}).status_code == 404
    assert signed_in.calls == 0


def test_enabled_invitation_reads_and_writes_require_a_session(monkeypatch):
    monkeypatch.setenv("CUADRAO_PERSONAL_INVITATIONS_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "false")
    monkeypatch.setattr(state, "supabase_gateway", MagicMock())
    monkeypatch.delenv("NEXT_PUBLIC_MOCK_AUTH", raising=False)
    monkeypatch.delenv("CUADRAO_MOCK_AUTH", raising=False)
    assert client.get(PATH).status_code == 401
    assert client.post(PATH, json={"email": "person@example.test", "language": "es-419", "idempotency_key": str(uuid4())}).status_code == 401
