"""A Personal draft for tests, saved at the service: no route saves one.

It stands in where a test needs only the shared draft, read and review path.
No dispatch records a read for it, so its attempt is recorded on the row
directly and read as ``tests.document_reads_support`` reads."""

import asyncio
from pathlib import Path
from uuid import uuid4

from argus.api.documents import documents_service
from argus.api.financial_accounts import financial_accounts_service
from argus.domain.ingestion.documents.jobs import PreparationJobs
from argus.domain.ingestion.documents.service import DocumentOutcome, DocumentsService
from argus.domain.owner_scope import PERSONAL
from argus.domain.recording.repository import StoredAccount
from argus.domain.recording.schemas import CreateFinancialAccountRequest
from fastapi.testclient import TestClient

from tests import document_reads_support as reads

RECEIPT = (Path(__file__).parent / "document_extraction_fixtures/receipt-dop.png").read_bytes()


async def _record(
    service: DocumentsService, user_id: str, connection_id: str, read: bool
) -> None:
    await asyncio.to_thread(
        PreparationJobs(service).start, user_id=user_id, connection_id=connection_id
    )
    if read:
        await reads.read_receipt(service, user_id, connection_id)


def save_personal(
    client: TestClient,
    user_id: str,
    *,
    content: bytes = RECEIPT,
    media_type: str = "image/png",
    consent: bool = True,
    read: bool = True,
) -> DocumentOutcome:
    """Save ``content`` on the app's loop; the outcome as the save left it.
    With consent the draft is queued and its attempt recorded; ``read`` takes
    that attempt at once, else it waits for a running worker."""

    async def save() -> DocumentOutcome:
        service = documents_service()
        outcome = await service.upload(
            user_id=user_id,
            content=content,
            filename="document",
            media_type=media_type,
            consent=consent,
            scope=PERSONAL,
        )
        if outcome.status == "queued":
            await _record(service, user_id, outcome.connection_id, read)
        return outcome

    return client.portal.call(save)


def prepare_personal(
    client: TestClient,
    user_id: str,
    connection_id: str,
    *,
    consent: bool = True,
    read: bool = True,
) -> DocumentOutcome:
    """The owner asks for the read again, as "Leer de nuevo" queues it."""

    async def prepare() -> DocumentOutcome:
        service = documents_service()
        outcome = await asyncio.to_thread(
            service.queue,
            user_id=user_id,
            connection_id=connection_id,
            consent=consent,
            scope=PERSONAL,
        )
        await _record(service, user_id, connection_id, read)
        return outcome

    return client.portal.call(prepare)


def personal_checking_account(
    user_id: str, *, currency: str = "DOP", nickname: str = "Personal"
) -> StoredAccount:
    """Seed an account through the shared ledger, without a Personal HTTP route."""
    accounts = financial_accounts_service()
    assert accounts is not None
    return accounts.create(
        user_id=user_id,
        request=CreateFinancialAccountRequest(
            type="checking", currency=currency, nickname=nickname,
        ),
        scope=PERSONAL,
        idempotency_key=str(uuid4()),
    ).stored
