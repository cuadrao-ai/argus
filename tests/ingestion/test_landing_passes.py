"""When the document worker makes a WhatsApp landing pass (#2952)."""

from __future__ import annotations

import asyncio
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from argus.domain.ingestion.documents import worker as worker_module
from argus.domain.ingestion.documents.config import DocumentJobSettings
from argus.domain.ingestion.documents.jobs import LandingPasses, sweep_forever
from argus.domain.ingestion.documents.worker import DocumentWorker


class Turns:
    """Work that says when two pieces of it ran at the same moment."""

    def __init__(self) -> None:
        self.ran: list[str] = []
        self.overlapped = False
        self._inside = threading.Lock()

    def take(self, name: str) -> None:
        if not self._inside.acquire(blocking=False):
            self.overlapped = True
            return
        try:
            self.ran.append(name)
            time.sleep(0.01)
        finally:
            self._inside.release()


async def until(done, seconds: float = 2.0) -> None:  # noqa: ANN001
    async def poll() -> None:
        while not done():
            await asyncio.sleep(0.005)

    await asyncio.wait_for(poll(), seconds)


async def stopped(task: asyncio.Task) -> None:
    task.cancel()
    await asyncio.wait({task})


@pytest.mark.asyncio
@pytest.mark.parametrize("extraction", ["true", "false"])
async def test_a_pass_runs_at_the_start_and_when_asked_and_never_beside_a_sweep(
    monkeypatch: pytest.MonkeyPatch, extraction: str
) -> None:
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", extraction)
    turns = Turns()
    jobs = SimpleNamespace(sweep=lambda: turns.take("sweep"))
    landings = LandingPasses(lambda: turns.take("land"))
    landings.wanted.set()
    sweeper = asyncio.create_task(
        sweep_forever(jobs, 0.02, lambda: turns.take("upkeep"), None, landings)
    )
    try:
        await until(lambda: "upkeep" in turns.ran)
        assert turns.ran[0] == "land"
        for asked in (2, 3):
            landings.wanted.set()
            await until(lambda asked=asked: turns.ran.count("land") == asked)
        await asyncio.sleep(0.1)
    finally:
        await stopped(sweeper)
    assert turns.ran.count("land") == 3 and not turns.overlapped
    assert ("sweep" in turns.ran) == (extraction == "true")


@pytest.mark.asyncio
async def test_a_pass_that_fails_does_not_stop_the_sweep_or_the_next_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", "true")
    calls: list[str] = []

    def land() -> None:
        calls.append("land")
        raise RuntimeError("database away")

    jobs = SimpleNamespace(sweep=lambda: calls.append("sweep"))
    landings = LandingPasses(land)
    landings.wanted.set()
    sweeper = asyncio.create_task(sweep_forever(jobs, 0.01, None, None, landings))
    try:
        await until(lambda: "sweep" in calls)
        landings.wanted.set()
        await until(lambda: calls.count("land") == 2)
    finally:
        await stopped(sweeper)
    assert calls[0] == "land"


@pytest.mark.asyncio
async def test_no_pass_runs_on_a_timer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", "true")
    calls: list[str] = []
    jobs = SimpleNamespace(sweep=lambda: calls.append("sweep"))
    landings = LandingPasses(lambda: calls.append("land"))
    sweeper = asyncio.create_task(sweep_forever(jobs, 0.01, None, None, landings))
    try:
        await until(lambda: calls.count("sweep") >= 5)
    finally:
        await stopped(sweeper)
    assert "land" not in calls


class Wake:
    """A listener a test notifies by hand."""

    def __init__(self) -> None:
        self.notified = asyncio.Event()

    def arm(self) -> None:
        pass

    async def close(self) -> None:
        pass


@pytest.mark.asyncio
async def test_the_worker_asks_for_a_pass_at_its_start_and_on_each_notification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", "false")
    asked: list[bool] = []

    async def sweep(jobs, interval, upkeep, scheduled, landings) -> None:  # noqa: ANN001
        while True:
            await landings.wanted.wait()
            landings.wanted.clear()
            asked.append(True)

    monkeypatch.setattr(worker_module, "sweep_forever", sweep)
    service = SimpleNamespace(
        store=SimpleNamespace(pull=Mock(return_value=None)),
        hub=SimpleNamespace(clock=lambda: datetime.now(timezone.utc)),
    )
    wake = Wake()
    worker = DocumentWorker(service, DocumentJobSettings(), wake=wake, land=Mock())
    stop = asyncio.Event()
    running = asyncio.create_task(worker.run(stop))
    try:
        await until(lambda: len(asked) == 1)
        for expected in (2, 3):
            wake.notified.set()
            await until(lambda expected=expected: len(asked) == expected)
    finally:
        stop.set()
        await asyncio.wait_for(running, 5)
    service.store.pull.assert_not_called()


@pytest.mark.asyncio
async def test_full_download_pass_continues_after_giving_scheduled_work_its_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", "false")
    loop = asyncio.get_running_loop()
    calls: list[str] = []
    remaining = 17

    def land() -> None:
        if remaining:
            loop.call_soon_threadsafe(landings.download_wanted.set)

    async def download() -> bool:
        nonlocal remaining
        remaining -= min(8, remaining)
        calls.append("download")
        return bool(remaining)

    def scheduled() -> None:
        calls.append("scheduled")

    landings = LandingPasses(land, download=download)
    landings.wanted.set()
    sweeper = asyncio.create_task(
        sweep_forever(SimpleNamespace(), 30, None, scheduled, landings)
    )
    try:
        await until(lambda: not remaining, seconds=0.4)
    finally:
        await stopped(sweeper)
    assert calls[:6] == ["download", "scheduled"] * 3
