"""A private, bounded certificate handoff; only its expiry and company survive."""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID, uuid4

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from argus.domain.business.authority import authorize
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.invoice_issuance import (
    InvoiceCertificate,
    InvoiceIssuer,
)

from .provider_client import CertificateResult, FiscalProviderError
from .setup import activity, require_issuer, require_setup, setup_row
from .store import InvoiceError

FILE_LIMIT = 1024 * 1024
PASSWORD_LIMIT = 512


@dataclass(frozen=True)
class CertificateClaim:
    id: UUID
    issuer: InvoiceIssuer
    company_id: str | None
    actor: dict = field(repr=False)


def claim_certificate(
    pool: ConnectionPool, actor: TrustedActor, grant: UUID | None
) -> CertificateClaim:
    with (
        pool.connection() as conn,
        conn.transaction(),
        conn.cursor(row_factory=dict_row) as db,
    ):
        auth = authorize(conn, actor, grant)
        require_setup(auth)
        row = setup_row(db, actor.space_id, lock=True)
        issuer = require_issuer(row)
        if row["certificate_claim"] is not None:
            raise InvoiceError("stale_version", "invoice_certificate_pending")
        if row["company_id"] is not None and row["certificate_rnc"] != issuer.rnc:
            raise InvoiceError("stale_version", "invoice_certificate_rnc_changed")
        hold = uuid4()
        db.execute(
            "update public.business_invoice_setup set certificate_claim=%s where space_id=%s",
            (hold, actor.space_id),
        )
        return CertificateClaim(
            hold, issuer, row["company_id"], auth.provenance.model_dump(mode="json")
        )


def release_certificate(
    pool: ConnectionPool, space_id: UUID, claim: CertificateClaim
) -> None:
    with pool.connection() as conn, conn.transaction():
        conn.execute(
            "update public.business_invoice_setup set certificate_claim=null"
            " where space_id=%s and certificate_claim=%s",
            (space_id, claim.id),
        )


def finish_certificate(
    pool: ConnectionPool,
    space_id: UUID,
    claim: CertificateClaim,
    result: CertificateResult,
) -> InvoiceCertificate:
    with (
        pool.connection() as conn,
        conn.transaction(),
        conn.cursor(row_factory=dict_row) as db,
    ):
        row = setup_row(db, space_id, lock=True)
        if (
            row["business_rnc"] != claim.issuer.rnc
            or row["certificate_claim"] != claim.id
        ):
            raise InvoiceError("stale_version", "invoice_certificate_rnc_changed")
        db.execute(
            "update public.business_invoice_setup set company_id=%s,certificate_rnc=%s,"
            " certificate_expires_on=%s,certificate_claim=null where space_id=%s",
            (result.company_id, claim.issuer.rnc, result.expires_on, space_id),
        )
        activity(db, space_id, claim.actor, "invoice_certificate_saved", claim.id)
        return InvoiceCertificate(expires_on=result.expires_on)


async def forward_certificate(
    pool: ConnectionPool,
    actor: TrustedActor,
    grant: UUID | None,
    provider,
    content: bytes,
    password: SecretStr,
) -> InvoiceCertificate:
    import asyncio

    claim = await asyncio.to_thread(claim_certificate, pool, actor, grant)
    profile = claim.issuer
    try:
        result = await provider.certificate(
            claim.company_id,
            profile.rnc,
            {"name": profile.legal_name, "address": profile.address},
            content,
            password,
        )
    except FiscalProviderError as error:
        if error.code in (
            "certificate_invalid",
            "certificate_required",
            "certificate_expired",
            "certificate_password",
            "certificate_format",
        ):
            await asyncio.to_thread(release_certificate, pool, actor.space_id, claim)
        raise InvoiceError("invalid_input", error.code) from None
    return await asyncio.to_thread(
        finish_certificate, pool, actor.space_id, claim, result
    )
