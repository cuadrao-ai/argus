"""The default-off creation route is hidden even without a session."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

SWITCH = "CUADRAO_BUSINESS_PURCHASE_DOCUMENTS_ENABLED"


def test_create_purchases_is_off_and_uses_no_store(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(SWITCH, raising=False)

    response = client.post(
        f"/api/v1/business/drafts/{uuid4()}/create-purchases",
        json={"version": 1, "purchase_indexes": [1]},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 404
    assert response.json()["code"] == "business_record_not_found"
    assert response.headers["cache-control"] == "no-store"


def test_create_purchases_does_not_read_anonymous_writes(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(SWITCH, "true")
    response = client.post(
        f"/api/v1/business/drafts/{uuid4()}/create-purchases",
        json={"version": 1, "purchase_indexes": [1]},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code in (401, 403)
