"""A read is dispatched only for a Business, or for a held WhatsApp file, and
each is charged before the provider call. No route saves a Personal document."""

from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from argus.api.documents import dispatch_preparation, documents_service
from argus.domain.business.read_budget import HELD_READ_REFUSAL, InMemoryReadBudget
from argus.domain.ingestion.documents.jobs import DISPATCH_WINDOW, PreparationJobs
from argus.domain.ingestion.documents.service import DocumentServiceError
from argus.domain.ingestion.whatsapp.held import held_files
from argus.domain.owner_scope import PERSONAL

from tests.document_reads_support import read_receipt
from tests.ingestion import test_read_budget as budgets
from tests.ingestion import test_whatsapp_held as held
from tests.ingestion.conftest import ALICE, bearer

DOCUMENTS = "/api/v1/financial-documents"
RECEIPT = Path(__file__).parents[1] / "document_extraction_fixtures/receipt-dop.png"

intake = held.intake


@pytest.fixture
def rig(monkeypatch):
    """The read budget rig, dispatching as the in-memory API does: no grant store."""
    service, extractor, clock = budgets.rig.__wrapped__()
    monkeypatch.setattr(service, "business_actions", None)
    return service, extractor, clock


def attempt(service, owner: str, connection: str):  # noqa: ANN001, ANN201
    return service.store.job(user_id=owner, connection_id=connection)


def test_the_personal_document_routes_only_read(client):
    routes = {
        (method, route.path)
        for route in client.app.routes
        if getattr(route, "path", "").startswith(DOCUMENTS)
        for method in route.methods - {"HEAD"}
    }
    assert routes == {
        ("GET", DOCUMENTS),
        ("GET", f"{DOCUMENTS}/{{connection_id}}"),
        ("GET", f"{DOCUMENTS}/{{connection_id}}/source"),
    }


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", ""),
        ("POST", "/{id}/prepare"),
        ("POST", "/{id}/resume"),
        ("PATCH", "/{id}/proposal"),
    ],
)
def test_a_retired_personal_write_saves_and_reads_nothing(
    client, monkeypatch, identities, method, path
):
    monkeypatch.setenv("ARGUS_DOCUMENT_EXTRACTION_ENABLED", "true")
    response = client.request(
        method,
        DOCUMENTS + path.format(id=uuid4()),
        content=RECEIPT.read_bytes(),
        headers={
            **bearer(ALICE),
            "Content-Type": "image/png",
            "X-Extraction-Consent": "true",
        },
    )
    assert response.status_code == (405 if path == "" else 404)
    assert response.json().get("code") != "financial_document_not_found", "no handler ran"
    saved = documents_service().hub.connections.list(
        user_id=identities[ALICE]["id"], scope=PERSONAL
    )
    assert saved == []


@pytest.mark.asyncio
async def test_a_personal_draft_that_is_not_held_is_never_dispatched(rig):
    service, extractor, _ = rig
    connection = await budgets.queued(service, "owner", PERSONAL)

    with pytest.raises(DocumentServiceError, match="document_reading_not_allowed"):
        await dispatch_preparation(service, "owner", connection, scope=PERSONAL)

    draft = service.get(user_id="owner", connection_id=connection, scope=PERSONAL)
    assert (draft.status, draft.consent, draft.error_code) == (
        "saved",
        False,
        "document_reading_not_allowed",
    )
    assert attempt(service, "owner", connection) is None, "nothing waits for a puller"
    assert await read_receipt(service, "owner", connection) is None
    assert extractor.provider_calls == 0


@pytest.mark.asyncio
async def test_the_sweep_records_no_first_attempt_for_a_personal_draft_that_is_not_held(
    rig,
):
    service, extractor, clock = rig
    connection = await budgets.queued(service, "owner", PERSONAL)
    clock.now += DISPATCH_WINDOW + timedelta(seconds=1)

    report = PreparationJobs(service).sweep()

    assert report.redispatched == []
    draft = service.get(user_id="owner", connection_id=connection, scope=PERSONAL)
    assert (draft.status, draft.consent, draft.error_code) == (
        "saved",
        False,
        "document_reading_not_allowed",
    )
    assert attempt(service, "owner", connection) is None
    assert service.store.pull(now=clock(), cap=3) is None
    assert extractor.provider_calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["held", "business"])
async def test_the_sweep_records_a_lost_first_attempt_where_a_read_may_be_dispatched(
    rig, intake, scope
):
    service, _, clock = rig
    if scope == "held":
        owner, connection = "owner", (await held.capture(rig)).connection_id
    else:
        business, owner = budgets.business(service)
        connection = await budgets.queued(service, owner, business)
    clock.now += DISPATCH_WINDOW + timedelta(seconds=1)

    assert PreparationJobs(service).sweep().redispatched == [connection]
    assert await read_receipt(service, owner, connection) == "prepared"


@pytest.mark.asyncio
async def test_a_held_file_is_dispatched_and_charged_to_the_held_cap(
    rig, intake, monkeypatch
):
    monkeypatch.setenv("CUADRAO_WHATSAPP_HELD_READS_PER_DAY", "1")
    service, extractor, _ = rig
    business = service.read_budget = InMemoryReadBudget()
    first, second = await held.capture(rig), await held.capture(rig)

    await dispatch_preparation(service, "owner", first.connection_id, scope=PERSONAL)
    assert attempt(service, "owner", first.connection_id).attempt == 1
    assert await read_receipt(service, "owner", first.connection_id) == "prepared"
    assert sum(held_files(service.store).budget()._reads.values()) == 1
    assert not business._reads, "a held read is never charged to a Business"

    await dispatch_preparation(service, "owner", second.connection_id, scope=PERSONAL)
    assert await read_receipt(service, "owner", second.connection_id) == HELD_READ_REFUSAL
    assert extractor.provider_calls == 1, "the refused read never reached the provider"


@pytest.mark.asyncio
async def test_a_business_receipt_is_dispatched_and_charged_to_its_budget(rig):
    service, extractor, _ = rig
    budget = budgets.budget(service, per_day=1)
    scope, owner = budgets.business(service)
    first, second = [await budgets.queued(service, owner, scope) for _ in range(2)]

    await dispatch_preparation(service, owner, first, scope=scope)
    assert attempt(service, owner, first).attempt == 1
    assert await read_receipt(service, owner, first) == "prepared"
    assert sum(budget._reads.values()) == 1

    await dispatch_preparation(service, owner, second, scope=scope)
    assert await read_receipt(service, owner, second) == "business_read_budget_day"
    assert extractor.provider_calls == 1, "the refused read never reached the provider"
