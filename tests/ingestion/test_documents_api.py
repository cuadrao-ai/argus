"""A saved Personal draft through reviewed acceptance, with real preparation and a
scripted provider response. The draft is saved at the service: no route saves one."""

from pathlib import Path
from uuid import uuid4

import pytest
from argus.api.documents import documents_service

from tests.ingestion.conftest import ALICE, BOB, bearer
from tests.personal_documents_support import prepare_personal, save_personal

DOCUMENTS = "/api/v1/financial-documents"
IMPORTS = "/api/v1/financial-imports"
BUSINESS_RECEIPTS = "/api/v1/business/receipts"


@pytest.fixture
def extraction(client, monkeypatch):
    from unittest.mock import AsyncMock

    from argus.domain.ingestion.documents import extractor as provider
    from argus.domain.ingestion.documents.config import DocumentExtractionSettings
    from argus.domain.ingestion.documents.models import ExtractionResult

    monkeypatch.setenv("ARGUS_DOCUMENT_EXTRACTION_ENABLED", "true")
    monkeypatch.setenv("ARGUS_VISION_MODEL", "test/vision")
    monkeypatch.setenv("CUADRAO_OPENROUTER_API_KEY_DEV", "offline-test-key")
    result = ExtractionResult.model_validate(
        {
            "complete": True,
            "readable": True,
            "pages_read": [1],
            "observations": [
                {
                    "page": 1,
                    "row": 1,
                    "evidence": "transaction",
                    "status": "posted",
                    "amount": "250.50",
                    "currency": "DOP",
                    "occurred_on": "2026-09-10",
                    "direction": "outflow",
                    "kind_hint": "expense",
                    "account": {"name": "Cuenta de prueba", "currency": "DOP"},
                }
            ],
        }
    )
    invoke = AsyncMock(return_value=result)
    monkeypatch.setattr(provider, "invoke_openrouter_json_schema", invoke)
    monkeypatch.setattr(
        documents_service(),
        "extractor",
        provider.DocumentExtractor(
            DocumentExtractionSettings(enabled=True),
        ),
    )
    return invoke


def test_save_review_accept_and_duplicate_remain_one_activity(
    client, extraction, identities
):
    alice = identities[ALICE]["id"]
    account = client.post(
        "/api/v1/financial-accounts",
        json={"type": "checking", "currency": "DOP", "nickname": "Personal"},
        headers={**bearer(ALICE), "Idempotency-Key": str(uuid4())},
    ).json()
    result = save_personal(client, alice)
    assert result.status == "queued"
    prepared = client.get(
        f"{DOCUMENTS}/{result.connection_id}", headers=bearer(ALICE)
    ).json()
    assert len(prepared["preparation"]["candidates"]) == 1
    duplicate = save_personal(client, alice)
    assert duplicate.replayed is True
    assert duplicate.connection_id == result.connection_id
    assert extraction.await_count == 1
    current = client.get(
        f"/api/v1/financial-accounts/{account['id']}", headers=bearer(ALICE)
    ).json()
    assert current["version"] == account["version"]
    [event] = client.get(IMPORTS, headers=bearer(ALICE)).json()["items"]
    resolved = client.patch(
        f"{IMPORTS}/{event['id']}",
        headers=bearer(ALICE),
        json={
            "version": event["version"],
            "changes": {"account_id": account["id"]},
        },
    ).json()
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
    headers = {**bearer(ALICE), "Idempotency-Key": str(uuid4())}
    accepted = client.post(f"{IMPORTS}/{event['id']}/accept", json=body, headers=headers)
    assert accepted.status_code == 200, accepted.text
    activity = accepted.json()["activity"]
    assert activity["amount"] == "250.50"
    assert activity["currency"] == "DOP"
    replay = client.post(f"{IMPORTS}/{event['id']}/accept", json=body, headers=headers)
    assert replay.json()["activity"]["activity_id"] == activity["activity_id"]
    assert replay.json()["replayed"] is True
    assert client.get(IMPORTS, headers=bearer(ALICE)).json()["items"] == []


