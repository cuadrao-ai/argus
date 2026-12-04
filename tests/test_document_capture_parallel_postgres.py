"""Captures on real Postgres: different files of one owner are written
together, the same bytes are written by one capture at a time and stay one
document of one type, and an erase waits for a capture in flight."""

from __future__ import annotations

import asyncio
import threading

import pytest
from argus.domain.ingestion.documents.objects import owner_prefix
from argus.domain.ingestion.documents.service import (
    DocumentServiceError,
    DocumentsService,
)
from argus.domain.owner_scope import PERSONAL
from faker import Faker

from tests import test_document_source_objects_postgres as sources

pytestmark = sources.pytestmark
rig = sources.rig
fake = Faker()


def _pdf() -> bytes:
    return b"%PDF-1.4\n" + fake.binary(length=64)


async def _send(
    service: DocumentsService, user: str, content: bytes, document_type=None
):
    return await service.upload(
        user_id=user,
        content=content,
        filename=fake.file_name(extension="pdf"),
        media_type="application/pdf",
        scope=PERSONAL,
        document_type=document_type,
    )


class _HeldPuts:
    """Holds every object write open and counts the writes open at once,
    in all and for one path."""

    def __init__(self, objects, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
        self.open: list[str] = []
        self.most = self.most_per_path = 0
        self.release = threading.Event()
        self._lock = threading.Lock()
        put = objects.put

        def held(path: str, content: bytes, media_type: str) -> None:
            with self._lock:
                self.open.append(path)
                self.most = max(self.most, len(self.open))
                self.most_per_path = max(self.most_per_path, self.open.count(path))
            try:
                assert self.release.wait(10)
                put(path, content, media_type)
            finally:
                with self._lock:
                    self.open.remove(path)

        monkeypatch.setattr(objects, "put", held)

    async def reaches(self, count: int, seconds: float = 3.0) -> bool:
        for _ in range(int(seconds / 0.01)):
            if len(self.open) >= count:
                return True
            await asyncio.sleep(0.01)
        return False


def _documents(rig: dict) -> int:
    with rig["pool"].connection() as connection:
        return connection.execute(
            "select count(*) from public.financial_document_extractions where user_id=%s",
            (rig["owner"],),
        ).fetchone()[0]


@pytest.mark.asyncio
async def test_one_owner_writes_different_files_at_once(rig: dict, monkeypatch) -> None:
    puts = _HeldPuts(rig["objects"], monkeypatch)
    sends = [
        asyncio.create_task(_send(rig["service"], rig["owner"], _pdf()))
        for _ in range(3)
    ]
    try:
        assert await puts.reaches(3), "one file's write waited for another's"
    finally:
        puts.release.set()
        outcomes = await asyncio.gather(*sends)
    assert [outcome.replayed for outcome in outcomes] == [False] * 3
    assert _documents(rig) == 3
    assert len(sources._paths(rig["pool"], owner_prefix(rig["owner"]))) == 3


@pytest.mark.asyncio
async def test_the_same_bytes_at_once_are_one_document_written_one_at_a_time(
    rig: dict, monkeypatch
) -> None:
    puts = _HeldPuts(rig["objects"], monkeypatch)
    content = _pdf()
    sends = [
        asyncio.create_task(_send(rig["service"], rig["owner"], content))
        for _ in range(4)
    ]
    try:
        assert await puts.reaches(1)
        await asyncio.sleep(0.3)
        assert len(puts.open) == 1
    finally:
        puts.release.set()
        outcomes = await asyncio.gather(*sends)
    assert sorted(outcome.replayed for outcome in outcomes) == [False, True, True, True]
    assert len({outcome.connection_id for outcome in outcomes}) == 1
    assert puts.most_per_path == 1
    assert _documents(rig) == 1
    assert len(sources._paths(rig["pool"], owner_prefix(rig["owner"]))) == 1


@pytest.mark.asyncio
async def test_the_same_bytes_sent_as_a_sale_and_a_purchase_at_once_keep_one_type(
    rig: dict, monkeypatch
) -> None:
    service, owner, content = rig["service"], rig["owner"], _pdf()
    capture = service.store.capture
    both = threading.Barrier(2)

    def together(**kwargs):  # noqa: ANN003, ANN202
        both.wait(10)
        return capture(**kwargs)

    monkeypatch.setattr(service.store, "capture", together)
    results = await asyncio.gather(
        *(_send(service, owner, content, kind) for kind in ("venta", "recibo")),
        return_exceptions=True,
    )
    refused = [item for item in results if isinstance(item, DocumentServiceError)]
    saved = [item for item in results if not isinstance(item, BaseException)]
    assert [error.code for error in refused] == ["document_type_conflict"], results
    assert len(saved) == 1
    kept = service.get(
        user_id=owner, connection_id=saved[0].connection_id, scope=PERSONAL
    )
    assert kept.document_type == ("venta", "recibo")[results.index(saved[0])]
    assert _documents(rig) == 1
    assert len(sources._paths(rig["pool"], owner_prefix(owner))) == 1


@pytest.mark.asyncio
async def test_an_erase_waits_for_a_capture_in_flight_and_leaves_nothing(
    rig: dict, monkeypatch
) -> None:
    owner, service, hub = rig["owner"], rig["service"], rig["hub"]
    first = await _send(service, owner, _pdf())
    puts = _HeldPuts(rig["objects"], monkeypatch)
    second = asyncio.create_task(_send(service, owner, _pdf()))
    assert await puts.reaches(1)
    erase = asyncio.create_task(
        asyncio.to_thread(
            hub.disconnect, user_id=owner, connection_id=first.connection_id, scope=PERSONAL
        )
    )
    await asyncio.sleep(0.3)
    try:
        assert not erase.done(), "the erase ran beside a capture's write"
    finally:
        puts.release.set()
        await second
        await erase
    assert _documents(rig) == 1
    assert len(sources._paths(rig["pool"], owner_prefix(owner))) == 1
