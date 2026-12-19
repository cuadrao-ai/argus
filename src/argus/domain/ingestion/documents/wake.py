"""A payload-free wake for the durable document queue."""

from __future__ import annotations

import asyncio

from loguru import logger
from psycopg import Error

from argus.domain.db_timing import connect_document_listener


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
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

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
