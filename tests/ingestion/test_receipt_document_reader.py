"""Measured receipt-documents request and projection, without a provider call."""

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from argus.domain.business.actions import mutations
from argus.domain.business.actions.mutations import _due_notice_mark, _purchase_read
from argus.domain.business.receipt_documents import child_batch
from argus.domain.ingestion.documents import extractor
from argus.domain.ingestion.documents.config import DocumentExtractionSettings
from argus.domain.ingestion.documents.models import ReceiptDetails
from argus.domain.ingestion.documents.preparation import PreparedDocument
from argus.domain.ingestion.documents.receipt_document_reader import (
    ReceiptDocumentExtractionResult,
)
from argus.llm.openrouter import openrouter_profile_for_task, openrouter_schema_payload
from PIL import Image
from pydantic import ValidationError

from tests.business.receipt_stub import receipt_details, receipt_purchase
from tests.dgii_qr_support import ENCF, URL, qr_png
from tests.tax_id_support import fake_rnc
from tests.test_openrouter_request_policy import _READER_MODEL

SWITCH = "CUADRAO_BUSINESS_RECEIPT_DOCUMENTS_ENABLED"
BASE_PROMPT = "a4a7c0c8c59bf9dc6d12bc1570ac22cd3acc5306606c5a289d79c736f5700296"
BASE_SCHEMA = "d0db2cd6c1ab3646a164ea35fed29a1551679855b3cc248d56ffdb87c2d2814d"
MEASURED_PROMPT = "bdfa05f39b610be4521f3372739df9e5760f4a20bea0f0d26c3ec024624b0e2b"
MEASURED_SCHEMA = "ec0a30d7aef379e0aab38980d8e8c7e33834df84219b80615ab92f891757d92c"


def _digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def _capture(monkeypatch, response: dict):
    model = _READER_MODEL
    calls = []
    monkeypatch.setenv("CUADRAO_VISION_MODEL", model)
    monkeypatch.setattr(extractor, "resolve_openrouter_api_key", lambda _: "offline")

    async def invoke(
        task, model_name, messages, schema_model, schema_name, before_request=None, **_
    ):
        if before_request is not None:
            await before_request()
        assert task == "document_extraction"
        assert model_name == model
        calls.append(openrouter_schema_payload(
            model=model_name, messages=messages, schema_model=schema_model,
            schema_name=schema_name, profile=openrouter_profile_for_task(task),
        ))
        return schema_model.model_validate(response)

    monkeypatch.setattr(extractor, "invoke_openrouter_json_schema", invoke)
    return calls


def _wire(payload: dict) -> tuple[str, str]:
    assert payload["max_tokens"] == 16000
    assert payload["reasoning"]["effort"] == "low"
    assert "temperature" not in payload
    contents = payload["messages"][0]["content"]
    if not isinstance(contents, str):
        contents = contents[0]["text"]
    response = payload["response_format"]["json_schema"]
    assert response["name"] == "document_observations" and response["strict"] is True
    return hashlib.sha256(contents.encode()).hexdigest(), _digest(response["schema"])


def _reply(**changes) -> dict:
    reply = dict(complete=True, readable=True, pages_read=[1],
                 observations=[receipt_purchase()], receipt=receipt_details())
    return {**reply, **changes}


async def _extract(*, many: bool = False, prepared: PreparedDocument | None = None):
    args = {"receipt_documents": True} if many else {}
    return await extractor.DocumentExtractor(DocumentExtractionSettings(enabled=True)).extract(
        b"synthetic receipt evidence", "receipt.png", "image/png", "connection",
        datetime.now(timezone.utc), prepared=prepared or PreparedDocument(pages=1, images=()),
        **args,
    )


@pytest.mark.asyncio
async def test_switch_off_keeps_the_wire_prompt_and_schema_byte_identical(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)
    calls = _capture(monkeypatch, _reply())
    batch = await _extract(many=True)
    assert batch.receipt_count is None
    [sent] = calls
    assert _wire(sent) == (BASE_PROMPT, BASE_SCHEMA)
    assert sent["messages"][1]["content"] == [{"type": "text", "text": "Read all 1 pages."}]


