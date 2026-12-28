"""An accountant works inside a client's Business through one of their own
grants, named per request; the server takes the Business from the grant,
never from the client. Owner-only routes stay the owner's; approve never
leaves the owner; a dead grant stops at once; the one-time access line is
remembered per grant, server side."""

from __future__ import annotations

from uuid import uuid4

import pytest
from argus.api.business_spaces import business_access

from tests.business.receipt_stub import ReceiptStub
from tests.business.test_business_api import (  # noqa: F401
    ALICE,
    BASE,
    BOB,
    RECEIPT,
    Owner,
    alice,
    bob,
)
from tests.business.test_business_email_api import runtime  # noqa: F401
from tests.business.test_business_whatsapp import wa_biz  # noqa: F401
from tests.ingestion.test_whatsapp_api import UNSHOWN_LINK, link_body
from tests.ingestion.whatsapp_link_support import SYNTHETIC_TAX_ID

GRANT = "X-Business-Grant"
OTHER_RECEIPT = RECEIPT[:-8] + bytes(8)
THIRD_RECEIPT = RECEIPT[:-8] + b"\x01" * 8


@pytest.fixture(autouse=True)
def invitations_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_EMAIL_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_APP_ORIGIN", "https://app.example.test")
    monkeypatch.setattr(
        "argus.domain.business.invite_email.send_resend_email",
        lambda **message: "fake-receipt",
    )


def get_as(owner: Owner, path: str, grant: str | None, **params: str):  # noqa: ANN201
    headers = {**owner.auth, **({GRANT: grant} if grant else {})}
    return owner.client.get(BASE + path, params=params, headers=headers)


def _grant(alice: Owner, bob: Owner) -> str:  # noqa: F811
    """Bob holds read and prepare on Alice's Business; the grant id as listed."""

    store = business_access()
    assert store is not None
    renamed = alice.client.patch(
        BASE + "/space", json={"name": "Ferretería Prueba"}, headers=alice.auth
    )
    assert renamed.status_code == 200, renamed.text
    store.confirm(bob.person, "bob@example.test")
    given = alice.post("/access", {"email": "bob@example.test"})
    assert given.status_code == 201, given.text
    invite = given.json()["invites"][0]
    store.accept_invite(bob.person, alice.scope().owner.space_id, invite["id"])
    [grant] = [g for g in alice.get("/access").json()["grants"] if not g["owner"]]
    return grant["id"]


def _listed(owner: Owner) -> list[dict]:
    answer = owner.get("/spaces")
    assert answer.status_code == 200, answer.text
    assert answer.headers["cache-control"] == "no-store"
    return answer.json()["spaces"]


def test_the_listing_names_every_business_the_caller_may_enter_own_first(
    alice: Owner,  # noqa: F811
    bob: Owner,  # noqa: F811
) -> None:
    own_only = _listed(bob)
    assert [(s["role"], s["access_seen"]) for s in own_only] == [("owner", True)]
    grant = _grant(alice, bob)
    spaces = _listed(bob)
    assert [(s["role"], s["capabilities"], s["access_seen"]) for s in spaces] == [
        ("owner", ["read", "prepare", "approve"], True),
        ("accountant", ["read", "prepare"], False),
    ]
    assert spaces[1]["grant_id"] == grant
    assert spaces[1]["space_id"] == alice.scope().owner.space_id
    assert spaces[1]["name"] == alice.get("/space").json()["name"]
    # Alice's own listing never shows Bob's grant.
    assert [s["role"] for s in _listed(alice)] == ["owner"]


def test_the_one_time_line_is_remembered_per_grant_and_never_for_the_own_business(
    alice: Owner,  # noqa: F811
    bob: Owner,  # noqa: F811
) -> None:
    grant = _grant(alice, bob)
    assert _listed(bob)[1]["access_seen"] is False
    assert bob.post(f"/spaces/{grant}/seen").status_code == 204
    assert _listed(bob)[1]["access_seen"] is True
    assert bob.post(f"/spaces/{grant}/seen").status_code == 204
    # A grant that is not Bob's, or nobody's, changes nothing and reveals nothing.
    own = _listed(alice)[0]["grant_id"]
    assert bob.post(f"/spaces/{own}/seen").status_code == 204
    assert bob.post(f"/spaces/{uuid4()}/seen").status_code == 204
    assert _listed(alice)[0]["access_seen"] is True
    # Revoked and granted again: a new grant, the line shows again.
    gone = alice.client.delete(
        f"/api/v1/business/access/grants/{grant}", headers=alice.auth
    )
    assert gone.status_code == 204
    again = _grant(alice, bob)
    assert again != grant
    assert _listed(bob)[1]["access_seen"] is False


