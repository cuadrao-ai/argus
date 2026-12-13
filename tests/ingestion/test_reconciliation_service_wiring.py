"""Ingestion wiring and review rules through the shared services."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from argus.api.ingestion import ingestion_hub
from argus.domain.ingestion.reconcile.model import (
    EventNotFound,
    ReconcileError,
    StaleEvent,
)
from argus.domain.ingestion.reconcile.recording import DEFAULT_ZONE
from argus.domain.ingestion.reconcile.service import ReconciliationService
from argus.domain.owner_scope import PERSONAL
from argus.domain.recording.loop_service import local_recording_date
from argus.domain.recording.money_schemas import MoneyRequest

from tests.ingestion.conftest import ALICE, BOB
from tests.personal_documents_support import personal_checking_account


@pytest.fixture
def saved_source(client, identities, faker, monkeypatch):
    from tests.ingestion.reconcile_cases import cand

    def clock() -> datetime:
        return datetime(2026, 12, 13, 1, tzinfo=timezone.utc)

    hub = ingestion_hub()
    monkeypatch.setattr(hub, "clock", clock)
    monkeypatch.setattr(hub.sink, "clock", clock)
    monkeypatch.setattr(hub.sink.money.accounts, "_clock", clock)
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
        occurred_on=local_recording_date(hub.clock(), DEFAULT_ZONE),
        direction="outflow",
        kind_hint="expense",
        merchant=merchant,
    )
    hub.sink.submit(
        user_id=owner, connection_id=connection.id, candidates=[item], scope=PERSONAL
    )
    return merchant


def test_reconciliation_is_the_wired_sink(client):
    assert isinstance(ingestion_hub().sink, ReconciliationService)


def test_saved_import_is_reviewed_then_recorded_once(saved_source, identities):
    owner = identities[ALICE]["id"]
    sink = ingestion_hub().sink
    account = personal_checking_account(owner, currency="USD").account.id
    scope = dict(user_id=owner, scope=PERSONAL)
    [event] = sink.list(**scope, states=("open", "accepting"))
    assert event["observations"][0]["source"] == "plaid"
    assert (event["facts"]["amount"], event["facts"]["currency"]) == ("4.5", "USD")
    assert "account_id" in event["unresolved"]
    before = sink.money.accounts.get(**scope, account_id=account)
    assert before.account.version == 1
    assert sink.money.purchases(**scope)["items"] == []

    event_args = dict(**scope, event_id=event["id"])
    resolved = sink.resolve(
        **event_args, version=event["version"], changes={"account_id": account}
    )
    assert resolved["unresolved"] == []
    assert resolved["account_shared_with_household"] is False
    preview = sink.preview(**event_args)["preview"]
    assert preview["ready"] is True
    command = dict(
        **event_args,
        version=resolved["version"],
        request=MoneyRequest.model_validate(
            {**preview["reviewed_request"], "preview_token": preview["preview_token"]}
        ),
    )
    accepted = sink.accept(**command, idempotency_key="accept-t1")
    activity = accepted["activity"]
    assert activity["occurred_at"] == datetime(2026, 12, 12, 4, tzinfo=timezone.utc)
    assert (activity["amount"], activity["kind"], activity["note"]) == (
        "4.50",
        "expense",
        saved_source,
    )
    replay = sink.accept(**command, idempotency_key="accept-t1")
    assert replay["replayed"] is True
    assert replay["activity"]["activity_id"] == activity["activity_id"]
    with pytest.raises(ReconcileError, match="import_already_accepted"):
        sink.accept(**command, idempotency_key="another")
    after = sink.money.accounts.get(**scope, account_id=account)
    assert after.account.version == before.account.version + 1
    assert [item["activity_id"] for item in sink.money.purchases(**scope)["items"]] == [
        activity["activity_id"]
    ]
    assert sink.list(**scope, states=("open", "accepting")) == []
    [done] = sink.list(**scope, states=("accepted",))
    assert done["activity_id"] == activity["activity_id"]


def test_imports_are_private_and_versioned(saved_source, identities):
    sink = ingestion_hub().sink
    owner, other = (identities[token]["id"] for token in (ALICE, BOB))
    [event] = sink.list(user_id=owner, scope=PERSONAL, states=("open", "accepting"))
    assert sink.list(user_id=other, scope=PERSONAL, states=("open", "accepting")) == []
    with pytest.raises(EventNotFound):
        sink.detail(user_id=other, scope=PERSONAL, event_id=event["id"])
    with pytest.raises(EventNotFound):
        sink.detail(user_id=owner, scope=PERSONAL, event_id=str(uuid4()))
    args = dict(user_id=owner, scope=PERSONAL, event_id=event["id"])
    with pytest.raises(StaleEvent):
        sink.dismiss(**args, version=event["version"] + 5)
    assert sink.dismiss(**args, version=event["version"])["state"] == "dismissed"


def test_invalid_review_input_is_rejected(saved_source, identities):
    sink = ingestion_hub().sink
    owner = identities[ALICE]["id"]
    account = personal_checking_account(owner, currency="USD").account.id
    [event] = sink.list(user_id=owner, scope=PERSONAL, states=("open", "accepting"))
    args = dict(user_id=owner, scope=PERSONAL, event_id=event["id"])
    resolved = sink.resolve(
        **args, version=event["version"], changes={"account_id": account}
    )
    with pytest.raises(ReconcileError, match="activity_invalid"):
        sink.preview(**args, overrides={"kind": "bogus"})
    with pytest.raises(ReconcileError, match="kind_invalid"):
        sink.resolve(**args, version=resolved["version"], changes={"kind": "bogus"})
    with pytest.raises(ReconcileError, match="field_not_resolvable"):
        sink.resolve(**args, version=resolved["version"], changes={"activity_id": "x"})
    with pytest.raises(ReconcileError, match="import_merge_self"):
        sink.merge(
            **args,
            into_event_id=event["id"],
            version=resolved["version"],
            into_version=resolved["version"],
        )
