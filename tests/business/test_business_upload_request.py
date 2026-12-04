"""What the upload request itself decides, before any receipt is read: the
filename header's encoding, the size bound and the cache headers."""

from urllib.parse import quote
from uuid import uuid4

import pytest
from argus.api.documents import documents_service
from argus.domain.ingestion.gmail.attachments import MAX_ATTACHMENT_BYTES

from tests.business.receipt_stub import ReceiptStub
from tests.business.test_business_api import BASE, RECEIPT, Owner, alice  # noqa: F401


def _post(owner: Owner, content: bytes = RECEIPT, **headers: str | bytes):
    return owner.client.post(
        BASE + "/receipts",
        content=content,
        headers={
            **owner.auth,
            "Content-Type": "image/png",
            "Idempotency-Key": str(uuid4()),
            **headers,
        },
    )


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (quote("Ñame recibo.png"), "Ñame recibo.png"),
        ("Ñame recibo.png".encode(), "Ñame recibo.png"),
        ("Ñ 50%20off.pdf".encode(), "Ñ 50%20off.pdf"),
    ],
    ids=["percent-encoded", "raw utf-8", "raw utf-8 keeps its percent"],
)
def test_the_filename_header_is_utf8(alice: Owner, header, expected) -> None:  # noqa: F811
    saved = _post(alice, **{"X-Document-Filename": header})
    assert saved.status_code == 200, saved.text
    draft = documents_service().get(
        user_id=alice.person, connection_id=saved.json()["id"], scope=alice.scope().owner
    )
    assert draft.filename == expected


def test_upload_answers_are_never_cached(alice: Owner) -> None:  # noqa: F811
    saved = _post(alice)
    assert saved.status_code == 200, saved.text
    assert saved.headers["cache-control"] == "no-store"
    refused = _post(alice, content=b"plain", **{"Content-Type": "application/zip"})
    assert refused.status_code == 415
    assert refused.headers["cache-control"] == "no-store"


def test_upload_size_is_bounded_before_extraction(alice: Owner, stub: ReceiptStub) -> None:  # noqa: F811
    alice.reading(True)
    before = len(stub.calls)
    response = _post(alice, content=b"x" * (MAX_ATTACHMENT_BYTES + 1))
    assert (response.status_code, response.json()["code"]) == (413, "document_too_large")
    assert len(stub.calls) == before
    assert alice.get("/receipts", view="all").json()["items"] == []
