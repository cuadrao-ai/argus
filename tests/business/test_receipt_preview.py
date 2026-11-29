from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from argus.api.documents import documents_service
from argus.domain.business.contracts.dossier import (
    AttachmentSource,
    ComparedFile,
    SupportingFile,
)
from argus.domain.business.receipt_preview import RECEIPT_PREVIEW_TYPES

from tests.business import test_business_api as business
from tests.business import test_membership_api as memberships
from tests.business.test_business_api import Owner

alice = memberships.alice
bob = business.bob
invitations_configured = memberships.invitations_configured
FIXTURES = Path(__file__).parents[1] / "document_extraction_fixtures"


@pytest.mark.parametrize(
    ("filename", "media_type", "expected_type"),
    [
        ("receipt-dop.png", "image/png", "image/jpeg"),
        ("hotel-ecf.pdf", "application/pdf", "application/pdf"),
    ],
)
def test_inline_preview_uses_the_verified_receipt_copy(
    alice: Owner, filename: str, media_type: str, expected_type: str
) -> None:
    receipt = alice.upload(
        (FIXTURES / filename).read_bytes(), False, filename, media_type
    )
    assert receipt.status_code == 200, receipt.text
    assert receipt.json()["preview_media_type"] == expected_type
    path = f"/receipts/{receipt.json()['id']}"
    preview = alice.get(f"{path}/preview")
    assert preview.status_code == 200, preview.text
    assert preview.headers["content-type"] == expected_type
    assert preview.headers["content-disposition"] == "inline"
    assert preview.headers["cache-control"] == "private, no-store"
    assert preview.headers["x-content-type-options"] == "nosniff"
    source = alice.get(f"{path}/source")
    assert source.headers["content-disposition"].startswith("attachment;")
    assert preview.content == source.content


@pytest.mark.parametrize(
    ("filename", "media_type"),
    [
        ("hotel-ecf.eml", "message/rfc822"),
        ("hotel-ecf.xml", "application/xml"),
    ],
)
def test_preview_rejects_other_formats_before_object_access(
    alice: Owner, monkeypatch: pytest.MonkeyPatch, filename: str, media_type: str
) -> None:
    receipt = alice.upload(
        (FIXTURES / filename).read_bytes(), False, filename, media_type
    )
    assert receipt.status_code == 200, receipt.text
    assert receipt.json()["preview_media_type"] is None
    attachment = alice.get(f"/receipts/{receipt.json()['id']}/source")
    assert attachment.status_code == 200
    assert attachment.content == (FIXTURES / filename).read_bytes()
    assert attachment.headers["content-disposition"].startswith("attachment;")
    monkeypatch.setattr(
        documents_service().store.objects,
        "get",
        lambda *args: pytest.fail("Unsupported preview read the source object"),
    )
    preview = alice.get(f"/receipts/{receipt.json()['id']}/preview")
    assert preview.status_code == 422
    assert preview.json()["code"] == "document_media_type_unsupported"


def test_viewer_permission_opens_the_preview_and_refuses_the_attachment(
    alice: Owner, bob: Owner
) -> None:
    path = f"/api/v1/business/receipts/{alice.upload(consent=False).json()['id']}"
    selected = {**bob.auth, "X-Business-Grant": memberships.join(alice, bob, "viewer")}
    preview = bob.client.get(f"{path}/preview", headers=selected)
    assert preview.status_code == 200, preview.text
    assert preview.headers["content-type"] == "image/jpeg"
    assert bob.client.get(f"{path}/source", headers=selected).status_code == 403


def test_revocation_during_object_read_refuses_inline_response(
    alice: Owner, bob: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    from argus.api.business_spaces import business_access

    receipt = alice.upload(consent=False).json()["id"]
    grant = memberships.join(alice, bob, "viewer")
    space_id = alice.scope().owner.space_id
    # Build the JPEG first so the following request reads one existing object.
    assert alice.get(f"/receipts/{receipt}/source").status_code == 200
    objects = documents_service().store.objects
    get = objects.get

    def get_and_revoke(path: str) -> bytes:
        content = get(path)
        business_access().revoke_grant(space_id, alice.person, grant)
        return content

    monkeypatch.setattr(objects, "get", get_and_revoke)
    result = bob.client.get(
        f"/api/v1/business/receipts/{receipt}/preview",
        headers={**bob.auth, "X-Business-Grant": grant},
    )
    assert result.status_code == 403, result.headers
    assert result.json()["code"] == "business_grant_not_live"


def test_receipt_detail_follows_the_current_preview_policy(
    alice: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    receipt_id = alice.upload(consent=False).json()["id"]
    monkeypatch.delitem(RECEIPT_PREVIEW_TYPES, "image/png")
    path = f"/receipts/{receipt_id}"
    assert alice.get(path).json()["preview_media_type"] is None
    assert alice.get(f"{path}/preview").status_code == 422
    assert alice.get(f"{path}/source").status_code == 200


def test_dossier_files_derive_preview_from_the_same_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    receipt = uuid4()
    source = uuid4()
    metadata = dict(media_type="image/png", filename="receipt.png")
    arrival = dict(
        connection_id=receipt, received_at=datetime.now(timezone.utc), channel="web"
    )
    files = (
        AttachmentSource(id=source, **arrival, **metadata),
        ComparedFile(**arrival, **metadata),
        SupportingFile(
            source_id=source,
            receipt_id=receipt,
            state="linked",
            size_bytes=10,
            **metadata,
        ),
    )
    for file in files:
        assert (
            file.model_dump()["preview_media_type"] == RECEIPT_PREVIEW_TYPES["image/png"]
        )
    monkeypatch.delitem(RECEIPT_PREVIEW_TYPES, "image/png")
    for file in files:
        wire = file.model_dump()
        assert wire["preview_media_type"] is None
        wire["preview_media_type"] = "image/jpeg"
        assert type(file).model_validate(wire).preview_media_type is None
