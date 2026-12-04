"""A standalone document reader: ``python -m workflows.document_worker``.

It is the only process that reads receipts: the API records each read as an
attempt on its row and never reads it. Every worker pulls under the same
``max_reads`` cap. SIGTERM stops the pulls and gives reads in flight
``drain_seconds``. Its sweep loop also runs every purge in one pass, at most
once a day (``Purges``), and starts again, at most once every ten minutes, the
reads a spent Business read budget left waiting.
The same sweep moves saved WhatsApp files' reactions, sends grouped WhatsApp
intake replies and expires their state.
"""

from __future__ import annotations

import asyncio
import signal
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from argus.api.account_deletion_runtime import build_service
from argus.domain.business.actions.document_purge import DocumentExpiry
from argus.domain.connection_budget import budget_for
from argus.domain.db_timing import TimedConnectionPool
from argus.domain.ingestion.documents.config import load_document_job_settings
from argus.domain.ingestion.documents.worker import DocumentWorker
from argus.domain.ingestion.whatsapp.config import validate_whatsapp_startup
from argus.domain.ingestion.whatsapp.document_step import FailureReplyUpkeep
from argus.domain.ingestion.whatsapp.held import HeldFileExpiry
from argus.domain.ingestion.whatsapp.reactions import (
    PostgresReactions,
    SavedFiles,
    file_state,
)
from argus.domain.ingestion.whatsapp.reply_groups_postgres import PostgresReplyGroups
from argus.llm.openrouter_key_policy import validate_hosted_openrouter_configuration
from argus.log_sink import configure_logging
from loguru import logger

from workflows.document_job import (
    postgres_documents_service,
    service_role_client,
    storage_source_objects,
)
from workflows.proof import require_database_url
from workflows.read_resume import ReadResume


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
    """Every purge, in one pass, at most once per ``every``. This pass is the
    only schedule a purge has, and ``purge_every_seconds`` is its only
    interval. Zero turns every purge off. A purge that fails waits for the
    next pass and does not cost the others theirs."""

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
    pool: Any,
    objects: Any,
    deletions: Callable[[], Any],
    *,
    every: timedelta,
    clock: Callable[[], datetime],
) -> Purges:
    """The worker's one purge pass. ``resume_pending`` retries the erasures an
    account deletion still owes and purges the Businesses closed past their
    reopen window. Its service is built inside the pass, so a deletion setting
    that is wrong fails that purge and never stops the worker's reads."""

    return Purges(
        {
            "deleted_documents": DocumentExpiry(pool, objects).run,
            "held_files": HeldFileExpiry(pool, objects).run,
            "erasures_and_closed_businesses": lambda now: deletions().resume_pending(),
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
    with TimedConnectionPool(
        database_url, budget_for(database_url).worker(settings.max_reads)
    ) as pool:
        objects = storage_source_objects()
        service = postgres_documents_service(pool, objects)
        purge_pass = purges(
            pool,
            objects,
            lambda: build_service(pool=pool, supabase_client=service_role_client()),
            every=timedelta(seconds=settings.purge_every_seconds),
            clock=service.hub.clock,
        )
        replies = FailureReplyUpkeep(
            PostgresReplyGroups(pool),
            clock=service.hub.clock,
            reactions=SavedFiles(PostgresReactions(pool), partial(file_state, service)),
        )
        upkeep = in_turn(purge_pass.tick, ReadResume(service).tick, replies.cleanup)
        await DocumentWorker(service, settings, upkeep, scheduled_upkeep=replies.send_due).run(stop)


def main() -> None:
    configure_logging()
    validate_hosted_openrouter_configuration()
    validate_whatsapp_startup(webhook=False)
    asyncio.run(serve())


if __name__ == "__main__":
    main()
