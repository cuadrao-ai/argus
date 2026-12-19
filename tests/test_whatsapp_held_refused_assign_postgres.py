"""On real Postgres, a WhatsApp file held in Archivos sin negocio lands in the
Business it is assigned to the way a web upload of the same file lands there
(#2577). A saved read the hand-off refuses becomes a draft that needs attention
under the refusal's code, with no new read. A held read no other read follows
lands as it ended, with no new read. Any other read becomes a draft as before."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from typing import Any

import pytest
from argus.domain.business.bandeja_group import bandeja_label
from argus.domain.business.receipts import compose
from argus.domain.ingestion.documents.extractor import batch_from_result
from argus.domain.ingestion.documents.failures import ANSWER_CUT_OFF, NEVER_READ_AGAIN
from argus.domain.ingestion.documents.models import (
    DocumentExtractionError,
    ExtractionResult,
)
from argus.domain.ingestion.whatsapp.held import HeldFile, held_files
from argus.domain.ingestion.whatsapp.landing import land
from argus.domain.owner_scope import BusinessSpace
from faker import Faker

from tests.document_extractor_support import start_request
from tests.document_reads_support import read_receipt
from tests.ingestion import whatsapp_cases as cases
from tests.ingestion.whatsapp_support import ALICE_PHONE, RECEIPT_PNG
from tests.test_whatsapp_reactions_postgres import _second_business, _send
from tests.test_whatsapp_receipt_read_postgres import (
    _rig,
    _route,
    actions,
    pytestmark,
    users,
)

__all__ = ["_route", "actions", "pytestmark", "users"]

fake = Faker()

# What the reader returns for each read the hand-off refuses.
REFUSED_READS: dict[str, dict[str, Any]] = {
    "unreadable_document": dict(readable=False),
    "not_a_receipt": dict(),
    "receipt_requires_review": dict(complete=False, receipt=dict(merchant=fake.company())),
}


@pytest.fixture
def reads_finish_inside_the_request() -> None:
    """Each test takes the queued attempt after capture."""


def _reader(
    extractor,  # noqa: ANN001
    monkeypatch,  # noqa: ANN001
    refused: dict[bytes, dict[str, Any] | str],
) -> None:
    """Read each file in ``refused`` as that read, or fail its read on that
    code; any other file as an invoice."""
    invoice = extractor.extract

    async def extract(**kwargs: Any):  # noqa: ANN202
        read = refused.get(kwargs["content"])
        if read is None:
            return await invoice(**kwargs)
        await start_request(kwargs)
        extractor.calls += 1
        if isinstance(read, str):
            raise DocumentExtractionError(read)
        result = ExtractionResult.model_validate(
            dict(complete=True, readable=True, pages_read=[1], observations=[]) | read
        )
        digest = sha256(kwargs["content"]).hexdigest()
        batch = batch_from_result(
            result, digest, kwargs["connection_id"], datetime.now(timezone.utc), 1
        )
        return batch.model_copy(update={"metadata": {"sha256": digest}})

    monkeypatch.setattr(extractor, "extract", extract)


async def _held_read(world: cases.World, content: bytes) -> HeldFile:
    """Send one file to a number linked to two Businesses and read it."""
    await world.link(world.alice, ALICE_PHONE)
    message_id = f"wamid.{fake.uuid4()}"
    await _send(world, message_id, content=content)
    connection_id = world.record(message_id).connection_id
    await read_receipt(world.documents, world.alice, connection_id)
    [row] = _rows(world)
    return row


def _rows(world: cases.World) -> list[HeldFile]:
    return held_files(world.documents.store).list_for_user(world.alice)


def _rnc(actions) -> str:  # noqa: ANN001
    with actions[0].authority.pool.connection() as db:
        return db.execute(
            "select business_rnc from public.spaces where id=%s",
            (str(actions[1].actor.space_id),),
        ).fetchone()[0]


def _landed(world: cases.World, connection_id: str) -> tuple[str, str | None, str | None]:
    """The Business draft's status and code, and the label the Bandeja gives it."""
    store = world.documents.store
    draft = store.draft(user_id=world.alice, connection_id=connection_id)
    batch = store.get(user_id=world.alice, connection_id=connection_id)
    attention = compose(draft, batch, (), read_pending=False).attention
    return draft.status, draft.error_code, bandeja_label("attention", attention)


def _file() -> bytes:
    return RECEIPT_PNG + fake.binary(length=16)


