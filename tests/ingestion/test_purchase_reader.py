"""Locked split-reader request and local projection, without a provider call."""

import hashlib
import json
from datetime import datetime, timezone
from io import BytesIO

import pytest
from argus.domain.ingestion.documents import extractor
from argus.domain.ingestion.documents.config import DocumentExtractionSettings
from argus.domain.ingestion.documents.models import ReceiptDetails
from argus.domain.ingestion.documents.preparation import PreparedDocument
from argus.llm.openrouter import openrouter_profile_for_task, openrouter_schema_payload
from PIL import Image

from tests.business.receipt_stub import receipt_details, receipt_purchase
from tests.dgii_qr_support import ENCF, URL, qr_png
from tests.tax_id_support import fake_rnc
from tests.test_openrouter_request_policy import _READER_MODEL

SWITCH = "CUADRAO_BUSINESS_PURCHASE_DOCUMENTS_ENABLED"
BASE_PROMPT = "a97a68acf0c65690542f12610d54daa1aed1836318ee1e94f7e0bca4cfd14085"
BASE_SCHEMA = "d0db2cd6c1ab3646a164ea35fed29a1551679855b3cc248d56ffdb87c2d2814d"
MEASURED_PROMPT = "89d24edffef47de280f7b806da5ebf2f5811b41ebb9dca18309ced74822ab77d"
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
    args = {"purchase_documents": True} if many else {}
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
             "due_on": "2040-01-01"},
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
async def test_on_uses_the_measured_request_and_not_the_side_rows(monkeypatch, faker):
    monkeypatch.setenv(SWITCH, "true")
    response, merchant = _many(faker)
    calls = _capture(monkeypatch, response)
    batch = await _extract(many=True)
    [sent] = calls
    assert _wire(sent) == (MEASURED_PROMPT, MEASURED_SCHEMA)
    assert batch.receipt_count == 2 and not batch.candidates
    assert batch.receipt is None and batch.observations == ()
    first, second = batch.purchases
    assert (first.receipt.merchant, first.receipt.total) == (merchant, "210.51")
    assert "due_on" not in first.model_dump()
    assert (first.area.left, first.area.bottom) == (0, 0.45)
    assert first.complete is True
    assert second.complete is False
    assert second.receipt.total is None and second.receipt.rnc is None


@pytest.mark.asyncio
async def test_overlapping_boxes_are_not_read_as_child_crops(monkeypatch, faker):
    monkeypatch.setenv(SWITCH, "true")
    reply, _ = _many(faker)
    reply["receipts"][1]["box"]["y_min"] = 300
    _capture(monkeypatch, reply)
    batch = await _extract(many=True)
    assert batch.receipt_count == 2
    assert [purchase.area for purchase in batch.purchases] == [None, None]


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
    assert tuple(item.dgii_qr.encf for item in batch.purchases) == encfs
    assert tuple(item.ecf_checks.encf for item in batch.purchases) == encfs


@pytest.mark.asyncio
async def test_single_receipt_projects_from_its_entry_even_when_the_side_row_disagrees(
    monkeypatch, faker,
):
    monkeypatch.setenv(SWITCH, "true")
    reply, merchant = _many(faker)
    reply["receipts"].pop()
    reply["receipt_count"] = 1
    _capture(monkeypatch, reply)
    batch = await _extract(many=True)
    assert batch.receipt_count is None
    assert batch.receipt.merchant == merchant
    assert batch.receipt.total == "210.51"
    [observation] = batch.observations
    assert (observation.merchant, observation.amount, observation.due_on) == (
        merchant, "210.51", None,
    )
