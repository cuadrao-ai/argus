from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from argus.domain.ingestion.whatsapp.config import WhatsAppSettings

from scripts.ops.staging_env import (
    ManifestError,
    Rule,
    compute_plan,
    load_manifest,
    names_to_delete,
    rule_for,
)

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "scripts" / "ops" / "staging_env_manifest.json"
RENDER_PATH = ROOT / "render.yaml"

DOCUMENT_SWITCH = "CUADRAO_BUSINESS_RECEIPT_DOCUMENTS_ENABLED"
WHATSAPP_SWITCHES = (
    "CUADRAO_WHATSAPP_INTAKE_ENABLED",
    "CUADRAO_WHATSAPP_OUTBOUND_ENABLED",
)
WORKER_SWITCHES = (*WHATSAPP_SWITCHES, DOCUMENT_SWITCH)

_EMAIL_OFF_IN_PRODUCTION = (
    "Staging keeps in-development features on. Production runs staging's "
    "features with email receiving off (launch plan 2026-11-04)."
)

APPROVED_STAGING_OVERRIDES: dict[str, str] = {
    "CUADRAO_BUSINESS_EMAIL_CAPTURE_ENABLED": _EMAIL_OFF_IN_PRODUCTION,
    "CUADRAO_BUSINESS_EMAIL_INTAKE_ENABLED": _EMAIL_OFF_IN_PRODUCTION,
    "CUADRAO_PERSONAL_INVITATIONS_ENABLED": (
        "Founder approved access-request approval for staging only (#1733, 2026-12-23)."
    ),
    "NEXT_PUBLIC_CUADRAO_BUSINESS_LIFECYCLE_CONTROLS_ENABLED": (
        "Lucas turned Transferir and Cerrar on in the staging dashboard to walk "
        "them (#2734). Prod stays false."
    ),
}


def production_values(manifest: dict) -> dict:
    """The manifest's fixed production values, shaped {services: {label: {env}}}."""
    return {
        "services": {
            label: {
                "env": {
                    entry["name"]: entry["production"]["value"]
                    for entry in service["entries"]
                    if not entry.get("local_only") and "value" in entry["production"]
                }
            }
            for label, service in manifest["services"].items()
        }
    }


def _is_feature_flag(name: str) -> bool:
    return name.endswith("_ENABLED") or name.startswith("ENABLE_") or "_ENABLE_" in name


def turned_on_default_off_flags(
    production: dict,
    manifest: dict,
    overrides: Mapping[str, str],
) -> list[str]:
    default_off = [
        name
        for service in production["services"].values()
        for name, value in service["env"].items()
        if value == "false" and _is_feature_flag(name)
    ]
    declared: dict[str, list[str]] = {}
    for service in manifest["services"].values():
        for entry in service.get("entries", []):
            if "value" not in entry:
                continue
            declared.setdefault(entry["name"], []).append(entry["value"])
    exempt = {name for name, reason in overrides.items() if reason.strip()}
    return sorted(
        {
            name
            for name in default_off
            if name not in exempt
            and any(value != "false" for value in declared.get(name, []))
        }
    )


def test_temp_manifest_true_flag_fails_and_a_reasoned_override_passes() -> None:
    profile = {
        "services": {
            "api": {
                "env": {
                    "SAMPLE_FLAG_ENABLED": "false",
                    "CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED": "true",
                    "ARGUS_DEV_MEMORY_FALLBACK": "false",
                }
            }
        }
    }
    turned_on = {
        "services": {
            "api": {
                "entries": [
                    {"name": "SAMPLE_FLAG_ENABLED", "value": "true"},
                    {
                        "name": "CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED",
                        "value": "true",
                    },
                ]
            }
        }
    }
    assert turned_on_default_off_flags(profile, turned_on, {}) == [
        "SAMPLE_FLAG_ENABLED"
    ]
    assert turned_on_default_off_flags(
        profile,
        turned_on,
        {"SAMPLE_FLAG_ENABLED": "staging sample is approved"},
    ) == []
    assert turned_on_default_off_flags(
        profile,
        turned_on,
        {"SAMPLE_FLAG_ENABLED": "  "},
    ) == ["SAMPLE_FLAG_ENABLED"]
    false_value = {
        "services": {
            "api": {
                "entries": [
                    {"name": "SAMPLE_FLAG_ENABLED", "value": "false"},
                ]
            }
        }
    }
    assert turned_on_default_off_flags(profile, false_value, {}) == []
    absent = {"services": {"api": {"entries": []}}}
    assert turned_on_default_off_flags(profile, absent, {}) == []


