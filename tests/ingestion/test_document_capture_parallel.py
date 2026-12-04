"""Captures of different files run together, up to the bound, and the same
bytes sent twice at once are still one document of one type."""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import pytest
from argus.api import documents as documents_api
from argus.domain.connection_budget import budget_for
from argus.domain.ingestion.documents.config import (
    CAPTURES_AT_ONCE,
    DocumentExtractionSettings,
)
from argus.domain.ingestion.documents.extractor import DocumentExtractor
from argus.domain.ingestion.documents.service import (
    DocumentServiceError,
    DocumentsService,
)
from argus.domain.owner_scope import PERSONAL
from faker import Faker

from tests.ingestion.test_document_service import rig

__all__ = ["rig"]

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


def _api_service(rig, monkeypatch, database_url: str) -> DocumentsService:
    """The API's service over a Business pool sized for ``database_url``. The
    saves go to the rig's memory store, so the pool is never borrowed from."""

    memory, hub = rig[0], rig[1]
    pool = SimpleNamespace(max_size=budget_for(database_url).business.max_size)
    monkeypatch.setattr(documents_api.api_state, "PERSISTENCE_MODE", "supabase")
    monkeypatch.setattr(
        documents_api.api_state,
        "supabase_gateway",
        SimpleNamespace(
            client=SimpleNamespace(storage=SimpleNamespace(from_=lambda _bucket: None))
        ),
    )
    service = documents_api._service_over(
        SimpleNamespace(state=SimpleNamespace(financial_accounts_pool=pool)),
        hub,
        DocumentExtractor(DocumentExtractionSettings(enabled=False)),
    )
    service.store = memory.store
    return service


@pytest.mark.parametrize(
    ("database_url", "bound"),
    [
        ("postgresql://postgres.ref:x@pooler.example.test:6543/postgres", 4),
        ("postgresql://postgres.ref:x@pooler.example.test:5432/postgres", 2),
    ],
    ids=["transaction", "session"],
)
@pytest.mark.asyncio
async def test_saves_at_once_leave_a_business_connection_free_in_each_pooler_mode(
    rig, monkeypatch, database_url: str, bound: int
) -> None:
    service = _api_service(rig, monkeypatch, database_url)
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
async def test_saves_at_once_stop_at_the_bound(rig, monkeypatch) -> None:
    service = rig[0]
    bound = CAPTURES_AT_ONCE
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


@pytest.mark.asyncio
async def test_the_same_bytes_sent_as_a_sale_and_a_purchase_at_once_keep_one_type(
    rig, monkeypatch
) -> None:
    service = rig[0]
    user, content = fake.uuid4(), _pdf()
    gate = _Gate(service.store, monkeypatch)
    sends = [
        asyncio.create_task(_send(service, user, content, document_type))
        for document_type in ("venta", "recibo")
    ]
    try:
        assert await gate.reaches(2)
    finally:
        gate.release.set()
        results = await asyncio.gather(*sends, return_exceptions=True)
    refused = [item for item in results if isinstance(item, DocumentServiceError)]
    saved = [item for item in results if not isinstance(item, BaseException)]
    assert [error.code for error in refused] == ["document_type_conflict"], results
    assert len(saved) == 1
    kept = service.get(
        user_id=user, connection_id=saved[0].connection_id, scope=PERSONAL
    )
    assert kept.document_type == ("venta", "recibo")[results.index(saved[0])]
