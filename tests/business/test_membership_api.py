from smtplib import (
    SMTPAuthenticationError,
    SMTPDataError,
    SMTPRecipientsRefused,
    SMTPSenderRefused,
    SMTPServerDisconnected,
)
from uuid import uuid4

import pytest
from argus.api.business_spaces import business_access
from argus.domain.business.receipt_consent import SCOPE_VERSION
from fastapi.testclient import TestClient

from tests.business import test_business_api as api_fixtures
from tests.business.conftest import ALICE
from tests.business.test_business_api import Owner

bob = api_fixtures.bob


@pytest.fixture(autouse=True)
def invitations_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_EMAIL_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_APP_ORIGIN", "https://app.example.test")
    monkeypatch.setattr(
        "argus.domain.business.invite_email.send_resend_email",
        lambda **message: "fake-receipt",
    )


@pytest.fixture
def alice(biz: TestClient, identities) -> Owner:
    owner = Owner(biz, ALICE, identities[ALICE]["id"])
    assert owner.start({"name": "Colmado"}).status_code == 201
    return owner


def join(alice, bob, role):
    store = business_access()
    store.confirm(bob.person, "member@example.test")
    response = alice.post("/access", {"email": "member@example.test", "role": role})
    assert response.status_code == 201, response.text
    invite = response.json()["invites"][0]
    assert all(
        s["space_id"] != alice.scope().owner.space_id
        for s in bob.get("/spaces").json()["spaces"]
    )
    accepted = bob.post(
        f"/invitations/{invite['id']}/accept", {"space_id": alice.scope().owner.space_id}
    )
    assert accepted.status_code == 200, accepted.text
    return accepted.json()["grant_id"]


@pytest.mark.parametrize("role", ["owner", "admin", "editor", "viewer"])
def test_roles_require_explicit_recipient_acceptance(alice, bob, role):
    grant = join(alice, bob, role)
    selected = {**bob.auth, "X-Business-Grant": grant}
    listing = next(
        s for s in bob.get("/spaces").json()["spaces"] if s["grant_id"] == grant
    )
    assert listing["business_role"] == role
    assert listing["role"] == ("owner" if role == "owner" else "accountant")
    assert (
        bob.client.get("/api/v1/business/space", headers=selected).json()["id"]
        == alice.scope().owner.space_id
    )
    manage = bob.client.get("/api/v1/business/access", headers=selected)
    assert manage.status_code == (200 if role in ("owner", "admin") else 403)
    raw = bob.client.get(f"/api/v1/business/receipts/{uuid4()}/source", headers=selected)
    assert raw.status_code == (403 if role == "viewer" else 404)


def test_coowner_selected_space_never_changes_default_business(alice, bob):
    grant = join(alice, bob, "owner")
    assert bob.start({"name": "Otro"}).status_code in (200, 201)
    default_name = bob.get("/space").json()["name"]
    default = bob.get("/space").json()["id"]
    selected = {**bob.auth, "X-Business-Grant": grant}
    first = alice.scope().owner.space_id
    assert first != default
    assert (
        bob.client.get("/api/v1/business/space", headers=selected).json()["id"] == first
    )
    renamed = bob.client.patch(
        "/api/v1/business/space/name",
        headers=selected,
        json={"space_id": first, "name": "Nombre compartido"},
    )
    assert renamed.status_code == 200, renamed.text
    assert alice.get("/space").json()["name"] == "Nombre compartido"
    assert bob.get("/space").json()["name"] == default_name