def prod_values_other_than_false(
    production: dict,
    render_config: dict,
    overrides: Mapping[str, str],
) -> list[str]:
    bad: list[str] = []
    for name, reason in overrides.items():
        if not reason.strip():
            continue
        profile_values = [
            service["env"][name]
            for service in production["services"].values()
            if name in service.get("env", {})
        ]
        render_values = [
            item.get("value")
            for service in render_config.get("services", [])
            if service.get("name") not in (
                "cuadrao-api-staging", "cuadrao-app-staging", "cuadrao-documents-worker-staging"
            )
            for item in service.get("envVars", [])
            if item.get("key") == name
        ]
        if any(value != "false" for value in profile_values):
            bad.append(name)
        if any(value != "false" for value in render_values):
            bad.append(name)
    return sorted(set(bad))


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_document_worker_switches_match_each_environment(environment: str) -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    worker = manifest["services"]["documents_worker"]
    service_name = (
        worker["production"]["service_name"]
        if environment == "production"
        else worker["service_name"]
    )
    services = yaml.safe_load(RENDER_PATH.read_text(encoding="utf-8"))["services"]
    service = next(s for s in services if s["name"] == service_name)
    declarations = {item["key"]: item for item in service["envVars"]}
    for name in WORKER_SWITCHES:
        expected = (
            {"value": "true"} if environment == "production" and name in WHATSAPP_SWITCHES
            else {"sync": False}
        )
        assert declarations[name] == {"key": name, **expected}
    defaults = {
        name: item["value"] for name, item in declarations.items() if "value" in item
    }

    if environment == "production":
        worker_entries = {entry["name"]: entry for entry in worker["entries"]}
        fixed_values = production_values(manifest)["services"]
        for name in WHATSAPP_SWITCHES:
            rule = rule_for(worker_entries[name], environment, worker)
            assert rule == Rule("value", "true")
            assert fixed_values["documents_worker"]["env"][name] == defaults[name]
        assert rule_for(worker_entries[DOCUMENT_SWITCH], environment, worker) == Rule(
            "copy_from", DOCUMENT_SWITCH, source="api",
        )
        assert fixed_values["api"]["env"][DOCUMENT_SWITCH] == "true"

    with patch.dict("os.environ", defaults, clear=True):
        settings = WhatsAppSettings()
    on = environment == "production"
    assert settings.intake_enabled is on
    assert settings.outbound_enabled is on


@pytest.mark.parametrize(
    "api_values", [None, ("true", "false", "true"), ("false", "true", "false"),
                   ("false", "false", "true")],
)
def test_staging_worker_inherits_declared_api_switches(
    tmp_path: Path, api_values: tuple[str, ...] | None
) -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    api = {entry["name"]: entry for entry in manifest["services"]["api"]["entries"]}
    if api_values is None:
        assert api[DOCUMENT_SWITCH]["value"] == "true"
    else:
        for name, value in zip(WORKER_SWITCHES, api_values, strict=True):
            api[name]["value"] = value
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    worker = load_manifest(path)["services"]["documents_worker"]
    expected = {name: api[name]["value"] for name in WORKER_SWITCHES}
    stale = {name: "false" if value == "true" else "true" for name, value in expected.items()}
    for live in ({}, stale, expected):
        plan = compute_plan(worker, live, {})
        assert {name: plan.final.get(name) for name in WORKER_SWITCHES} == expected
        with patch.dict("os.environ", plan.final, clear=True):
            settings = WhatsAppSettings()
        assert (settings.intake_enabled, settings.outbound_enabled) == tuple(
            expected[name] == "true" for name in WHATSAPP_SWITCHES
        )


@pytest.mark.parametrize(
    ("source_service", "source_name"),
    [("unknown", WORKER_SWITCHES[0]), ("api", "UNKNOWN"), ("api", "CUADRAO_WHATSAPP_ACCESS_TOKEN")],
)
def test_staging_worker_rejects_missing_or_secret_copy_source(
    tmp_path: Path, source_service: str, source_name: str
) -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    entries = manifest["services"]["documents_worker"]["entries"]
    switch = next(entry for entry in entries if entry["name"] == WORKER_SWITCHES[0])
    switch.update(service=source_service, copy_from=source_name)
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ManifestError, match=WORKER_SWITCHES[0]):
        load_manifest(path)


def test_override_true_in_prod_fails() -> None:
    overrides = {"SAMPLE_FLAG_ENABLED": "staging sample is approved"}
    profile_true = {
        "services": {"api": {"env": {"SAMPLE_FLAG_ENABLED": "true"}}}
    }
    render_false = {
        "services": [
            {"envVars": [{"key": "SAMPLE_FLAG_ENABLED", "value": "false"}]}
        ]
    }
    assert prod_values_other_than_false(profile_true, render_false, overrides) == [
        "SAMPLE_FLAG_ENABLED"
    ]
    profile_false = {
        "services": {"api": {"env": {"SAMPLE_FLAG_ENABLED": "false"}}}
    }
    render_true = {
        "services": [
            {"envVars": [{"key": "SAMPLE_FLAG_ENABLED", "value": "true"}]}
        ]
    }
    assert prod_values_other_than_false(profile_false, render_true, overrides) == [
        "SAMPLE_FLAG_ENABLED"
    ]
    assert (
        prod_values_other_than_false(profile_false, render_false, overrides) == []
    )


def test_approved_staging_overrides_record_a_reason() -> None:
    assert [
        name
        for name, reason in APPROVED_STAGING_OVERRIDES.items()
        if not reason.strip()
    ] == []