def _assigned(documents, *, user_id: str, held_id: str, business_id: str):
    """The request, then the worker's landing: the file as its Business holds it."""
    answered = documents.adopt(user_id=user_id, held_id=held_id, business_id=business_id)
    land(documents, user_id, answered.connection_id)
    return documents.outcome(
        user_id=documents.store.owner(connection_id=answered.connection_id),
        connection_id=answered.connection_id,
        scope=BusinessSpace(business_id),
        replayed=answered.replayed,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "label"),
    [
        ("unreadable_document", "cant_read"),
        ("not_a_receipt", "cant_read"),
        ("receipt_requires_review", "needs_attention"),
    ],
)
async def test_a_held_file_whose_read_was_refused_lands_in_the_business_it_is_assigned_to(
    actions, users, monkeypatch, code, label  # noqa: ANN001
):
    world, extractor = _rig(actions, users)
    _second_business(world, monkeypatch)
    content = _file()
    _reader(extractor, monkeypatch, {content: REFUSED_READS[code]})
    held = await _held_read(world, content)
    assert held.state == "held"
    business = str(actions[1].actor.space_id)

    result = _assigned(world.documents,
        user_id=world.alice, held_id=held.id, business_id=business
    )

    assert result.status == "needs_attention"
    assert _landed(world, result.connection_id) == ("needs_attention", code, label)
    [assigned] = _rows(world)
    assert (
        assigned.state,
        assigned.assigned_space_id,
        assigned.assigned_connection_id,
    ) == ("assigned", business, result.connection_id)
    assert extractor.calls == 1


@pytest.mark.asyncio
# A held file whose stored copy is gone is refused before it lands anywhere.
@pytest.mark.parametrize("code", sorted(NEVER_READ_AGAIN - {"document_source_unavailable"}))
async def test_a_held_file_no_other_read_follows_lands_as_its_read_ended_and_is_not_read_again(
    actions, users, monkeypatch, code  # noqa: ANN001
):
    world, extractor = _rig(actions, users)
    _second_business(world, monkeypatch)
    content = _file()
    _reader(extractor, monkeypatch, {content: code})
    held = await _held_read(world, content)
    assert held.state == "held"
    business = str(actions[1].actor.space_id)

    result = _assigned(world.documents,
        user_id=world.alice, held_id=held.id, business_id=business
    )

    assert result.status == "needs_attention"
    assert _landed(world, result.connection_id) == ("needs_attention", code, "cant_read")
    [assigned] = _rows(world)
    assert (assigned.state, assigned.assigned_connection_id) == (
        "assigned",
        result.connection_id,
    )
    assert await read_receipt(world.documents, world.alice, result.connection_id) is None
    assert extractor.calls == 1


@pytest.mark.asyncio
async def test_a_held_file_assigned_to_a_business_that_holds_it_cut_off_is_not_read_there(
    actions, users, monkeypatch  # noqa: ANN001
):
    world, extractor = _rig(actions, users)
    _second_business(world, monkeypatch)
    content = _file()
    _reader(extractor, monkeypatch, {content: "extraction_provider_failed"})
    held = await _held_read(world, content)
    business = str(actions[1].actor.space_id)
    documents = world.documents
    uploaded = await documents.upload(
        user_id=world.alice,
        content=content,
        filename=fake.file_name(extension="png"),
        media_type="image/png",
        consent=True,
        scope=BusinessSpace(business),
    )
    draft = documents.store.draft(
        user_id=world.alice, connection_id=uploaded.connection_id
    )
    documents._update(
        world.alice, draft, status="needs_attention", error_code=ANSWER_CUT_OFF
    )

    result = _assigned(documents, user_id=world.alice, held_id=held.id, business_id=business)

    assert (result.connection_id, result.status) == (
        uploaded.connection_id,
        "needs_attention",
    )
    assert _landed(world, result.connection_id) == (
        "needs_attention",
        ANSWER_CUT_OFF,
        "cant_read",
    )
    assert await read_receipt(documents, world.alice, result.connection_id) is None
    assert extractor.calls == 1


async def _unread_copy(world: cases.World, content: bytes, business: str) -> str:
    """The same file uploaded to ``business`` without a read."""
    uploaded = await world.documents.upload(
        user_id=world.alice,
        content=content,
        filename=fake.file_name(extension="png"),
        media_type="image/png",
        consent=False,
        scope=BusinessSpace(business),
    )
    return uploaded.connection_id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "code"),
    [("saved", None), ("needs_attention", "extraction_provider_failed")],
)
async def test_a_cut_off_held_file_assigned_to_a_business_that_holds_it_unread_lands_cut_off(
    actions, users, monkeypatch, status, code  # noqa: ANN001
):
    world, extractor = _rig(actions, users)
    _second_business(world, monkeypatch)
    content = _file()
    _reader(extractor, monkeypatch, {content: ANSWER_CUT_OFF})
    held = await _held_read(world, content)
    business = str(actions[1].actor.space_id)
    documents = world.documents
    copy = await _unread_copy(world, content, business)
    draft = documents.store.draft(user_id=world.alice, connection_id=copy)
    documents._update(world.alice, draft, status=status, error_code=code)

    result = _assigned(documents, user_id=world.alice, held_id=held.id, business_id=business)

    assert (result.connection_id, result.status) == (copy, "needs_attention")
    assert _landed(world, copy) == ("needs_attention", ANSWER_CUT_OFF, "cant_read")
    assert await read_receipt(documents, world.alice, copy) is None
    assert extractor.calls == 1


