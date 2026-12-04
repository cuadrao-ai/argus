"""The documents worker runs the deletion step of the purge pass, so it must
hold every hosted setting that step reads. The names are found by following
the code from the worker's entry point, not kept by hand here."""

import ast
import json
from functools import cache
from pathlib import Path

import pytest
import yaml
from argus.api import account_deletion_runtime
from argus.domain import resend_email
from argus.settings_names import setting_names

from scripts.ci.settings_reach import reads_under

ROOT = Path(__file__).resolve().parents[2]
ENTRY = account_deletion_runtime.build_service
MANIFEST = json.loads((ROOT / "scripts/ops/staging_env_manifest.json").read_text())
#: Settings the step's code names and the pass never reads, each with why.
#: The reach follows whole classes, so a class can bring a setting that only
#: its other methods read.
NOT_READ_BY_THE_PASS = {
    "CUADRAO_INVITE_CODE_SECRET": (
        "PostgresHouseholdRepository hashes an invite code only to create,"
        " preview or accept an invitation; deletion uses its connection alone"
    ),
}


@cache
def _read() -> frozenset[str]:
    return reads_under(ROOT, ENTRY.__module__, ENTRY.__name__)


@cache
def _declared() -> dict[str, frozenset[str]]:
    blueprint = yaml.safe_load((ROOT / "render.yaml").read_text())
    return {
        service["name"]: frozenset(item["key"] for item in service.get("envVars", []))
        for service in blueprint["services"]
    }


def _hosted(service: str, *, production: bool) -> str:
    entry = MANIFEST["services"][service]
    return entry["production"]["service_name"] if production else entry["service_name"]


def _needed(*, production: bool) -> frozenset[str]:
    """What the step reads that the API of the same environment is given."""
    api = _declared()[_hosted("api", production=production)]
    return (_read() & api) - NOT_READ_BY_THE_PASS.keys()


def test_the_reach_starts_where_the_worker_starts_and_finds_the_mail_settings():
    worker = ast.parse((ROOT / "workflows/document_worker.py").read_text())
    imported = {
        alias.name
        for node in ast.walk(worker)
        if isinstance(node, ast.ImportFrom) and node.module == ENTRY.__module__
        for alias in node.names
    }
    handed_to_the_pass = {
        name.id
        for call in ast.walk(worker)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "purges"
        for name in ast.walk(call)
        if isinstance(name, ast.Name)
    }
    assert ENTRY.__name__ in imported & handed_to_the_pass
    # The day-23 reminder: its sender's key and the link it carries.
    assert {resend_email.SMTP_PASSWORD_ENV, setting_names("APP_ORIGIN")[0]} <= _read()


@pytest.mark.parametrize("production", [True, False], ids=["production", "staging"])
def test_each_worker_declares_every_setting_the_deletion_step_reads(production):
    worker = _hosted("documents_worker", production=production)
    missing = _needed(production=production) - _declared()[worker]
    assert not missing, (
        f"{worker} runs the deletion step and render.yaml does not give it"
        f" {sorted(missing)}"
    )


@pytest.mark.parametrize("production", [True, False], ids=["production", "staging"])
def test_the_environment_manifest_carries_those_settings_to_the_worker(production):
    carried = {
        entry["name"]
        for entry in MANIFEST["services"]["documents_worker"]["entries"]
        if (
            not entry.get("production", {}).get("not_set")
            if production
            else not entry.get("production_only")
        )
    }
    missing = _needed(production=production) - carried
    assert not missing, f"the manifest gives the worker no {sorted(missing)}"


def test_each_exception_is_still_a_setting_the_reach_finds_and_an_api_holds():
    held = (
        _declared()[_hosted("api", production=True)]
        | _declared()[_hosted("api", production=False)]
    )
    assert NOT_READ_BY_THE_PASS.keys() <= _read() & held
