"""What a Business needs to send invoices, sending them, and their originals."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from psycopg import Cursor
from psycopg.rows import dict_row
from pydantic import SecretStr
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as FrameworkHTTPException

from argus.api.body_limits import body_limit, read_body
from argus.api.business_invoicing import require_invoicing_switch
from argus.api.documents import NO_STORE
from argus.api.invoice_issuance import issue_service, local_mail_port
from argus.api.routers.business_customers import Context, invoice_problem
from argus.api.routers.business_fiscal_operations import _actor
from argus.domain.business.authority import ActionError, Authorization, authorize
from argus.domain.business.contracts.invoice_issuance import (
    InvoiceCertificate,
    InvoiceDelivery,
    InvoiceIssue,
    InvoiceReview,
    InvoiceSetupWrite,
)
from argus.domain.business.contracts.invoicing import Invoice, InvoicePrepare
from argus.domain.business.invoicing.certificate import (
    FILE_LIMIT,
    PASSWORD_LIMIT,
    forward_certificate,
)
from argus.domain.business.invoicing.issue_service import IssueService
from argus.domain.business.invoicing.issue_store import IssueStore
from argus.domain.business.invoicing.local_delivery import deliver_local
from argus.domain.business.invoicing.numbering import NumberRange, RangeInput, add_range
from argus.domain.business.invoicing.provider_client import FiscalProviderError
from argus.domain.business.invoicing.setup import (
    InvoiceSetup,
    activity,
    require_issuer,
    require_setup,
    save_setup,
    setup_row,
    setup_view,
)

CALLBACK_LIMIT = 32 * 1024
_UNUSABLE_CALLBACK = frozenset(
    {"invalid_callback", "identity_mismatch", "invalid_provider_id"}
)

router = APIRouter(tags=["business"], dependencies=[Depends(require_invoicing_switch)])
webhook = APIRouter(tags=["business"], dependencies=[Depends(require_invoicing_switch)])


def _wired(request: Request) -> IssueService:
    service = issue_service(request)
    if service is None:
        raise HTTPException(
            404, detail="business_invoicing_unavailable", headers=NO_STORE
        )
    return service


Submission = Annotated[IssueService, Depends(_wired)]


@contextmanager
def _authorized(
    request: Request, context: Context
) -> Iterator[tuple[Cursor, Authorization]]:
    try:
        with (
            context.service.authority.pool.connection() as conn,
            conn.transaction(),
            conn.cursor(row_factory=dict_row) as db,
        ):
            yield db, authorize(conn, _actor(context), context.grant_id)
    except ActionError as error:
        raise invoice_problem(request, error) from None


def _setup(request: Request, db: Cursor, auth: Authorization) -> InvoiceSetup:
    return setup_view(
        db,
        auth,
        setup_row(db, auth.context.actor.space_id),
        provider_ready=issue_service(request) is not None,
    )


@router.get("/business/invoices/setup", response_model=InvoiceSetup)
def read_setup(request: Request, context: Context) -> InvoiceSetup:
    with _authorized(request, context) as (db, auth):
        auth.require("read")
        return _setup(request, db, auth)


@router.put("/business/invoices/setup", response_model=InvoiceSetup)
def write_setup(
    request: Request, context: Context, body: InvoiceSetupWrite
) -> InvoiceSetup:
    with _authorized(request, context) as (db, auth):
        save_setup(db, auth, body)
        return _setup(request, db, auth)


@router.post("/business/invoices/ranges", status_code=201, response_model=NumberRange)
def create_range(request: Request, context: Context, body: RangeInput) -> NumberRange:
    with _authorized(request, context) as (db, auth):
        require_setup(auth)
        space_id = auth.context.actor.space_id
        seller = require_issuer(setup_row(db, space_id, lock=True))
        number_range = add_range(db, space_id, seller.rnc, body)
        activity(
            db,
            space_id,
            auth.provenance.model_dump(mode="json"),
            "invoice_range_added",
            number_range.id,
        )
        return number_range


async def _uploaded_certificate(request: Request) -> tuple[bytes, SecretStr]:
    """The file and its password. A file of an allowed size never leaves memory."""
    too_large = HTTPException(413, detail="invoice_certificate_size", headers=NO_STORE)
    unusable = HTTPException(422, detail="invoice_certificate_format", headers=NO_STORE)
    try:
        async with request.form(max_files=1, max_fields=1) as form:
            file, password = form.get("file"), form.get("password")
            content = await file.read() if isinstance(file, UploadFile) else b""
    except FrameworkHTTPException as error:
        raise (too_large if error.status_code == 413 else unusable) from None
    if len(content) > FILE_LIMIT:
        raise too_large
    if (
        not content
        or not isinstance(password, str)
        or not 0 < len(password) <= PASSWORD_LIMIT
    ):
        raise unusable
    return content, SecretStr(password)


@router.put(
    "/business/invoices/certificate",
    response_model=InvoiceCertificate,
    max_body_size=body_limit(FILE_LIMIT),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file", "password"],
                        "properties": {
                            "file": {"type": "string", "format": "binary"},
                            "password": {"type": "string", "format": "password"},
                        },
                    }
                }
            },
        }
    },
)
async def write_certificate(
    request: Request, context: Context, service: Submission
) -> InvoiceCertificate:
    content, password = await _uploaded_certificate(request)
    try:
        return await forward_certificate(
            service.store.pool,
            _actor(context),
            context.grant_id,
            service.provider,
            content,
            password,
        )
    except ActionError as error:
        raise invoice_problem(request, error) from None


@router.post("/business/invoices/{invoice_id}/review", response_model=InvoiceReview)
def review_invoice(
    request: Request, context: Context, invoice_id: UUID, body: InvoicePrepare
) -> InvoiceReview:
    try:
        return IssueStore(context.service.authority.pool).review(
            _actor(context), context.grant_id, invoice_id, body.expected_version
        )
    except ActionError as error:
        raise invoice_problem(request, error) from None


@router.post(
    "/business/invoices/{invoice_id}/issue", response_model=Invoice, status_code=202
)
async def issue_invoice(
    request: Request,
    context: Context,
    invoice_id: UUID,
    body: InvoiceIssue,
    service: Submission,
) -> Invoice:
    try:
        return await service.issue(_actor(context), context.grant_id, invoice_id, body)
    except ActionError as error:
        raise invoice_problem(request, error) from None


@router.post("/business/invoices/{invoice_id}/reconcile", response_model=Invoice)
async def reconcile_invoice(
    request: Request, context: Context, invoice_id: UUID, service: Submission
) -> Invoice:
    try:
        return await service.reconcile(_actor(context), context.grant_id, invoice_id)
    except ActionError as error:
        raise invoice_problem(request, error) from None


@router.get("/business/invoices/{invoice_id}/artifacts/{kind}")
def read_original(
    request: Request, context: Context, invoice_id: UUID, kind: Literal["pdf", "xml"]
) -> Response:
    try:
        pdf, xml = IssueStore(context.service.authority.pool).originals(
            _actor(context), context.grant_id, invoice_id
        )
    except ActionError as error:
        raise invoice_problem(request, error) from None
    return Response(
        pdf if kind == "pdf" else xml,
        media_type=f"application/{kind}",
        headers={
            **NO_STORE,
            "Content-Disposition": f'attachment; filename="invoice.{kind}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/business/invoices/{invoice_id}/deliver", status_code=204)
def deliver_invoice(
    request: Request,
    context: Context,
    invoice_id: UUID,
    body: InvoiceDelivery,
    service: Submission,
) -> Response:
    port = local_mail_port(request)
    if port is None:
        raise HTTPException(404, detail="invoice_delivery_unavailable", headers=NO_STORE)
    try:
        pdf, xml = service.store.originals(
            _actor(context), context.grant_id, invoice_id, to_send=True
        )
        deliver_local(port, body.email, xml, pdf)
    except ActionError as error:
        raise invoice_problem(request, error) from None
    return Response(status_code=204, headers=NO_STORE)


@webhook.post(
    "/webhooks/fiscal/emission",
    status_code=202,
    max_body_size=body_limit(CALLBACK_LIMIT),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": {"type": "object"}}},
        }
    },
)
async def emission_callback(
    request: Request,
    service: Submission,
    secret: Annotated[str | None, Header(alias="X-Cuadrao-Fiscal-Callback")] = None,
) -> Response:
    try:
        service.authenticate(secret or "")
    except PermissionError:
        raise HTTPException(
            401, detail="invoice_callback_authentication", headers=NO_STORE
        ) from None
    raw = await read_body(
        request,
        CALLBACK_LIMIT,
        lambda: HTTPException(413, detail="invoice_callback_size", headers=NO_STORE),
    )
    try:
        handled = await service.callback(raw)
    except FiscalProviderError as error:
        raise HTTPException(
            422 if error.code in _UNUSABLE_CALLBACK else 503,
            detail="invoice_callback_unconfirmed",
            headers=NO_STORE,
        ) from None
    except ActionError:
        raise HTTPException(
            503, detail="invoice_callback_unconfirmed", headers=NO_STORE
        ) from None
    return Response(status_code=202 if handled else 200, headers=NO_STORE)
