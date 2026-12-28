import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from argus.api import business_annotations
from argus.api.business import require_business_surface
from argus.api.business_drafts import DraftContext, require_drafts
from argus.api.documents import (
    _in_flight,
    _minute,
    require_saved_documents,
)
from argus.domain.business.annotations import NoteResult
from argus.domain.business.authority import ActionContext, ActionError
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.dossier import AttachmentSource, BusinessDossier
from argus.domain.business.contracts.facts import BusinessFacts
from argus.domain.business.roles import BusinessRole
from argus.domain.business.supporting_files import (
    SupportingLinkCommand,
    SupportingLinkResult,
    SupportingResult,
)
from argus.domain.ingestion.documents.config import load_document_extraction_settings
from argus.domain.ingestion.documents.service import DocumentsService
from fastapi import FastAPI
from fastapi.testclient import TestClient


class NoteService:
    authority = object()
    role = BusinessRole.OWNER

    def __init__(self, owner: UUID, space: UUID, dossier: BusinessDossier):
        self.owner, self.space, self.view = owner, space, dossier

    def context_for_draft(self, actor, draft, **_pin):
        return ActionContext(
            actor=TrustedActor(actor_id=actor, actor_kind="member", space_id=self.space),
            grant_id=uuid4(),
            owner_id=str(self.owner),
            space_name="Shop",
            current_owner_id=str(self.owner),
            business_role=self.role,
        )

    def dossier(self, actor, draft):
        return self.view


def _view(space: UUID, *sources: AttachmentSource) -> BusinessDossier:
    return BusinessDossier(
        draft_id=uuid4(),
        version=4,
        space_id=space,
        space_name="Shop",
        accounts=(),
        capabilities={"read"},
        review_state="open",
        facts=BusinessFacts(),
        sources=sources,
        questions=(),
        history=(),
        blockers=(),
        approval_available=False,
    )


def _app(owner: UUID, space: UUID, view: BusinessDossier) -> FastAPI:
    app = FastAPI()
    app.include_router(business_annotations.router)
    app.dependency_overrides[require_business_surface] = lambda: None
    app.dependency_overrides[require_drafts] = lambda: DraftContext(
        NoteService(owner, space, view), owner
    )

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "annotations-api"
        return await call_next(request)

    return app


