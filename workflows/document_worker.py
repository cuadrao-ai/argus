"""A standalone document reader: ``python -m workflows.document_worker``.

It is the only process that reads receipts: the API records each read as an
attempt on its row and never reads it. Every worker pulls under the same
``max_reads`` cap. SIGTERM stops the pulls and gives reads in flight
``drain_seconds``. Its sweep loop also runs the document purges in one pass, at
most once a day (``Purges``), and starts again, at most once every ten minutes,
the reads a spent Business read budget left waiting.
The same sweep moves saved WhatsApp files' reactions, sends grouped WhatsApp
intake replies and expires their state.
"""

from __future__ import annotations

import asyncio
import os
import signal
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from functools import partial
from typing import Any

import httpx
from argus.api.whatsapp import build_whatsapp_intake
from argus.domain.business.actions.document_purge import DocumentExpiry
from argus.domain.connection_budget import budget_for, document_listener_url
from argus.domain.db_timing import TimedConnectionPool
from argus.domain.ingestion.documents.config import load_document_job_settings
from argus.domain.ingestion.documents.wake import DocumentWake
from argus.domain.ingestion.documents.worker import DocumentWorker
from argus.domain.ingestion.whatsapp.config import (
    load_whatsapp_settings,
    validate_whatsapp_startup,
)
from argus.domain.ingestion.whatsapp.document_step import FailureReplyUpkeep
from argus.domain.ingestion.whatsapp.held import HeldFileExpiry
from argus.domain.ingestion.whatsapp.landing import land_owed
from argus.domain.ingestion.whatsapp.reactions import PostgresReactions
from argus.domain.ingestion.whatsapp.reply_groups_postgres import PostgresReplyGroups
from argus.domain.ingestion.whatsapp.store_postgres import PostgresWhatsAppStore
from argus.llm.openrouter_key_policy import validate_hosted_openrouter_configuration
from argus.log_sink import configure_logging
from loguru import logger

from workflows.document_job import postgres_documents_service, storage_source_objects
from workflows.held_recheck import HeldRecheck
from workflows.read_resume import ReadResume


def require_database_url() -> str:
    database_url = (os.getenv("ARGUS_WORKFLOW_DATABASE_URL") or os.getenv("DATABASE_URL") or "").strip()
    if not database_url:
        raise RuntimeError("The document worker needs a database URL.")
    return database_url


def in_turn(*passes: Callable[[], object]) -> Callable[[], None]:
    """One upkeep for the sweep loop. Each pass paces itself, and one that
    fails does not cost the next its turn."""

    def upkeep() -> None:
        for work in passes:
            try:
                work()
            except Exception as error:  # noqa: BLE001
                logger.warning(
                    "Document upkeep pass failed",
                    work=getattr(work, "__qualname__", repr(work)),
                    failure_mode=type(error).__name__,
                )

    return upkeep


class Purges:
    """The document purges, in one pass, at most once per ``every``. This pass
    is the only schedule they have, and ``purge_every_seconds`` is its only
    interval. Zero turns them off. A purge that fails waits for the next pass
    and does not cost the other its run."""

    def __init__(
        self,
        purges: Mapping[str, Callable[[datetime], Mapping[str, int]]],
        *,
        every: timedelta,
        clock: Callable[[], datetime],
    ) -> None:
        self.purges, self.every, self.clock = purges, every, clock
        self._next: datetime | None = None

    def tick(self) -> None:
        now = self.clock()
        if self.every <= timedelta(0) or (self._next is not None and now < self._next):
            return
        self._next = now + self.every
        counts: dict[str, Mapping[str, int]] = {}
        for name, purge in self.purges.items():
            try:
                counts[name] = purge(now)
            except Exception as error:  # noqa: BLE001
                logger.warning(
                    "Purge failed; the next pass retries it",
                    purge=name,
                    failure_mode=type(error).__name__,
                )
        logger.info("Purge pass {}", counts)


def purges(
    pool: Any, objects: Any, *, every: timedelta, clock: Callable[[], datetime]
) -> Purges:
    """The worker's one purge pass. The closed-Business purge and the account
    deletion retries are not in it: an operator runs those by hand."""

    return Purges(
        {
            "deleted_documents": DocumentExpiry(pool, objects).run,
            "held_files": HeldFileExpiry(pool, objects).run,
        },
        every=every,
        clock=clock,
    )


async def serve() -> None:
    settings = load_document_job_settings()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    database_url = require_database_url()
    listener_url = document_listener_url(database_url)
    wake = DocumentWake(listener_url) if listener_url is not None else None
    if wake is None:
        logger.warning("No document listener session endpoint; polling continues")
    with TimedConnectionPool(
        database_url, budget_for(database_url).worker(settings.max_reads)
    ) as pool:
        objects = storage_source_objects()
        service = postgres_documents_service(pool, objects)
        purge_pass = purges(
            pool,
            objects,
            every=timedelta(seconds=settings.purge_every_seconds),
            clock=service.hub.clock,
        )
        whatsapp = load_whatsapp_settings()
        landing = whatsapp.intake_ready
        replies = (
            FailureReplyUpkeep(
                PostgresReplyGroups(pool),
                clock=service.hub.clock,
                reactions=PostgresReactions(pool),
            )
            if landing
            else None
        )
        async with httpx.AsyncClient() as client:
            intake = (
                build_whatsapp_intake(
                    whatsapp,
                    documents=service,
                    store=PostgresWhatsAppStore(pool),
                    client=client,
                    box=whatsapp.sealing_box,
                )
                if landing
                and whatsapp.access_token
                and whatsapp.sender_key
                and whatsapp.phone_number_id
                else None
            )

            def download_due() -> None:
                assert worker.landings is not None
                loop.call_soon_threadsafe(worker.landings.download_wanted.set)

            async def download() -> bool:
                assert intake is not None
                return bool(await intake.download_due(limit=8, budget_seconds=45))

            passes = [purge_pass.tick, ReadResume(service).tick]
            if replies is not None:
                passes += [
                    replies.cleanup,
                    HeldRecheck(service, download_due if intake is not None else None).tick,
                ]
            upkeep = in_turn(*passes)
            worker = DocumentWorker(
                service,
                settings,
                upkeep,
                scheduled_upkeep=replies.send_due if replies is not None else None,
                wake=wake,
                land=partial(
                    land_owed,
                    service,
                    download_due=download_due if intake is not None else None,
                    reaction_due=replies.react_due if replies is not None and whatsapp.replies_ready else None,
                )
                if landing
                else None,
                download=download if intake is not None else None,
            )
            await worker.run(stop)


def main() -> None:
    configure_logging()
    validate_hosted_openrouter_configuration()
    validate_whatsapp_startup(webhook=False)
    asyncio.run(serve())


if __name__ == "__main__":
    main()
