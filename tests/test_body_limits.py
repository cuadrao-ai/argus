"""What a caller is told when a body is over its limit, on every route that
takes a file or a delivery and on the ones that take JSON."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from argus.api import (
    apple_sign_in,
    body_limits,
    business_annotations,
    business_invite_landing,
    business_workspace,
    business_workspace_images,
    profile_images,
)
from argus.api.app_setup import cors_allow_origins
from argus.api.business_guide import GuideRoute
from argus.api.main import app
from argus.api.rate_limits import SlidingWindowLimiter
from argus.api.routers import (
    business_bank,
    business_fiscal_operations,
    business_invoice_issuance,
    business_logo,
    business_parts,
    email_intake,
    profile,
    whatsapp,
)
from argus.api.routers.business_export import ExportRoute
from argus.domain.ingestion.documents.config import SOURCE_MAX_BYTES
from argus.domain.ingestion.documents.preparation import validate_source
from argus.domain.profile_images.images import MAX_BYTES as IMAGE_MAX_BYTES
from fastapi import HTTPException
from fastapi.routing import APIRoute

from tests.test_request_id_middleware import (  # noqa: F401
    Answer,
    Watched,
    answered,
    watched,
)

API = "/api/v1"
ORIGIN = cors_allow_origins()[0]
ITEM = "00000000-0000-4000-8000-000000000007"
CHUNK = 64 * 1024
LANDING = f"{API}/business/invitations/landing"
LOGIN = f"{API}/auth/login"
QUERY = f"{API}/business/reports/query"


@dataclass(frozen=True)
class Upload:
    method: str
    path: str
    owner: int
    status: int
    code: str
    detail: str
    media_type: str = "image/png"
    field: str | None = None

    @property
    def template(self) -> str:
        return API + self.path

    def body(self, size: int) -> bytes:
        """``size`` bytes of content, in a form when the route takes one."""

        content = b"\0" * size
        if self.field is None:
            return content
        name = f'Content-Disposition: form-data; name="{self.field}"; filename="a.png"'
        account = f'Content-Disposition: form-data; name="account_id"\r\n\r\n{ITEM}'
        head = f"--b\r\n{account}\r\n--b\r\n{name}\r\nContent-Type: image/png\r\n\r\n"
        return head.encode() + content + b"\r\n--b--\r\n"

    def headers(self) -> list[tuple[str, str]]:
        media = "multipart/form-data; boundary=b" if self.field else self.media_type
        return [
            ("content-type", media),
            ("idempotency-key", "k1"),
            ("x-draft-version", "1"),
        ]


DOCUMENT = (SOURCE_MAX_BYTES, 413, "document_too_large")
PICTURE = (IMAGE_MAX_BYTES, 413, "image_too_large", "Upload a picture of at most 10 MiB.")
DOCUMENT_DETAIL = "Upload a document of at most 10 MiB."
PART_DETAIL = (
    "The document could not be prepared for review. Retry or upload a clearer copy."
)
WEBHOOK_DETAIL = "Webhook body is larger than allowed."
UPLOADS = [
    Upload("POST", "/business/receipts", *DOCUMENT, DOCUMENT_DETAIL),
    Upload(
        "POST",
        "/business/drafts/{draft_id}/supporting-files",
        *DOCUMENT,
        DOCUMENT_DETAIL,
    ),
    Upload("PUT", "/me/photo", *PICTURE),
    Upload("PUT", "/business/logo", *PICTURE),
    Upload("POST", "/business/spaces/{space_id}/appearance/assets", *PICTURE),
    Upload(
        "POST",
        "/webhooks/resend",
        email_intake.MAX_WEBHOOK_BYTES,
        413,
        "email_webhook_too_large",
        WEBHOOK_DETAIL,
    ),
    Upload(
        "POST",
        "/webhooks/whatsapp",
        whatsapp.MAX_WEBHOOK_BYTES,
        413,
        "whatsapp_webhook_too_large",
        WEBHOOK_DETAIL,
    ),
    Upload(
        "POST",
        "/webhooks/fiscal-sandbox/emission",
        business_fiscal_operations.MAX_CALLBACK_BYTES,
        413,
        "http_error",
        "fiscal_callback_size",
    ),
    Upload(
        "POST",
        "/webhooks/fiscal/emission",
        business_invoice_issuance.CALLBACK_LIMIT,
        413,
        "http_error",
        "invoice_callback_size",
    ),
    Upload(
        "PUT",
        "/business/invoices/certificate",
        business_invoice_issuance.FILE_LIMIT,
        413,
        "http_error",
        "invoice_certificate_size",
        field="file",
    ),
    Upload(
        "POST",
        "/business/drafts/{draft_id}/parts",
        SOURCE_MAX_BYTES,
        422,
        "document_too_large",
        PART_DETAIL,
        field="file",
    ),
    Upload(
        "POST",
        "/business/bank/imports",
        business_bank._MAX_BYTES,
        413,
        "statement_too_large",
        "statement_too_large",
        field="statement",
    ),
]
EACH_UPLOAD = pytest.mark.parametrize("upload", UPLOADS, ids=lambda upload: upload.path)
DECLARED = pytest.mark.parametrize("declared", [True, False], ids=["declared", "chunked"])
JUST_OVER, FAR_OVER = 1, 3 * CHUNK
OVER_DEFAULT = b" " * (body_limits.JSON_BODY_BYTES + 1)
JSON = [("content-type", "application/json")]
TOO_LARGE = {
    "type": "https://api.argus.app/problems/http-error",
    "title": "Request Failed",
    "status": 413,
    "detail": "Content Too Large",
    "code": "http_error",
    "request_id": "r1",
}


def _calls(dependant: Any) -> Iterator[Any]:
    for child in dependant.dependencies:
        yield child.call
        yield from _calls(child)


def _route(method: str, template: str) -> APIRoute:
    [route] = [
        route
        for route in app.routes
        if isinstance(route, APIRoute)
        and route.path == template
        and method in route.methods
    ]
    return route


@pytest.fixture
def admitted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every check that comes before the body passes, with no session or store."""

    routes = [_route(upload.method, upload.template) for upload in UPLOADS]
    for route in [*routes, _route("POST", QUERY)]:
        for call in _calls(route.dependant):
            if call is not profile_images.image_upload:
                monkeypatch.setitem(app.dependency_overrides, call, lambda: MagicMock())
    for module in (profile, business_logo, business_workspace_images):
        monkeypatch.setattr(module, "require_profile_images", MagicMock())
    monkeypatch.setattr(business_logo, "_require_manager", MagicMock())
    monkeypatch.setattr(business_logo, "manager_only", MagicMock())
    monkeypatch.setattr(business_annotations, "_preparer", MagicMock())
    monkeypatch.setattr(business_workspace, "_selected", MagicMock())
    monkeypatch.setattr(business_parts, "_grants", MagicMock())
    scope = SimpleNamespace(actor_id=ITEM, person_id=ITEM)
    monkeypatch.setattr(business_bank, "_scope", lambda *_: scope)

    async def add(*sent: Any) -> None:
        *_, media_type, content, _ = sent
        validate_source(content, media_type)

    monkeypatch.setattr(business_parts.part_upload, "add", add)


