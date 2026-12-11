"""Personal connection setup and sync are retired; existing data can still be removed."""

from uuid import uuid4

from argus.api.main import app

from tests.ingestion.conftest import ALICE, bearer


def test_no_personal_connection_setup_list_or_sync_routes():
    paths = {
        route.path
        for route in app.routes
        if route.path.startswith(
            ("/api/v1/financial-connections", "/api/v1/ingestion/shortcuts")
        )
    }
    assert paths == {"/api/v1/financial-connections/{connection_id}/disconnect"}


def test_flag_off_refuses_saved_source_disconnect_before_sign_in(
    client, monkeypatch, signed_in
):
    # Start with the ingestion hub mounted, then turn off accounts so the
    # shared accounts gate, not the upstream ingestion setup, makes the refusal.
    monkeypatch.setenv("CUADRAO_FINANCIAL_ACCOUNTS_ENABLED", "false")
    path = f"/api/v1/financial-connections/{uuid4()}/disconnect"
    for headers in (bearer(ALICE), {}):
        response = client.post(path, headers=headers)
        assert response.status_code == 404, response.text
        assert response.json()["code"] == "financial_accounts_unavailable"
    assert signed_in.calls == 0


def test_only_revocation_uses_the_existing_grant_clients(faker):
    import httpx
    from argus.domain.ingestion.gmail.client import GmailClient
    from argus.domain.ingestion.plaid.client import PlaidClient
    from argus.domain.ingestion.plaid.config import PlaidConfig

    calls = []

    def capture(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(capture)
    bank = PlaidClient(PlaidConfig(), transport=transport)
    mail = GmailClient(transport=transport)
    try:
        bank.item_remove(faker.uuid4())
        mail.revoke(faker.uuid4())
    finally:
        bank.close()
        mail.close()
    assert calls == [("POST", "/item/remove"), ("POST", "/revoke")]
