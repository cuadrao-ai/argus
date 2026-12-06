"""Turning email receiving off hides every email route and email row; receipt
provenance stays."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from argus.api import email_intake as intake
from argus.domain.ingestion.email_intake.models import EmailDeliveryPart
from faker import Faker

from tests.business.receipt_stub import receipt_date
from tests.business.test_business_api import BASE, Owner, alice, bob  # noqa: F401
from tests.business.test_business_email_api import runtime  # noqa: F401
from tests.business.test_business_review_counts import _email


@pytest.mark.parametrize("runtime_present", [True, False])
def test_receiving_off_refuses_email_and_keeps_receipt_provenance(
    alice: Owner, bob: Owner, runtime, monkeypatch, runtime_present  # noqa: F811
):
    fake = Faker()
    original, attachment = _email(alice, runtime)
    space = alice.scope().owner.space_id
    route = runtime.store.route_for_space(space)
    waiting = runtime.store.enqueue(
        runtime.store.list(space)[0].provider, fake.uuid4(), (route.recipient,), route_id=route.id,
        space_id=space, principal_id=route.principal_id,
    )
    claimed = runtime.store.claim(delivery_id=waiting.id)
    runtime.store.update(claimed, subject=fake.sentence())
    runtime.store.put_part(
        claimed, EmailDeliveryPart("1", "file.bin", "application/octet-stream", "rejected", None, "email_part_unsupported")
    )
    runtime.store.finish(claimed, "rejected", "email_parts_rejected")
    runtime.store._deliveries[waiting.id] = replace(
        runtime.store.get(waiting.id, space), inbox_group="bandeja"
    )
    kept = (("/receipt-activity", {}), ("/overview", {"from": receipt_date(), "to": receipt_date()}))
    before = {path: alice.get(path, **params).json() for path, params in kept}
    before["/email/deliveries"] = alice.get("/email/deliveries").json()
    assert len(alice.get("/search", q="Factura 0113", limit="5").json()["email_deliveries"]) == 1
    assert any(row["id"] == waiting.id for row in before["/email/deliveries"]["items"])
    [waiting_row] = [
        row for row in before["/email/deliveries"]["items"] if row["id"] == waiting.id
    ]
    assert waiting_row["bandeja_group"]["label"] == "needs_attention"
    monkeypatch.setattr(intake, "webhook_enabled", lambda: False)
    if not runtime_present:
        pool = object()
        documents = SimpleNamespace(
            store=runtime.documents.store,
            business_actions=SimpleNamespace(authority=SimpleNamespace(pool=pool)),
        )
        monkeypatch.setattr(intake, "documents_service", lambda: documents)
        monkeypatch.setattr(intake, "PostgresEmailStore", lambda selected: runtime.store if selected is pool else None)
        intake.configure_email_intake(None)
    assert alice.get("/workspace").json()["receiving_channels"]["email"] == {"available": False}
    email_row = {"bandeja_attention_count": 1, "pending_review_count": 1}
    for path, params in kept:
        response = alice.get(path, **params)
        assert response.status_code == 200, response.text
        assert response.json() == {
            key: value - email_row[key] if key in email_row else value
            for key, value in before[path].items()
        }, f"{path} drops the email row the Bandeja no longer lists"
    for path in ("/email/deliveries", "/email/inbox", f"/email/deliveries/{waiting.id}"):
        for person in (alice, bob):
            response = person.get(path)
            assert response.status_code == 404, response.text
            assert response.json()["code"] == "email_intake_unavailable"
    assert alice.post(f"/email/deliveries/{waiting.id}/retry").status_code == 404
    receipts = {row["id"]: row for row in alice.get("/receipts", view="all").json()["items"]}
    assert receipts[attachment]["channel"] == receipts[original]["channel"] == "email"
    assert receipts[original]["email_original"] is True
    assert receipts[attachment]["email_delivery_ids"] == receipts[original]["email_delivery_ids"]
    assert alice.get(f"/receipts/{original}/source").status_code == 200
    assert alice.get("/search", q="Factura 0113", limit="5").json()["email_deliveries"] == []
    assert alice.client.get(BASE + "/email/deliveries").status_code == 404
