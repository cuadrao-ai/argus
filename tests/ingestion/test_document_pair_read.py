"""Two files joined as one receipt are read once, together, in one request."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from argus.domain.ingestion.connections import InMemoryConnectionRepository
from argus.domain.ingestion.documents.config import load_document_extraction_settings
from argus.domain.ingestion.documents.models import (
    DocumentExtractionError,
    ExtractionBatch,
)
from argus.domain.ingestion.documents.preparation import PreparedDocument
from argus.domain.ingestion.documents.service import (
    DocumentServiceError,
    DocumentsService,
)
from argus.domain.ingestion.documents.store import InMemoryDocumentStore, PairRead
from argus.domain.ingestion.hub import IngestionHub
from argus.domain.owner_scope import BusinessSpace

from tests.business_reading_support import reading_setting, turn_reading
from tests.document_extractor_support import start_request


class Pair:
    """Two stored files of one Business and the reader that reads them."""

    def __init__(self) -> None:
        repo = InMemoryConnectionRepository()
        self.store = InMemoryDocumentStore(repo)
        hub = IngestionHub(
            repo, box=None, sink=Mock(), clock=lambda: datetime.now(timezone.utc)
        )
        self.requests: list[dict] = []
        self.pages = 1
        self.extractor = Mock(extract=AsyncMock(side_effect=self._extract))
        self.extractor.prepare.side_effect = lambda content, media_type, **_: (
            PreparedDocument(self.pages, (content,) * self.pages)
        )
        self.service = DocumentsService(
            hub, self.store, self.extractor, business_actions=Mock()
        )
        self.service.business_receipt_consent = reading_setting()
        self.scope = BusinessSpace(str(uuid4()))
        self.owner = str(uuid4())
        turn_reading(
            self.service.business_receipt_consent, self.scope.space_id, self.owner
        )
        self.during_read = lambda: None

    async def _extract(self, **request: object) -> ExtractionBatch:
        await start_request(request)
        self.requests.append(request)
        self.during_read()
        return ExtractionBatch(candidates=(), metadata={"read": len(self.requests)})

    async def upload(self, content: bytes, *, media_type: str = "application/pdf") -> str:
        receipt = await self.service.upload(
            user_id=self.owner,
            content=content,
            filename="receipt.pdf" if media_type == "application/pdf" else "receipt.png",
            media_type=media_type,
            consent=True,
            scope=self.scope,
        )
        return receipt.connection_id

    def join(self, part: str, other: str, *, leads: bool = False) -> None:
        self.store.pairs[(self.owner, part)] = PairRead(str(uuid4()), other, leads)

    async def read(self, connection_id: str) -> None:
        await self.service.resume(
            user_id=self.owner, connection_id=connection_id, scope=self.scope
        )

    def reading(self, connection_id: str) -> ExtractionBatch | None:
        return self.store.get(user_id=self.owner, connection_id=connection_id)


@pytest.fixture
def pair() -> Pair:
    return Pair()


@pytest.mark.asyncio
@pytest.mark.parametrize("leads", [False, True])
async def test_joined_files_go_to_the_reader_as_one_document(
    pair: Pair, leads: bool
) -> None:
    first = await pair.upload(b"%PDF-first")
    part = await pair.upload(b"%PDF-part")
    pair.join(part, first, leads=leads)

    await pair.read(part)

    [request] = pair.requests
    pages = (b"%PDF-part", b"%PDF-first") if leads else (b"%PDF-first", b"%PDF-part")
    assert request["prepared"].pages == 2
    assert request["prepared"].images == pages
    assert pair.reading(part).metadata == {"read": 1}
    assert pair.reading(first) is None


@pytest.mark.asyncio
async def test_a_file_keeps_its_own_reading_while_it_is_joined(pair: Pair) -> None:
    first = await pair.upload(b"%PDF-first")
    part = await pair.upload(b"%PDF-part")
    await pair.read(part)
    pair.join(part, first)

    assert pair.reading(part) is None
    pair.service.queue(
        user_id=pair.owner, connection_id=part, consent=True, scope=pair.scope
    )
    await pair.read(part)

    assert pair.reading(part).metadata == {"read": 2}
    del pair.store.pairs[(pair.owner, part)]
    assert pair.reading(part).metadata == {"read": 1}


@pytest.mark.asyncio
async def test_a_reading_that_ends_after_the_files_were_separated_is_not_saved(
    pair: Pair,
) -> None:
    first = await pair.upload(b"%PDF-first")
    part = await pair.upload(b"%PDF-part")
    pair.join(part, first)
    pair.during_read = lambda: pair.store.pairs.pop((pair.owner, part))

    with pytest.raises(DocumentServiceError, match="document_lease_lost"):
        await pair.read(part)

    assert pair.reading(part) is None


@pytest.mark.asyncio
async def test_both_files_together_stay_within_the_page_limit(pair: Pair) -> None:
    first = await pair.upload(b"%PDF-first")
    part = await pair.upload(b"%PDF-part")
    pair.join(part, first)
    pair.pages = load_document_extraction_settings().max_pages // 2 + 1

    with pytest.raises(DocumentExtractionError, match="document_page_limit"):
        await pair.read(part)

    assert pair.requests == []


@pytest.mark.asyncio
async def test_joined_photos_download_each_original_once(pair: Pair, monkeypatch) -> None:
    from tests.ingestion.test_document_rebuilt import image_bytes

    content = image_bytes()
    first = await pair.upload(content, media_type="image/png")
    part = await pair.upload(content + b"second photo", media_type="image/png")
    pair.join(part, first)
    fetch = Mock(wraps=pair.store.objects.get)
    monkeypatch.setattr(pair.store.objects, "get", fetch)

    await pair.read(part)

    originals = [
        call.args[0] for call in fetch.call_args_list if call.args[0].startswith("sealed/")
    ]
    assert len(originals) == len(set(originals)) == 2
    assert len(pair.requests) == 1
    assert pair.reading(part).metadata == {"read": 1}
