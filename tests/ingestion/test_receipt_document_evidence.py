"""One receipt document's evidence belongs to the stored read, not the model schema."""

import pytest
from argus.domain.ingestion.documents.models import ExtractionBatch, ExtractionResult
from faker import Faker
from pydantic import ValidationError


def _document(merchant: str, *, page: int = 1) -> dict:
    return {
        "page": page,
        "area": {"left": 0.05, "top": 0.10, "right": 0.95, "bottom": 0.45},
        "receipt": {"merchant": merchant, "total": "210.51"},
    }


def test_stored_read_keeps_each_document_in_its_own_area(faker: Faker) -> None:
    first, second = faker.company(), faker.company()
    found = ExtractionBatch.model_validate({
        "candidates": [],
        "readable": True,
        "metadata": {"pages": 2},
        "receipt": {"merchant": "Different headline", "total": "421.02"},
        "receipt_count": 2,
        "receipt_documents": [_document(first), _document(second, page=2)],
    })

    restored = ExtractionBatch.model_validate_json(found.model_dump_json())
    assert restored.receipt_count == 2
    assert tuple((p.page, p.receipt.merchant) for p in restored.receipt_documents) == (
        (1, first), (2, second)
    )
    assert all(p.receipt.rnc is None and p.receipt.ncf is None for p in restored.receipt_documents)
    assert restored.receipt_documents[0].area.right == 0.95


def test_legacy_read_serialization_and_model_schema_stay_unchanged() -> None:
    legacy = ExtractionBatch(candidates=())
    assert "receipt_count" not in legacy.model_dump()
    assert "receipt_documents" not in legacy.model_dump()
    assert set(ExtractionResult.model_json_schema()["properties"]) == {
        "complete", "readable", "pages_read", "observations", "receipt",
    }


def test_one_document_with_no_area_is_valid(faker: Faker) -> None:
    merchant = faker.company()
    read = ExtractionBatch.model_validate({
        "candidates": [],
        "readable": True,
        "metadata": {"pages": 1},
        "receipt_count": 1,
        "receipt_documents": [{**_document(merchant), "area": None}],
    })
    assert read.receipt_documents[0].area is None


@pytest.mark.parametrize(
    "changes,field",
    [
        ({"receipt_count": 1}, "count"),
        ({"receipt_count": True}, "receipt_count"),
        ({"page": 9}, "page"),
        ({"page": 2}, "page"),
        ({"area": {"left": 0.9, "top": 0.1, "right": 0.4, "bottom": 0.9}}, "area"),
    ],
)
def test_bad_constituent_cannot_be_used_as_receipt_document_evidence(
    faker: Faker, changes: dict, field: str
) -> None:
    first, second = _document(faker.company()), _document(faker.company())
    if "receipt_count" in changes:
        count = changes["receipt_count"]
    else:
        first.update(changes)
        count = 2
    with pytest.raises(ValidationError, match=field):
        ExtractionBatch.model_validate({
            "candidates": [],
            "readable": True,
            "metadata": {"pages": 1},
            "receipt_count": count,
            "receipt_documents": [first, second],
        })



def test_only_the_selected_area_from_the_selected_page_is_prepared(tmp_path) -> None:
    from io import BytesIO

    from argus.domain.document_geometry import (
        ReceiptArea,
        ReceiptDocumentCrop,
    )
    from argus.domain.ingestion.documents.preparation import prepare_document
    from PIL import Image

    first = Image.new("RGB", (90, 90), "blue")
    second = Image.new("RGB", (90, 90), "red")
    second.paste("green", (45, 0, 90, 90))
    bundle = tmp_path / "synthetic.pdf"
    first.save(bundle, save_all=True, append_images=[second])
    read = prepare_document(
        bundle.read_bytes(), "application/pdf",
        crop=ReceiptDocumentCrop(
            page=2, area=ReceiptArea(left=0.0, top=0.0, right=0.4, bottom=1.0)
        ),
    )
    assert read.pages == len(read.images) == 1
    assert read.text is None
    with Image.open(BytesIO(read.images[0])) as crop:
        for x, y in ((0, 0), (crop.width-1, crop.height-1)):
            red, green, blue = crop.getpixel((x, y))
            assert red > 200 and green < 40 and blue < 40
