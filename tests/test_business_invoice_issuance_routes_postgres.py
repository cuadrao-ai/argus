"""The routes that set up and send invoices: silent while the switch is off, read
only while no fiscal service is wired, and open to the right people."""

from __future__ import annotations

import asyncio
import json
import socket
import sys
import threading
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import pytest
from argus.api.app_setup import add_core_middleware_and_handlers
from argus.api.business_drafts import require_drafts
from argus.api.routers import business_invoice_issuance as routes
from argus.api.routers import business_invoices
from argus.domain.business import ledger
from argus.domain.business.invoicing.provider_client import (
    FiscalProvider,
    FiscalProviderError,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.formparsers import MultiPartParser
from starlette.routing import Match

from tests import invoice_issuance_support as support
from tests import test_financial_accounts_postgres as shared
from tests import test_request_access_log as real_server
from tests.fiscal_wire_support import FiscalWire
from tests.invoice_issuance_support import (
    FIRST,
    PASSWORD,
    FakeCertificateService,
    FakeFiscalService,
    Untouched,
    certificate_file,
    invoice_draft,
)
from tests.tax_id_support import business_rnc

desk = support.desk
traces = support.traces
users = shared.users
SWITCH = "CUADRAO_BUSINESS_INVOICING_ENABLED"
NO_SERVICE = (
    ("PUT", "/business/invoices/certificate"),
    ("POST", "/business/invoices/{invoice_id}/issue"),
    ("POST", "/business/invoices/{invoice_id}/reconcile"),
    ("POST", "/business/invoices/{invoice_id}/deliver"),
    ("POST", "/webhooks/fiscal/emission"),
)
ROUTES = (
    ("GET", "/business/invoices/setup"),
    ("PUT", "/business/invoices/setup"),
    ("POST", "/business/invoices/ranges"),
    ("POST", "/business/invoices/{invoice_id}/review"),
    ("GET", "/business/invoices/{invoice_id}/artifacts/{kind}"),
    *NO_SERVICE,
)
IDS = {"invoice_id": UUID(int=2), "kind": "pdf"}
ISSUE = {"expected_version": 1, "digest": "0" * 64}
LAST_DAY = ledger.today() + timedelta(days=90)
FILE = certificate_file(LAST_DAY)
CERTIFICATE = {"file": ("c.p12", FILE), "password": (None, PASSWORD.get_secret_value())}


@pytest.fixture(autouse=True)
def no_outside_call(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("an outside call started")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def mounted(context) -> FastAPI:
    app = FastAPI()
    # The order the product mounts them in.
    app.include_router(routes.router)
    app.include_router(routes.webhook)
    app.include_router(business_invoices.router)
    app.dependency_overrides[require_drafts] = lambda: context
    return app


def app_for(context) -> TestClient:
    app = mounted(context)

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "request-1"
        return await call_next(request)

    return TestClient(app)


@pytest.fixture
def closed():
    pool = Untouched()
    context = SimpleNamespace(
        actor_id=uuid4(),
        space_id=str(uuid4()),
        grant_id=None,
        service=SimpleNamespace(authority=SimpleNamespace(pool=pool)),
    )
    with app_for(context) as client:
        yield client


@pytest.fixture
def client(desk, monkeypatch):
    monkeypatch.setenv(SWITCH, "true")
    context = SimpleNamespace(
        actor_id=desk.owner.actor_id,
        space_id=str(desk.owner.space_id),
        grant_id=None,
        service=SimpleNamespace(authority=SimpleNamespace(pool=desk.pool)),
    )
    with app_for(context) as client:
        client.context = context
        yield client


def everything(desk) -> list[int]:
    """How many rows each table that a save writes has."""
    return [
        desk.one(f"select count(*) from public.{table}")
        for table in (
            "business_invoices",
            "business_invoice_revisions",
            "business_invoice_commands",
            "business_action_receipts",
        )
    ]


def body(path: str) -> dict:
    return ISSUE if path.endswith("/issue") else {"email": "persona@example.test"}


def test_every_route_is_listed():
    assert set(ROUTES) == {
        (method, route.path)
        for router in (routes.router, routes.webhook)
        for route in router.routes
        for method in route.methods
    }


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_the_switch_off_answers_only_404_and_reads_nothing(
    closed, monkeypatch, method, path
):
    monkeypatch.setenv(SWITCH, "false")
    closed.app.state.invoice_issuer = Untouched()
    closed.app.state.invoice_local_smtp_port = 2525
    response = closed.request(method, path.format(**IDS), json=body(path))
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "business_invoicing_unavailable"}
    assert response.headers["cache-control"] == "no-store"


def test_the_switch_off_answers_404_before_it_reads_a_file(monkeypatch):
    from tests import test_body_limits as limits

    monkeypatch.setenv(SWITCH, "false")
    owners = {routes.FILE_LIMIT, routes.CALLBACK_LIMIT}
    uploads = [
        upload
        for upload in limits.UPLOADS
        if (upload.method, upload.path) in ROUTES and upload.owner in owners
    ]
    assert len(uploads) == 2
    for upload in uploads:
        large = upload.body(upload.owner + limits.FAR_OVER)
        answer = limits._send(
            upload.method, upload.template, large, upload.headers(), declared=True
        )
        assert answer.status == 404
        assert json.loads(answer.body)["detail"] == "business_invoicing_unavailable"


@pytest.mark.parametrize(("method", "path"), NO_SERVICE)
def test_with_no_fiscal_service_nothing_can_be_sent(closed, monkeypatch, method, path):
    monkeypatch.setenv(SWITCH, "true")
    response = closed.request(method, path.format(**IDS), json=body(path))
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "business_invoicing_unavailable"}