def test_staging_overrides_stay_false_in_prod() -> None:
    profile = production_values(json.loads(MANIFEST_PATH.read_text(encoding="utf-8")))
    render_config = yaml.safe_load(RENDER_PATH.read_text(encoding="utf-8"))
    assert (
        prod_values_other_than_false(
            profile, render_config, APPROVED_STAGING_OVERRIDES
        )
        == []
    )


def test_production_off_flags_are_not_turned_on_in_staging() -> None:
    profile = production_values(json.loads(MANIFEST_PATH.read_text(encoding="utf-8")))
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert (
        turned_on_default_off_flags(profile, manifest, APPROVED_STAGING_OVERRIDES)
        == []
    )


@pytest.mark.parametrize("surface", ["profile", "render", "unknown", "unnamed"])
def test_staging_exception_cannot_hide_other_true_values(surface: str) -> None:
    profile = production_values(json.loads(MANIFEST_PATH.read_text(encoding="utf-8")))
    render_config = yaml.safe_load(RENDER_PATH.read_text(encoding="utf-8"))
    name = "CUADRAO_BUSINESS_EMAIL_INTAKE_ENABLED"
    if surface == "profile":
        profile["services"]["web"]["env"][name] = "true"
    elif surface == "render":
        production = next(
            service
            for service in render_config["services"]
            if service["name"] == "cuadrao-app"
        )
        production.setdefault("envVars", []).append({"key": name, "value": "true"})
    else:
        service = {"envVars": [{"key": name, "value": "true"}]}
        if surface == "unknown":
            service["name"] = "cuadrao-web-preview-staging"
        render_config["services"].append(service)
    assert prod_values_other_than_false(
        profile, render_config, APPROVED_STAGING_OVERRIDES
    ) == [name]


def test_another_staging_flag_still_needs_its_own_approval() -> None:
    profile = production_values(json.loads(MANIFEST_PATH.read_text(encoding="utf-8")))
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    name = "NEXT_PUBLIC_CUADRAO_BUSINESS_BANK_MATCHING_ENABLED"
    entry = next(
        entry for entry in manifest["services"]["web"]["entries"] if entry["name"] == name
    )
    entry["value"] = "true"
    assert turned_on_default_off_flags(profile, manifest, APPROVED_STAGING_OVERRIDES) == [
        name
    ]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("NEXT_PUBLIC_CUADRAO_BUSINESS_BANK_MATCHING_ENABLED", "false"),
    ],
)
def test_staging_web_flags_match_the_20261029_decision(
    name: str,
    expected: str,
) -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    render_config = yaml.safe_load(RENDER_PATH.read_text(encoding="utf-8"))
    stage = next(
        service
        for service in render_config["services"]
        if service["name"] == "cuadrao-app-staging"
    )
    assert next(entry for entry in stage["envVars"] if entry["key"] == name)[
        "value"
    ] == expected
    assert next(
        entry
        for entry in manifest["services"]["web"]["entries"]
        if entry["name"] == name
    )["value"] == expected


def test_staging_cleanup_lists_retired_switch() -> None:
    now, later = names_to_delete(
        load_manifest(),
        "staging",
        "api",
        {"CUADRAO_RETIRED_TEST_SURFACE_ENABLED", "CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED"},
    )
    assert now == ["CUADRAO_RETIRED_TEST_SURFACE_ENABLED"]
    assert later == []


@pytest.mark.parametrize("environment", ["staging", "production"])
@pytest.mark.parametrize("label", ["api", "documents_worker"])
def test_whatsapp_intake_requires_the_shared_ingestion_key(environment, label):
    manifest = load_manifest(MANIFEST_PATH)
    service = manifest["services"][label]
    entry, = [entry for entry in service["entries"] if entry["name"] == "CUADRAO_INGESTION_SECRET_KEY"]
    rule = rule_for(entry, environment, service)
    assert rule.mode == "enter"
    assert not rule.optional


#: Numbers with one value everywhere that are hosted settings today. A new one is a constant in code.
SAME_EVERYWHERE = {
    "CUADRAO_AUTH_EMAIL_OTP_EXP_SECONDS",
    "CUADRAO_BUSINESS_INVITE_RESENDS_PER_DAY",
    "CUADRAO_BUSINESS_INVITE_RESEND_COOLDOWN_SECONDS",
    "CUADRAO_BUSINESS_INVITE_SENDS_PER_INVITE",
    "CUADRAO_BUSINESS_READS_PER_DAY",
    "CUADRAO_BUSINESS_READS_PER_MONTH",
    "CUADRAO_DOCUMENT_JOBS_DRAIN_SECONDS",
    "CUADRAO_DOCUMENT_JOBS_MAX_READS",
    "CUADRAO_WHATSAPP_HELD_READS_PER_DAY",
    "MALLOC_ARENA_MAX",
}


def test_a_number_that_is_the_same_everywhere_is_not_a_new_setting() -> None:
    services = load_manifest(MANIFEST_PATH)["services"].values()
    assert {
        entry["name"]
        for service in services
        for entry in service["entries"]
        if entry.get("value", "").isdigit()
        and entry.get("production", {}).get("value") == entry["value"]
    } == SAME_EVERYWHERE
