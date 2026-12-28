import base64
from collections.abc import Callable
from unittest.mock import AsyncMock, Mock

import pytest
from argus.api import state, whatsapp
from argus.api.main import app
from argus.domain.ingestion.whatsapp import config
from fastapi.testclient import TestClient
from loguru import logger

from tests.ingestion.whatsapp_support import ENV, encode, fixture, sign
from workflows import document_worker


@pytest.fixture(params=("api", "worker"))
def start(request, monkeypatch, ingestion_env) -> Callable[[], None]:
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("ARGUS_INGESTION_SECRET_KEY")
    monkeypatch.setenv("CUADRAO_WHATSAPP_OUTBOUND_ENABLED", "true")
    if request.param == "worker":
        for suffix in ("VERIFY_TOKEN", "APP_SECRET"):
            monkeypatch.delenv("CUADRAO_WHATSAPP_" + suffix)
        monkeypatch.setattr(document_worker, "configure_logging", lambda: None)
        monkeypatch.setattr(document_worker, "serve", AsyncMock())
        return document_worker.main

    def start_api() -> None:
        with TestClient(app):
            pass

    return start_api


@pytest.mark.parametrize("value", ["", "invalid-test-value"])
def test_missing_or_invalid_intake_key_logs_once_without_stopping_startup(
    start, monkeypatch, value
):
    name = "CUADRAO_INGESTION_SECRET_KEY"
    monkeypatch.setenv(name, value)
    monkeypatch.setattr(config, "_warned", set())
    records = []
    sink = logger.add(lambda m: records.append(m.record["message"]), level="WARNING")
    try:
        start()
        start()
    finally:
        logger.remove(sink)
    assert sum(name in message for message in records) == 1
    assert "invalid-test-value" not in "".join(records)


@pytest.mark.parametrize("intake,outbound", [(True, True), (True, False), (False, True)])
def test_key_is_needed_whenever_intake_is_on(start, monkeypatch, intake, outbound):
    monkeypatch.setenv("CUADRAO_WHATSAPP_INTAKE_ENABLED", str(intake))
    monkeypatch.setenv("CUADRAO_WHATSAPP_OUTBOUND_ENABLED", str(outbound))
    monkeypatch.setenv("CUADRAO_INGESTION_SECRET_KEY", "")
    assert config.load_whatsapp_settings().webhook_ready is False
    if intake:
        monkeypatch.setenv("CUADRAO_INGESTION_SECRET_KEY", base64.urlsafe_b64encode(b"w" * 32).decode())
    start()


@pytest.mark.parametrize("value", ["", "invalid-test-value"])
def test_unsealable_media_is_refused_like_intake_off(ingestion_env, monkeypatch, value):
    for name, setting in ENV.items():
        monkeypatch.setenv(name, setting)
    monkeypatch.setenv("CUADRAO_WHATSAPP_OUTBOUND_ENABLED", "false")
    monkeypatch.setenv("CUADRAO_INGESTION_SECRET_KEY", value)
    body = encode(fixture("image_message.json"))
    with TestClient(app) as client:
        response = client.post(
            whatsapp.WEBHOOK_PATH, content=body, headers={"X-Hub-Signature-256": sign(body)}
        )
        assert (response.status_code, response.json()["code"]) == (404, "whatsapp_unavailable")
        assert whatsapp.whatsapp_runtime() is None
        assert not whatsapp.whatsapp_receiving_available()


def test_readiness_reports_unavailable_intake_without_blocking_shared_api(monkeypatch):
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CUADRAO_INGESTION_SECRET_KEY", "")
    monkeypatch.setenv("CUADRAO_OPS_TOKEN", "test-token")
    monkeypatch.setattr(
        state, "supabase_gateway", Mock(health_check=Mock(return_value={"status": "ready", "duration_ms": 1}))
    )
    response = TestClient(app).get(
        "/internal/readiness", headers={"Authorization": "Bearer test-token"}
    )
    assert response.status_code == 200
    check, = [item for item in response.json()["checks"] if item["name"] == "whatsapp_intake"]
    assert check["status"] == "unavailable"
    assert check["reason"] == "sealing_key_unavailable"


@pytest.mark.parametrize("missing", ["VERIFY_TOKEN", "APP_SECRET"])
def test_api_keeps_webhook_closed_without_each_webhook_credential(ingestion_env, monkeypatch, missing):
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("CUADRAO_WHATSAPP_" + missing)
    with TestClient(app) as client:
        assert client.get("/api/v1/webhooks/whatsapp").status_code == 404
        assert client.post("/api/v1/webhooks/whatsapp", content=b"{}").status_code == 404


def test_memory_mode_names_an_account_from_its_own_users(ingestion_env, monkeypatch):
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    with TestClient(app):
        user = state.store.get_or_create_dev_user()
        store = whatsapp.whatsapp_runtime().intake.store
        assert store.account_name(user.id) == user.display_name
        assert store.account_name("unknown") is None
