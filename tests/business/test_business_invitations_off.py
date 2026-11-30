"""Invitations off means gone: no pending invite shows in Equipo or the bell,
and every invitation route refuses before it reads or writes."""

from __future__ import annotations

from uuid import uuid4

import pytest
from argus.api.business_spaces import business_access
from faker import Faker

from tests.business.conftest import BOB
from tests.business.test_business_access_invites_work import (  # noqa: F401
    _invite,
    invites_on,
    people,
)
from tests.business.test_business_api import BASE, Owner


@pytest.fixture
def bell_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CUADRAO_BUSINESS_NOTIFICATIONS_ENABLED", "true")


def _kinds(person: Owner) -> list[str]:
    response = person.get("/notifications")
    assert response.status_code == 200, response.text
    return [item["kind"] for item in response.json()["items"]]


def test_invitations_off_hide_pending_invites_and_refuse_every_invitation_route(
    people: tuple[Owner, Owner],  # noqa: F811
    invites_on: list[dict],  # noqa: F811
    identities,  # noqa: ANN001
    bell_on: None,
    monkeypatch: pytest.MonkeyPatch,
    faker: Faker,
) -> None:
    alice, bob = people
    space_id = alice.scope().owner.space_id
    invite = _invite(alice, identities[BOB]["email"], "admin")
    assert [i["id"] for i in alice.get("/access").json()["invites"]] == [invite["invite_id"]]
    assert _kinds(bob) == ["invitation_received"]

    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_EMAIL_ENABLED", "false")
    store = business_access()
    before = (len(store._invites), len(store._commands), len(store.ledger))
    assert alice.get("/spaces").json()["invitations_available"] is False
    assert alice.get("/access").json()["invites"] == []
    assert _kinds(bob) == []
    refused = {
        "accept": bob.post(f"/invitations/{invite['invite_id']}/accept", {"space_id": space_id}),
        "revoke": alice.client.delete(
            BASE + f"/access/invites/{invite['invite_id']}", headers=alice.auth
        ),
        "resend": alice.post(f"/access/invites/{invite['invite_id']}/resend"),
        "give": alice.post("/access", {"email": faker.ascii_safe_email()}),
        "invite": alice.post(
            "/access/invitations",
            {"recipients": [{"email": faker.ascii_safe_email(), "role": "admin", "command_key": str(uuid4())}]},
        ),
    }
    for route, response in refused.items():
        assert response.status_code == 409, (route, response.text)
        assert response.json()["code"] == "business_invitations_unavailable", route
    assert (len(store._invites), len(store._commands), len(store.ledger)) == before
    assert [g["space_id"] for g in bob.get("/spaces").json()["spaces"]] == []

    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_EMAIL_ENABLED", "true")
    assert [i["id"] for i in alice.get("/access").json()["invites"]] == [invite["invite_id"]]
