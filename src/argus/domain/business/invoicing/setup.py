"""What a Business needs before it can send invoices. It never holds a secret."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID, uuid4

from psycopg import Cursor
from psycopg.types.json import Jsonb

from argus.domain.business.authority import ActionError, Authorization
from argus.domain.business.contracts.facts import Contract
from argus.domain.business.contracts.invoice_issuance import (
    InvoiceCertificate,
    InvoiceIssuer,
    InvoiceLedgerAction,
    InvoiceSetupPermissions,
    InvoiceSetupWrite,
)
from argus.domain.business.ledger import today
from argus.domain.business.rnc_registry import dgii_rnc_join
from argus.domain.business.workspace import BusinessDetails
from argus.domain.email_address import email_valid
from argus.domain.idempotency import canonical_digest

from .issue_payload import NAME_LIMIT
from .numbering import NumberRange, list_ranges
from .store import InvoiceError


class InvoiceSetup(Contract):
    profile: InvoiceIssuer
    issuer_ready: bool
    email_configured: bool
    certificate: InvoiceCertificate | None
    ranges: tuple[NumberRange, ...]
    provider_ready: bool
    permissions: InvoiceSetupPermissions
    #: Every fact above holds, and this person may issue.
    dispatch_available: bool


def setup_row(db: Cursor, space_id: UUID, *, lock: bool = False) -> dict[str, Any]:
    if lock:
        db.execute(
            "insert into public.business_invoice_setup(space_id) values(%s) on conflict do nothing",
            (space_id,),
        )
        db.execute(
            "select 1 from public.business_invoice_setup where space_id=%s for update",
            (space_id,),
        )
    return db.execute(
        "select s.country,s.business_rnc,s.business_legal_name,"
        " s.business_legal_name_confirmed_at,s.business_provided_details,"
        " f.branch,f.company_id,f.certificate_rnc,f.certificate_expires_on,f.certificate_claim,"
        " f.certificate_create_rnc,dgii.trade_name as dgii_trade_name,"
        " p.name as province_name,m.name as municipality_name"
        " from public.spaces s left join public.business_invoice_setup f on f.space_id=s.id"
        + dgii_rnc_join("s.business_rnc")
        + " left join public.dominican_locations p on p.code=s.business_provided_details->>'province' and p.parent_code is null"
        " left join public.dominican_locations m on m.code=s.business_provided_details->>'municipality' and m.parent_code=p.code"
        " where s.id=%s",
        (space_id,),
    ).fetchone()


def permissions(auth: Authorization) -> InvoiceSetupPermissions:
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


def _details(row: dict[str, Any]) -> BusinessDetails:
    return BusinessDetails.model_validate(row["business_provided_details"])
    listed = row["dgii_trade_name"] or ""


def issuer_view(row: dict[str, Any]) -> InvoiceIssuer:
    details = _details(row)
    return InvoiceIssuer(
        rnc=row["business_rnc"] or "",
        legal_name=row["business_legal_name"]
        if row["business_legal_name_confirmed_at"]
        else "",
        trade_name=listed if len(listed) <= NAME_LIMIT else "",
        branch=row["branch"] or "",
        address=details.address,
        province_code=details.province,
        municipality_code=details.municipality,
        province_name=row["province_name"] or "",
        municipality_name=row["municipality_name"] or "",
    )


def _issuer_errors(row: dict[str, Any], seller: InvoiceIssuer) -> dict[str, str]:
    """Each fact of the Business that a send still needs, and why."""
    email = _details(row).email
    facts = {
        "legal_name": seller.legal_name,
        "rnc": seller.rnc if row["country"] == "DO" else "",
        "address": seller.address,
        "email": email,
    }
    errors = {name: "required" for name, value in facts.items() if not value}
    if len(seller.legal_name) > NAME_LIMIT:
        errors["legal_name"] = f"provider_max_{NAME_LIMIT}"
    if email and not email_valid(email):
        errors["email"] = "email"
    return errors


def require_issuer(row: dict[str, Any]) -> InvoiceIssuer:
    seller = issuer_view(row)
    if errors := _issuer_errors(row, seller):
        raise InvoiceError(
            "invalid_input", "invoice_issuer_incomplete", field_errors=errors
        )
    return seller


def certificate_on(row: dict[str, Any]) -> InvoiceCertificate | None:
    if row["company_id"] is None or row["certificate_rnc"] != row["business_rnc"]:
        return None
    return InvoiceCertificate(expires_on=row["certificate_expires_on"])


def certificate_over(last_day: date) -> bool:
    """It can end at any hour of its last day, so that day does not count."""
    return last_day <= today()


def certificate_usable(row: dict[str, Any]) -> bool:
    certificate = certificate_on(row)
    return (
        certificate is not None
        and not certificate_over(certificate.expires_on)
        and row["certificate_claim"] is None
    )


def require_certificate(row: dict[str, Any]) -> None:
    if not certificate_usable(row):
        raise InvoiceError("invalid_input", "invoice_certificate_required")


def setup_view(
    db: Cursor, auth: Authorization, row: dict[str, Any], *, provider_ready: bool
) -> InvoiceSetup:
    seller = issuer_view(row)
    errors = _issuer_errors(row, seller)
    allowed = permissions(auth)
    ranges = (
        list_ranges(db, auth.context.actor.space_id, seller.rnc) if seller.rnc else ()
    )
    return InvoiceSetup(
        profile=seller,
        issuer_ready=not errors,
        email_configured="email" not in errors,
        certificate=certificate_on(row),
        ranges=ranges,
        provider_ready=provider_ready,
        permissions=allowed,
        dispatch_available=provider_ready
        and not errors
        and certificate_usable(row)
        and any(grant.next_number for grant in ranges)
        and allowed.issue,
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
            canonical_digest(command),
            Jsonb(command),
        ),
    )


def save_setup(db: Cursor, auth: Authorization, body: InvoiceSetupWrite) -> None:
    require_setup(auth)
    space_id = auth.context.actor.space_id
    db.execute(
        "insert into public.business_invoice_setup(space_id,branch) values(%s,%s)"
        " on conflict(space_id) do update set branch=excluded.branch"
        " where business_invoice_setup.branch is distinct from excluded.branch",
        (space_id, body.branch),
    )
    if db.rowcount:
        activity(
            db,
            space_id,
            auth.provenance.model_dump(mode="json"),
            "invoice_setup_saved",
            uuid4(),
        )
