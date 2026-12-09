from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from argus.api.business import (
    require_business,
    require_business_document_write,
    require_business_person,
    require_business_surface,
)
from argus.api.business_drafts import require_drafts, stored_drafts
from argus.api.documents import require_saved_documents
from argus.api.ingestion import require_ingestion_context
from argus.api.routers import business_receipt_preview
from argus.api.routers.business import router as business_router
from argus.api.routers.business_manual import router as captures_router
from argus.domain.business.actions import document_deletion
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.deletion import PURGE_AFTER

from tests import test_business_document_delete_postgres as deleting

actions = deleting.actions
users = deleting.users
pytestmark = deleting.pytestmark


@pytest.mark.parametrize("minutes_left", [1, -1])
def test_receipt_and_note_leave_at_deadline_before_worker_runs(
    actions, monkeypatch, minutes_left
):
    service, context, receipt, draft, web = deleting._ready(actions)
    note = deleting._captured_purchase(service, context)
    client = deleting._client(service, context)
    client.app.include_router(business_router, prefix="/api/v1")
    client.app.include_router(captures_router, prefix="/api/v1")
    client.app.include_router(business_receipt_preview.router, prefix="/api/v1")
    client.app.dependency_overrides[stored_drafts] = client.app.dependency_overrides[
        require_drafts
    ]
    client.app.dependency_overrides[require_business_person] = lambda: SimpleNamespace(
        spaces=None
    )
    client.app.dependency_overrides[require_ingestion_context] = lambda: None
    client.app.dependency_overrides[require_saved_documents] = (
        lambda: web.service.documents
    )
    monkeypatch.setattr(business_receipt_preview, "require_business", lambda *_: web)
    client.app.dependency_overrides[require_business] = lambda: web
    client.app.dependency_overrides[require_business_surface] = lambda: None
    at = datetime.now(timezone.utc) - PURGE_AFTER + timedelta(minutes=minutes_left)

    class DeletedAt(datetime):
        @classmethod
        def now(cls, tz=None):
            return at

    with monkeypatch.context() as clock:
        clock.setattr(document_deletion, "datetime", DeletedAt)
        for target in (draft, note):
            response = deleting._act(client, target, "delete")
            assert response.status_code == 200, response.text

    visible = minutes_left > 0
    page = client.get("/api/v1/business/receipts?view=all").json()
    captures = client.get("/api/v1/business/captures?view=eliminados&limit=1").json()
    assert {r["id"] for r in page["items"] if r["restore_available"]} == (
        {str(receipt)} if visible else set()
    )
    assert {r["draft_id"] for r in captures["items"] if r["restore_available"]} == (
        {str(note)} if visible else set()
    )
    assert len(page["items"]) == len(captures["items"]) == int(visible)
    assert page["activity"]["bandeja_eliminados_count"] == (2 if visible else 0)
    for url in (
        f"receipts/{receipt}",
        f"drafts/{draft}/dossier",
        f"drafts/{note}/dossier",
    ):
        result = client.get(f"/api/v1/business/{url}")
        if visible:
            assert result.status_code == 200, result.text
            assert result.json()["restore_available"]
        else:
            assert (result.status_code, result.json()["code"]) == (
                404,
                "business_document_purged",
            )
    if not visible:
        for view in ("source", "preview"):
            file = client.get(f"/api/v1/business/receipts/{receipt}/{view}")
            assert (file.status_code, file.json()["code"]) == (
                404,
                "business_document_purged",
            )
        for target in (draft, note):
            assert (
                deleting._act(client, target, "restore").json()["code"]
                == "business_document_restore_expired"
            )


def test_deleted_saved_upload_cannot_be_opened_by_its_receipt_id(actions, monkeypatch):
    service, context, receipt, _, web = deleting._unread(actions)
    client = deleting._client(service, context)
    client.app.include_router(business_router, prefix="/api/v1")
    client.app.dependency_overrides[require_business_document_write] = lambda: web
    client.app.dependency_overrides[require_business_surface] = lambda: None
    assert deleting._act(client, receipt, "delete").status_code == 200
    monkeypatch.setattr(
        "argus.domain.business.contracts.deletion.PURGE_AFTER", timedelta(0)
    )
    assert not deleting.receipt_summaries(web, "all")
    for preview in (True, False):
        with pytest.raises(ActionError, match="business_document_purged"):
            web.service.source(web.scope, receipt, preview=preview)
    replay = client.post(
        "/api/v1/business/receipts",
        content=deleting.RECEIPT,
        headers={"Content-Type": "image/png", "Idempotency-Key": str(uuid4())},
    )
    assert (replay.status_code, replay.json()["code"]) == (
        404,
        "business_document_purged",
    )
