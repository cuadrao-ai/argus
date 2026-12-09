"""A two-part document uses one page budget, even with automatic reading off."""

from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image

from tests import test_business_listos_postgres as inbox
from tests.test_business_receipt_parts_postgres import _dossier, _join

people = inbox.people
rig = inbox.rig
pytestmark = inbox.pytestmark


def _pdf(pages: int, shade: int) -> bytes:
    target = BytesIO()
    Image.new("RGB", (100, 100), (shade, shade, shade)).save(
        target,
        format="PDF",
        save_all=True,
        append_images=[Image.new("RGB", (100, 100), "white") for _ in range(pages - 1)],
    )
    return target.getvalue()


def _receipt(rig, pages, shade, missing):
    inbox._set_read(rig, next(rig.reads), {missing: None})
    uploaded = rig.client.post(
        f"{inbox.API}/business/receipts",
        content=_pdf(pages, shade),
        headers={
            **rig.alice.headers,
            "Content-Type": "application/pdf",
            "Idempotency-Key": str(uuid4()),
            "X-Document-Filename": "factura.pdf",
        },
    )
    assert uploaded.status_code == 200, uploaded.text
    receipt_id = uploaded.json()["id"]
    return inbox._named_draft(rig, receipt_id)


@pytest.mark.parametrize("second_pages", [1, 2], ids=["at-limit", "one-over"])
@pytest.mark.parametrize("command", ["add", "join"])
def test_parts_share_one_page_limit(rig, monkeypatch, command, second_pages):
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_MAX_PAGES", "3")
    first = _receipt(rig, 2, 30, "rnc")
    if command == "join":
        second = _receipt(rig, second_pages, 60, "ncf")
    else:
        assert inbox._reading(rig, False).status_code == 200
    calls = len(rig.stub.calls)

    def captures() -> int:
        with inbox.Connection.connect(inbox.shared.DSN) as db:
            [count] = db.execute(
                "select count(*) from public.financial_document_extractions d"
                " join public.financial_source_connections c on d.connection_id=c.id"
                " where c.owner_space_id=%s",
                (rig.alice.space_id,),
            ).fetchone()
            return count

    captured = captures()
    if command == "join":
        result = _join(rig, [first, second])
    else:
        result = rig.client.post(
            f"{inbox.API}/business/drafts/{first}/parts",
            files={"file": ("segunda.pdf", _pdf(second_pages, 60), "application/pdf")},
            headers={**rig.alice.headers, "Idempotency-Key": str(uuid4())},
        )

    if second_pages == 1:
        assert result.status_code == 200, result.text
        assert len(_dossier(rig, first)["parts"]) == 2
    else:
        assert result.status_code == 422, result.text
        assert result.json()["code"] == "document_page_limit"
        assert len(_dossier(rig, first)["parts"]) == 1
        if command == "join":
            assert len(_dossier(rig, second)["parts"]) == 1
        assert len(inbox._get(rig, "/business/receipts", view="all")["items"]) == (
            2 if command == "join" else 1
        )
    assert captures() == captured + int(command == "add" and second_pages == 1)
    assert len(rig.stub.calls) == calls


def test_part_route_accepts_only_the_types_the_workspace_offers(rig):
    drafts = [_receipt(rig, 1, shade, "rnc") for shade in (30, 40, 50)]
    first = drafts[0]
    assert inbox._reading(rig, False).status_code == 200
    limits = inbox._get(rig, "/business/workspace")["receipt_limits"]

    def add(draft, media_type, data):
        return rig.client.post(
            f"{inbox.API}/business/drafts/{draft}/parts",
            files={"file": ("sintetico", data, media_type)},
            headers={**rig.alice.headers, "Idempotency-Key": str(uuid4())},
        )

    allowed = ["application/pdf", "image/jpeg", "image/png"]
    for mime in set(limits["media_types"]).difference(allowed) | {"image/webp"}:
        refused = add(first, mime, b"documento sintetico")
        assert (refused.status_code, refused.json()["code"]) == (
            415, "document_media_type_unsupported",
        )
    assert len(_dossier(rig, first)["parts"]) == 1
    assert limits["part_media_types"] == allowed

    for draft, mime in zip(drafts, allowed, strict=True):
        picture = BytesIO()
        Image.new("RGB", (20, 20), "white").save(picture, mime.split("/")[1])
        added = add(draft, mime, picture.getvalue())
        assert added.status_code == 200, added.text
