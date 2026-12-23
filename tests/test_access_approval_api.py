"""Access-request approval is a session action, never a mail-link action."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from argus.api import state
from argus.api.account_access import AllowlistEntry
from argus.api.main import app
from argus.api.routers.auth import reset_auth_attempt_limiter_for_tests
from argus.api.schemas import User
from fastapi.testclient import TestClient

client = TestClient(app)
FLAG = "CUADRAO_PERSONAL_INVITATIONS_ENABLED"
PATH = "/api/v1/auth/access-requests"


@pytest.fixture
def world(monkeypatch, signed_in, faker):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "false")
    reset_auth_attempt_limiter_for_tests()
    gateway = MagicMock()
    admin_email = faker.email(domain='example.test')
    ordinary_email = faker.email(domain='example.test')
    gateway.private_alpha_entry.side_effect = lambda email: AllowlistEntry(
        "admin" if email == admin_email else "user", False
    )
    now = datetime.now(timezone.utc)
    for token, email in (("admin", admin_email), ("ordinary", ordinary_email)):
        signed_in.add(token, user_id=str(uuid4()), email=email)
    gateway.get_or_create_profile_for_auth_user.side_effect = lambda identity: User(
        id=identity["id"], email=identity["email"], is_admin=True,
        created_at=now, updated_at=now,
    )
    monkeypatch.setattr(state, "supabase_gateway", gateway)
    request_id = str(uuid4())
    address = faker.email(domain='example.test')
    gateway.request_private_alpha_access.return_value = request_id
    return SimpleNamespace(
        gateway=gateway, request_id=request_id, address=address,
        path=f"{PATH}/{request_id}",
        admin={"Authorization": "Bearer admin"},
        ordinary={"Authorization": "Bearer ordinary"},
    )


def test_new_requests_schedule_notice_only_after_the_public_reply(world, monkeypatch):
    from argus.domain import resend_email

    events = []
    send = MagicMock(side_effect=lambda **_: events.append("mail") or "accepted")

    async def observed(scope, receive, send_response):
        async def observe(message):
            if message["type"] == "http.response.body" and not message.get("more_body"):
                events.append("response")
            await send_response(message)
        await app(scope, receive, observe)
    observed_client = TestClient(observed)
    monkeypatch.setattr(resend_email, "send_resend_email", send)
    monkeypatch.setenv("CUADRAO_APP_ORIGIN", "https://app.example.test")
    world.gateway.client.rpc.return_value.execute.return_value.data = world.address
    first = observed_client.post(PATH, json={"email": world.address, "language": "en"})
    world.gateway.request_private_alpha_access.return_value = None
    again = client.post(PATH, json={"email": world.address, "language": "en"})
    assert first.status_code == again.status_code == 202
    assert first.json() == again.json() == {"accepted": True}
    assert send.call_count == 1
    assert events == ["response", "mail"]
    assert str(world.request_id) in send.call_args.kwargs["html"]
    assert world.request_id in send.call_args.kwargs["plain_text"]


def test_a_bare_get_never_approves_even_as_admin(world):
    answer = {"email": world.address, "state": "waiting"}
    world.gateway.client.rpc.return_value.execute.return_value.data = answer

    response = client.get(world.path, headers=world.admin)

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json() == answer
    assert world.gateway.client.rpc.call_count == 1
    assert world.gateway.client.rpc.call_args.args[0] == "read_access_approval"


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("actor", ["ordinary", "absent"])
def test_no_admission_or_mail_for_a_non_admin_or_signed_out_actor(world, actor, method):
    headers = world.ordinary if actor == "ordinary" else {}
    url = world.path if method == "GET" else f"{world.path}/approve"
    response = client.request(method, url, headers=headers)
    assert response.status_code == (403 if actor == "ordinary" else 401)
    assert world.address not in response.text
    world.gateway.client.rpc.assert_not_called()


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_switch_off_refuses_before_identity_or_data(world, monkeypatch, signed_in, method):
    monkeypatch.delenv(FLAG)
    url = world.path if method == "GET" else f"{world.path}/approve"
    response = client.request(method, url, headers=world.admin)
    assert response.status_code == 404
    assert signed_in.calls == 0
    world.gateway.client.rpc.assert_not_called()


def test_untrusted_origin_never_reserves_approval(world):
    response = client.post(f"{world.path}/approve", headers={
        **world.admin, "Origin": "https://elsewhere.example.test",
    })
    assert response.status_code == 403
    world.gateway.client.rpc.assert_not_called()


def test_unknown_request_never_returns_an_email(world):
    world.gateway.client.rpc.return_value.execute.return_value.data = None
    assert client.get(world.path, headers=world.admin).status_code == 404
    assert client.post(f"{world.path}/approve", headers=world.admin).status_code == 404