def test_the_product_mounts_every_route_and_setup_is_not_an_invoice(monkeypatch):
    from argus.api.main import app

    monkeypatch.setenv(SWITCH, "false")
    mounted = {
        (method, route.path) for route in app.routes for method in route.methods or ()
    }
    assert {(method, "/api/v1" + path) for method, path in ROUTES} <= mounted
    (first, *_) = (
        route
        for route in app.routes
        if route.matches(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/business/invoices/setup",
                "headers": [],
            }
        )[0]
        is Match.FULL
    )
    assert first.endpoint is routes.read_setup


def test_setup_says_what_is_missing_and_that_no_service_is_wired(client, desk):
    value = client.get("/business/invoices/setup").json()
    assert (value["provider_ready"], value["dispatch_available"]) == (False, False)
    assert value["issuer_ready"] and value["email_configured"]
    assert value["profile"]["rnc"] == desk.issuer
    assert value["certificate"] == {"expires_on": f"{ledger.today().year + 1}-12-31"}
    assert [(r["kind"], r["next_number"], r["remaining"]) for r in value["ranges"]] == [
        ("E31", FIRST["E31"], 50),
        ("E32", FIRST["E32"], 50),
    ]
    assert desk.company not in str(value)


@pytest.mark.parametrize(
    "missing",
    [
        "update public.business_invoice_setup set certificate_expires_on=current_date-2 where space_id=%s",
        "update public.business_invoice_setup set certificate_claim=gen_random_uuid() where space_id=%s",
        "delete from public.business_invoice_setup where space_id=%s",
        "delete from argus_private.business_invoice_ranges where space_id=%s",
        "update public.spaces set business_provided_details=business_provided_details-'email' where id=%s",
        "update public.spaces set business_provided_details=business_provided_details-'address' where id=%s",
        "update public.spaces set business_legal_name=null,business_legal_name_confirmed_at=null where id=%s",
    ],
)
def test_ready_means_certificate_issuer_details_and_a_usable_range(client, desk, missing):
    client.app.state.invoice_issuer = desk.service(FakeFiscalService())
    ready = client.get("/business/invoices/setup").json()
    assert ready["provider_ready"] and ready["dispatch_available"]
    with desk.pool.connection() as db:
        db.execute(missing, (desk.owner.space_id,))
    assert not client.get("/business/invoices/setup").json()["dispatch_available"]