@pytest.mark.asyncio
async def test_a_cut_off_held_file_leaves_a_read_queued_in_the_business_alone(
    actions, users, monkeypatch  # noqa: ANN001
):
    world, extractor = _rig(actions, users)
    _second_business(world, monkeypatch)
    content = _file()
    _reader(extractor, monkeypatch, {content: ANSWER_CUT_OFF})
    held = await _held_read(world, content)
    business = str(actions[1].actor.space_id)
    documents = world.documents
    copy = await _unread_copy(world, content, business)
    documents.queue(
        user_id=world.alice, connection_id=copy, scope=BusinessSpace(business), consent=True
    )
    queued = documents.store.draft(user_id=world.alice, connection_id=copy)

    result = _assigned(documents, user_id=world.alice, held_id=held.id, business_id=business)

    assert result.connection_id == copy
    assert documents.store.draft(user_id=world.alice, connection_id=copy) == queued
    assert extractor.calls == 1


@pytest.mark.asyncio
async def test_an_incomplete_receipt_that_names_a_business_lands_there_after_its_read(
    actions, users, monkeypatch  # noqa: ANN001
):
    world, extractor = _rig(actions, users)
    _second_business(world, monkeypatch)
    content = _file()
    refused = REFUSED_READS["receipt_requires_review"]
    read = refused | dict(receipt=refused["receipt"] | dict(buyer_rnc=_rnc(actions)))
    _reader(extractor, monkeypatch, {content: read})

    assigned = await _held_read(world, content)

    assert (assigned.state, assigned.assigned_space_id) == (
        "assigned",
        str(actions[1].actor.space_id),
    )
    assert _landed(world, assigned.assigned_connection_id) == (
        "needs_attention",
        "receipt_requires_review",
        "needs_attention",
    )
    assert extractor.calls == 1


@pytest.mark.asyncio
async def test_a_held_top_half_that_names_its_supplier_lands_as_an_open_record(
    actions, users, monkeypatch  # noqa: ANN001
):
    """The top half of a long receipt (cut off, the supplier's RNC and NCF, no
    total) that names the Business lands there as an open record, not as a
    refused file, with no new read."""
    world, extractor = _rig(actions, users)
    _second_business(world, monkeypatch)
    content = _file()
    supplier = "199990021"
    assert _rnc(actions) != supplier
    receipt = dict(
        merchant=fake.company(), rnc=supplier, ncf="B0100000001", buyer_rnc=_rnc(actions)
    )
    _reader(extractor, monkeypatch, {content: dict(complete=False, receipt=receipt)})

    assigned = await _held_read(world, content)

    business = str(actions[1].actor.space_id)
    assert (assigned.state, assigned.assigned_space_id) == ("assigned", business)
    connection_id = assigned.assigned_connection_id
    draft = world.documents.store.draft(user_id=world.alice, connection_id=connection_id)
    assert (draft.status, draft.error_code) == ("needs_attention", "incomplete_extraction")
    with actions[0].authority.pool.connection() as db:
        records = db.execute(
            "select e.owner_space_id::text, e.state from public.business_sources s"
            " join public.business_draft_sources l on l.source_id=s.id and l.space_id=s.space_id"
            " join public.financial_import_events e on e.id=l.draft_id where s.connection_id=%s",
            (connection_id,),
        ).fetchall()
    assert records == [(business, "open")]
    assert extractor.calls == 1


@pytest.mark.asyncio
async def test_a_held_invoice_still_lands_ready_for_review(
    actions, users, monkeypatch  # noqa: ANN001
):
    world, extractor = _rig(actions, users)
    _second_business(world, monkeypatch)
    held = await _held_read(world, _file())
    business = str(actions[1].actor.space_id)

    result = _assigned(world.documents,
        user_id=world.alice, held_id=held.id, business_id=business
    )

    draft = world.documents.store.draft(
        user_id=world.alice, connection_id=result.connection_id
    )
    assert (result.status, draft.status, draft.error_code) == (
        "review_ready",
        "review_ready",
        None,
    )
    [assigned] = _rows(world)
    assert (assigned.state, assigned.assigned_space_id) == ("assigned", business)
    assert extractor.calls == 1