def test_drafts_are_owner_scoped(client, extraction, identities):
    first = save_personal(client, identities[ALICE]["id"])
    assert client.get(IMPORTS, headers=bearer(BOB)).json()["items"] == []
    other = client.get(f"{DOCUMENTS}/{first.connection_id}", headers=bearer(BOB))
    assert other.status_code == 404
    second = save_personal(client, identities[BOB]["id"])
    assert second.connection_id != first.connection_id
    assert extraction.await_count == 2


def test_a_draft_saved_without_consent_is_not_read(client, extraction, identities):
    saved = save_personal(client, identities[ALICE]["id"], consent=False)
    assert saved.status == "saved"
    assert extraction.await_count == 0


@pytest.mark.parametrize(
    ("raw", "enabled"),
    [
        (None, False),
        ("", False),
        ("false", False),
        ("0", False),
        ("no", False),
        ("off", False),
        ("garbage", False),
        ("true", True),
        ("TRUE", True),
        ("1", True),
        ("yes", True),
        ("on", True),
    ],
)
def test_document_extraction_flag_uses_the_shared_true_values(monkeypatch, raw, enabled):
    from argus.domain.ingestion.documents.config import DocumentExtractionSettings

    if raw is None:
        monkeypatch.delenv("ARGUS_DOCUMENT_EXTRACTION_ENABLED", raising=False)
    else:
        monkeypatch.setenv("ARGUS_DOCUMENT_EXTRACTION_ENABLED", raw)
    assert DocumentExtractionSettings().enabled is enabled


@pytest.mark.parametrize(
    "overrides",
    [
        {"ARGUS_DOCUMENT_EXTRACTION_ENABLED": ""},
        {"ARGUS_DOCUMENT_EXTRACTION_ENABLED": "garbage"},
        *(
            {
                "ARGUS_DOCUMENT_EXTRACTION_ENABLED": "true",
                "ARGUS_DOCUMENT_EXTRACTION_MAX_BYTES": value,
            }
            for value in ("not-an-integer", "0", "-1", str(10 * 1024 * 1024 + 1))
        ),
    ],
)
def test_bad_document_settings_fail_closed_without_darkening_connectors(
    surface_env, gateway, monkeypatch, overrides
):
    from unittest.mock import patch

    from argus.api import state as api_state
    from argus.api.ingestion import ingestion_hub
    from argus.api.main import app
    from argus.domain.ingestion.documents import config
    from fastapi.testclient import TestClient
    from loguru import logger

    monkeypatch.setattr(config, "_warned_invalid", False)
    monkeypatch.setenv("ARGUS_INGESTION_ENABLED", "true")
    for name, value in overrides.items():
        monkeypatch.setenv(name, value)
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="WARNING")
    try:
        with (
            patch.object(api_state, "supabase_gateway", gateway),
            TestClient(app) as client,
        ):
            listed = client.get("/api/v1/financial-connections", headers=bearer(ALICE))
            missing = client.post(
                f"/api/v1/financial-connections/{uuid4()}/disconnect",
                headers=bearer(ALICE),
            )
            documents = client.post(BUSINESS_RECEIPTS, content=b"%PDF-1.4")
            assert ingestion_hub() is not None
    finally:
        logger.remove(sink)
    assert listed.status_code == 200, listed.text
    assert listed.json()["items"] == []
    assert missing.status_code == 404
    assert missing.json()["code"] == "financial_connection_not_found"
    assert documents.status_code == 404
    assert documents.json()["code"] == "financial_connections_unavailable"
    assert documents.headers["cache-control"] == "no-store"
    assert any("document surface stays off" in line for line in lines)


