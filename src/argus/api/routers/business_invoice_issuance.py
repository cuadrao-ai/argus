"""The reviewed issue, setup and private archive routes for the incubation."""

from __future__ import annotations

from email import policy
from email.parser import BytesParser
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from psycopg.rows import dict_row
from pydantic import SecretStr

from argus.api.business_invoicing import require_invoicing
from argus.api.documents import NO_STORE
from argus.api.invoice_issuance import issue_service
from argus.api.routers.business_customers import Context, invoice_problem
from argus.api.routers.business_fiscal_operations import _actor
from argus.domain.business.authority import ActionError, authorize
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
from argus.domain.business.invoicing.issue_service import IssueService, archive_bytes
from argus.domain.business.invoicing.issue_store import IssueStore
from argus.domain.business.invoicing.local_delivery import deliver_local
from argus.domain.business.invoicing.numbering import NumberRange, RangeInput, add_range
from argus.domain.business.invoicing.provider_client import FiscalProviderError
from argus.domain.business.invoicing.setup import (
    InvoiceSetup,
    activity,
    require_issue,
    require_issuer,
    require_setup,
    save_setup,
    setup_row,
    setup_view,
)

router = APIRouter(tags=["business"], dependencies=[Depends(require_invoicing)])
webhook = APIRouter(tags=["business"], dependencies=[Depends(require_invoicing)])


def _issuer(request: Request) -> IssueService:
    service = issue_service(request)
    if service is None:
        raise HTTPException(
            404, detail="business_invoicing_unavailable", headers=NO_STORE
        )
    return service


Submission = Annotated[IssueService, Depends(_issuer)]


@router.get("/business/invoices/setup", response_model=InvoiceSetup)
def setup(request: Request, context: Context) -> InvoiceSetup:
    actor = _actor(context)
    pool = context.service.authority.pool
    try:
        with (
            pool.connection() as conn,
            conn.transaction(),
            conn.cursor(row_factory=dict_row) as db,
        ):
            auth = authorize(conn, actor, context.grant_id)
            auth.require("read")
            row = setup_row(db, actor.space_id)
            value = setup_view(
                db, auth, row, provider_ready=issue_service(request) is not None
            )
        return value
    except ActionError as error:
        raise invoice_problem(request, error) from None


@router.put("/business/invoices/setup", response_model=InvoiceSetup)
def defaults(request: Request, context: Context, body: InvoiceSetupWrite) -> InvoiceSetup:
    actor = _actor(context)
    pool = context.service.authority.pool
    try:
        with (
            pool.connection() as conn,
            conn.transaction(),
            conn.cursor(row_factory=dict_row) as db,
        ):
            auth = authorize(conn, actor, context.grant_id)
            save_setup(db, auth, body)
            row = setup_row(db, actor.space_id)
            return setup_view(
                db, auth, row, provider_ready=issue_service(request) is not None
            )
    except ActionError as error:
        raise invoice_problem(request, error) from None


@router.post("/business/invoices/ranges", status_code=201, response_model=NumberRange)
def grant_range(request: Request, context: Context, body: RangeInput) -> NumberRange:
    actor = _actor(context)
    pool = context.service.authority.pool
    try:
        with (
            pool.connection() as conn,
            conn.transaction(),
            conn.cursor(row_factory=dict_row) as db,
        ):
            auth = authorize(conn, actor, context.grant_id)
            require_setup(auth)
            seller = require_issuer(setup_row(db, actor.space_id, lock=True))
            number_range = add_range(db, actor.space_id, seller.rnc, body)
            activity(
                db,
                actor.space_id,
                auth.provenance.model_dump(mode="json"),
                "invoice_range_added",
                number_range.id,
            )
            return number_range
    except ActionError as error:
        raise invoice_problem(request, error) from None


async def _bounded_body(request: Request, limit: int) -> bytes:
    result = bytearray()
    async for chunk in request.stream():
        if len(chunk) + len(result) > limit:
            raise HTTPException(413, detail="invoice_request_size", headers=NO_STORE)
        result.extend(chunk)
    return bytes(result)


