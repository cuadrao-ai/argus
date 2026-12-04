"""Captures of different files run together, up to the configured bound, and
the same bytes sent twice at once are still one document."""

from __future__ import annotations

import asyncio
import threading

import pytest
from argus.domain.ingestion.documents.config import (
    load_document_extraction_settings,
)
from argus.domain.ingestion.documents.service import DocumentsService
from argus.domain.owner_scope import PERSONAL
from faker import Faker

from tests.ingestion.test_document_service import rig

__all__ = ["rig"]

fake = Faker()


def _pdf() -> bytes:
    return b"%PDF-1.4\n" + fake.binary(length=64)


async def _send(service: DocumentsService, user: str, content: bytes):
    return await service.upload(
        user_id=user,
        content=content,
        filename=fake.file_name(extension="pdf"),
        media_type="application/pdf",
        scope=PERSONAL,
    )


class _Gate:
    """Counts the captures inside the store at once and holds each one there."""

    def __init__(self, store, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
        self.inside = self.most = 0
        self.release = threading.Event()
        self._lock = threading.Lock()
        original = store.capture

        def held(**kwargs):  # noqa: ANN003, ANN202
            with self._lock:
                self.inside += 1
                self.most = max(self.most, self.inside)
            try:
                assert self.release.wait(5)
                return original(**kwargs)
            finally:
                with self._lock:
                    self.inside -= 1

        monkeypatch.setattr(store, "capture", held)

    async def reaches(self, count: int) -> bool:
        for _ in range(200):
            if self.inside >= count:
                return True
            await asyncio.sleep(0.005)
        return False


@pytest.mark.asyncio
async def test_two_people_save_different_files_at_once(rig, monkeypatch) -> None:
    service = rig[0]
    gate = _Gate(service.store, monkeypatch)
    sends = [
        asyncio.create_task(_send(service, fake.uuid4(), _pdf())) for _ in range(2)
    ]
    try:
        assert await gate.reaches(2), "the second save waited for the first"
    finally:
        gate.release.set()
        outcomes = await asyncio.gather(*sends)
    assert [outcome.replayed for outcome in outcomes] == [False, False]


@pytest.mark.asyncio
async def test_saves_at_once_stop_at_the_configured_bound(rig, monkeypatch) -> None:
    service = rig[0]
    bound = load_document_extraction_settings().captures_at_once
    gate = _Gate(service.store, monkeypatch)
    sends = [
        asyncio.create_task(_send(service, fake.uuid4(), _pdf()))
        for _ in range(bound + 2)
    ]
    try:
        assert await gate.reaches(bound)
        await asyncio.sleep(0.05)
        assert gate.inside == bound
    finally:
        gate.release.set()
        await asyncio.gather(*sends)
    assert gate.most == bound


@pytest.mark.asyncio
async def test_the_same_bytes_sent_twice_at_once_are_one_document(rig) -> None:
    service, hub, _, _ = rig
    user, content = fake.uuid4(), _pdf()
    outcomes = await asyncio.gather(*(_send(service, user, content) for _ in range(6)))
    assert sorted(outcome.replayed for outcome in outcomes) == [False] + [True] * 5
    assert len({outcome.connection_id for outcome in outcomes}) == 1
    assert len(hub.connections.list(user_id=user, scope=PERSONAL)) == 1
