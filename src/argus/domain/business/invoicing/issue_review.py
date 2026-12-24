"""The invoice a person confirms. Its digest names the exact revision and facts."""

from __future__ import annotations

from dataclasses import asdict
from uuid import UUID

from argus.domain.business.contracts.invoice_issuance import (
    InvoiceBuyer,
    InvoiceIssuer,
    InvoiceRepresentation,
    InvoiceReview,
    PrintLine,
    PrintTaxBucket,
    PrintTotals,
)
from argus.domain.business.contracts.invoicing import InvoiceDraft
from argus.domain.business.fiscal_identity import normalized_taxpayer_id
from argus.domain.business.fiscal_sandbox.contracts import digest

from .issue_payload import checked_calculation


def review(
    invoice_id: UUID, revision_id: UUID, seller: InvoiceIssuer, data: InvoiceDraft
) -> InvoiceReview:
    calculated = checked_calculation(data)
    customer = data.customer_input
    representation = InvoiceRepresentation(
        document_type=data.document_type,
        issued_on=data.issued_on,
        due_on=data.due_on if data.payment_type == "credit" else None,
        seller=seller,
        buyer=InvoiceBuyer(
            name=customer.name,
            tax_id=normalized_taxpayer_id(customer.tax_id) or "",
            address=customer.address,
        ),
        payment_type=data.payment_type,
        income_type=data.income_type,
        lines=tuple(
            PrintLine(description=item.description, **asdict(line))
            for item, line in zip(data.items, calculated.lines, strict=True)
        ),
        tax_buckets=tuple(
            PrintTaxBucket(**asdict(bucket)) for bucket in calculated.buckets
        ),
        totals=PrintTotals(
            **calculated.amounts.model_dump(),
            taxable=calculated.taxable,
            exempt=calculated.exempt,
        ),
    )
    return InvoiceReview(
        digest=digest(
            {
                "invoice": str(invoice_id),
                "revision": str(revision_id),
                "representation": representation.model_dump(mode="json"),
            }
        ),
        representation=representation,
    )
