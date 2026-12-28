"""One person opens many images while this server is still building one."""

from __future__ import annotations

import asyncio
import threading
from itertools import cycle

import httpx
import pytest
from argus.domain.ingestion.documents import rebuilt
from fastapi import FastAPI

# More than the threads a server gives its handlers.
OPENED_AT_ONCE = 45


def open_many_beside(
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    paths: list[str],
    other: str,
    headers: dict[str, str] | None = None,
) -> tuple[httpx.Response, list[httpx.Response]]:
    """``other``'s answer while ``paths`` wait for their image, then theirs."""
    produce, started, finish = rebuilt.rebuild_image, threading.Event(), threading.Event()

    def held_back(content: bytes, media_type: str) -> bytes:
        started.set()
        assert finish.wait(20)
        return produce(content, media_type)

    monkeypatch.setattr(rebuilt, "rebuild_image", held_back)

    async def visit() -> tuple[httpx.Response, list[httpx.Response]]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", headers=headers, timeout=30
        ) as client:
            openings = [
                asyncio.create_task(client.get(path))
                for path, _ in zip(cycle(paths), range(OPENED_AT_ONCE))
            ]
            try:
                assert await asyncio.to_thread(started.wait, 10)
                # Every opening has reached its thread or its wait.
                await asyncio.sleep(0.3)
                beside = await asyncio.wait_for(client.get(other), 5)
                assert not any(opening.done() for opening in openings)
            finally:
                finish.set()
            return beside, await asyncio.gather(*openings)

    return asyncio.run(visit())