@pytest.mark.parametrize(
    ("role", "configures", "issues"),
    [
        ("owner", True, True),
        ("admin", True, True),
        ("editor", False, True),
        ("viewer", False, False),
    ],
)
def test_who_may_set_up_and_who_may_only_read(client, desk, role, configures, issues):
    service = desk.service(FakeFiscalService())
    client.app.state.invoice_issuer = service
    client.context.actor_id = desk.role(role).actor_id
    value = client.get("/business/invoices/setup").json()
    assert value["permissions"] == {"configure": configures, "issue": issues}
    assert value["dispatch_available"] is issues
    number = {"kind": "E32", "authorization_number": "nueva"}
    answers = (
        client.put("/business/invoices/setup", json={"branch": "Norte"}),
        client.post(
            "/business/invoices/ranges",
            json={
                **number,
                "first_number": "E320000009001",
                "last_number": "E320000009010",
            },
        ),
    )
    assert [answer.status_code for answer in answers] == (
        [200, 201] if configures else [403, 403]
    )
    if not configures:
        refused = client.put("/business/invoices/certificate", files=CERTIFICATE)
        assert refused.status_code == 403
    else:
        assert answers[0].json()["profile"]["branch"] == "Norte"
        assert answers[1].json()["remaining"] == 10


@pytest.mark.parametrize(
    ("role", "status"),
    [("owner", 200), ("admin", 200), ("editor", 200), ("viewer", 403)],
)
def test_the_amounts_of_a_draft_are_the_ones_its_save_keeps(client, desk, role, status):
    """It asks for the lines alone, saves nothing and contacts no service."""
    client.app.state.invoice_issuer = desk.service(Untouched())
    client.context.actor_id = desk.role(role).actor_id
    data = invoice_draft().model_dump(mode="json")
    asked = {field: data[field] for field in ("items", "tax_inclusion")}
    before = everything(desk)
    answer = client.post("/business/invoices/amounts", json=asked)
    assert answer.status_code == status, answer.text
    assert everything(desk) == before
    if status == 200:
        saved = client.post(
            "/business/invoices", json={"data": data}, headers={"Idempotency-Key": "k"}
        ).json()
        computed = {"line_amounts", "taxable", "exempt", "tax_buckets"}
        kept = {field: saved[field] for field in ("amounts", *computed)}
        assert answer.json() == kept
        assert len(kept["line_amounts"]) == len(data["items"]) and kept["amounts"]
        assert client.get(f"/business/invoices/{saved['id']}").json() == saved
        (listed,) = client.get("/business/invoices").json()["items"]
        assert not computed & listed.keys()


@pytest.mark.parametrize("unit", [23, None])
def test_a_line_shows_its_unit_and_never_a_null_one(client, desk, unit):
    """The app of today refuses a line with a null there."""
    client.app.state.invoice_issuer = desk.service(Untouched())
    data = invoice_draft().model_dump(mode="json")
    data["items"][0]["unit"] = unit
    answer = client.post(
        "/business/invoices", json={"data": data}, headers={"Idempotency-Key": "k"}
    )
    assert answer.status_code == 201, answer.text
    saved = answer.json()
    (listed,) = client.get("/business/invoices").json()["items"]
    stored = desk.one(
        "select data from public.business_invoice_revisions where invoice_id=%s",
        (saved["id"],),
    )
    for shown in (saved["data"], listed["data"], stored):
        (line,) = shown["items"]
        assert line.get("unit", "absent") == (unit or "absent")


def test_a_setup_write_takes_only_the_branch(client):
    for extra in ("payment_type", "income_type", "certificate_expires_on"):
        response = client.put("/business/invoices/setup", json={extra: "x"})
        assert response.status_code == 422


