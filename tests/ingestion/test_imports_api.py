import os

import pytest
from argus.api.ingestion import ingestion_hub
from argus.domain.ingestion.reconcile.service import ReconciliationService
from argus.domain.owner_scope import PERSONAL

from tests.ingestion.conftest import ALICE, ANONYMOUS_TOKEN, BOB, bearer

IMPORTS = "/api/v1/financial-imports"


@pytest.fixture
def saved_source(client, identities, faker):
    from tests.ingestion.reconcile_cases import cand

    hub = ingestion_hub()
    owner = identities[ALICE]["id"]
    merchant = faker.company()
    connection = hub.connections.create(
        user_id=owner,
        source="plaid",
        external_ref=faker.uuid4(),
        label=None,
        secret=None,
        now=hub.clock(),
        scope=PERSONAL,
    )
    item = cand(
        connection.id,
        faker.uuid4(),
        source="plaid",
        status="posted",
        amount="4.5",
        currency="USD",
        occurred_on=hub.clock().date(),
        direction="outflow",
        kind_hint="expense",
        merchant=merchant,
    )
    hub.sink.submit(
        user_id=owner, connection_id=connection.id, candidates=[item], scope=PERSONAL
    )
    return merchant


def _user(client):  # noqa: ANN001
    accounts = ingestion_hub().sink.money.accounts
    owners = {s.account.user_id for s in accounts._repository._accounts.values()}
    [owner] = owners
    return owner