def test_with_the_chosen_grant_the_accountant_reads_and_prepares_the_clients_business_only(
    alice: Owner,  # noqa: F811
    bob: Owner,  # noqa: F811
    stub: ReceiptStub,
) -> None:
    grant = _grant(alice, bob)
    uploaded = alice.upload(consent=False)
    assert uploaded.status_code == 200, uploaded.text
    receipt_id = uploaded.json()["id"]
    bob_own = bob.upload(consent=False, content=OTHER_RECEIPT)
    assert bob_own.status_code == 200, bob_own.text
    headers = {GRANT: grant}
    # Alice's receipts, not Bob's own.
    listed = get_as(bob, "/receipts", grant, view="all")
    assert listed.status_code == 200, listed.text
    ids = [r["id"] for r in listed.json()["items"]]
    assert receipt_id in ids and bob_own.json()["id"] not in ids
    detail = get_as(bob, f"/receipts/{receipt_id}", grant)
    assert detail.status_code == 200, detail.text
    assert set(detail.json()["record_context"]["capabilities"]) == {"read", "prepare"}
    alice.resolve_receipt(
        receipt_id, detail.json()["version"], merchant="Ferretería Luna"
    )
    # An upload needs prepare permission; approval stays with the owner.
    reviewed = _grantee_upload(bob, grant, OTHER_RECEIPT)
    assert reviewed.status_code == 200, reviewed.text
    refused = bob.post(
        f"/receipts/{receipt_id}/confirm",
        {"version": detail.json()["version"]},
        key=str(uuid4()),
        **headers,
    )
    assert (refused.status_code, refused.json()["code"]) == (
        403,
        "business_permission_denied",
    )
    # Preparing needs a separate prior reading consent, even with Editor access.
    assert (
        bob.post(
            f"/receipts/{receipt_id}/prepare",
            key=str(uuid4()),
            **{**headers, "X-Extraction-Consent": "true"},
        ).status_code
        == 409
    )
    # A grantee's consent header is ignored: the owner's setting is off, so the
    # receipt is saved unread and the provider is never called.
    uploaded_with_consent = _grantee_upload(bob, grant, OTHER_RECEIPT)
    assert uploaded_with_consent.status_code == 200, uploaded_with_consent.text
    assert uploaded_with_consent.json()["status"] == "saved"
    assert stub.calls == []


def _grantee_upload(bob: Owner, grant: str, content: bytes):  # noqa: F811, ANN202
    return bob.client.post(
        "/api/v1/business/receipts",
        content=content,
        headers={
            **bob.auth,
            GRANT: grant,
            "Content-Type": "image/png",
            "Idempotency-Key": str(uuid4()),
            "X-Extraction-Consent": "true",
        },
    )


def test_a_grantees_upload_follows_the_owners_reading_setting(
    alice: Owner,  # noqa: F811
    bob: Owner,  # noqa: F811
    stub: ReceiptStub,
) -> None:
    grant = _grant(alice, bob)
    assert alice.reading(True).status_code == 200
    uploaded = _grantee_upload(bob, grant, OTHER_RECEIPT)
    assert uploaded.status_code == 200, uploaded.text
    receipt_id = uploaded.json()["id"]
    assert uploaded.json()["status"] == "queued"
    assert stub.calls == [receipt_id]
    assert alice.detail(receipt_id)["status"] == "review_ready"
    assert alice.reading(False).status_code == 200
    unread = _grantee_upload(bob, grant, THIRD_RECEIPT)
    assert unread.status_code == 200, unread.text
    assert unread.json()["status"] == "saved"
    assert stub.calls == [receipt_id]