def _send(
    method: str,
    template: str,
    body: bytes,
    headers: list[tuple[str, str]],
    *,
    declared: bool,
) -> Answer:
    path = re.sub(r"{\w+}", ITEM, template)
    chunks = [body[at : at + CHUNK] for at in range(0, len(body), CHUNK)] or [b""]
    named = [("x-request-id", "r1"), ("origin", ORIGIN), *headers]
    if declared:
        named.append(("content-length", str(len(body))))
    return answered(app, method, path, named, chunks)


def _signed_off(answer: Answer, watched: Watched, method: str, route: str) -> None:  # noqa: F811
    """What every answer carries, and the one log line that names its route."""

    assert answer.all("x-request-id") == ["r1"]
    assert answer.all("access-control-allow-origin") == [ORIGIN]
    assert answer.all("content-type") == ["application/json"]
    assert answer.all("content-length") == [str(len(answer.body))]
    line = f"request method={method} route={route} status={answer.status}"
    assert watched.access == [line]
    assert watched.captured == []


@EACH_UPLOAD
@DECLARED
@pytest.mark.parametrize("over", [JUST_OVER, FAR_OVER], ids=["just-over", "far-over"])
def test_an_upload_over_its_limit_keeps_its_own_answer(
    admitted: None,
    watched: Watched,  # noqa: F811
    upload: Upload,
    declared: bool,
    over: int,
) -> None:
    answer = _send(
        upload.method,
        upload.template,
        upload.body(upload.owner + over),
        upload.headers(),
        declared=declared,
    )
    problem = json.loads(answer.body)
    assert (answer.status, problem["status"]) == (upload.status, upload.status)
    assert (problem["code"], problem["detail"]) == (upload.code, upload.detail)
    assert problem["request_id"] == "r1"
    _signed_off(answer, watched, upload.method, upload.template)


@pytest.mark.parametrize(
    "upload", [u for u in UPLOADS if u.field is None], ids=lambda upload: upload.path
)
@pytest.mark.parametrize("over", [JUST_OVER, FAR_OVER], ids=["just-over", "far-over"])
def test_a_raw_upload_is_refused_for_the_caller_before_its_size(
    watched: Watched,  # noqa: F811
    upload: Upload,
    over: int,
) -> None:
    named = upload.headers()
    asked = (upload.method, upload.template)
    small = _send(*asked, b"1", named, declared=True)
    large = _send(*asked, upload.body(upload.owner + over), named, declared=True)
    assert small.status in (401, 403, 404, 503)
    assert (large.status, large.body) == (small.status, small.body)
    assert large.all("cache-control") == small.all("cache-control")
    assert len(watched.access) == 2 and len(set(watched.access)) == 1