@pytest.mark.parametrize(
    "bounds",
    [
        ("E320000008001", "E320000008010"),
        ("E320000008050", "E320000008060"),
        ("E320000007001", "E320000009000"),
    ],
)
def test_a_range_that_overlaps_is_refused(client, bounds):
    first, last = bounds
    response = client.post(
        "/business/invoices/ranges",
        json={
            "kind": "E32",
            "authorization_number": "otra",
            "first_number": first,
            "last_number": last,
        },
    )
    assert response.status_code == 422
    assert "invoice_range_invalid" in response.text


def upload(client, desk, answer):
    service = FakeCertificateService(answer)
    client.app.state.invoice_issuer = desk.service(service)
    response = client.put("/business/invoices/certificate", files=CERTIFICATE)
    return service, response


def test_a_certificate_leaves_only_its_company_and_expiry_here(client, desk):
    desk.without_certificate()
    service, response = upload(client, desk, "company-1")
    assert response.status_code == 200, response.text
    assert response.json() == {"expires_on": LAST_DAY.isoformat()}
    ((company_id, issuer, company, content),) = service.received
    assert (company_id, issuer, content) == (None, desk.issuer, FILE)
    assert set(company) == {"name", "address"}
    stored = desk.one(
        "select to_jsonb(s)::text from public.business_invoice_setup s where space_id=%s",
        (desk.owner.space_id,),
    )
    assert "company-1" in stored and "synthetic" not in stored


@pytest.mark.parametrize(
    ("first_upload", "error", "still_held"),
    [
        (True, FiscalProviderError("certificate_password", no_document=True), False),
        (True, FiscalProviderError("service_unreachable", no_document=True), False),
        (True, FiscalProviderError("transport_uncertain"), True),
        (False, FiscalProviderError("transport_uncertain"), False),
    ],
)
def test_only_an_unsure_first_upload_keeps_its_hold(
    client, desk, first_upload, error, still_held
):
    if first_upload:
        desk.without_certificate()
    _, response = upload(client, desk, error)
    assert response.status_code == 422
    assert error.code in response.text and "synthetic" not in response.text
    _, again = upload(client, desk, desk.company)
    assert again.status_code == (409 if still_held else 200)


@pytest.mark.parametrize("first_upload", [True, False])
@pytest.mark.parametrize(("seconds", "status"), [(60, 409), (-1, 200)])
def test_an_upload_cut_off_by_a_restart_gives_way_after_its_time(
    client, desk, first_upload, seconds, status
):
    if first_upload:
        desk.without_certificate()
    desk.hold_certificate(seconds)
    _, response = upload(client, desk, desk.company)
    assert response.status_code == status, response.text
    assert ("invoice_certificate_pending" in response.text) is (status == 409)
    ready = client.get("/business/invoices/setup").json()
    assert ready["dispatch_available"] is (status == 200)


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({"file": ("c.p12", b"")}, 422),
        ({"file": ("c.p12", b"x" * (routes.FILE_LIMIT + 1))}, 413),
        ({"password": (None, "")}, 422),
        ({"password": (None, "x" * 513)}, 422),
        ({"file": (None, "not a file")}, 422),
        ({"other": (None, "x")}, 422),
    ],
    ids=["empty file", "large file", "no password", "long password", "text", "extra"],
)
def test_a_bad_certificate_upload_reaches_nobody(client, desk, changes, status):
    service = FakeCertificateService(None)
    client.app.state.invoice_issuer = desk.service(service)
    response = client.put("/business/invoices/certificate", files=CERTIFICATE | changes)
    assert response.status_code == status
    assert service.received == []


