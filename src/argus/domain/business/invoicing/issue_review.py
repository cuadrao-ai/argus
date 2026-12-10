"""The review binds the exact saved invoice and issuer facts, not a draft copy."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from argus.domain.business.contracts.invoice_issuance import (
    InvoiceBuyer,
    InvoiceRepresentation,
    InvoiceReview,
    PrintLine,
    PrintTaxBucket,
    PrintTotals,
)
from argus.domain.business.contracts.invoicing import InvoiceDraft
from argus.domain.business.fiscal_sandbox.contracts import digest

from .setup import require_issuer
from .store import InvoiceError
from .validation import calculate_invoice, draft_errors, fiscal_blockers


def public_draft(data: InvoiceDraft) -> InvoiceDraft:
    return data.model_copy(update={"terms": "", "notes": "", "instructions": ""})


def review(
    row: Mapping[str, Any],
    settings: dict[str, Any],
    data: InvoiceDraft,
) -> InvoiceReview:
    errors = draft_errors(public_draft(data))
    if blockers := fiscal_blockers(data):
        errors["currency"] = blockers[0]
    if errors:
        raise InvoiceError("invalid_input", "invoice_not_ready", field_errors=errors)
    seller = require_issuer(settings)
    computed = calculate_invoice(data)
    if computed is None or data.payment_type not in ("cash", "credit"):
        raise InvoiceError("invalid_input", "invoice_not_ready")
    representation = InvoiceRepresentation(
        document_type=data.document_type,
        issued_on=data.issued_on,
        due_on=data.due_on if data.payment_type == "credit" else None,
        seller=seller,
        buyer=InvoiceBuyer(
            name=data.customer_input.name,
            tax_id=data.customer_input.tax_id,
            address=data.customer_input.address,
        ),
        payment_type=data.payment_type,
        income_type=data.income_type,
        lines=tuple(
            PrintLine(
                description=item.description,
                **line.model_dump(exclude={"id"}),
            )
            for item, line in zip(data.items, computed.lines, strict=True)
        ),
        tax_buckets=tuple(
            PrintTaxBucket.model_validate(b.model_dump()) for b in computed.tax_buckets
        ),
        totals=PrintTotals(
            **computed.amounts.model_dump(),
            taxable=computed.taxable_subtotal,
            exempt=computed.exempt_subtotal,
        ),
    )
    return InvoiceReview(
        digest=digest(
            {
                "invoice": str(row["id"]),
                "revision": str(row["revision_id"]),
                "representation": representation.model_dump(mode="json"),
                "appearance": settings["business_appearance"],
            }
        ),
        representation=representation,
    )
