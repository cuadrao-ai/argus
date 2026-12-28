"""The document purges ride the documents worker's one purge pass: at most one
run a day, extraction on or off, and nothing at all when its setting is 0.
Nothing else schedules them, and the pass runs nothing else: the closed-Business
purge and the account deletion retries stay with the operator."""

import ast
import asyncio
import inspect
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml
from argus.domain.account_deletion.service import AccountDeletionService
from argus.domain.business.actions.document_purge import DocumentExpiry
from argus.domain.business.contracts.deletion import PURGE_AFTER
from argus.domain.business.purge import PostgresBusinessPurge
from argus.domain.ingestion.documents.config import DocumentJobSettings
from argus.domain.ingestion.documents.jobs import sweep_forever
from argus.domain.ingestion.whatsapp.held import HELD_FILE_WAIT, HeldFileExpiry

from workflows import document_worker
from workflows.document_worker import Purges, in_turn

ROOT = Path(__file__).resolve().parents[2]
START = datetime(2026, 11, 13, 12, tzinfo=timezone.utc)
DAY = timedelta(days=1)
SETTING = "CUADRAO_DOCUMENT_PURGE_EVERY_SECONDS"
PURGES = ("deleted_documents", "held_files")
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


def test_a_thirty_second_loop_runs_each_document_purge_once_a_day():
    purges, clock, runs = _pass(_default_every())
    _loop(purges, clock, days=2)
    assert runs == {name: [START, START + DAY, START + 2 * DAY] for name in PURGES}


def test_a_failed_purge_does_not_cost_the_other_its_run():
    purges, clock, runs = _pass(DAY, failing=PURGES[0])
    _loop(purges, clock, days=1)
    assert runs == {name: [START, START + DAY] for name in PURGES}


def test_zero_turns_the_document_purges_off():
    purges, clock, runs = _pass(timedelta(0))
    _loop(purges, clock, days=2)
    assert runs == {name: [] for name in PURGES}


def test_the_setting_defaults_to_one_day(monkeypatch):
    for name in ("CUADRAO", "ARGUS"):
        monkeypatch.delenv(f"{name}_DOCUMENT_PURGE_EVERY_SECONDS", raising=False)
    assert DocumentJobSettings().purge_every_seconds == 86400
    monkeypatch.setenv(SETTING, "0")
    assert DocumentJobSettings().purge_every_seconds == 0


def test_a_deleted_document_waits_seven_days_and_a_held_file_thirty():
    assert PURGE_AFTER == timedelta(days=7)
    assert HELD_FILE_WAIT == timedelta(days=30)


def test_the_worker_pass_runs_the_document_purges_and_no_deletion_work(monkeypatch):
    monkeypatch.setenv("CUADRAO_WHATSAPP_INTAKE_ENABLED", "false")
    clock = Clock()
    documents, held_files = Mock(return_value={}), Mock(return_value={})
    monkeypatch.setattr(DocumentExpiry, "run", documents)
    monkeypatch.setattr(HeldFileExpiry, "run", held_files)
    manual = {
        "resume_pending": Mock(),
        "closed_business_sweep": Mock(),
        "closed_business_purge": Mock(),
    }
    monkeypatch.setattr(AccountDeletionService, "resume_pending", manual["resume_pending"])
    monkeypatch.setattr(PostgresBusinessPurge, "sweep", manual["closed_business_sweep"])
    monkeypatch.setattr(PostgresBusinessPurge, "purge", manual["closed_business_purge"])
    purges = document_worker.purges(Mock(), None, every=_default_every(), clock=clock)
    assert tuple(purges.purges) == PURGES
    _loop(purges, clock, days=1)
    assert documents.call_count == held_files.call_count == 2
    assert {name: call.call_count for name, call in manual.items()} == dict.fromkeys(
        manual, 0
    )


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


def test_nothing_but_the_worker_pass_schedules_a_document_purge():
    callers = _callers(
        "DocumentExpiry",
        "HeldFileExpiry",
        "resume_pending",
        "PostgresBusinessPurge",
        "build_service",
    )
    assert callers["DocumentExpiry"] == callers["HeldFileExpiry"] == {WORKER}
    # The manual path: only the operator script resumes deletions, and the
    # closed-Business sweep is built inside the deletion service only.
    assert callers["resume_pending"] == {"scripts/ops/resume_account_deletions.py"}
    assert callers["PostgresBusinessPurge"] == {
        "src/argus/domain/account_deletion/service.py"
    }
    assert WORKER not in callers["build_service"]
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