def test_an_upload_whose_reader_cannot_start_can_be_tried_again_at_once(
    client, desk, monkeypatch, traces
):
    """The server had no process to give, which says nothing about the file."""
    desk.without_certificate()
    with monkeypatch.context() as patched:
        patched.setattr(sys, "executable", "/nowhere/python")
        service, response = upload(client, desk, "company-1")
    assert (response.status_code, service.received) == (409, [])
    assert "invoice_certificate_pending" in response.text
    (line,) = traces
    assert "no process: No such file or directory" in line
    _, again = upload(client, desk, "company-1")
    assert again.status_code == 200


def test_an_allowed_certificate_file_never_reaches_the_disk():
    assert routes.FILE_LIMIT <= MultiPartParser.spool_max_size


def test_an_invoice_is_reviewed_sent_and_downloaded_over_http(client, desk):
    provider = FakeFiscalService()
    client.app.state.invoice_issuer = desk.service(provider)
    saved = desk.save()
    path = f"/business/invoices/{saved.id}"
    review = client.post(path + "/review", json={"expected_version": saved.version})
    assert review.status_code == 200, review.text
    issue = {"expected_version": saved.version, "digest": review.json()["digest"]}
    assert client.post(path + "/issue", json=issue).status_code == 202
    assert client.post(path + "/issue", json=issue).status_code == 202
    assert len(provider.sent) == 1
    assert client.get(path + "/artifacts/pdf").status_code == 404
    provider.sign(desk.latest(saved)["provider_document_id"], provider.sent[0][1])
    assert client.post(path + "/reconcile").status_code == 200
    download = client.get(path + "/artifacts/xml")
    assert download.headers["content-type"] == "application/xml"
    assert download.headers["cache-control"] == "no-store"
    assert b"<eNCF>" + FIRST["E32"].encode() in download.content
    assert client.get("/business/invoices/setup").json()["ranges"][1]["remaining"] == 49


def test_a_send_finishes_after_the_page_that_asked_for_it_closes(client, desk):
    """The connection drops while the service works, on a real server."""
    working, answer = threading.Event(), threading.Event()
    provider = FakeFiscalService({"processing": "FINISHED", "legal": "ACCEPTED"})

    async def work():
        working.set()
        await asyncio.to_thread(answer.wait, 10)

    provider.before_answer = work
    app = mounted(client.context)
    add_core_middleware_and_handlers(app)
    app.state.invoice_issuer = desk.service(provider)
    saved = desk.save()
    path = f"/business/invoices/{saved.id}"

    def ask(method: str, path: str, body: str = "") -> socket.socket:
        page = socket.socket()
        page.connect(("127.0.0.1", urlsplit(base).port))
        page.sendall(
            f"{method} {path} HTTP/1.1\r\nHost: test\r\nConnection: close\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n\r\n{body}".encode()
        )
        return page

    with real_server._served(app) as base:
        page = ask("POST", path + "/issue", desk.reviewed(saved).model_dump_json())
        assert working.wait(10)
        page.close()
        # The server has handled the hang-up when it answers the next page.
        with ask("GET", path) as reloaded, reloaded.makefile() as shown:
            assert '"state":"sending"' in shown.read()
        answer.set()
    assert desk.latest(saved)["state"] == "accepted"
    assert len(provider.sent) == 1


def issued(client, desk, wire, draft=None):
    client.app.state.invoice_issuer = desk.service(FiscalProvider(wire))
    saved = desk.save(draft)
    path = f"/business/invoices/{saved.id}"
    body = desk.reviewed(saved).model_dump(mode="json")
    return path, client.post(path + "/issue", json=body)


