import base64
from collections.abc import Callable
from unittest.mock import AsyncMock

import pytest
from argus.api.main import app
from fastapi.testclient import TestClient
from loguru import logger

from tests.ingestion.whatsapp_support import ENV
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
def test_missing_or_invalid_reply_key_refuses_startup(start, monkeypatch, value):
    name = "CUADRAO_INGESTION_SECRET_KEY"
    monkeypatch.setenv(name, value)
    records = []
    sink = logger.add(lambda m: records.append(m.record["message"]), level="ERROR")
    try:
        with pytest.raises(RuntimeError, match=name) as failure:
            start()
    finally:
        logger.remove(sink)
    assert any(name in message for message in records)
    assert "invalid-test-value" not in str(failure.value) + "".join(records)


@pytest.mark.parametrize("intake,outbound", [(True, True), (True, False), (False, True)])
def test_key_is_needed_only_when_replies_are_on(start, monkeypatch, intake, outbound):
    monkeypatch.setenv("CUADRAO_WHATSAPP_INTAKE_ENABLED", str(intake))
    monkeypatch.setenv("CUADRAO_WHATSAPP_OUTBOUND_ENABLED", str(outbound))
    value = base64.urlsafe_b64encode(b"w" * 32).decode() if intake and outbound else ""
    monkeypatch.setenv("CUADRAO_INGESTION_SECRET_KEY", value)
    start()


@pytest.mark.parametrize("missing", ["VERIFY_TOKEN", "APP_SECRET"])
def test_api_keeps_webhook_closed_without_each_webhook_credential(ingestion_env, monkeypatch, missing):
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("CUADRAO_WHATSAPP_" + missing)
    with TestClient(app) as client:
        assert client.get("/api/v1/webhooks/whatsapp").status_code == 404
        assert client.post("/api/v1/webhooks/whatsapp", content=b"{}").status_code == 404