def _many(faker) -> tuple[dict, str]:
    name = faker.company()
    first = ReceiptDetails(
        **{
            **receipt_details(), "merchant": name, "total": "210.51",
            "rnc": fake_rnc(faker),
            "ncf": "B0100000065", "itbis": "0.00",
        }
    ).model_dump(mode="json")
    second = ReceiptDetails(merchant=faker.company()).model_dump(mode="json")
    return {
        "complete": False,
        "readable": True,
        "pages_read": [1],
        "observations": [
            {**receipt_purchase(), "merchant": "Not the receipt entry", "amount": "1.00",
             "occurred_on": "2040-01-01", "currency": "USD",
             "direction": "inflow", "kind_hint": "income", "due_on": "2040-01-01"},
        ],
        "receipt_count": 2,
        "receipts": [
            {
                **first, "page": 1, "row": 1,
                "box": {"y_min": 0, "x_min": 0, "y_max": 450, "x_max": 1000},
            },
            {
                **second, "page": 1, "row": None,
                "box": {"y_min": 500, "x_min": 0, "y_max": 1000, "x_max": 1000},
            },
        ],
    }, name


@pytest.mark.asyncio
async def test_on_uses_the_measured_request_and_only_reads_side_hints_from_the_own_row(monkeypatch, faker):
    monkeypatch.setenv(SWITCH, "true")
    response, merchant = _many(faker)
    calls = _capture(monkeypatch, response)
    batch = await _extract(many=True)
    [sent] = calls
    assert _wire(sent) == (MEASURED_PROMPT, MEASURED_SCHEMA)
    assert batch.receipt_count == 2 and not batch.candidates
    assert batch.receipt is None and batch.observations == ()
    first, second = batch.receipt_documents
    assert (first.direction, first.kind_hint) == ("inflow", "income")
    assert (first.receipt.merchant, first.receipt.total) == (merchant, "210.51")
    assert str(first.receipt.occurred_on) == receipt_details()["occurred_on"]
    assert first.receipt.currency == receipt_details()["currency"]
    assert "due_on" not in first.model_dump()
    assert (second.direction, second.kind_hint) == ("unknown", "unknown")
    assert (first.area.left, first.area.bottom) == (0, 0.45)
    assert first.complete is True
    assert second.complete is False
    assert second.receipt.total is None and second.receipt.rnc is None


@pytest.mark.parametrize(
    ("printed", "amount", "currency", "code", "line", "separators"),
    [
        ("7,207.60", "7207.6", "RD$", "DOP", None, (",", ".")),
        ("1.500,00", "1500", "US$", "USD", "900.00", (".", ",")),
        ("2,000.00", "2000", " dop ", "DOP", "1700.00", None),
        ("1.125", "1.125", "DOP", "DOP", None, None),
        ("112.50", "112.5", " usd ", "USD", None, None),
        ("1,500", None, "DOP", "DOP", "900.00", None),
        ("-1,500.40", None, "DOP", "DOP", "900.00", None),
        ("1,5.40", None, "DOP", "DOP", None, None),
    ],
)
@pytest.mark.asyncio
async def test_created_document_keeps_its_own_total_date_and_currency(
    monkeypatch, faker, printed, amount, currency, code, line, separators,
):
    monkeypatch.setenv(SWITCH, "true")
    reply, _ = _many(faker)
    entry = reply["receipts"][0]
    entry.update(
        total=printed, currency=currency, subtotal=None, tax=None, itbis=None,
        items=[{"id": "1", "total": line}] if line else [],
    )
    if separators:
        group, dot = separators
        entry.update(
            itbis=f"1{group}099{dot}47", subtotal=f"6{group}108{dot}13", discount=f"1{group}000{dot}00",
            tip=f"1{group}234{dot}56", service=f"1{group}567{dot}89",
            tax=f"2{group}002{dot}03", estimated_tax=f"3{group}004{dot}05",
            items=[
                {"id": "1", "kind": "good", "total": f"5{group}000{dot}00",
                 "unit_price": f"2{group}500{dot}00", "quantity": "2"},
                {"id": "2", "kind": "service", "total": f"1{group}108{dot}13"},
            ],
        )
    _capture(monkeypatch, reply)
    batch = await _extract(many=True)
    document = batch.receipt_documents[0]
    child = child_batch(document)
    facts = mutations.project_read(
        SimpleNamespace(id=str(uuid4()), resolution={}), None, uuid4(),
        child, SimpleNamespace(document_type="recibo"),
        read_tax_id=lambda: None, selected_document=True,
    ).facts
    assert (facts.amount.value, str(facts.occurred_on.value), facts.currency.value) == (
        amount, entry["occurred_on"], code,
    )
    assert document.receipt.total == printed
    if separators:
        assert (
            facts.fiscal.itbis.value, facts.net_amount.value,
            facts.discount.value, facts.legal_tip.value,
        ) == ("1099.47", "6108.13", "1000", "1567.89")
        assert facts.lines.value is not None
        assert [(line.kind, line.amount) for line in facts.lines.value] == [
            ("good", "5000"), ("service", "1108.13"),
        ]
        assert (
            Decimal(child.receipt.tax), Decimal(child.receipt.estimated_tax),
            Decimal(child.receipt.tip), Decimal(child.receipt.items[0].unit_price),
            child.receipt.items[0].quantity,
        ) == (*map(Decimal, ("2002.03", "3004.05", "1234.56", "2500.00")), "2")
        assert document.receipt.itbis == entry["itbis"]
        assert document.receipt.items[0].total == entry["items"][0]["total"]


