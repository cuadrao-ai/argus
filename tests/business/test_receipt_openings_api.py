"""Opening a receipt's stored file through /api/v1/business."""

from __future__ import annotations

import pytest
from argus.api.documents import documents_service

from tests.business import test_business_api as business
from tests.business.test_business_api import BASE, RECEIPT, Owner, prepared
from tests.opening_turns_support import open_many_beside

alice = business.alice


def test_opening_many_images_leaves_other_requests_their_threads(
    alice: Owner, monkeypatch
) -> None:
    receipt_id = alice.upload(consent=False).json()["id"]
    paths = [f"{BASE}/receipts/{receipt_id}/{path}" for path in ("preview", "source")]
    beside, opened = open_many_beside(
        alice.client.app, monkeypatch, paths, f"{BASE}/workspace", alice.auth
    )
    assert beside.status_code == 200, beside.text
    assert {answer.status_code for answer in opened} == {200}
    assert len({answer.content for answer in opened}) == 1


@pytest.mark.parametrize("path", ["source", "preview"])
def test_opening_an_image_downloads_its_stored_copy_once(
    alice: Owner, monkeypatch, path
):
    receipt_id = prepared(alice)
    first = alice.get(f"/receipts/{receipt_id}/{path}")
    objects = documents_service().store.objects
    get, asked = objects.get, []

    def counted(name):
        asked.append(name.split("/")[0])
        return get(name)

    monkeypatch.setattr(objects, "get", counted)
    again = alice.get(f"/receipts/{receipt_id}/{path}")
    assert (first.status_code, again.status_code) == (200, 200)
    assert again.content == first.content
    assert asked == ["rebuilt"]


def test_an_image_that_cannot_be_opened_is_judged_once_and_says_so(
    alice: Owner, monkeypatch
):
    from argus.domain.ingestion.documents import rebuilt

    produce, started = rebuilt.rebuild_image, []

    def counted(content, media_type):
        started.append(media_type)
        return produce(content, media_type)

    monkeypatch.setattr(rebuilt, "rebuild_image", counted)
    cut_short = alice.upload(content=RECEIPT[: len(RECEIPT) // 2], consent=False)
    assert cut_short.status_code == 200, cut_short.text
    receipt_id = cut_short.json()["id"]
    for path in ("preview", "source", "preview"):
        refused = alice.get(f"/receipts/{receipt_id}/{path}")
        assert refused.status_code == 422, refused.text
        assert refused.json()["code"] == "document_source_unavailable"
    assert started == ["image/png"]
    shown = alice.detail(receipt_id)
    assert (shown["status"], shown["attention"]) == ("needs_attention", "unreadable")
    assert shown["preparable"] is False and shown["enterable"] is True
