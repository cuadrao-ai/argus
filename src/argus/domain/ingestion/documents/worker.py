"""The one way a queued receipt gets read: a loop that pulls waiting attempts.

Only ``python -m workflows.document_worker`` runs one; the API never does. Every
worker pulls from the same rows through ``store.pull``, which holds
``max_reads`` across every puller. While the read breaker is open a pulled
read goes straight back to the queue, so the breaker sits in front of those
shared slots. A stop takes no new read, gives reads in
flight ``drain_seconds`` to finish and cancels the rest, which releases their
leases for the next boot's sweep.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from datetime import datetime

from loguru import logger

from argus.domain.ingestion.documents.breaker import ask_breaker
from argus.domain.ingestion.documents.config import (
    CANCEL_SECONDS,
    DocumentJobSettings,
    load_document_extraction_settings,
)
from argus.domain.ingestion.documents.jobs import (
    LandingPasses,
    PreparationJobs,
    hold_back,
    run_attempt,
    sweep_forever,
)
from argus.domain.ingestion.documents.service import DocumentsService
from argus.domain.ingestion.documents.wake import DocumentWake
from argus.observability.envelope import capture_exception

POLL_SECONDS = 1.0


class DocumentWorker:
    def __init__(
        self,
        service: DocumentsService,
        settings: DocumentJobSettings,
        upkeep: Callable[[], object] | None = None,
        scheduled_upkeep: Callable[[], datetime | None] | None = None,
        *,
        wake: DocumentWake | None = None,
        land: Callable[[], object] | None = None,
        download: Callable[[], Awaitable[bool]] | None = None,
    ) -> None:
        self.service, self.settings, self.upkeep = service, settings, upkeep
        self.scheduled_upkeep = scheduled_upkeep
        self.wake = wake
        #: Lands the assigned files that wait: asked for at the start and on
        #: each notification, never on a timer of its own.
        self.landings = (
            LandingPasses(land, download=download) if land is not None else None
        )
        self.reads: set[asyncio.Task[str]] = set()

    async def run(self, stop: asyncio.Event) -> None:
        jobs = PreparationJobs(self.service)
        if self.landings is not None:
            # A notification sent while no worker listened is lost.
            self.landings.wanted.set()
        sweeper = asyncio.create_task(
            sweep_forever(
                jobs,
                self.settings.sweep_seconds,
                self.upkeep,
                self.scheduled_upkeep,
                self.landings,
            )
        )
        logger.info(
            "Document worker started max_reads={} malloc_arena_max_present={}",
            self.settings.max_reads,
            os.getenv("MALLOC_ARENA_MAX") is not None,
        )
        delay = POLL_SECONDS
        try:
            while not stop.is_set():
                if self.wake is not None:
                    self.wake.arm()
                found = await self._pull(stop)
                if found or self.reads:
                    delay = POLL_SECONDS
                if await self._nap(stop, delay) and self.landings is not None:
                    self.landings.wanted.set()
                delay = min(delay * 2, self.settings.idle_poll_seconds)
        finally:
            if self.wake is not None:
                await self.wake.close()
            sweeper.cancel()
            # Waiting, not awaiting, so a cancel of this loop is never mistaken
            # for the sweeper's own.
            await asyncio.wait({sweeper})
        await self._drain()

    async def _nap(self, stop: asyncio.Event, seconds: float) -> bool:
        """Whether a notification ended the wait."""
        waiting = {asyncio.create_task(stop.wait())}
        signal, woken = None, False
        # A landing needs no read slot, so a worker that lands always listens.
        if self.wake is not None and (
            self.landings is not None or len(self.reads) < self.settings.max_reads
        ):
            signal = asyncio.create_task(self.wake.notified.wait())
            waiting.add(signal)
        try:
            done, _ = await asyncio.wait(
                waiting, timeout=seconds, return_when=asyncio.FIRST_COMPLETED
            )
            woken = signal in done and self.wake is not None
            if woken:
                self.wake.notified.clear()
        finally:
            for task in waiting:
                task.cancel()
            await asyncio.gather(*waiting, return_exceptions=True)
        return woken

    async def _pull(self, stop: asyncio.Event) -> bool:
        # As in the sweep: with extraction off a queued read neither runs nor fails.
        if not load_document_extraction_settings().enabled:
            return False
        found = False
        clock = self.service.hub.clock
        while len(self.reads) < self.settings.max_reads and not stop.is_set():
            try:
                pulled = await asyncio.to_thread(self._take, clock())
            except Exception as error:
                capture_exception(error, job="document_read_pull")
                logger.warning(
                    "Document read pull failed failure_mode={}", type(error).__name__
                )
                return True  # Retry failures at the existing busy pace.
            if pulled is None:
                return found
            found = True
            read = asyncio.create_task(self._read(*pulled))
            self.reads.add(read)
            read.add_done_callback(self.reads.discard)
        return found

    def _take(self, now: datetime) -> tuple[str, str] | None:
        """The next read to run. The breaker is asked only once a read was
        pulled, so an idle worker never reads it. A read pulled while it is
        open is put back to wait, unsent and uncharged."""
        store = self.service.store
        while (pulled := store.pull(now=now, cap=self.settings.max_reads)) is not None:
            until = ask_breaker(self.service.read_breaker, "paused_until", now)
            if until is None or not hold_back(self.service, *pulled, until):
                return pulled
        return None

    async def _read(self, connection_id: str, attempt_id: str) -> str:
        outcome = await run_attempt(self.service, connection_id, attempt_id)
        logger.info(
            "Document read finished connection_id={} outcome={}", connection_id, outcome
        )
        return outcome

    async def _drain(self) -> None:
        if not self.reads:
            return
        _, late = await asyncio.wait(set(self.reads), timeout=self.settings.drain_seconds)
        if late:
            logger.warning("Document reads outlived the drain count={}", len(late))
            for read in late:
                read.cancel()
            await asyncio.wait(late, timeout=CANCEL_SECONDS)