def test_batch_partial_send_retries_only_unsent(alice, monkeypatch):
    sent = []

    def send(**kwargs):
        email = kwargs["invite"].email
        sent.append(email)
        if email == "second@example.test" and sent.count(email) == 1:
            raise SMTPDataError(550, b"synthetic transport refusal")
        return "synthetic-id"

    monkeypatch.setattr("argus.api.business_invite_delivery.send_invite_email", send)
    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_APP_ORIGIN", "https://app.example.test")
    body = {
        "recipients": [
            {"email": f"{name}@example.test", "role": "viewer", "command_key": name}
            for name in ("first", "second")
        ]
    }
    first = alice.post("/access/invitations", body)
    assert first.status_code == 200, first.text
    assert [r["delivery"] for r in first.json()["results"]] == ["accepted", "failed"]
    second = alice.post("/access/invitations", body)
    assert second.status_code == 200, second.text
    assert [r["delivery"] for r in second.json()["results"]] == ["accepted", "accepted"]
    assert sent == ["first@example.test", "second@example.test", "second@example.test"]
    invitation = second.json()["results"][0]["invite_id"]
    assert (
        alice.client.delete(
            f"/api/v1/business/access/invites/{invitation}", headers=alice.auth
        ).status_code
        == 204
    )
    stale = alice.post("/access/invitations", body)
    assert stale.json()["results"][0]["state"] == "revoked"
    assert len(sent) == 3


def test_viewer_reads_receipt_metadata_but_cannot_download_original(
    alice, bob, monkeypatch
):
    from argus.api.documents import documents_service

    receipt = alice.upload(consent=False).json()["id"]
    grant = join(alice, bob, "viewer")
    selected = {**bob.auth, "X-Business-Grant": grant}
    metadata = bob.client.get(f"/api/v1/business/receipts/{receipt}", headers=selected)
    assert metadata.status_code == 200, metadata.text
    assert "source_url" not in metadata.json() and "download_url" not in metadata.json()
    objects = documents_service().store.objects
    monkeypatch.setattr(
        objects,
        "get",
        lambda *args: pytest.fail("Viewer reached original object storage"),
    )
    original = bob.client.get(
        f"/api/v1/business/receipts/{receipt}/source", headers=selected
    )
    assert original.status_code == 403


@pytest.mark.parametrize(
    "role,can_change", [("admin", True), ("editor", False), ("viewer", False)]
)
def test_reading_controls_and_writes_follow_selected_grant(
    alice, bob, role, can_change, faker
):
    selected = {**bob.auth, "X-Business-Grant": join(alice, bob, role)}
    workspace = bob.client.get("/api/v1/business/workspace", headers=selected)
    assert workspace.status_code == 200, workspace.text
    setting = workspace.json()["receipt_reading"]
    assert setting["can_change"] is can_change

    for enabled in (True, False):
        result = bob.client.post(
            "/api/v1/business/receipt-reading",
            headers={**selected, "Idempotency-Key": faker.uuid4()},
            json={
                "enabled": enabled,
                "scope_version": setting["scope_version"],
                "disclosure_token": setting["disclosure_token"],
            },
        )
        assert result.status_code == (200 if can_change else 403), result.text
        if can_change:
            assert result.json()["enabled"] is enabled
        else:
            assert result.json()["code"] == "business_permission_denied"
        assert alice.reading_status()["enabled"] is (can_change and enabled)


def test_new_admin_grant_does_not_reactivate_its_predecessors_consent(alice, bob, faker):
    grant = join(alice, bob, "admin")
    headers = {**bob.auth, "X-Business-Grant": grant}
    setting = alice.reading_status()
    body = {
        "enabled": True,
        "scope_version": setting["scope_version"],
        "disclosure_token": setting["disclosure_token"],
    }
    first = bob.client.post(
        "/api/v1/business/receipt-reading",
        json=body,
        headers={**headers, "Idempotency-Key": faker.uuid4()},
    )
    assert first.status_code == 200, first.text
    removed = alice.client.delete(
        f"/api/v1/business/access/grants/{grant}", headers=alice.auth
    )
    assert removed.status_code == 204, removed.text
    replacement = join(alice, bob, "admin")
    assert replacement != grant
    assert not alice.reading_status()["enabled"]
    fresh = bob.client.post(
        "/api/v1/business/receipt-reading",
        json=body,
        headers={
            **bob.auth,
            "X-Business-Grant": replacement,
            "Idempotency-Key": faker.uuid4(),
        },
    )
    assert fresh.status_code == 200, fresh.text
    assert (
        fresh.json()["enabled"]
        and fresh.json()["consent_id"] != first.json()["consent_id"]
    )


