"""A read that was saved but whose hosted hand-off refused or failed never
shows as "no purchase found": the receipt keeps the real code, waits as
interrupted, and a retry replays the saved read (no new provider call) and
runs the hand-off again. A read that found nothing still says so."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from argus.domain.business.authority import ActionError
from argus.domain.business.receipts import compose
from argus.domain.business.record_origin import OriginUpload, UploadIntake, record_origins
from argus.domain.ingestion.documents.extractor import batch_from_result
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    ExtractionBatch,
    ExtractionResult,
    ReceiptDetails,
)
from argus.domain.owner_scope import BusinessSpace

from tests.business.receipt_stub import receipt_details, receipt_purchase
from tests.ingestion.test_business_document_bridge import (  # noqa: F401
    document_bridge,
    reading_on,
)
from tests.test_business_attachment_preparation import checked  # noqa: F401

NOW = datetime(2026, 10, 12, 20, 26, tzinfo=timezone.utc)


def _draft(error_code: str | None, status: str = "needs_attention") -> DocumentDraft:
    return DocumentDraft(
        connection_id=str(uuid4()),
        filename="image.png",
        media_type="image/png",
        sha256="a" * 64,
        size_bytes=214_557,
        consent=True,
        status=status,
        error_code=error_code,
        source_available=True,
        created_at=NOW,
        updated_at=NOW,
    )


def _batch(draft: DocumentDraft, rows: list[dict]):  # noqa: ANN202
    result = ExtractionResult.model_validate(
        dict(
            complete=True,
            readable=True,
            pages_read=[1],
            observations=rows,
            receipt=receipt_details(NOW),
        )
    )
    return batch_from_result(result, draft.sha256, draft.connection_id, NOW, 1)


@pytest.mark.parametrize(
    "code",
    [
        "business_preparation_binding_live",
        "business_preparation_binding_denied",
        "business_preparation_batch_changed",
        "business_record_not_found",
        "document_extraction_failed",
    ],
)
def test_a_saved_read_whose_handoff_failed_waits_as_interrupted_and_retryable(code):
    draft = _draft(code)
    batch = _batch(draft, [receipt_purchase(NOW)])
    assert len(batch.candidates) == 1 and batch.issues == ()
    receipt = compose(draft, batch, [], read_pending=False)
    assert (receipt.status, receipt.attention, receipt.error_code) == (
        "needs_attention",
        "interrupted",
        code,
    )
    assert receipt.preparable is True
    origin = record_origins(None, [OriginUpload.model_validate(draft)], UploadIntake(frozenset(), {}))[receipt.id]
    assert receipt.detail(origin)["evidence"]["total"] == receipt_details(NOW)["total"]
    assert receipt.detail(origin)["draft_id"] is None


def test_a_read_that_found_nothing_still_says_no_purchase_found():
    draft = _draft("no_financial_observations")
    batch = _batch(draft, [])
    receipt = compose(draft, batch, [], read_pending=False)
    # The read's own finding keeps its code; the inbox says no purchase was found.
    assert (receipt.status, receipt.attention, receipt.error_code) == (
        "needs_attention",
        "no_purchase_found",
        "no_financial_observations",
    )
    assert receipt.preparable is False and receipt.enterable is True


def test_a_stored_priced_statement_stays_reprocessable():
    draft = _draft("receipt_requires_review")
    statement = {
        **receipt_purchase(NOW),
        "evidence": "statement_period",
        "direction": "unknown",
        "kind_hint": "unknown",
        "currency": "USD",
        "amount": "42.00",
    }
    result = ExtractionResult.model_validate(
        dict(
            complete=True,
            readable=True,
            pages_read=[1],
            observations=[statement],
            receipt=None,
        )
    )
    batch = batch_from_result(result, draft.sha256, draft.connection_id, NOW, 1)
    receipt = compose(draft, batch, [], read_pending=False)
    assert (receipt.attention, receipt.preparable, receipt.enterable) == (
        "interrupted",
        True,
        True,
    )
    assert receipt.error_code == "receipt_requires_review"


def test_a_stored_unreadable_refusal_reads_as_unreadable():
    draft = _draft("receipt_requires_review")
    result = ExtractionResult.model_validate(
        dict(
            complete=True,
            readable=False,
            pages_read=[1],
            observations=[],
            receipt=None,
        )
    )
    batch = batch_from_result(result, draft.sha256, draft.connection_id, NOW, 1)
    receipt = compose(draft, batch, [], read_pending=False)
    assert (receipt.attention, receipt.preparable, receipt.enterable) == (
        "unreadable",
        False,
        True,
    )


def test_a_stored_ncf_bill_refusal_stays_reprocessable():
    draft = _draft("receipt_requires_review")
    notice = {
        **receipt_purchase(NOW),
        "evidence": "due_notice",
        "direction": "unknown",
        "kind_hint": "unknown",
    }
    result = ExtractionResult.model_validate(
        dict(
            complete=False,
            readable=True,
            pages_read=[1],
            observations=[notice],
            receipt=dict(total="1500.00", currency="DOP", ncf="B0100000001"),
        )
    )
    batch = batch_from_result(result, draft.sha256, draft.connection_id, NOW, 1)
    receipt = compose(draft, batch, [], read_pending=False)
    assert (receipt.attention, receipt.preparable, receipt.enterable) == (
        "interrupted",
        True,
        True,
    )


def test_an_error_the_read_itself_produced_keeps_its_own_blocker():
    draft = _draft("receipt_purchase_ambiguous")
    batch = _batch(draft, [receipt_purchase(NOW), {**receipt_purchase(NOW), "row": 2, "amount": "100.00"}])
    receipt = compose(draft, batch, [], read_pending=False)
    assert receipt.error_code == "receipt_purchase_ambiguous"
    assert receipt.preparable is False and receipt.enterable is True


#: The top half of a long receipt: it names its supplier and has no total.
_IDENTITY = {
    "rnc_no_total": dict(rnc="199990021"),
    "ncf_no_total": dict(ncf="B0100000001"),
    "ecf_no_total": dict(ecf="E310000000001"),
}


def _saved_read(kind: str) -> ExtractionBatch:
    """One saved read of each refusal shape the hand-off can meet again."""

    receipt = ReceiptDetails(
        total="250.50", currency="DOP", merchant="Colmado La Esquina"
    )
    if kind == "incomplete":
        return ExtractionBatch(
            complete=False, readable=True, candidates=(), receipt=receipt
        )
    if kind == "no_total":
        return ExtractionBatch(
            complete=False,
            readable=True,
            candidates=(),
            receipt=ReceiptDetails(merchant="Colmado La Esquina"),
        )
    if kind == "unreadable":
        return ExtractionBatch(
            complete=True, readable=False, candidates=(), receipt=receipt
        )
    if kind == "no_receipt":
        return ExtractionBatch(complete=True, readable=True, candidates=())
    if kind == "ncf_bill":
        return ExtractionBatch(
            complete=False,
            readable=True,
            candidates=(),
            receipt=ReceiptDetails(total="1500.00", currency="DOP", ncf="B0100000001"),
        )
    if kind in _IDENTITY:
        return ExtractionBatch(
            complete=False,
            readable=True,
            candidates=(),
            receipt=ReceiptDetails(merchant="Colmado La Esquina", **_IDENTITY[kind]),
        )
    raise AssertionError(kind)


_RECEIPT = dict(merchant="Colmado La Esquina", currency="DOP")
_ROW = dict(page=1, row=1, direction="outflow", kind_hint="expense")
_READS = {
    "priced_total": dict(complete=False, receipt=_RECEIPT | dict(total="250.50")),
    "no_total": dict(complete=False, receipt=_RECEIPT),
    "unreadable": dict(readable=False, receipt=_RECEIPT | dict(total="250.50")),
    "no_receipt": dict(),
    "ncf_bill": dict(
        complete=False, receipt=_RECEIPT | dict(total="1500.00", ncf="B0100000001")
    ),
    "due_notice_only": dict(
        observations=[_ROW | dict(evidence="due_notice", amount="19.00")],
        receipt=dict(merchant="Colmado La Esquina"),
    ),
    "transfer_with_no_currency": dict(
        observations=[_ROW | dict(evidence="transaction", amount="500.00")]
    ),
    "zero_purchase": dict(
        observations=[_ROW | dict(evidence="transaction", amount="0.00", currency="DOP")],
        receipt=_RECEIPT | dict(total="0.00"),
    ),
    "leading_zero_total": dict(complete=False, receipt=_RECEIPT | dict(total="01180.00")),
    **{
        kind: dict(complete=False, receipt=dict(merchant="Colmado La Esquina") | fields)
        for kind, fields in _IDENTITY.items()
    },
}


@pytest.mark.parametrize(
    "stored_code", ["receipt_requires_review", "business_preparation_batch_changed"]
)
@pytest.mark.parametrize("kind", list(_READS))
def test_a_receipt_offers_another_hand_off_only_when_it_would_make_a_draft(
    checked,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    stored_code: str,
):
    """A saved read that waits for the hand-off shows what the hand-off would
    do with it now. A read it refuses shows that refusal and offers no new
    read. A read it turns into a draft waits as interrupted, with a new read."""

    from argus.domain.business.actions import mutations, sources
    from argus.domain.business.actions.facts import validate_facts
    from argus.domain.business.receipts import READ_REFUSAL_ATTENTION

    _, tx, binding, row = checked
    tx.context.owner_id = str(binding.owner_id)
    draft = DocumentDraft.model_validate(row["draft"]).model_copy(
        update={"status": "needs_attention", "error_code": stored_code}
    )
    read = dict(complete=True, readable=True, pages_read=[1], observations=[])
    result = ExtractionResult.model_validate(read | _READS[kind])
    batch = batch_from_result(result, draft.sha256, draft.connection_id, NOW, 1)
    monkeypatch.setattr(sources, "record_source", lambda *args: uuid4())
    monkeypatch.setattr(
        mutations,
        "save_revision",
        lambda tx, event, before, after, *args, **kwargs: validate_facts(tx, after),
    )
    try:
        mutations.prepare_attachment(tx, None, batch, draft, binding.actor)
    except ActionError as refused:
        expected = (READ_REFUSAL_ATTENTION.get(refused.code), False)
    else:
        expected = ("interrupted", True)
    shown = compose(draft, batch, [], read_pending=False)
    assert (shown.attention, shown.preparable) == expected
    assert shown.enterable is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "attention", "preparable"),
    [
        ("incomplete", "interrupted", True),
        ("no_total", "check_details", False),
        ("unreadable", "unreadable", False),
        ("no_receipt", "not_a_receipt", False),
        ("ncf_bill", "interrupted", True),
        ("rnc_no_total", "interrupted", True),
        ("ncf_no_total", "interrupted", True),
        ("ecf_no_total", "interrupted", True),
    ],
)
async def test_a_retry_replays_the_saved_read_and_never_reads_again(
    document_bridge,  # noqa: F811
    kind: str,
    attention: str,
    preparable: bool,
):
    """A second prepare never asks the provider: the saved read is the only
    read a document has. A read the hand-off still refuses ends in the same
    refusal. A fiscal bill, or a receipt with no total that names its
    supplier, replays and finishes."""

    service, bridge, extractor, _ = document_bridge
    saved = _saved_read(kind)
    extractor.extract.return_value = saved
    replays = kind == "ncf_bill" or kind in _IDENTITY
    if replays:
        bridge.prepare_attachment.side_effect = [
            ActionError("invalid_input", "receipt_requires_review"),
            None,
        ]
    else:
        bridge.prepare_attachment.side_effect = ActionError(
            "invalid_input", "receipt_requires_review"
        )
    scope = BusinessSpace(str(uuid4()))
    owner = str(uuid4())
    reading_on(service, scope, owner)
    uploaded = await service.upload(
        user_id=owner,
        content=b"%PDF-fixture",
        filename="receipt.pdf",
        media_type="application/pdf",
        consent=True,
        scope=scope,
    )
    with pytest.raises(ActionError):
        await service.resume(
            user_id=owner, connection_id=uploaded.connection_id, scope=scope
        )
    draft = service.get(user_id=owner, connection_id=uploaded.connection_id, scope=scope)
    batch = service.store.get(user_id=owner, connection_id=uploaded.connection_id)
    shown = compose(draft, batch, [], read_pending=False)
    assert (shown.attention, shown.preparable) == (attention, preparable)
    if replays:
        outcome = await service.resume(
            user_id=owner, connection_id=uploaded.connection_id, scope=scope
        )
        assert outcome.replayed is True
    else:
        with pytest.raises(ActionError, match="receipt_requires_review"):
            await service.resume(
                user_id=owner, connection_id=uploaded.connection_id, scope=scope
            )
    assert extractor.extract.await_count == 1
    assert service.store.get(user_id=owner, connection_id=uploaded.connection_id) == saved


@pytest.mark.asyncio
async def test_a_terminal_refusal_is_logged_without_the_document(
    document_bridge,  # noqa: F811
):
    from loguru import logger

    service, bridge, _, _ = document_bridge
    bridge.prepare_attachment.side_effect = ActionError("invalid_input", "not_a_receipt")
    scope = BusinessSpace(str(uuid4()))
    owner = str(uuid4())
    reading_on(service, scope, owner)
    receipt = await service.upload(
        user_id=owner,
        content=b"%PDF-fixture",
        filename="receipt.pdf",
        media_type="application/pdf",
        consent=True,
        scope=scope,
    )
    messages: list[str] = []
    sink = logger.add(
        lambda message: messages.append(message.record["message"]), level="WARNING"
    )
    try:
        with pytest.raises(ActionError, match="not_a_receipt"):
            await service.resume(
                user_id=owner, connection_id=receipt.connection_id, scope=scope
            )
    finally:
        logger.remove(sink)
    logged = [line for line in messages if "document_preparation_refused" in line]
    assert logged
    assert receipt.connection_id in logged[0]
    assert "not_a_receipt" in logged[0]
    assert "receipt.pdf" not in logged[0]
    assert "%PDF" not in logged[0]


@pytest.mark.asyncio
async def test_a_refused_handoff_keeps_the_read_and_the_retry_hands_off_again(
    document_bridge,  # noqa: F811
):
    service, bridge, extractor, sink = document_bridge
    bridge.prepare_attachment.side_effect = [
        ActionError("invalid_input", "business_preparation_binding_live"),
        None,
    ]
    scope = BusinessSpace(str(uuid4()))
    owner = str(uuid4())
    reading_on(service, scope, owner)
    receipt = await service.upload(
        user_id=owner,
        content=b"%PDF-fixture",
        filename="receipt.pdf",
        media_type="application/pdf",
        consent=True,
        scope=scope,
    )
    with pytest.raises(ActionError, match="business_preparation_binding_live"):
        await service.resume(
            user_id=owner, connection_id=receipt.connection_id, scope=scope
        )
    draft = service.get(user_id=owner, connection_id=receipt.connection_id, scope=scope)
    assert (draft.status, draft.error_code) == (
        "needs_attention",
        "business_preparation_binding_live",
    )
    assert (
        service.store.get(user_id=owner, connection_id=receipt.connection_id) is not None
    )
    outcome = await service.resume(
        user_id=owner, connection_id=receipt.connection_id, scope=scope
    )
    assert outcome.replayed is True
    extractor.extract.assert_awaited_once()
    assert bridge.prepare_attachment.call_count == 2
    sink.ingest.assert_not_called()
    after = service.get(user_id=owner, connection_id=receipt.connection_id, scope=scope)
    assert after.error_code is None