async def _certificate_upload(request: Request) -> tuple[bytes, SecretStr]:
    media_type = request.headers.get("content-type", "")
    if (
        not media_type.startswith("multipart/form-data;")
        or "\n" in media_type
        or "\r" in media_type
        or len(media_type) > 256
    ):
        raise HTTPException(415, detail="invoice_certificate_format", headers=NO_STORE)
    raw = await _bounded_body(request, FILE_LIMIT + PASSWORD_LIMIT + 2048)
    try:
        form = BytesParser(policy=policy.default).parsebytes(
            b"Content-Type: " + media_type.encode("ascii") + b"\r\n\r\n" + raw
        )
        fields: dict[str, bytes] = {}
        for part in form.iter_parts():
            name = part.get_param("name", header="content-disposition")
            content = part.get_payload(decode=True)
            if (
                name not in {"file", "password"}
                or name in fields
                or not isinstance(content, bytes)
            ):
                raise ValueError
            fields[name] = content
        if form.defects or not (
            0 < len(fields["file"]) <= FILE_LIMIT
            and 0 < len(fields["password"]) <= PASSWORD_LIMIT
        ):
            raise ValueError
        return fields["file"], SecretStr(fields["password"].decode("utf-8"))
    except (KeyError, ValueError):
        raise HTTPException(
            422, detail="invoice_certificate_format", headers=NO_STORE
        ) from None


@router.put("/business/invoices/certificate", response_model=InvoiceCertificate)
async def certificate(
    request: Request, context: Context, service: Submission
) -> InvoiceCertificate:
    actor = _actor(context)
    file, password = await _certificate_upload(request)
    try:
        return await forward_certificate(
            service.store.pool,
            actor,
            context.grant_id,
            service.provider,
            file,
            password,
        )
    except ActionError as error:
        raise invoice_problem(request, error) from None


@router.post("/business/invoices/{invoice_id}/review", response_model=InvoiceReview)
def review(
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
async def issue(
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
async def reconcile(
    request: Request, context: Context, invoice_id: UUID, service: Submission
) -> Invoice:
    try:
        return await service.reconcile(_actor(context), context.grant_id, invoice_id)
    except ActionError as error:
        raise invoice_problem(request, error) from None


@router.get("/business/invoices/{invoice_id}/artifacts/{kind}")
def archive(
    request: Request, context: Context, invoice_id: UUID, kind: Literal["pdf", "xml"]
) -> Response:
    try:
        pdf, xml = archive_bytes(
            IssueStore(context.service.authority.pool),
            _actor(context),
            context.grant_id,
            invoice_id,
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
def deliver(
    request: Request, context: Context, invoice_id: UUID, body: InvoiceDelivery
) -> Response:
    port = getattr(request.app.state, "invoice_local_smtp_port", None)
    if port is None:
        raise HTTPException(404, detail="invoice_delivery_unavailable", headers=NO_STORE)
    actor = _actor(context)
    pool = context.service.authority.pool
    try:
        with pool.connection() as conn, conn.transaction():
            require_issue(authorize(conn, actor, context.grant_id))
        pdf, xml = archive_bytes(IssueStore(pool), actor, context.grant_id, invoice_id)
        deliver_local(port, body.email, xml, pdf)
    except ActionError as error:
        raise invoice_problem(request, error) from None
    return Response(status_code=204, headers=NO_STORE)


@webhook.post("/webhooks/fiscal/emission", status_code=202)
async def callback(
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
    raw = await _bounded_body(request, 32768)
    try:
        handled = await service.callback(raw)
    except FiscalProviderError as error:
        status = (
            422
            if error.code
            in {"invalid_callback", "identity_mismatch", "invalid_provider_id"}
            else 503
        )
        raise HTTPException(
            status, detail="invoice_callback_unconfirmed", headers=NO_STORE
        ) from None
    except (ValueError, ActionError):
        raise HTTPException(
            503, detail="invoice_callback_unconfirmed", headers=NO_STORE
        ) from None
    return Response(status_code=202 if handled else 200, headers=NO_STORE)