@pytest.mark.parametrize("conflict", ["duplicate_row", "two_receipts_claim_row", "not_a_transaction"])
@pytest.mark.asyncio
async def test_no_side_is_taken_from_an_ambiguous_or_nontransaction_row(
    monkeypatch, faker, conflict,
):
    monkeypatch.setenv(SWITCH, "true")
    reply, _ = _many(faker)
    if conflict == "duplicate_row":
        reply["observations"].append({**reply["observations"][0], "direction": "outflow"})
    elif conflict == "two_receipts_claim_row":
        reply["receipts"][1]["row"] = 1
    else:
        reply["observations"][0]["evidence"] = "due_notice"
    _capture(monkeypatch, reply)
    batch = await _extract(many=True)
    assert all((item.direction, item.kind_hint) == ("unknown", "unknown") for item in batch.receipt_documents)


@pytest.mark.asyncio
async def test_overlapping_boxes_are_not_read_as_child_crops(monkeypatch, faker):
    monkeypatch.setenv(SWITCH, "true")
    reply, _ = _many(faker)
    reply["receipts"][1]["box"]["y_min"] = 300
    _capture(monkeypatch, reply)
    batch = await _extract(many=True)
    assert batch.receipt_count == 2
    assert [purchase.area for purchase in batch.receipt_documents] == [None, None]


@pytest.mark.asyncio
async def test_each_receipt_gets_only_the_qr_inside_its_area(monkeypatch, faker):
    monkeypatch.setenv(SWITCH, "true")
    reply, _ = _many(faker)
    _capture(monkeypatch, reply)
    page = Image.new("RGB", (600, 1200), "white")
    encfs = (ENCF, "E320000001235")
    for offset, encf in enumerate(encfs):
        with Image.open(BytesIO(qr_png(URL.replace(ENCF, encf)))) as code:
            page.paste(code.convert("RGB"), (30, 40 + offset * 650))
    image = BytesIO()
    page.save(image, format="JPEG")
    prepared = extractor.prepare_document(image.getvalue(), "image/jpeg")
    batch = await _extract(many=True, prepared=prepared)
    assert batch.dgii_qr is None
    assert tuple(item.dgii_qr.encf for item in batch.receipt_documents) == encfs
    assert tuple(item.ecf_checks.encf for item in batch.receipt_documents) == encfs


def _one(faker, *, location=1, observations=None):
    reply, merchant = _many(faker)
    reply["receipts"].pop()
    reply["receipts"][0]["row"] = location
    reply["receipt_count"] = 1
    receipt = reply["receipts"][0]
    observation = {
        **receipt_purchase(), "merchant": receipt["merchant"], "amount": receipt["total"],
        "currency": receipt["currency"], "occurred_on": receipt["occurred_on"],
    }
    reply["observations"] = observations if observations is not None else [observation]
    return reply, merchant


@pytest.mark.asyncio
async def test_single_receipt_keeps_the_amount_cross_check(monkeypatch, faker):
    monkeypatch.setenv(SWITCH, "true")
    reply, merchant = _one(faker)
    reply["observations"][0].update(merchant="Observation merchant", amount="1.00")
    _capture(monkeypatch, reply)
    batch = await _extract(many=True)
    assert batch.receipt_count is None
    assert (batch.receipt.merchant, batch.receipt.total) == (merchant, "210.51")
    [observation] = batch.observations
    assert (observation.merchant, observation.amount) == ("Observation merchant", "1.00")
    assert "receipt_purchase_ambiguous" in {issue.code for issue in batch.issues}


