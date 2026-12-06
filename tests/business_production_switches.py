"""The Business switches as production runs them: the ``cuadrao-api`` service
in ``render.yaml``."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.ingestion.whatsapp_support import ENV as WHATSAPP

_SWITCH = ("CUADRAO_BUSINESS_", "CUADRAO_WHATSAPP_", "CUADRAO_ECF_", "CUADRAO_FISCAL_SANDBOX_")


def production_switches() -> dict[str, str]:
    blueprint = yaml.safe_load((Path(__file__).parents[1] / "render.yaml").read_text())
    [api] = [service for service in blueprint["services"] if service["name"] == "cuadrao-api"]
    return {
        entry["key"]: str(entry["value"])
        for entry in api["envVars"]
        if entry["key"].startswith(_SWITCH)
        and entry["key"].endswith("_ENABLED")
        and "value" in entry
    }


@pytest.fixture
def production_env(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Production's switches, set before the app starts. WhatsApp gets the
    test credentials its intake needs to be ready."""

    switches = production_switches()
    for name, value in {**WHATSAPP, **switches}.items():
        monkeypatch.setenv(name, value)
    return switches


def email_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Email receiving as the switches say, undoing the stand-in runtime the
    shared rig installs."""

    from argus.api import email_intake

    monkeypatch.setattr(email_intake, "_runtime", None)
    monkeypatch.setattr(email_intake, "webhook_enabled", WEBHOOK_ENABLED)


def _webhook_enabled():  # noqa: ANN202
    from argus.api import email_intake

    return email_intake.webhook_enabled


WEBHOOK_ENABLED = _webhook_enabled()


@pytest.fixture
def production_rig(production_env, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):  # noqa: ANN001, ANN201
    """The requesting module's ``rig``, started under production's switches."""

    rig = request.getfixturevalue("rig")
    email_off(monkeypatch)
    return rig