def test_coowner_reading_consent_is_explicit_and_stops_with_role_loss(alice, bob):
    grant = join(alice, bob, "owner")
    selected = {**bob.auth, "X-Business-Grant": grant}
    workspace = bob.client.get("/api/v1/business/workspace", headers=selected)
    assert workspace.status_code == 200, workspace.text
    before = workspace.json()["receipt_reading"]
    assert before["can_change"] and not before["enabled"]
    body = {
        "enabled": True,
        "scope_version": SCOPE_VERSION,
        "disclosure_token": before["disclosure_token"],
    }
    changed = bob.client.post(
        "/api/v1/business/receipt-reading",
        headers={**selected, "Idempotency-Key": "coowner-reading"},
        json=body,
    )
    assert changed.status_code == 200 and changed.json()["enabled"], changed.text
    assert alice.reading_status()["enabled"]
    demoted = alice.client.patch(
        f"/api/v1/business/access/grants/{grant}",
        headers=alice.auth,
        json={"role": "editor"},
    )
    assert demoted.status_code == 200
    assert not alice.reading_status()["enabled"]
    replay = bob.client.post(
        "/api/v1/business/receipt-reading",
        headers={**selected, "Idempotency-Key": "coowner-reading"},
        json=body,
    )
    assert replay.status_code == 403
    promotion = alice.client.patch(
        f"/api/v1/business/access/grants/{grant}",
        headers=alice.auth,
        json={"role": "admin"},
    )
    assert promotion.status_code == 200, promotion.text
    assert promotion.json()["invites"] == []
    assert not alice.reading_status()["enabled"]


@pytest.mark.parametrize("current,requested", [("editor", "admin"), ("viewer", "owner")])
def test_admin_changes_an_existing_members_role_immediately(
    alice, bob, faker, current, requested
):
    admin = join(alice, bob, "admin")
    space = alice.scope().owner.space_id
    store = business_access()
    recipient, email = faker.uuid4(), faker.email()
    store.confirm(recipient, email)
    _, listing = store.give(space, alice.person, email, current)
    grant = store.accept_invite(recipient, space, listing.invites[0].id)
    headers = {**bob.auth, "X-Business-Grant": admin}
    changed = bob.client.patch(
        f"/api/v1/business/access/grants/{grant}",
        headers=headers,
        json={"role": requested},
    )
    assert changed.status_code == 200, changed.text
    reread = bob.client.get("/api/v1/business/access", headers=headers)
    for response in (changed, reread):
        assert (
            next(
                g["business_role"] for g in response.json()["grants"] if g["id"] == grant
            )
            == requested
        )
        assert response.json()["invites"] == []
    assert store.invitations_for(recipient) == ()


@pytest.mark.parametrize("requested", ["editor", "admin", "owner"])
def test_inviting_a_member_keeps_the_grant_and_returns_already_member(
    alice, bob, requested
):
    grant = join(alice, bob, "editor")
    recipient = {
        "email": "member@example.test",
        "role": requested,
        "command_key": "again",
    }
    for _ in range(2):
        reply = alice.post("/access/invitations", {"recipients": [recipient]})
        [result] = reply.json()["results"]
        assert result["state"] == "already_member"
        assert result["invite_id"] is None and result["delivery"] is None
    assert business_access().granted(bob.person, grant).business_role == "editor"
    assert alice.get("/access").json()["invites"] == []


def test_replaying_an_older_invitation_does_not_send_to_a_live_member(
    alice, bob, monkeypatch
):
    store = business_access()
    email = "member@example.test"
    store.confirm(bob.person, email)
    _, listing = store.give(
        alice.scope().owner.space_id, alice.person, email, "admin", "older"
    )
    # A stored invitation can coexist with access granted before this release.
    grant = store._insert_grant(alice.scope().owner.space_id, bob.person, alice.person)
    monkeypatch.setattr(
        "argus.api.business_invite_delivery.deliver_invite",
        lambda *args: pytest.fail("repeat invitation attempted delivery"),
    )
    reply = alice.post("/access", {"email": email, "role": "admin"})
    assert reply.status_code == 200, reply.text
    assert [i["id"] for i in reply.json()["invites"]] == [listing.invites[0].id]
    repeated = alice.post(
        "/access/invitations",
        {"recipients": [{"email": email, "role": "admin", "command_key": "older"}]},
    )
    [result] = repeated.json()["results"]
    assert (result["state"], result["invite_id"], result["delivery"]) == (
        "already_member",
        None,
        None,
    )
    assert store.granted(bob.person, grant["id"]).business_role == "editor"