def test_invalid_document_settings_warn_once_per_process(monkeypatch):
    from argus.domain.ingestion.documents import config
    from loguru import logger

    monkeypatch.setattr(config, "_warned_invalid", False)
    monkeypatch.setenv("ARGUS_DOCUMENT_EXTRACTION_ENABLED", "true")
    monkeypatch.setenv("ARGUS_DOCUMENT_EXTRACTION_MAX_BYTES", "0")
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="WARNING")
    try:
        loaded = [config.load_document_extraction_settings() for _ in range(3)]
    finally:
        logger.remove(sink)
    assert [settings.enabled for settings in loaded] == [False, False, False]
    assert sum("settings are invalid" in line for line in lines) == 1


def test_source_reopen_failure_and_explicit_recovery(client, extraction, identities):
    from argus.domain.ingestion.documents.models import DocumentExtractionError

    alice = identities[ALICE]["id"]
    original = extraction.return_value
    extraction.side_effect = DocumentExtractionError("missing_vision_model")
    connection = save_personal(client, alice).connection_id
    draft = client.get(f"{DOCUMENTS}/{connection}", headers=bearer(ALICE))
    assert draft.json()["status"] == "needs_attention"
    assert draft.headers["cache-control"] == "no-store"
    assert draft.json()["source_available"] is True
    source = client.get(f"{DOCUMENTS}/{connection}/source", headers=bearer(ALICE))
    assert source.status_code == 200
    assert source.content.startswith(b"\xff\xd8")
    service = documents_service()
    owner = service.store.owner(connection_id=connection)
    sealed = service.store.source(user_id=owner, connection_id=connection)
    assert sealed.startswith(b"\x89PNG") and sealed != source.content
    assert client.get(f"{DOCUMENTS}/{connection}/source", headers=bearer(ALICE)).content == source.content
    assert source.headers["content-type"] == "image/jpeg"
    assert source.headers["cache-control"] == "no-store"
    assert source.headers["x-content-type-options"] == "nosniff"
    from unittest.mock import patch

    from argus.domain.ingestion.documents.objects import SourceStorageUnavailable

    with patch.object(
        service.store, "download_source", side_effect=SourceStorageUnavailable("unavailable")
    ):
        unavailable = client.get(
            f"{DOCUMENTS}/{connection}/source", headers=bearer(ALICE)
        )
    assert unavailable.status_code == 503
    assert unavailable.json()["code"] == "document_storage_unavailable"

    assert (
        client.get(f"{DOCUMENTS}/{connection}/source", headers=bearer(BOB)).status_code
        == 404
    )
    duplicate = save_personal(client, alice)
    assert (duplicate.connection_id, duplicate.status) == (connection, "needs_attention")
    assert extraction.await_count == 1
    extraction.side_effect = None
    extraction.return_value = original
    prepare_personal(client, alice, connection)
    completed = client.get(f"{DOCUMENTS}/{connection}", headers=bearer(ALICE)).json()
    assert completed["status"] == "review_ready"
    assert completed["connection_id"] == connection
    assert "metadata" not in completed["preparation"]
    assert extraction.await_count == 2
    listing = client.get(DOCUMENTS, headers=bearer(ALICE)).json()
    assert len(listing["items"]) == 1 and "preparation" not in listing["items"][0]


@pytest.mark.parametrize("field", ["issue_date_printed", "buyer_rnc", "buyer_name"])
@pytest.mark.parametrize("contract", ["docs/API_CONTRACT.md", "docs/api/openapi.yaml"])
def test_read_fields_a_draft_returns_are_in_the_contract(client, field, contract):
    from argus.domain.ingestion.documents.models import ReceiptDetails

    assert field in ReceiptDetails().model_dump(mode="json")
    documented = (Path(__file__).parents[2] / contract).read_text(encoding="utf-8")
    assert f"`{field}`" in documented or f"receipt.{field}`" in documented
    draft = client.app.openapi()["paths"][f"{DOCUMENTS}/{{connection_id}}"]["get"]
    assert f"`{field}`" in draft["description"]
