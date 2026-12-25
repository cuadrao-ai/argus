"""The certificate file is opened here and then goes to the fiscal service. Only its
company and expiry date stay here, never the file or its password."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from uuid import UUID, uuid4

from loguru import logger
from psycopg import Cursor
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from argus.domain.business.authority import authorize
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.invoice_issuance import (
    InvoiceCertificate,
    InvoiceIssuer,
)

from .certificate_file import certificate_expiry
from .provider_client import FiscalProvider, FiscalProviderError
from .setup import activity, require_issuer, require_setup, setup_row
from .store import InvoiceError

FILE_LIMIT = 1024 * 1024
PASSWORD_LIMIT = 512
#: The longest time to read the service's list of companies.
LOOKUP_TIME = timedelta(seconds=30)
#: The longest time to open the file, read that list and send, all together. Another
#: upload waits for it, so the list it then reads shows any company that this one made.
UPLOAD_TIME = timedelta(minutes=3)


@dataclass(frozen=True)
class CertificateClaim:
    """``company_id`` is the bound company of the issuer's current tax ID, and
    ``unfinished_create`` says that an earlier create for it has no clear answer."""

    id: UUID
    issuer: InvoiceIssuer
    company_id: str | None
    unfinished_create: bool
    actor: dict = field(repr=False)


@contextmanager
def _cursor(pool: ConnectionPool) -> Iterator[Cursor]:
    with (
        pool.connection() as conn,
        conn.transaction(),
        conn.cursor(row_factory=dict_row) as db,
    ):
        yield db


def claim_certificate(
    pool: ConnectionPool, actor: TrustedActor, grant: UUID | None
) -> CertificateClaim:
    """The one upload that a Business can have at a time."""
    with _cursor(pool) as db:
        auth = authorize(db.connection, actor, grant)
        require_setup(auth)
        row = setup_row(db, actor.space_id, lock=True)
        issuer = require_issuer(row)
        hold = uuid4()
        held = db.execute(
            "update public.business_invoice_setup set certificate_claim=%s,"
            " certificate_busy_until=clock_timestamp()+%s where space_id=%s"
            " and (certificate_busy_until is null or certificate_busy_until<clock_timestamp())"
            " returning space_id",
            (hold, UPLOAD_TIME, actor.space_id),
        ).fetchone()
        if held is None:
            raise InvoiceError("stale_version", "invoice_certificate_pending")
        return CertificateClaim(
            hold,
            issuer,
            # A binding to an earlier tax ID stays until a new one replaces it.
            row["company_id"] if row["certificate_rnc"] == issuer.rnc else None,
            row["certificate_create_rnc"] == issuer.rnc,
            auth.provenance.model_dump(mode="json"),
        )


def release_certificate(
    pool: ConnectionPool,
    space_id: UUID,
    claim: CertificateClaim,
    *,
    create_refused: bool = False,
) -> None:
    """This upload is over, so the next one can start."""
    with _cursor(pool) as db:
        db.execute(
            "update public.business_invoice_setup set certificate_claim=null,"
            " certificate_busy_until=null,certificate_create_rnc="
            "case when %s then null else certificate_create_rnc end"
            " where space_id=%s and certificate_claim=%s",
            (create_refused and not claim.unfinished_create, space_id, claim.id),
        )


def _own_row(db: Cursor, space_id: UUID, claim: CertificateClaim) -> None:
    """Lock the setup, and stop when this upload no longer speaks for it."""
    row = setup_row(db, space_id, lock=True)
    if row["business_rnc"] != claim.issuer.rnc:
        raise InvoiceError("stale_version", "invoice_certificate_rnc_changed")
    if row["certificate_claim"] != claim.id:
        raise InvoiceError("stale_version", "invoice_certificate_pending")


def note_create(pool: ConnectionPool, space_id: UUID, claim: CertificateClaim) -> None:
    """Note the create before it goes out. The list just read had no company with
    this tax ID, so one that appears there later can be this one."""
    with _cursor(pool) as db:
        _own_row(db, space_id, claim)
        db.execute(
            "update public.business_invoice_setup set certificate_create_rnc=%s"
            " where space_id=%s",
            (claim.issuer.rnc, space_id),
        )


def own_company(
    pool: ConnectionPool,
    space_id: UUID,
    claim: CertificateClaim,
    companies: tuple[str, ...],
) -> str:
    """The company that this Business's own unfinished create made. A person
    must link any other one: its tax ID alone does not prove whose it is."""
    with _cursor(pool) as db:
        _own_row(db, space_id, claim)
        named = db.execute(
            "select 1 from public.business_invoice_setup where company_id=any(%s)",
            (list(companies),),
        ).fetchone()
    if not claim.unfinished_create or len(companies) != 1 or named:
        logger.warning("Invoice certificate: a person must link the company")
        raise InvoiceError("invalid_input", "invoice_company_link_required")
    return companies[0]


def finish_certificate(
    pool: ConnectionPool,
    space_id: UUID,
    claim: CertificateClaim,
    company_id: str,
    expires_on: date,
) -> InvoiceCertificate:
    with _cursor(pool) as db:
        _own_row(db, space_id, claim)
        db.execute(
            "update public.business_invoice_setup set company_id=%s,certificate_rnc=%s,"
            " certificate_expires_on=%s,certificate_claim=null,certificate_busy_until=null,"
            " certificate_create_rnc=null where space_id=%s",
            (company_id, claim.issuer.rnc, expires_on, space_id),
        )
        activity(db, space_id, claim.actor, "invoice_certificate_saved", claim.id)
        return InvoiceCertificate(expires_on=expires_on)


async def _companies(
    provider: FiscalProvider, claim: CertificateClaim
) -> tuple[str, ...]:
    try:
        return await asyncio.wait_for(
            provider.associated_companies(claim.issuer.rnc),
            LOOKUP_TIME.total_seconds(),
        )
    except (FiscalProviderError, asyncio.TimeoutError) as error:
        logger.warning(
            "Invoice certificate: the company list was not read ({})",
            getattr(error, "code", "timeout"),
        )
        raise InvoiceError("stale_version", "invoice_certificate_pending") from None


async def forward_certificate(
    pool: ConnectionPool,
    actor: TrustedActor,
    grant: UUID | None,
    provider: FiscalProvider,
    content: bytes,
    password: SecretStr,
) -> InvoiceCertificate:
    claim = await asyncio.to_thread(claim_certificate, pool, actor, grant)
    upload = (pool, actor.space_id, claim)
    company_id = claim.company_id
    try:
        expires_on = await certificate_expiry(content, password, actor.actor_id)
        if company_id is None:
            companies = await _companies(provider, claim)
            if companies:
                company_id = await asyncio.to_thread(own_company, *upload, companies)
            else:
                await asyncio.to_thread(note_create, *upload)
        saved_in = await provider.certificate(
            company_id,
            claim.issuer.rnc,
            {"name": claim.issuer.legal_name, "address": claim.issuer.address},
            content,
            password,
        )
        return await asyncio.to_thread(finish_certificate, *upload, saved_in, expires_on)
    except FiscalProviderError as error:
        # A create with no clear answer keeps its time: the company may still appear.
        if error.no_document or company_id is not None:
            await asyncio.to_thread(
                release_certificate, *upload, create_refused=company_id is None
            )
        raise InvoiceError("invalid_input", error.code) from None
    except InvoiceError:
        await asyncio.to_thread(release_certificate, *upload)
        raise