@pytest.mark.parametrize("role", ["editor", "viewer"])
@pytest.mark.parametrize("path", ["/space", "/space/name"])
def test_name_routes_refuse_live_non_managers_but_hide_foreign_scope(
    alice, bob, role, path
):
    grant = join(alice, bob, role)
    headers = {**bob.auth, "X-Business-Grant": grant}
    body = {"name": "Changed"}
    if path.endswith("/name"):
        body["space_id"] = alice.scope().owner.space_id
    refused = bob.client.patch("/api/v1/business" + path, json=body, headers=headers)
    assert refused.status_code == 403
    assert refused.json()["code"] == "business_permission_denied"
    if path.endswith("/name"):
        body["space_id"] = str(uuid4())
        missing = bob.client.patch("/api/v1/business" + path, json=body, headers=headers)
        assert missing.status_code == 404
        assert missing.json()["code"] == "business_space_missing"
    assert alice.get("/space").json()["name"] == "Colmado"


@pytest.mark.parametrize("state", ["owner", "viewer", "revoked"])
def test_default_business_bootstrap_rechecks_live_membership(alice, bob, state):
    from copy import deepcopy

    from argus.api.business_spaces import business_spaces

    access = business_access()
    spaces = business_spaces()
    space = alice.scope().owner.space_id
    join(alice, bob, "owner")
    owner = next(
        g.id
        for g in access.list(space, bob.person).grants
        if g.grantee_id == alice.person
    )
    if state == "revoked":
        access.revoke_grant(space, bob.person, owner)
    elif state == "viewer":
        access.change_role(space, bob.person, owner, state)
    before = deepcopy((spaces._spaces, access._grants, access.ledger))
    replay = alice.start({"name": "Do not replace", "country": "DO"})
    assert (spaces._spaces, access._grants, access.ledger) == before
    if state == "revoked":
        assert replay.status_code == 404
        assert replay.json()["code"] == "business_record_not_found"
        assert "id" not in replay.json() and "name" not in replay.json()
        assert access.capabilities(space, alice.person) == ()
    else:
        assert replay.status_code == 200
        assert replay.json()["id"] == space
        assert replay.json()["name"] == "Colmado"
        assert access.granted(alice.person, owner).business_role == state