def test_owner_only_routes_refuse_a_grantee_and_a_dead_or_foreign_grant_stops_everything(
    alice: Owner,  # noqa: F811
    bob: Owner,  # noqa: F811
) -> None:
    grant = _grant(alice, bob)
    headers = {GRANT: grant}
    assert get_as(bob, "/access", grant).status_code == 403
    assert bob.post("/access", {"email": "x@example.test"}, **headers).status_code == 403
    assert (
        bob.post(
            "/accounts",
            {"nickname": "Caja", "type": "cash", "currency": "DOP"},
            key=str(uuid4()),
            **headers,
        ).status_code
        == 403
    )
    expense = {
        "account_id": str(uuid4()),
        "amount": "125.00",
        "occurred_on": "2026-10-06",
        "merchant": "Colmado",
        "category_id": None,
    }
    assert bob.post("/expenses", expense, key=str(uuid4()), **headers).status_code == 403
    # Reads through the grant work; the own Business is untouched by the header.
    period = {"from": "2026-10-01", "to": "2026-10-31"}
    assert get_as(bob, "/overview", grant, **period).status_code == 200
    assert get_as(bob, "/workspace", grant).status_code == 200
    # A grant that is Alice's own, a random id, or Bob's grant once revoked: 403, nothing revealed.
    own = _listed(alice)[0]["grant_id"]
    for bad in (own, str(uuid4()), "not-a-grant"):
        refused = get_as(bob, "/receipts", bad)
        assert (refused.status_code, refused.json()["code"]) == (
            403,
            "business_grant_not_live",
        ), bad
    gone = alice.client.delete(
        f"/api/v1/business/access/grants/{grant}", headers=alice.auth
    )
    assert gone.status_code == 204
    for path in ("/receipts", "/overview", "/workspace", "/expenses", "/updates"):
        refused = get_as(bob, path, grant, **period)
        assert (refused.status_code, refused.json()["code"]) == (
            403,
            "business_grant_not_live",
        ), path
    # Without the header Bob is back in his own Business.
    assert bob.get("/receipts").status_code == 200


def test_a_record_of_another_business_is_missing_not_forbidden(
    alice: Owner,  # noqa: F811
    bob: Owner,  # noqa: F811
) -> None:
    grant = _grant(alice, bob)
    own = bob.upload(consent=False, content=OTHER_RECEIPT)
    assert own.status_code == 200, own.text
    # Bob's own receipt, asked for through Alice's grant: not in that Business.
    answer = get_as(bob, f"/receipts/{own.json()['id']}", grant)
    assert answer.status_code == 404
    # Alice's receipt, asked for with no header (Bob's own Business): not there either.
    theirs = alice.upload(consent=False)
    assert bob.get(f"/receipts/{theirs.json()['id']}").status_code == 404


def test_the_own_business_routes_and_the_owner_channels_refuse_a_chosen_grant(
    alice: Owner,  # noqa: F811
    bob: Owner,  # noqa: F811
    runtime,  # noqa: ANN001, F811
) -> None:
    """The own space's name and the receiving address are the owner's: under a
    client grant the space routes, the address writes and the senders list
    refuse; the address itself is view-only."""

    grant = _grant(alice, bob)
    headers = {GRANT: grant}
    selected = get_as(bob, "/space", grant)
    assert selected.status_code == 200
    assert selected.json()["id"] == alice.get("/space").json()["id"]
    renamed = bob.client.patch(
        BASE + "/space", json={"name": "Otro nombre"}, headers={**bob.auth, **headers}
    )
    assert (renamed.status_code, renamed.json()["code"]) == (
        403,
        "business_permission_denied",
    )
    # Without the header Bob's own space is his to read and rename.
    assert bob.get("/space").status_code == 200
    # The email address: seen, never created or stopped, by a grantee.
    assert get_as(bob, "/email", grant).status_code == alice.get("/email").status_code
    created = bob.post("/email", key=str(uuid4()), **headers)
    assert (created.status_code, created.json()["code"]) == (
        403,
        "business_permission_denied",
    )
    stopped = bob.client.delete(BASE + "/email", headers={**bob.auth, **headers})
    assert (stopped.status_code, stopped.json()["code"]) == (
        403,
        "business_permission_denied",
    )
    listed = get_as(bob, "/email/senders", grant)
    assert (listed.status_code, listed.json()["code"]) == (
        403,
        "business_permission_denied",
    )
    posted = bob.post(
        "/email/senders",
        {"kind": "address", "value": "caja@tienda.test", "status": "authorized"},
        **headers,
    )
    assert (posted.status_code, posted.json()["code"]) == (
        403,
        "business_permission_denied",
    )
    removed = bob.client.delete(
        BASE + f"/email/senders/{uuid4()}",
        headers={**bob.auth, **headers},
    )
    assert (removed.status_code, removed.json()["code"]) == (
        403,
        "business_permission_denied",
    )
    changed = bob.post("/email/address", {"alias": "otroalias"}, **headers)
    assert (changed.status_code, changed.json()["code"]) == (
        403,
        "business_permission_denied",
    )
    for path in ("/email/availability", "/email/suggestion"):
        refused = get_as(bob, path, grant, alias="ferreterianunez", name="Ferreteria")
        assert (refused.status_code, refused.json()["code"]) == (
            403,
            "business_permission_denied",
        ), path