@pytest.mark.parametrize("missing", ["xml", "pdf"])
def test_an_original_that_did_not_arrive_is_reported_and_fetched_on_the_next_read(
    client, desk, traces, missing
):
    wire = FiscalWire(down=(missing,))
    path, answer = issued(client, desk, wire)
    assert answer.status_code == 202
    issuance = answer.json()["issuance"]
    assert (issuance["state"], issuance["artifacts_ready"]) == ("accepted", False)
    assert client.get(path + "/artifacts/pdf").status_code == 404
    (line,) = traces
    (sent,) = wire.sent
    assert "code=artifact_unavailable" in line
    for private in (desk.issuer, desk.company, sent.number, sent.ident, "http"):
        assert private not in line
    wire.down.clear()
    again = client.post(path + "/reconcile")
    assert again.json()["issuance"]["artifacts_ready"] is True
    for kind, original in sent.originals.items():
        assert client.get(f"{path}/artifacts/{kind}").content == original
    assert (wire.calls.count("create"), len(traces)) == (1, 1)
    calls = list(wire.calls)
    assert client.post(path + "/reconcile").status_code == 200
    assert wire.calls == calls


def test_delivery_only_reaches_a_mail_catcher_on_this_machine(client, desk, monkeypatch):
    sent = []

    class Catcher:
        def __init__(self, host, port, timeout):
            sent.append((host, port))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def send_message(self, message):
            sent.append([part.get_filename() for part in message.iter_attachments()])

    from argus.domain.business.invoicing import local_delivery

    monkeypatch.setattr(local_delivery, "SMTP", Catcher)
    provider = FakeFiscalService()
    client.app.state.invoice_issuer = desk.service(provider)
    saved = desk.save()
    path = f"/business/invoices/{saved.id}"
    client.post(
        path + "/issue", json=desk.reviewed(saved).model_dump(mode="json")
    ).raise_for_status()
    provider.sign(desk.latest(saved)["provider_document_id"], provider.sent[0][1])
    client.post(path + "/reconcile").raise_for_status()
    to = {"email": "persona@example.test"}
    assert client.post(path + "/deliver", json=to).status_code == 404
    client.app.state.invoice_local_smtp_port = 2525
    assert client.post(path + "/deliver", json={"email": "a@b.com"}).status_code == 422
    assert sent == []
    assert client.post(path + "/deliver", json=to).status_code == 204
    assert sent == [("127.0.0.1", 2525), ["invoice.pdf", "invoice.xml"]]


def test_the_callback_checks_its_secret_before_it_reads_the_body(client, desk):
    client.app.state.invoice_issuer = desk.service(FakeFiscalService())
    path, header = "/webhooks/fiscal/emission", "X-Cuadrao-Fiscal-Callback"
    assert client.post(path, content=b"not json").status_code == 401
    known = {header: "synthetic"}
    assert client.post(path, content=b"not json", headers=known).status_code == 422
    assert client.post(path, content=b"[]", headers=known).status_code == 422
    test_message = b'{"message":"Test message"}'
    assert client.post(path, content=test_message, headers=known).status_code == 200
    unknown = b'{"id":"abc","documentNumber":"E320000000999"}'
    assert client.post(path, content=unknown, headers=known).status_code == 202
    assert client.post(path, content=b"x" * 40000, headers=known).status_code == 413


def test_only_a_fault_of_the_callback_itself_refuses_it(client, desk):
    """After a 503 the next delivery of the same callback can still be applied."""
    wire = FiscalWire()
    path, _ = issued(client, desk, wire, invoice_draft("E31"))
    (sent,) = wire.sent
    wire.decide("ACCEPTED")
    known = {"X-Cuadrao-Fiscal-Callback": "synthetic"}

    def deliver(body: bytes = sent.notice()) -> int:
        return client.post(
            "/webhooks/fiscal/emission", content=body, headers=known
        ).status_code

    issuer = sent.payload["sender"]["rnc"]
    assert deliver(sent.notice(id="a/b")) == 422
    wire.down = {"read"}
    assert deliver() == 503
    wire.down.clear()
    sent.payload["sender"]["rnc"] = business_rnc()
    assert deliver() == 503
    sent.payload["sender"]["rnc"] = issuer
    assert deliver() == 202
    invoice = client.get(path).json()
    assert invoice["issuance"]["state"] == "accepted"
    assert invoice["issuance"]["artifacts_ready"] is True
