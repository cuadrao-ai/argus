"""A payload-free wake for the durable document queue."""

from __future__ import annotations

import asyncio

from loguru import logger
from psycopg import Error

from argus.domain.db_timing import connect_document_listener

#: Notified with ``pg_notify`` in the transaction that queues the work.
CHANNEL = "cuadrao_document_jobs"
CLOSE_SECONDS = 1.0
CANCEL_RETRY_SECONDS = 0.05


class DocumentWake:
    """One socket per worker. The existing pull loop also retries broken sockets."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self.notified = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def arm(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._listen())

    async def close(self) -> None:
        """Waits at most ``CLOSE_SECONDS``. psycopg's socket waits on Python
        3.10 can return through a cancel, so one cancel may not end the task."""

        task, self._task = self._task, None
        if task is None:
            return
        loop = asyncio.get_running_loop()
        deadline = loop.time() + CLOSE_SECONDS
        while not task.done() and (left := deadline - loop.time()) > 0:
            task.cancel()
            await asyncio.wait({task}, timeout=min(CANCEL_RETRY_SECONDS, left))
        if not task.done():
            logger.warning("Document listener outlived its stop; shutdown continues")

    async def _listen(self) -> None:
        try:
            async with await connect_document_listener(self.database_url) as connection:
                await connection.execute("LISTEN cuadrao_document_jobs")
                async for _ in connection.notifies():
                    self.notified.set()
        except (Error, OSError) as error:
            logger.warning(
                "Document listener unavailable; polling continues failure_mode={}",
                type(error).__name__,
            )
