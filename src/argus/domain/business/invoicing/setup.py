"""A Business's invoice preferences and certificate binding, never secrets."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from psycopg import Cursor
from psycopg.types.json import Jsonb

from argus.domain.business.authority import ActionError, Authorization
from argus.domain.business.contracts.invoice_issuance import (
    InvoiceCertificate,
    InvoiceDefaults,
    InvoiceIssuer,
    InvoiceLedgerAction,
    InvoiceSetupPermissions,
    InvoiceSetupWrite,
)
from argus.domain.business.fiscal_profile import _stored_legal_name, _tax_id
from argus.domain.business.fiscal_sandbox.contracts import Strict, digest
from argus.domain.business.ledger import today
from argus.domain.business.workspace import DETAIL_LIMITS, BusinessDetails

from .numbering import NumberRange, list_ranges
from .store import InvoiceError
from .validation import email_valid


class InvoiceSetup(Strict):
    profile: InvoiceIssuer
    email_configured: bool
    defaults: InvoiceDefaults
    certificate: InvoiceCertificate | None
    permissions: InvoiceSetupPermissions
    ranges: tuple[NumberRange, ...]
    dispatch_available: bool


def setup_row(db: Cursor, space_id: UUID, *, lock: bool = False) -> dict[str, Any]:
    if lock:
        db.execute(
            "insert into public.business_invoice_setup(space_id) values(%s) on conflict do nothing",
            (space_id,),
        )
    if lock:
        db.execute(
            "select space_id from public.business_invoice_setup where space_id=%s for update",
            (space_id,),
        )
    return db.execute(
        "select s.name,s.country,s.business_rnc,s.business_tax_id_type,s.business_legal_name,"
        " s.business_legal_name_confirmed_at,s.business_provided_details,s.business_appearance,"
        " f.branch,f.income_type,f.payment_type,f.company_id,f.certificate_rnc,"
        " f.certificate_expires_on,f.certificate_claim,p.name as province_name,m.name as municipality_name"
        " from public.spaces s left join public.business_invoice_setup f on f.space_id=s.id"
        " left join public.dominican_locations p on p.code=s.business_provided_details->>'province' and p.parent_code is null"
        " left join public.dominican_locations m on m.code=s.business_provided_details->>'municipality' and m.parent_code=p.code"
        " where s.id=%s",
        (space_id,),
    ).fetchone()


def permissions(auth: Authorization) -> InvoiceSetupPermissions:
    # Invoice issue and drafting currently share the same three member roles.
    # The web renders this answer; record approval remains a different permission.
    member = auth.context.actor.actor_kind == "member"
    return InvoiceSetupPermissions(
        configure=member and "manage" in auth.permissions,
        issue=member and "prepare" in auth.permissions,
    )


def require_issue(auth: Authorization) -> None:
    if not permissions(auth).issue:
        raise ActionError("permission_denied", "business_permission_denied")


def require_setup(auth: Authorization) -> None:
    if not permissions(auth).configure:
        raise ActionError("permission_denied", "business_permission_denied")


def issuer_view(row: dict[str, Any]) -> InvoiceIssuer:
    details = BusinessDetails.model_validate(row["business_provided_details"])
    tax_id = _tax_id(row)
    legal = _stored_legal_name(row)
    return InvoiceIssuer(
        rnc=tax_id["value"] if tax_id and tax_id["type"] == "rnc" else "",
        legal_name=legal["value"] if legal and legal["confirmed_at"] else "",
        trade_name=row["name"],
        branch=row["branch"] or "",
        address=details.address,
        province_code=details.province,
        municipality_code=details.municipality,
        province_name=row["province_name"] or "",
        municipality_name=row["municipality_name"] or "",
    )


def certificate_on(row: dict[str, Any]) -> InvoiceCertificate | None:
    if row["certificate_rnc"] != row["business_rnc"] or row["company_id"] is None:
        return None
    return InvoiceCertificate(expires_on=row["certificate_expires_on"])


def contact_configured(row: dict[str, Any]) -> bool:
    return email_valid(
        BusinessDetails.model_validate(row["business_provided_details"]).email
    )


def require_issuer(row: dict[str, Any]) -> InvoiceIssuer:
    seller = issuer_view(row)
    if (
        row["country"] != "DO"
        or not seller.rnc
        or not seller.legal_name
        or len(seller.legal_name) > 150
        or not 1 <= len(seller.address) <= DETAIL_LIMITS["address"]
        or not contact_configured(row)
    ):
        raise InvoiceError("invalid_input", "invoice_issuer_incomplete")
    return seller


def setup_view(
    db: Cursor, auth: Authorization, row: dict[str, Any], *, provider_ready: bool
) -> InvoiceSetup:
    profile = issuer_view(row)
    certificate = certificate_on(row)
    allowed = permissions(auth)
    ranges = (
        list_ranges(db, auth.context.actor.space_id, profile.rnc) if profile.rnc else ()
    )
    configured = (
        provider_ready
        and certificate is not None
        and certificate.expires_on >= today()
        and row["certificate_claim"] is None
        and contact_configured(row)
    )
    return InvoiceSetup(
        profile=profile,
        email_configured=contact_configured(row),
        defaults=InvoiceDefaults(
            income_type=row["income_type"] or 1,
            payment_type=row["payment_type"] or "cash",
        ),
        certificate=certificate,
        permissions=allowed,
        ranges=ranges,
        dispatch_available=bool(configured and allowed.issue),
    )


def activity(
    db: Cursor,
    space_id: UUID,
    actor: dict[str, Any],
    action: InvoiceLedgerAction,
    subject: UUID,
) -> None:
    command = {"action": action}
    db.execute(
        "insert into public.business_action_receipts"
        " (space_id,actor_id,actor,idempotency_key,input_hash,command,outcome)"
        ' values (%s,%s,%s,%s,%s,%s,\'{"outcome":"applied"}\'::jsonb) on conflict do nothing',
        (
            space_id,
            actor["actor_id"],
            Jsonb(actor),
            f"invoice:{action}:{subject}",
            digest(command),
            Jsonb(command),
        ),
    )


def save_setup(db: Cursor, auth: Authorization, body: InvoiceSetupWrite) -> None:
    require_setup(auth)
    space_id = auth.context.actor.space_id
    db.execute(
        "insert into public.business_invoice_setup(space_id,branch,income_type,payment_type)"
        " values(%s,%s,%s,%s) on conflict(space_id) do update set"
        " branch=excluded.branch,income_type=excluded.income_type,payment_type=excluded.payment_type"
        " where (business_invoice_setup.branch,business_invoice_setup.income_type,"
        " business_invoice_setup.payment_type) is distinct from"
        " (excluded.branch,excluded.income_type,excluded.payment_type)",
        (space_id, body.branch, body.income_type, body.payment_type),
    )
    if db.rowcount:
        activity(
            db,
            space_id,
            auth.provenance.model_dump(mode="json"),
            "invoice_setup_saved",
            uuid4(),
        )
