from types import SimpleNamespace
from uuid import uuid4

import pytest
from argus.api.business_drafts import require_drafts
from argus.api.routers.business_customers import router as customers_router
from argus.api.routers.business_invoices import router
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests import invoice_issuance_support as support
from tests import test_business_invoice_editor as unit
from tests import test_financial_accounts_postgres as shared

desk, users, draft = support.desk, shared.users, unit.draft
pytestmark = [
    pytest.mark.skipif(not shared.DSN, reason="Disposable database required"),
    pytest.mark.parametrize("desk", ["rnc"], indirect=True),
]


@pytest.fixture
def client(desk, monkeypatch):
    monkeypatch.setenv("CUADRAO_BUSINESS_INVOICING_ENABLED", "true")
    app = FastAPI()
    app.include_router(router)
    app.include_router(customers_router)

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "synthetic-request"
        return await call_next(request)

    app.dependency_overrides[require_drafts] = lambda: SimpleNamespace(
        actor_id=desk.owner.actor_id,
        space_id=str(desk.owner.space_id),
        grant_id=None,
        service=SimpleNamespace(authority=SimpleNamespace(pool=desk.pool)),
    )
    app.state.invoice_issuer = object()
    with TestClient(app) as result:
        yield result


def test_create_reload_conflict_and_list(client, draft):
    body = {"data": draft.model_dump(mode="json")}
    response = client.post(
        "/business/invoices", json=body, headers={"Idempotency-Key": str(uuid4())}
    )
    assert response.status_code == 201, response.text
    saved = response.json()
    assert response.headers["cache-control"] == "no-store"
    assert client.get("/business/invoices/" + saved["id"]).json() == saved
    response = client.put(
        "/business/invoices/" + saved["id"],
        json={**body, "expected_version": 2},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["context"]["attempted"]["data"] == body["data"]
    page = client.get("/business/invoices").json()
    assert page["total"] == 1
    assert client.get("/business/invoices?page_size=13").status_code == 422


def test_nothing_is_offered_without_the_fiscal_service(client, draft):
    """A missing provider credential offers no Facturación at all, so no draft
    is created and no page is read while the provider is unwired."""
    client.app.state.invoice_issuer = None
    response = client.post(
        "/business/invoices",
        json={"data": draft.model_dump(mode="json")},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "business_invoicing_unavailable"
    assert client.get("/business/invoices").status_code == 404
    assert client.get("/business/customers").status_code == 404


def test_disabled_and_invalid_customer_never_creates(client, monkeypatch):
    response = client.post(
        "/business/customers",
        json={"data": {"name": "", "email": "unfinished"}},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 422
    assert client.get("/business/customers").json()["total"] == 0
    monkeypatch.setenv("CUADRAO_BUSINESS_INVOICING_ENABLED", "false")
    assert client.get("/business/invoices").status_code == 404
    assert client.get("/business/customers").status_code == 404
