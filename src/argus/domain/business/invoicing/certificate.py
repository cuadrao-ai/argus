"""The certificate goes straight to the fiscal service. Only its company and
expiry date stay here, never the file or its password."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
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

from .provider_client import CertificateResult, FiscalProvider, FiscalProviderError
from .setup import activity, require_issuer, require_setup, setup_row
from .store import InvoiceError

FILE_LIMIT = 1024 * 1024
PASSWORD_LIMIT = 512
#: The longest time to read the service's list of companies.
LOOKUP_TIME = timedelta(seconds=30)
#: The longest time for that read and one send together. Another upload waits for
#: it, so the list it then reads shows any company that this one made.
UPLOAD_TIME = timedelta(minutes=3)


@dataclass(frozen=True)
class CertificateClaim:
    id: UUID
    issuer: InvoiceIssuer
    company_id: str | None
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
        if row["company_id"] is not None and row["certificate_rnc"] != issuer.rnc:
            raise InvoiceError("stale_version", "invoice_certificate_rnc_changed")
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
            hold, issuer, row["company_id"], auth.provenance.model_dump(mode="json")
        )


def release_certificate(
    pool: ConnectionPool, space_id: UUID, claim: CertificateClaim, *, settled: bool
) -> None:
    """Let the next upload start now. The hold stays while it is not known
    whether the company exists."""
    with _cursor(pool) as db:
        db.execute(
            "update public.business_invoice_setup set certificate_busy_until=null,"
            " certificate_claim=case when %s then null else certificate_claim end"
            " where space_id=%s and certificate_claim=%s",
            (settled, space_id, claim.id),
        )


def finish_certificate(
    pool: ConnectionPool,
    space_id: UUID,
    claim: CertificateClaim,
    result: CertificateResult,
) -> InvoiceCertificate:
    with _cursor(pool) as db:
        row = setup_row(db, space_id, lock=True)
        if row["business_rnc"] != claim.issuer.rnc:
            raise InvoiceError("stale_version", "invoice_certificate_rnc_changed")
        if row["certificate_claim"] != claim.id:
            raise InvoiceError("stale_version", "invoice_certificate_pending")
        db.execute(
            "update public.business_invoice_setup set company_id=%s,certificate_rnc=%s,"
            " certificate_expires_on=%s,certificate_claim=null,certificate_busy_until=null"
            " where space_id=%s",
            (result.company_id, claim.issuer.rnc, result.expires_on, space_id),
        )
        activity(db, space_id, claim.actor, "invoice_certificate_saved", claim.id)
        return InvoiceCertificate(expires_on=result.expires_on)


async def _known_company(
    pool: ConnectionPool,
    space_id: UUID,
    claim: CertificateClaim,
    provider: FiscalProvider,
) -> str | None:
    """The company that this upload replaces the certificate of. None, after a
    complete read, when the service has no company with this tax ID."""
    if claim.company_id is not None:
        return claim.company_id
    try:
        return await asyncio.wait_for(
            provider.associated_company(claim.issuer.rnc), LOOKUP_TIME.total_seconds()
        )
    except (FiscalProviderError, asyncio.TimeoutError) as error:
        logger.warning(
            "Invoice certificate: the company list was not read ({})",
            getattr(error, "code", "timeout"),
        )
        await asyncio.to_thread(release_certificate, pool, space_id, claim, settled=False)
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
    company_id = await _known_company(pool, actor.space_id, claim, provider)
    try:
        result = await provider.certificate(
            company_id,
            claim.issuer.rnc,
            {"name": claim.issuer.legal_name, "address": claim.issuer.address},
            content,
            password,
        )
    except FiscalProviderError as error:
        # Only a create with no clear answer keeps its time: the company may still appear.
        if error.no_document or company_id is not None:
            await asyncio.to_thread(
                release_certificate, pool, actor.space_id, claim, settled=True
            )
        raise InvoiceError("invalid_input", error.code) from None
    return await asyncio.to_thread(
        finish_certificate, pool, actor.space_id, claim, result
    )