@pytest.mark.parametrize(
    ("role", "rnc", "reading", "expected"),
    [
        pytest.param("viewer", True, True, False, id="lector-only"),
        pytest.param("editor", True, True, True, id="eligible-editor"),
        pytest.param("editor", False, True, False, id="missing-rnc"),
        pytest.param("editor", True, False, False, id="reading-off"),
    ],
)
def test_whatsapp_linking_uses_all_current_businesses(
    wa_biz, identities, monkeypatch, role, rnc, reading, expected  # noqa: F811
) -> None:
    from argus.api import whatsapp

    client, _ = wa_biz
    owner = Owner(client, ALICE, identities[ALICE]["id"])
    editor = Owner(client, BOB, identities[BOB]["id"])
    assert owner.start().status_code == 201
    grant = _grant(owner, editor)
    business_access().change_role(owner.scope().owner.space_id, owner.person, grant, role)
    monkeypatch.setattr(whatsapp, "_memory_tax_id", lambda _space: SYNTHETIC_TAX_ID if rnc else None)
    if reading:
        assert owner.reading(True).status_code == 200
    answer = client.post(
        "/api/v1/whatsapp/link-codes",
        headers=editor.auth,
        json=link_body(client, editor.auth) if expected else UNSHOWN_LINK,
    )
    status = client.get("/api/v1/whatsapp/link", headers=editor.auth)
    if expected:
        assert answer.status_code == 201, answer.text
        assert answer.json()["qr_data_url"].startswith("data:image/png;base64,")
        assert status.json()["receiving_businesses"] == [
            {"space_id": owner.scope().owner.space_id, "name": "Ferretería Prueba", "tax_id": SYNTHETIC_TAX_ID.model_dump()}
        ]
        assert status.json()["held_count"] == 0
    else:
        assert (answer.status_code, answer.json().get("code")) == (409, "whatsapp_setup_required")
        if role == "viewer":
            assert status.status_code == 404
        else:
            assert status.json()["receiving_businesses"] == []


def test_account_link_and_receiving_in_the_selected_business_are_independent(
    wa_biz, identities,  # noqa: ANN001, F811
) -> None:
    client, _ = wa_biz
    owner = Owner(client, ALICE, identities[ALICE]["id"])
    editor = Owner(client, BOB, identities[BOB]["id"])
    assert owner.start().status_code == 201
    assert editor.start().status_code == 201
    grant = _grant(owner, editor)
    assert owner.reading(True).status_code == 200
    assert get_as(editor, "/workspace", grant).json()["receiving_channels"]["whatsapp"]["available"]
    assert not get_as(editor, "/workspace", None).json()["receiving_channels"]["whatsapp"]["available"]
    issued = client.post(
        "/api/v1/whatsapp/link-codes", json=link_body(client, editor.auth), headers=editor.auth
    )
    assert issued.status_code == 201


@pytest.mark.parametrize("another_business", [False, True])
def test_whatsapp_code_rechecks_the_persons_live_prepare_at_redemption(
    wa_biz, identities, another_business  # noqa: ANN001, F811
) -> None:
    from argus.api.whatsapp import whatsapp_runtime

    from tests.ingestion.test_whatsapp_api import post
    from tests.ingestion.whatsapp_support import fixture

    client, _ = wa_biz
    owner = Owner(client, ALICE, identities[ALICE]["id"])
    editor = Owner(client, BOB, identities[BOB]["id"])
    assert owner.start().status_code == 201
    if another_business:
        assert editor.start().status_code == 201
    grant = _grant(owner, editor)
    assert owner.reading(True).status_code == 200
    if another_business:
        assert editor.reading(True).status_code == 200
    headers = {**editor.auth, GRANT: grant}
    issued = client.post(
        "/api/v1/whatsapp/link-codes", json=link_body(client, headers), headers=headers
    )
    assert issued.status_code == 201
    business_access().change_role(owner.scope().owner.space_id, owner.person, grant, "viewer")
    reply = post(client, fixture("text_link_code.json", text=issued.json()["message_text"]))
    assert reply.status_code == 200
    linked = whatsapp_runtime().intake.store.destination_link(destination_owner_id=editor.person)
    assert (linked is not None) is another_business