def checking_account(client, token=ALICE):  # noqa: ANN001
    response = client.post(
        "/api/v1/financial-accounts",
        json={"type": "checking", "currency": "USD", "nickname": "Chase"},
        headers={**bearer(token), "Idempotency-Key": os.urandom(8).hex()},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_reconciliation_is_the_wired_sink(client):  # noqa: ANN001
    assert isinstance(ingestion_hub().sink, ReconciliationService)


def test_saved_import_is_reviewed_then_recorded_once(client, saved_source):  # noqa: ANN001, F811
    account = checking_account(client)
    [event] = client.get(IMPORTS, headers=bearer(ALICE)).json()["items"]
    assert event["observations"][0]["source"] == "plaid"
    assert event["facts"]["amount"] == "4.5" and event["facts"]["currency"] == "USD"
    assert "account_id" in event["unresolved"]
    # A draft changes no account: same version, same balance, no activity.
    before_draft = client.get(
        f"/api/v1/financial-accounts/{account}", headers=bearer(ALICE)
    ).json()
    assert before_draft["version"] == 1
    assert (
        ingestion_hub().sink.money.purchases(user_id=_user(client), scope=PERSONAL)[
            "items"
        ]
        == []
    )

    resolved = client.patch(
        f"{IMPORTS}/{event['id']}",
        json={"version": event["version"], "changes": {"account_id": account}},
        headers=bearer(ALICE),
    ).json()
    assert resolved["unresolved"] == []
    assert resolved["account_shared_with_household"] is False
    preview = client.post(
        f"{IMPORTS}/{event['id']}/preview", json={}, headers=bearer(ALICE)
    ).json()["preview"]
    assert preview["ready"] is True
    body = {
        "version": resolved["version"],
        "request": {
            **preview["reviewed_request"],
            "preview_token": preview["preview_token"],
        },
    }
    missing_key = client.post(
        f"{IMPORTS}/{event['id']}/accept", json=body, headers=bearer(ALICE)
    )
    assert missing_key.status_code == 400
    headers = {**bearer(ALICE), "Idempotency-Key": "accept-t1"}
    accepted = client.post(f"{IMPORTS}/{event['id']}/accept", json=body, headers=headers)
    assert accepted.status_code == 200, accepted.text
    activity = accepted.json()["activity"]
    assert activity["amount"] == "4.50" and activity["kind"] == "expense"
    assert activity["note"] == saved_source
    replay = client.post(f"{IMPORTS}/{event['id']}/accept", json=body, headers=headers)
    assert replay.json()["replayed"] is True
    assert replay.json()["activity"]["activity_id"] == activity["activity_id"]
    other_key = client.post(
        f"{IMPORTS}/{event['id']}/accept",
        json=body,
        headers={**bearer(ALICE), "Idempotency-Key": "another"},
    )
    assert other_key.status_code == 409
    assert other_key.json()["code"] == "import_already_accepted"
    detail = client.get(
        f"/api/v1/financial-activities/{activity['activity_id']}", headers=bearer(ALICE)
    )
    assert detail.status_code == 200
    after = client.get(f"/api/v1/financial-accounts/{account}", headers=bearer(ALICE))
    assert after.json()["version"] == before_draft["version"] + 1
    assert (
        len(
            ingestion_hub().sink.money.purchases(user_id=_user(client), scope=PERSONAL)[
                "items"
            ]
        )
        == 1
    )
    assert client.get(IMPORTS, headers=bearer(ALICE)).json()["items"] == []
    [done] = client.get(f"{IMPORTS}?state=accepted", headers=bearer(ALICE)).json()[
        "items"
    ]
    assert done["activity_id"] == activity["activity_id"]


def test_imports_are_private_and_versioned(client, saved_source):  # noqa: ANN001, F811
    [event] = client.get(IMPORTS, headers=bearer(ALICE)).json()["items"]
    assert client.get(IMPORTS, headers=bearer(BOB)).json()["items"] == []
    assert client.get(f"{IMPORTS}/{event['id']}", headers=bearer(BOB)).status_code == 404
    assert client.get(IMPORTS, headers=bearer(ANONYMOUS_TOKEN)).status_code == 401
    stale = client.post(
        f"{IMPORTS}/{event['id']}/dismiss",
        json={"version": event["version"] + 5},
        headers=bearer(ALICE),
    )
    assert stale.status_code == 409 and stale.json()["code"] == "stale_version"
    dismissed = client.post(
        f"{IMPORTS}/{event['id']}/dismiss",
        json={"version": event["version"]},
        headers=bearer(ALICE),
    )
    assert dismissed.json()["state"] == "dismissed"
    assert client.get(f"{IMPORTS}/not-a-uuid", headers=bearer(ALICE)).status_code == 404
    unknown = client.patch(
        f"{IMPORTS}/{event['id']}",
        json={"version": 1, "changes": {"activity_id": "x"}},
        headers=bearer(ALICE),
    )
    assert unknown.status_code == 422


def test_flag_off_hides_the_queue(surface_env, gateway):  # noqa: ANN001
    from unittest.mock import patch

    from argus.api import state as api_state
    from argus.api.main import app
    from fastapi.testclient import TestClient

    with (
        patch.object(api_state, "supabase_gateway", gateway),
        TestClient(app) as test_client,
    ):
        for response in (
            test_client.get(IMPORTS, headers=bearer(ALICE)),
            test_client.get(IMPORTS),
        ):
            assert response.status_code == 404


def test_invalid_review_input_is_a_client_problem(client, saved_source):  # noqa: ANN001, F811
    account = checking_account(client)
    [event] = client.get(IMPORTS, headers=bearer(ALICE)).json()["items"]
    event = client.patch(
        f"{IMPORTS}/{event['id']}",
        json={"version": event["version"], "changes": {"account_id": account}},
        headers=bearer(ALICE),
    ).json()
    bogus = client.post(
        f"{IMPORTS}/{event['id']}/preview",
        json={"overrides": {"kind": "bogus"}},
        headers=bearer(ALICE),
    )
    assert bogus.status_code == 422 and bogus.json()["code"] == "activity_invalid"
    stored = client.patch(
        f"{IMPORTS}/{event['id']}",
        json={"version": event["version"], "changes": {"kind": "bogus"}},
        headers=bearer(ALICE),
    )
    assert stored.status_code == 422 and stored.json()["code"] == "kind_invalid"
    merge = client.post(
        f"{IMPORTS}/{event['id']}/merge",
        json={"version": event["version"], "into_event_id": event["id"]},
        headers=bearer(ALICE),
    )
    assert merge.status_code == 422
