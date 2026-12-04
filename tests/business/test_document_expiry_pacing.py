"""Every purge rides the documents worker's one purge pass: at most one run a
day, extraction on or off, and nothing at all when its setting is 0. Nothing
else schedules a purge."""

import ast
import asyncio
import inspect
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml
from argus.domain.business import lifecycle
from argus.domain.business.actions.document_purge import DocumentExpiry
from argus.domain.business.contracts.deletion import PURGE_AFTER
from argus.domain.ingestion.documents.config import DocumentJobSettings
from argus.domain.ingestion.documents.jobs import sweep_forever
from argus.domain.ingestion.whatsapp import held
from argus.domain.ingestion.whatsapp.held import HeldFileExpiry

from workflows import document_worker
from workflows.document_worker import Purges, in_turn

ROOT = Path(__file__).resolve().parents[2]
START = datetime(2026, 11, 13, 12, tzinfo=timezone.utc)
DAY = timedelta(days=1)
SETTING = "CUADRAO_DOCUMENT_PURGE_EVERY_SECONDS"
PURGES = ("deleted_documents", "held_files", "erasures_and_closed_businesses")
WORKER = "workflows/document_worker.py"


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


def _default_every() -> timedelta:
    return timedelta(
        seconds=DocumentJobSettings.model_fields["purge_every_seconds"].default
    )


def _pass(every: timedelta, failing: str | None = None):
    clock, runs = Clock(), {name: [] for name in PURGES}

    def purge(name: str):
        def run(now: datetime) -> dict[str, int]:
            runs[name].append(now)
            if name == failing:
                raise RuntimeError("storage down")
            return {"done": 1}

        return run

    purges = Purges({name: purge(name) for name in PURGES}, every=every, clock=clock)
    return purges, clock, runs


def _loop(purges: Purges, clock: Clock, *, days: int) -> None:
    for _ in range(days * 2880 + 1):
        purges.tick()
        clock.now += timedelta(seconds=30)


def test_a_thirty_second_loop_runs_every_purge_once_a_day():
    purges, clock, runs = _pass(_default_every())
    _loop(purges, clock, days=2)
    assert runs == {name: [START, START + DAY, START + 2 * DAY] for name in PURGES}


def test_a_failed_purge_does_not_cost_the_others_their_run():
    purges, clock, runs = _pass(DAY, failing=PURGES[0])
    _loop(purges, clock, days=1)
    assert runs == {name: [START, START + DAY] for name in PURGES}


def test_zero_turns_every_purge_off():
    purges, clock, runs = _pass(timedelta(0))
    _loop(purges, clock, days=2)
    assert runs == {name: [] for name in PURGES}


def test_the_setting_defaults_to_one_day(monkeypatch):
    for name in ("CUADRAO", "ARGUS"):
        monkeypatch.delenv(f"{name}_DOCUMENT_PURGE_EVERY_SECONDS", raising=False)
    assert DocumentJobSettings().purge_every_seconds == 86400
    monkeypatch.setenv(SETTING, "0")
    assert DocumentJobSettings().purge_every_seconds == 0


def test_the_retention_windows_are_seven_and_thirty_days():
    assert PURGE_AFTER == held.PURGE_AFTER == timedelta(days=7)
    assert lifecycle.REOPEN_WINDOW == timedelta(days=30)


def test_the_worker_pass_runs_the_closed_business_purge_and_the_erasure_retries(
    monkeypatch,
):
    monkeypatch.setenv("CUADRAO_WHATSAPP_INTAKE_ENABLED", "false")
    clock, deletions = Clock(), Mock()
    deletions.resume_pending.return_value = dict(done=1)
    documents = Mock(return_value=dict(purged=0))
    monkeypatch.setattr(DocumentExpiry, "run", documents)
    purges = document_worker.purges(
        Mock(), None, lambda: deletions, every=_default_every(), clock=clock
    )
    assert tuple(purges.purges) == PURGES
    _loop(purges, clock, days=1)
    assert deletions.resume_pending.call_count == documents.call_count == 2


def test_deletion_settings_that_cannot_build_the_service_fail_only_that_purge(
    monkeypatch,
):
    monkeypatch.setenv("CUADRAO_WHATSAPP_INTAKE_ENABLED", "false")
    documents = Mock(return_value=dict(purged=0))
    monkeypatch.setattr(DocumentExpiry, "run", documents)
    unbuilt = Mock(side_effect=RuntimeError("a deletion setting is missing"))
    purges = document_worker.purges(
        Mock(), None, unbuilt, every=_default_every(), clock=Clock()
    )
    purges.tick()
    assert documents.call_count == unbuilt.call_count == 1


def _callers(*names: str) -> dict[str, set[str]]:
    """The files under src, workflows and scripts that call each name."""

    callers: dict[str, set[str]] = {name: set() for name in names}
    for folder in ("src", "workflows", "scripts"):
        for path in (ROOT / folder).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                called = getattr(node.func, "attr", getattr(node.func, "id", ""))
                if called in callers:
                    callers[called].add(path.relative_to(ROOT).as_posix())
    return callers


def test_nothing_but_the_worker_pass_schedules_a_purge():
    callers = _callers(
        "DocumentExpiry", "HeldFileExpiry", "resume_pending", "PostgresBusinessPurge"
    )
    assert callers["DocumentExpiry"] == callers["HeldFileExpiry"] == {WORKER}
    assert callers["resume_pending"] == {WORKER}
    # The closed-Business sweep is built, and so runs, inside the deletion
    # service only, behind ``resume_pending``.
    assert callers["PostgresBusinessPurge"] == {
        "src/argus/domain/account_deletion/service.py"
    }
    for purge in (DocumentExpiry, HeldFileExpiry):
        assert not {"tick", "every", "_next"} & set(vars(purge))
        assert not {"every", "clock"} & set(inspect.signature(purge).parameters)


def test_no_hosted_declaration_repeats_the_cadence():
    """The default in ``documents/config.py`` is the one place the number lives."""

    blueprint = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))
    for service in blueprint["services"]:
        assert service["type"] != "cron"
        assert SETTING not in {entry.get("key") for entry in service.get("envVars", [])}
    manifest = json.loads(
        (ROOT / "scripts/ops/staging_env_manifest.json").read_text(encoding="utf-8")
    )
    assert SETTING not in json.dumps(manifest)
    assert f"\n{SETTING}=" not in (ROOT / ".env.example").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_upkeep_runs_while_extraction_is_off_and_survives_a_failure(monkeypatch):
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", "false")
    calls: list[str] = []

    class Jobs:
        def sweep(self) -> None:
            calls.append("sweep")

    def upkeep() -> None:
        calls.append("upkeep")
        raise RuntimeError("storage down")

    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(sweep_forever(Jobs(), 0.01, upkeep), 0.1)
    assert calls and set(calls) == {"upkeep"}


def test_a_failed_upkeep_pass_does_not_cost_the_next_its_turn():
    calls = []

    def fails() -> None:
        calls.append("fails")
        raise RuntimeError("store down")

    in_turn(fails, lambda: calls.append("next"))()
    assert calls == ["fails", "next"]
