"""Personal connection setup and sync are retired; existing data can still be removed."""

from argus.api.main import app


def test_no_personal_connection_setup_list_or_sync_routes():
    paths = {
        route.path
        for route in app.routes
        if route.path.startswith(
            ("/api/v1/financial-connections", "/api/v1/ingestion/shortcuts")
        )
    }
    assert paths == {"/api/v1/financial-connections/{connection_id}/disconnect"}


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
