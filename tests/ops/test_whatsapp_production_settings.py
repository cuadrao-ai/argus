import json
from pathlib import Path

import yaml


def test_production_api_declares_credentials_and_turns_whatsapp_on() -> None:
    services = yaml.safe_load(
        (Path(__file__).resolve().parents[2] / "render.yaml").read_text()
    )["services"]
    api = next(service for service in services if service["name"] == "cuadrao-api")
    entries = {entry["key"]: entry for entry in api["envVars"]}
    for suffix in (
        "VERIFY_TOKEN",
        "APP_SECRET",
        "ACCESS_TOKEN",
        "SENDER_KEY",
        "NUMBER_ID",
        "DISPLAY_PHONE_NUMBER",
    ):
        key = f"CUADRAO_WHATSAPP_{suffix}"
        assert entries[key] == {"key": key, "sync": False}
    for suffix in ("INTAKE_ENABLED", "OUTBOUND_ENABLED"):
        key = f"CUADRAO_WHATSAPP_{suffix}"
        assert entries[key] == {"key": key, "value": "true"}


def test_both_services_declare_the_ingestion_key_and_only_api_has_webhook_credentials() -> None:
    root = Path(__file__).resolve().parents[2]
    blueprint = yaml.safe_load((root / "render.yaml").read_text())["services"]
    manifest = json.loads((root / "scripts/ops/staging_env_manifest.json").read_text())["services"]
    key = "CUADRAO_INGESTION_SECRET_KEY"
    shared = {
        key,
        "CUADRAO_WHATSAPP_ACCESS_TOKEN",
        "CUADRAO_WHATSAPP_SENDER_KEY",
        "CUADRAO_WHATSAPP_NUMBER_ID",
    }
    webhook = {"CUADRAO_WHATSAPP_VERIFY_TOKEN", "CUADRAO_WHATSAPP_APP_SECRET"}
    for label, name in (("api", "cuadrao-api"), ("documents_worker", "cuadrao-documents-worker")):
        declarations = {row["name"]: row for row in manifest[label]["entries"]}
        assert webhook.intersection(declarations) == (webhook if label == "api" else set())
        for setting in shared:
            assert not declarations[setting].get("optional")
            rule = declarations[setting]["production"]
            assert rule["enter"]
            assert bool(rule.get("optional")) == (setting != key)
        for suffix in ("", "-staging"):
            service = next(row for row in blueprint if row["name"] == name + suffix)
            entries = {row["key"]: row for row in service["envVars"]}
            for setting in shared:
                assert entries[setting] == {"key": setting, "sync": False}
            assert webhook.intersection(entries) == (webhook if label == "api" else set())
