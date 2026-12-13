"""HTTP coverage for the retained beta invite routes."""

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from argus.api import beta_invites as surface
from argus.api.main import app
from argus.domain.business.beta_invites.invite_codes import InviteSettings
from argus.domain.business.beta_invites.invites import PostgresInviteStore
from psycopg_pool import ConnectionPool

from tests.beta_invite_fixtures import (  # noqa: F401 - shared pytest fixtures
    ALICE,
    BOB,
    alice,
    bob,
    client,
    gateway,
    identities,
    invite_code_secret,
    surface_env,
)
from tests.test_beta_invites_postgres import DSN


def test_invite_network_contract_only_reports_current_invite_kinds():
    schema = app.openapi()["components"]["schemas"]["NetworkNumbers"]
    assert set(schema["properties"]) == set(schema["required"]) == {"beta", "group_links"}


def test_invites_surface_is_off_by_default_before_auth(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("CUADRAO_BETA_INVITES_ENABLED", raising=False)
    response = client.get("/api/v1/invites/access")
    assert response.status_code == 404
    assert response.json()["code"] == "invites_unavailable"


def test_invites_surface_stays_off_in_memory_mode(monkeypatch, alice):  # noqa: F811
    monkeypatch.setenv("CUADRAO_BETA_INVITES_ENABLED", "true")
    response = alice.get("/invites/access")
    assert response.json()["code"] == "invites_unavailable"
    assert response.status_code == 404


@pytest.fixture
def beta_http_store(client, identities, monkeypatch) -> Iterator[ConnectionPool]:  # noqa: F811
    if not DSN:
        pytest.skip("Disposable PostgreSQL required")
    monkeypatch.setenv("CUADRAO_BETA_INVITES_ENABLED", "true")
    ids = [identities[token]["id"] for token in (ALICE, BOB)]
    with ConnectionPool(DSN, min_size=1, max_size=4, open=True) as pool:
        with pool.connection() as c:
            for uid in ids:
                c.execute(
                    "insert into auth.users(id,email,is_anonymous) values(%s,%s,false)",
                    (uid, f"api-{uid}@example.test"),
                )
        surface.configure_invites_store(
            PostgresInviteStore(
                pool,
                settings=InviteSettings(
                    founder_user_id=ids[0], waitlist_url="https://cuadrao.ai/waitlist"
                ),
            )
        )
        try:
            yield pool
        finally:
            surface.configure_invites_store(None)
            with pool.connection() as c, c.transaction():
                c.execute(
                    "delete from public.invite_referrals where beta_invitation_id in"
                    " (select id from public.beta_invitations where created_by=any(%s::uuid[]))"
                    " or acceptor_user_id=any(%s::uuid[])",
                    (ids, ids),
                )
                c.execute(
                    "delete from public.beta_invitations where created_by=any(%s::uuid[])",
                    (ids,),
                )
                c.execute("delete from auth.users where id=any(%s::uuid[])", (ids,))


def test_beta_invite_routes_over_postgres(client, alice, bob, beta_http_store):  # noqa: F811
    assert bob.write("/invites", {}).status_code == 201
    network = alice.get("/invites/network")
    assert network.status_code == 200
    assert set(network.json()) == {"beta", "group_links"}
    missing_key = client.post(
        "/api/v1/invites", json={}, headers={"Authorization": f"Bearer {BOB}"}
    )
    assert missing_key.status_code == 400
    assert missing_key.json()["code"] == "idempotency_key_required"
    key = str(uuid4())
    first = alice.write("/invites", {}, key=key)
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["quota"] == {"limit": 10, "used": 1, "remaining": 9}
    replay = alice.write("/invites", {}, key=key).json()["invitation"]
    assert replay["replayed"] and replay["token"] is None
    group = {
        "source_label": "  Chat  ",
        "cap": 1,
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
    }
    refused = bob.write("/invites/group-links", group)
    assert refused.status_code == 403 and refused.json()["code"] == "founder_required"
    assert (
        alice.write("/invites/group-links", group | {"source_label": "  "}).status_code
        == 422
    )
    link = alice.write("/invites/group-links", group)
    assert link.status_code == 201, link.text
    assert link.json()["invitation"]["source_label"] == "Chat"
    preview = bob.write("/invites/preview", {"code": link.json()["invitation"]["code"]})
    assert preview.json() == {
        "kind": "group_link",
        "available": True,
        "expires_at": preview.json()["expires_at"],
    }
    # Bob is not admitted yet, so the group link admits him.
    redeemed = bob.write("/invites/redeem", {"token": link.json()["invitation"]["token"]})
    assert redeemed.status_code == 200 and redeemed.json()["outcome"] == "admitted"
    # Without the founder role Alice is not admitted, so the full link
    # sends her to the waitlist and says so.
    surface.configure_invites_store(
        PostgresInviteStore(
            beta_http_store,
            settings=InviteSettings(waitlist_url="https://cuadrao.ai/waitlist"),
        )
    )
    access = alice.get("/invites/access")
    assert access.json()["admitted"] is True  # gate is off: today's behavior
    full = alice.write("/invites/redeem", {"code": link.json()["invitation"]["code"]})
    assert full.status_code == 409 and full.json()["code"] == "group_link_full"
    assert full.json()["context"] == {"waitlist_url": "https://cuadrao.ai/waitlist"}
    sent = alice.get("/invites").json()
    assert [i["state"] for i in sent["invitations"]] == ["pending"]
    numbers = alice.get("/invites/network")
    assert numbers.status_code == 403


def test_beta_code_paths_refuse_when_secret_is_removed(
    alice,  # noqa: F811
    bob,  # noqa: F811
    beta_http_store,
    monkeypatch,
):
    created = alice.write("/invites", {})
    assert created.status_code == 201
    invitation = created.json()["invitation"]
    monkeypatch.delenv("CUADRAO_INVITE_CODE_SECRET")
    for response in (
        alice.write("/invites", {}),
        bob.write("/invites/preview", {"code": invitation["code"]}),
        bob.write("/invites/redeem", {"code": invitation["code"]}),
    ):
        assert response.status_code == 503
        assert response.json()["code"] == "invite_codes_unavailable"
    preview = bob.write("/invites/preview", {"token": invitation["token"]})
    assert preview.status_code == 200 and preview.json()["available"] is True