def test_waiting_invitation_email_replays_uncertain_and_can_be_revoked(alice, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    waiting, release = Event(), Event()
    sent = []

    def send(**kwargs):
        sent.append(kwargs["invite"].id)
        waiting.set()
        assert release.wait(10)
        return "synthetic-id"

    monkeypatch.setattr("argus.api.business_invite_delivery.send_invite_email", send)
    body = {
        "recipients": [
            {"email": "waiting@example.test", "role": "viewer", "command_key": "waiting"}
        ]
    }
    with ThreadPoolExecutor(max_workers=2) as threads:
        first = threads.submit(alice.post, "/access/invitations", body)
        try:
            assert waiting.wait(5)
            replay = threads.submit(alice.post, "/access/invitations", body)
            answer = replay.result(timeout=2)
            assert answer.status_code == 200
            [result] = answer.json()["results"]
            assert result["delivery"] == "uncertain"
            revoked = threads.submit(
                alice.client.delete,
                f"/api/v1/business/access/invites/{result['invite_id']}",
                headers=alice.auth,
            )
            assert revoked.result(timeout=2).status_code == 204
        finally:
            release.set()
        assert first.result(timeout=5).status_code == 200
    assert len(sent) == 1
    assert alice.post("/access/invitations", body).json()["results"][0]["state"] == "revoked"


def test_slow_invitation_outcome_does_not_replace_a_resend(alice, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timedelta, timezone
    from threading import Event

    waiting, release = Event(), Event()
    sent = []
    now = datetime.now(timezone.utc)
    store = business_access()
    monkeypatch.setattr(store, "_now", lambda: now)

    def send(**kwargs):
        sent.append(kwargs["send_number"])
        if kwargs["send_number"] == 1:
            waiting.set()
            assert release.wait(10)
            raise SMTPDataError(550, b"synthetic transport refusal")
        return "synthetic-id"

    monkeypatch.setattr("argus.api.business_invite_delivery.send_invite_email", send)
    body = {
        "recipients": [
            {"email": "slow@example.test", "role": "viewer", "command_key": "slow"}
        ]
    }
    with ThreadPoolExecutor(max_workers=2) as threads:
        first = threads.submit(alice.post, "/access/invitations", body)
        try:
            assert waiting.wait(5)
            listing = threads.submit(alice.get, "/access").result(timeout=2)
            [invite] = listing.json()["invites"]
            now += timedelta(seconds=61)
            resend = threads.submit(alice.post, f"/access/invites/{invite['id']}/resend")
            assert resend.result(timeout=2).json()["invite_delivery"] == "accepted"
        finally:
            release.set()
        assert first.result(timeout=5).status_code == 200
    result = alice.post("/access/invitations", body).json()["results"][0]
    assert result["delivery"] == "accepted"
    assert sent == [1, 2]



@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (SMTPAuthenticationError(535, b"synthetic"), "failed"),
        (SMTPDataError(550, b"synthetic"), "failed"),
        (SMTPRecipientsRefused({"recipient@example.test": (550, b"synthetic")}), "failed"),
        (SMTPSenderRefused(550, b"synthetic", "sender@example.test"), "failed"),
        (ValueError("synthetic"), "failed"),
        (LookupError("synthetic"), "failed"),
        (SMTPServerDisconnected("synthetic"), "uncertain"),
        (TimeoutError("synthetic"), "uncertain"),
    ],
)
def test_invitation_delivery_preserves_transport_outcomes(alice, monkeypatch, error, expected):
    def send(**kwargs):
        raise error

    monkeypatch.setattr("argus.api.business_invite_delivery.send_invite_email", send)
    response = alice.post("/access/invitations", {
        "recipients": [
            {"email": "outcome@example.test", "role": "viewer", "command_key": "outcome"}
        ]
    })
    assert response.status_code == 200
    assert response.json()["results"][0]["delivery"] == expected
    state = business_access().invitation_command(alice.scope().owner.space_id, alice.person, "outcome")
    assert state["delivery"] == expected


@pytest.mark.parametrize("missing", ["owner", "business"])
def test_missing_invitation_labels_save_failed_without_sending(alice, monkeypatch, missing):
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import Mock

    from argus.api import business_invite_delivery

    store = business_access()
    space = alice.scope().owner.space_id
    _, listing = store.give(space, alice.person, "missing@example.test", "viewer", "missing")
    [invite] = listing.invites
    if missing == "owner":
        listing = replace(listing, grants=())
    else:
        monkeypatch.setattr(business_invite_delivery, "business_spaces", lambda: None)
    send = Mock()
    monkeypatch.setattr(business_invite_delivery, "send_invite_email", send)
    assert business_invite_delivery.deliver_invite(
        SimpleNamespace(), listing, invite, space, alice.person
    ) == "failed"
    assert store.invitation_command(space, alice.person, "missing")["delivery"] == "failed"
    send.assert_not_called()


def test_invitation_label_lookup_error_preserves_uncertain_claim(alice, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from argus.api import business_invite_delivery

    store = business_access()
    space = alice.scope().owner.space_id
    _, listing = store.give(space, alice.person, "lookup@example.test", "viewer", "lookup")
    [invite] = listing.invites

    def unavailable():
        raise RuntimeError("synthetic label read failure")

    monkeypatch.setattr(business_invite_delivery, "business_spaces", unavailable)
    send = Mock()
    monkeypatch.setattr(business_invite_delivery, "send_invite_email", send)
    assert business_invite_delivery.deliver_invite(
        SimpleNamespace(), listing, invite, space, alice.person
    ) == "uncertain"
    assert store.invitation_command(space, alice.person, "lookup")["delivery"] == "uncertain"
    send.assert_not_called()