def test_current_note_answers_the_dossier_with_its_channels(monkeypatch, stored_whatsapp_dossier) -> None:
    """The note's answer reads the captured set keyed on the Business owner, as
    every other dossier answer does, so a WhatsApp original stays WhatsApp."""

    owner, space = uuid4(), uuid4()
    original = AttachmentSource(
        id=uuid4(),
        channel="web",
        received_at=datetime.now(timezone.utc),
        connection_id=uuid4(),
        filename="recibo.jpg",
        media_type="image/jpeg",
    )
    view = _view(space, original)
    asked = stored_whatsapp_dossier(NoteService, owner, original.connection_id)
    monkeypatch.setattr(
        business_annotations,
        "edit_note",
        lambda authority, actor, draft_id, body, key: NoteResult(
            draft_id=draft_id, version=body.expected_version + 1, note=body.note
        ),
    )
    with TestClient(_app(owner, space, view)) as client:
        response = client.put(
            f"/drafts/{view.draft_id}/current-note",
            json={"expected_version": 4, "note": "Pagado en efectivo"},
            headers={"Idempotency-Key": "note"},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["result"]["note"] == "Pagado en efectivo"
    assert [s["channel"] for s in body["dossier"]["sources"]] == ["whatsapp"]
    assert asked == [str(owner)]


@pytest.mark.parametrize(
    ("method", "suffix", "action", "outcome"),
    [
        ("DELETE", "", "unlink_supporting_file", "unlinked"),
        ("POST", "/restore", "restore_supporting_file", "restored"),
    ],
)
def test_supporting_file_link_routes_send_one_command_and_answer_the_dossier(
    monkeypatch, method, suffix, action, outcome
) -> None:
    owner, space, source_id = uuid4(), uuid4(), uuid4()
    view = _view(space)
    sent = []

    def change(authority, actor, command, key):
        sent.append((command, key))
        return SupportingLinkResult(
            draft_id=command.draft_id,
            version=command.expected_version + 1,
            outcome=outcome,
            source_id=command.source_id,
        )

    monkeypatch.setattr(business_annotations, "change_file_link", change)
    path = f"/drafts/{view.draft_id}/supporting-files/{source_id}{suffix}"
    with TestClient(_app(owner, space, view)) as client:
        response = client.request(
            method, path, headers={"Idempotency-Key": "k", "X-Draft-Version": "4"}
        )
        unversioned = client.request(method, path, headers={"Idempotency-Key": "k"})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["result"] == {
        "draft_id": str(view.draft_id),
        "version": 5,
        "outcome": outcome,
        "source_id": str(source_id),
        "purge_at": None,
    }
    assert response.json()["dossier"]["draft_id"] == str(view.draft_id)
    assert sent == [
        (
            SupportingLinkCommand(
                action=action,
                draft_id=view.draft_id,
                expected_version=4,
                source_id=source_id,
            ),
            "k",
        )
    ]
    assert unversioned.status_code == 422


@pytest.mark.parametrize(
    ("outcome", "code", "status"),
    [
        ("invalid_input", "supporting_file_limit_reached", 422),
        ("invalid_input", "supporting_file_restore_expired", 422),
        ("not_found", "supporting_file_not_found", 404),
        ("stale_version", "stale_version", 409),
    ],
)
def test_a_refused_supporting_file_change_answers_its_code(
    monkeypatch, outcome, code, status
) -> None:
    owner, space = uuid4(), uuid4()
    view = _view(space)

    def refuse(authority, actor, command, key):
        raise ActionError(outcome, code)

    monkeypatch.setattr(business_annotations, "change_file_link", refuse)
    with TestClient(_app(owner, space, view)) as client:
        response = client.post(
            f"/drafts/{view.draft_id}/supporting-files/{uuid4()}/restore",
            headers={"Idempotency-Key": "k", "X-Draft-Version": "4"},
        )
    assert (response.status_code, response.json()["detail"]["code"]) == (status, code)


class Appends:
    """Stands in for the write behind a supporting file, and holds it open."""

    def __init__(self) -> None:
        self.started, self.release = threading.Semaphore(0), threading.Event()
        self.release.set()

    def __call__(self, authority, documents, actor, draft_id, version, *sent):  # noqa: ANN001, ANN002, ANN204
        self.started.release()
        assert self.release.wait(10)
        return SupportingResult(
            draft_id=draft_id,
            version=version + 1,
            outcome="appended",
            source_id=uuid4(),
            receipt_id=uuid4(),
            sha256="0" * 64,
        )


@pytest.fixture
def appends(monkeypatch) -> Appends:
    _in_flight.reset()
    _minute.reset()
    stand_in = Appends()
    monkeypatch.setattr(business_annotations, "append_file", stand_in)
    return stand_in


def _upload_app(owner: UUID, view: BusinessDossier, *, captures: int) -> FastAPI:
    app = _app(owner, view.space_id, view)
    documents = DocumentsService(Mock(), Mock(), Mock(), captures_at_once=captures)
    app.dependency_overrides[require_saved_documents] = lambda: documents
    return app


UPLOAD = {
    "Idempotency-Key": "k",
    "X-Draft-Version": "4",
    "Content-Type": "application/pdf",
}


def test_supporting_files_share_the_upload_limits_of_receipts(appends) -> None:
    owner, view = uuid4(), _view(uuid4())
    limit = load_document_extraction_settings().uploads_in_flight
    path = f"/drafts/{view.draft_id}/supporting-files"
    appends.release.clear()
    with (
        TestClient(_upload_app(owner, view, captures=limit)) as client,
        ThreadPoolExecutor(limit) as people,
    ):
        sent = [
            people.submit(client.post, path, content=b"%PDF-", headers=UPLOAD)
            for _ in range(limit)
        ]
        try:
            for _ in sent:
                assert appends.started.acquire(timeout=10)
            extra = client.post(path, content=b"%PDF-", headers=UPLOAD)
            receipts_wait_too = not _in_flight.take(f"{owner}:upload", limit=limit)
        finally:
            appends.release.set()
        assert [item.result(10).status_code for item in sent] == [200] * limit
        assert receipts_wait_too
        assert extra.status_code == 429, extra.text
        assert extra.json()["detail"]["code"] == "document_rate_limited"
        assert extra.headers["Retry-After"] == "1"
        assert client.post(path, content=b"%PDF-", headers=UPLOAD).status_code == 200


@pytest.mark.parametrize(
    ("missing", "status"),
    [("Idempotency-Key", 422), ("X-Draft-Version", 422), ("documents", 404)],
)
def test_a_refused_supporting_file_request_takes_no_upload_slot(
    appends, monkeypatch, missing, status
) -> None:
    owner, view = uuid4(), _view(uuid4())
    monkeypatch.setattr(
        _in_flight, "take", lambda *_, **__: pytest.fail("a refused request took a slot")
    )
    app = _upload_app(owner, view, captures=1)
    if missing == "documents":
        del app.dependency_overrides[require_saved_documents]
        monkeypatch.setattr("argus.api.documents.documents_service", lambda: None)
    headers = {name: value for name, value in UPLOAD.items() if name != missing}
    with TestClient(app) as client:
        answer = client.post(
            f"/drafts/{view.draft_id}/supporting-files", content=b"%PDF-", headers=headers
        )
    assert answer.status_code == status, answer.text


def test_a_supporting_file_waits_for_a_capture_slot_without_an_error(appends) -> None:
    owner, view = uuid4(), _view(uuid4())
    path = f"/drafts/{view.draft_id}/supporting-files"
    appends.release.clear()
    with (
        TestClient(_upload_app(owner, view, captures=1)) as client,
        ThreadPoolExecutor(2) as people,
    ):
        sent = [
            people.submit(client.post, path, content=b"%PDF-", headers=UPLOAD)
            for _ in range(2)
        ]
        try:
            assert appends.started.acquire(timeout=10)
            second_started = appends.started.acquire(timeout=0.3)
        finally:
            appends.release.set()
        assert [item.result(10).status_code for item in sent] == [200, 200]
        assert not second_started


def test_the_capture_slot_covers_only_the_save(appends, monkeypatch) -> None:
    owner, view = uuid4(), _view(uuid4())
    showing, shown = threading.Event(), threading.Event()
    read = business_annotations._dossier

    def slow(*args):
        showing.set()
        assert shown.wait(10)
        return read(*args)

    monkeypatch.setattr(business_annotations, "_dossier", slow)
    path = f"/drafts/{view.draft_id}/supporting-files"
    with (
        TestClient(_upload_app(owner, view, captures=1)) as client,
        ThreadPoolExecutor(2) as people,
    ):
        first = people.submit(client.post, path, content=b"%PDF-", headers=UPLOAD)
        try:
            assert appends.started.acquire(timeout=10) and showing.wait(10)
            second = people.submit(client.post, path, content=b"%PDF-", headers=UPLOAD)
            saved_beside_the_answer = appends.started.acquire(timeout=5)
        finally:
            shown.set()
        assert [item.result(10).status_code for item in (first, second)] == [200, 200]
        assert saved_beside_the_answer


@pytest.mark.parametrize(
    ("role", "status", "read"),
    [(BusinessRole.VIEWER, 403, False), (BusinessRole.EDITOR, 200, True)],
)
def test_a_supporting_file_is_read_only_for_someone_who_may_add_it(
    appends, monkeypatch, role, status, read
) -> None:
    owner, view = uuid4(), _view(uuid4())
    monkeypatch.setattr(NoteService, "role", role)
    bodies, original = [], business_annotations.read_document_upload

    async def reading(request):
        bodies.append(1)
        return await original(request)

    monkeypatch.setattr(business_annotations, "read_document_upload", reading)
    with TestClient(_upload_app(owner, view, captures=1)) as client:
        answer = client.post(
            f"/drafts/{view.draft_id}/supporting-files", content=b"%PDF-", headers=UPLOAD
        )
    assert answer.status_code == status, answer.text
    assert bool(bodies) is read
    if not read:
        assert answer.json()["detail"]["code"] == "business_permission_denied"
        assert not appends.started.acquire(blocking=False)