@pytest.mark.parametrize("path", [LOGIN, QUERY])
@DECLARED
def test_json_over_the_default_limit_is_refused(
    admitted: None,
    watched: Watched,  # noqa: F811
    path: str,
    declared: bool,
) -> None:
    answer = _send("POST", path, OVER_DEFAULT, JSON, declared=declared)
    assert (answer.status, json.loads(answer.body)) == (413, TOO_LARGE)
    _signed_off(answer, watched, "POST", path)


@DECLARED
def test_json_at_the_default_limit_is_read(declared: bool) -> None:
    body = b"{}".ljust(body_limits.JSON_BODY_BYTES)
    answer = _send("POST", LOGIN, body, JSON, declared=declared)
    assert (answer.status, json.loads(answer.body)["code"]) == (422, "validation_error")


def _default_routes() -> list[tuple[str, APIRoute]]:
    return [
        (method, route)
        for route in app.routes
        if isinstance(route, APIRoute)
        and route.max_body_size == body_limits.JSON_BODY_BYTES
        for method in route.methods
    ]


def test_nothing_runs_behind_a_size_refusal(
    monkeypatch: pytest.MonkeyPatch,
    watched: Watched,  # noqa: F811
) -> None:
    monkeypatch.setattr(apple_sign_in, "capture_enabled", lambda: True)
    ran = []

    def run(**_: Any) -> None:
        ran.append(route.path)
        raise HTTPException(418)

    asked = _default_routes()
    assert len(asked) > 150
    for _, route in asked:
        monkeypatch.setattr(route.dependant, "call", run)
        for call in _calls(route.dependant):
            monkeypatch.setitem(app.dependency_overrides, call, lambda: run())
    for method, route in asked:
        watched.records.clear()
        answer = _send(method, route.path, OVER_DEFAULT, JSON, declared=True)
        if not ran or ran[-1] != route.path:
            assert (answer.status, json.loads(answer.body)) == (413, TOO_LARGE)
            _signed_off(answer, watched, method, route.path)
    assert ran == []


@pytest.mark.parametrize(
    ("body", "declared", "status"),
    [(OVER_DEFAULT, True, 413), (OVER_DEFAULT, False, 413), (b'"\xff"', True, 400)],
    ids=["declared", "chunked", "unreadable"],
)
def test_a_route_that_is_never_stored_says_so_when_the_framework_refuses(
    body: bytes, declared: bool, status: int
) -> None:
    refuses_all = declared and status == 413
    stored = [
        (method, route.path)
        for method, route in _default_routes()
        if isinstance(route, (ExportRoute, GuideRoute))
        and (refuses_all or route.body_field)
        for answer in [_send(method, route.path, body, JSON, declared=declared)]
        if (answer.status, answer.all("cache-control")) != (status, ["no-store"])
    ]
    assert stored == []


def test_a_route_that_takes_no_body_ignores_one_of_no_declared_length() -> None:
    path = f"{API}/auth/logout"
    empty = _send("POST", path, b"", [], declared=False)
    large = _send("POST", path, OVER_DEFAULT, [], declared=False)
    assert empty.status == 200
    assert (large.status, large.body) == (empty.status, empty.body)


@DECLARED
@pytest.mark.parametrize("size", [0, 513, CHUNK + 513, 3 * CHUNK])
def test_the_invitation_link_answers_every_size_alike(
    monkeypatch: pytest.MonkeyPatch,
    watched: Watched,  # noqa: F811
    size: int,
    declared: bool,
) -> None:
    monkeypatch.setattr(business_invite_landing, "_limiter", SlidingWindowLimiter())
    monkeypatch.setattr(
        business_invite_landing, "business_invite_admission_enabled", lambda: True
    )
    answer = _send("POST", LANDING, b"0" * size, [], declared=declared)
    assert (answer.status, json.loads(answer.body)) == (200, {"state": "unavailable"})
    assert answer.all("cache-control") == ["no-store"]
    _signed_off(answer, watched, "POST", LANDING)

    monkeypatch.setattr(business_invite_landing, "REQUESTS_PER_WINDOW", 0)
    limited = _send("POST", LANDING, b"0" * size, [], declared=declared)
    assert (limited.status, limited.body) == (429, answer.body)
    assert limited.all("retry-after")


def test_every_limit_comes_from_the_number_its_route_owns() -> None:
    own = {(u.method, u.template): u.owner for u in UPLOADS}
    own["POST", LANDING] = business_invite_landing.MAX_PROOF_BYTES
    limits = {
        (method, route.path): route.max_body_size
        for route in app.routes
        if isinstance(route, APIRoute) and route.path != "/health"
        for method in route.methods
    }
    expected = {
        route: own[route] + body_limits.BODY_ALLOWANCE_BYTES
        if route in own
        else body_limits.JSON_BODY_BYTES
        for route in limits
    }
    assert limits == expected
    assert own.keys() <= limits.keys()
