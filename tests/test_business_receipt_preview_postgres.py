from types import SimpleNamespace
from uuid import uuid4

import pytest
from argus.api.documents import documents_service
from argus.domain.business.access import PostgresAccessStore
from argus.domain.business.roles import BusinessRole

from tests import test_business_scope_switch_routes_postgres as scope
from tests.ingestion.whatsapp_support import RECEIPT_PDF, RECEIPT_PNG

pytestmark = scope.pytestmark
web = scope.web


@pytest.mark.parametrize(
    "filename,content_type,content,preview_type",
    [
        ("factura.png", "image/png", RECEIPT_PNG, "image/jpeg"),
        ("factura.pdf", "application/pdf", RECEIPT_PDF, "application/pdf"),
    ],
    ids=["rebuilt-image", "pdf"],
)
def test_viewer_can_preview_in_selected_business_but_cannot_download_or_export(
    web: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
    content_type: str,
    content: bytes,
    preview_type: str,
) -> None:
    receipts = f"{scope.API}/business/receipts"
    owner = web.alice
    access = PostgresAccessStore(web.client.app.state.financial_accounts_pool)
    access.change_role(owner.space_id, owner.id, web.grant_a, BusinessRole.VIEWER)
    selected = scope._as(web.bob, web.grant_a)
    upload = web.client.post(
        receipts,
        headers={
            **owner.headers,
            "Content-Type": content_type,
            "X-Document-Filename": filename,
            "Idempotency-Key": str(uuid4()),
        },
        content=content,
    )
    assert upload.status_code == 200, upload.text
    receipt = f"{receipts}/{upload.json()['id']}"
    attachment = web.client.get(f"{receipt}/source", headers=owner.headers)
    assert attachment.status_code == 200
    assert attachment.headers["content-disposition"].startswith("attachment")

    preview = web.client.get(f"{receipt}/preview", headers=selected)
    assert preview.status_code == 200, preview.text
    assert preview.content == attachment.content
    assert preview.headers["content-type"] == preview_type
    assert preview.headers["content-disposition"].split(";")[0] == "inline"
    assert {"private", "no-store"} <= set(preview.headers["cache-control"].split(", "))
    assert preview.headers["x-content-type-options"] == "nosniff"
    assert web.client.get(f"{receipt}/source", headers=selected).status_code == 403
    export = web.client.get(
        f"{scope.API}/business/exports",
        headers=selected,
        params={"start": "2026-10-01", "end": "2026-10-31"},
    )
    assert export.status_code == 403
    other_business = web.client.get(
        f"{receipt}/preview", headers=scope._as(web.bob, web.grant_c)
    )
    assert scope._code(other_business) == (404, "business_record_not_found")
    objects = documents_service().store.objects
    get = objects.get

    def revoke_after_read(path: str) -> bytes:
        data = get(path)
        access.revoke_grant(owner.space_id, owner.id, web.grant_a)
        return data

    monkeypatch.setattr(objects, "get", revoke_after_read)
    revoked = web.client.get(f"{receipt}/preview", headers=selected)
    assert scope._code(revoked) == (403, "business_grant_not_live")