def test_accepted_membership_survives_issuer_loss_and_cannot_heal_issuer(
    alice: Owner,  # noqa: F811
    bob: Owner,  # noqa: F811
) -> None:
    from argus.domain.business.roles import BusinessRole

    grant = _grant(alice, bob)
    store = business_access()
    space = alice.scope().owner.space_id
    store.change_role(space, alice.person, grant, BusinessRole.OWNER)
    original = next(g for g in store._grants if g["grantee_id"] == alice.person)
    assert store.revoke_grant(space, bob.person, original["id"]) == "revoked"
    assert get_as(bob, "/receipts", grant).status_code == 200
    assert store.ensure_owner_grant(space, alice.person) is False
    assert len(store.spaces_for(bob.person)) == 2


def test_the_listing_never_reports_approve_for_a_grantee_and_nothing_is_in_scope_without_a_business(
    alice: Owner,  # noqa: F811
    bob: Owner,  # noqa: F811
) -> None:
    grant = _grant(alice, bob)
    store = business_access()
    assert store is not None
    # A row that carries approve for a grantee (hand-written) is reported without it.
    row = next(g for g in store._grants if g["id"] == grant)
    row["capabilities"] = ("read", "prepare", "approve")
    assert [s["capabilities"] for s in _listed(bob) if s["role"] == "accountant"] == [
        ["read", "prepare"]
    ]
    assert get_as(bob, f"/receipts/{uuid4()}", grant).status_code == 404
    # A person with no own Business and no chosen grant has nothing in scope, record ids included.
    uploaded = alice.upload(consent=False)
    receipt_id = uploaded.json()["id"]
    assert bob.get(f"/receipts/{receipt_id}").status_code == 404
    assert get_as(bob, f"/receipts/{receipt_id}", grant).status_code == 200


def test_a_grantee_cannot_rerun_an_email_delivery(
    alice: Owner,  # noqa: F811
    bob: Owner,  # noqa: F811
    runtime,  # noqa: ANN001, F811
) -> None:
    grant = _grant(alice, bob)
    refused = bob.post(
        f"/email/deliveries/{uuid4()}/retry", key=str(uuid4()), **{GRANT: grant}
    )
    assert (refused.status_code, refused.json()["code"]) == (
        403,
        "business_permission_denied",
    )
    # The owner reaches the route itself (a delivery that does not exist is simply not found).
    assert alice.post(
        f"/email/deliveries/{uuid4()}/retry", key=str(uuid4())
    ).status_code in (404, 409)


@pytest.mark.parametrize("manual", [False, True], ids=["enable-reading", "manual-read"])
def test_the_members_turn_follows_the_ask_not_the_business_custodian(
    alice: Owner,  # noqa: F811
    bob: Owner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    manual: bool,
) -> None:
    from argus.api.documents import documents_service

    from tests.business_reading_support import turn_reading
    from tests.document_reads_support import leave_reads_waiting

    leave_reads_waiting(monkeypatch)
    grant = _grant(alice, bob)
    first = alice.upload(content=RECEIPT, consent=False).json()["id"]
    second = alice.upload(content=OTHER_RECEIPT, consent=False).json()["id"]
    third = (
        alice.upload(content=THIRD_RECEIPT, consent=False)
        if manual else _grantee_upload(bob, grant, THIRD_RECEIPT)
    ).json()["id"]
    documents = documents_service()
    if manual:
        # Establish consent without queuing the backlog, then each person asks.
        turn_reading(
            documents.business_receipt_consent, alice.scope().owner.space_id,
            alice.person,
        )
        consent = {"X-Extraction-Consent": "true"}
        for receipt in (first, second):
            assert alice.post(f"/receipts/{receipt}/prepare", **consent).status_code == 200
        assert bob.post(
            f"/receipts/{third}/prepare", **{**consent, GRANT: grant}
        ).status_code == 200
    else:
        assert alice.reading(True).status_code == 200
    taken = [documents.store.pull(now=documents.hub.clock(), cap=2) for _ in range(2)]
    assert {receipt for receipt, _ in taken} == {first, third}
    assert second not in {receipt for receipt, _ in taken}