@pytest.mark.asyncio
async def test_single_unpaid_bill_preserves_the_payable_mark(monkeypatch, faker):
    monkeypatch.setenv(SWITCH, "true")
    reply, _ = _one(faker)
    reply["receipts"][0]["payment_status"] = "pending"
    reply["observations"].append(
        {"page": 1, "row": 2, "evidence": "due_notice", "due_on": "2040-01-01"}
    )
    _capture(monkeypatch, reply)
    batch = await _extract(many=True)
    read = _purchase_read(batch)
    assert _due_notice_mark(
        batch, bill=read.bill, booked_from_bill=read.booked_from_bill,
    ) == "Factura por pagar"


@pytest.mark.asyncio
async def test_single_receipt_preserves_uncertainty_and_credit_note_direction(monkeypatch, faker):
    monkeypatch.setenv(SWITCH, "true")
    reply, _ = _one(faker)
    reply["receipts"][0]["ncf"] = "B0400000050"
    reply["observations"][0].update(
        direction="inflow", kind_hint="refund", uncertain=["occurred_on"],
    )
    _capture(monkeypatch, reply)
    batch = await _extract(many=True)
    [candidate] = batch.candidates
    assert (candidate.direction, candidate.kind_hint) == ("inflow", "refund")
    assert "occurred_on" in candidate.uncertain


@pytest.mark.asyncio
async def test_single_receipt_with_null_row_keeps_model_observations(monkeypatch, faker):
    monkeypatch.setenv(SWITCH, "true")
    reply, merchant = _one(faker, location=None, observations=[
        {"page": 1, "row": 1, "evidence": "due_notice", "due_on": "2040-01-01"},
    ])
    _capture(monkeypatch, reply)
    batch = await _extract(many=True)
    assert batch.receipt.merchant == merchant
    [notice] = batch.observations
    assert notice.evidence == "due_notice"
    assert notice.due_on.isoformat() == "2040-01-01"


@pytest.mark.parametrize("row", [0, 301])
def test_receipt_locations_share_observations_row_bounds(faker, row):
    reply, _ = _one(faker, location=row)
    with pytest.raises(ValidationError, match=r"receipts\.0\.row"):
        ReceiptDocumentExtractionResult.model_validate(reply)



@pytest.mark.asyncio
@pytest.mark.parametrize(("count", "second"), [(1, False), (1, True), (0, True)])
@pytest.mark.parametrize("receipt_documents_enabled", [False, True])
async def test_new_ambiguous_ordinary_read_keeps_its_observations_and_purchase_list(
    monkeypatch, faker, receipt_documents_enabled, count, second,
):
    monkeypatch.setenv(SWITCH, "true" if receipt_documents_enabled else "false")
    reply, _ = _one(faker)
    original = reply["observations"][0]
    original["amount"] = "21.00"
    if second:
        reply["observations"].append({**original, "row": 2, "amount": "189.51"})
    if count == 0:
        reply["receipts"].clear()
        reply["receipt_count"] = 0
    if not receipt_documents_enabled:
        receipts = reply["receipts"]
        receipt = (
            {k: v for k, v in receipts[0].items() if k not in ("page", "row", "box")}
            if receipts else None
        )
        reply = _reply(observations=reply["observations"], receipt=receipt)
    _capture(monkeypatch, reply)
    batch = await _extract(many=True)
    assert len(batch.observations) == 1 + second
    if count == 1:
        assert "receipt_purchase_ambiguous" in {issue.code for issue in batch.issues}
    sent = []
    monkeypatch.setattr(mutations, "receipt_source", lambda *_: uuid4())
    monkeypatch.setattr(mutations, "save_revision", lambda *args, **_: sent.append(args))

    tx = SimpleNamespace(context=SimpleNamespace(owner_id=str(uuid4())))
    draft = SimpleNamespace(connection_id="connection", document_type="recibo")
    monkeypatch.setattr(mutations, "business_tax_id", lambda _: None)
    mutations.prepare_attachment(tx, None, batch, draft, None)
    [arguments] = sent
    facts, legacy_list, read_total = arguments[3], arguments[7], arguments[8]
    assert facts.amount.value is None
    assert read_total == ("210.51" if count else None)
    assert [Decimal(item.amount) for item in legacy_list] == [
        Decimal(row.amount) for row in batch.observations
    ]
