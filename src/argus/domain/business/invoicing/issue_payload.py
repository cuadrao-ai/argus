"""What an invoice must satisfy to be sent, and the request that carries it."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from argus.domain.business.contracts.invoice_issuance import (
    InvoiceIssuer,
    InvoiceRepresentation,
)
from argus.domain.business.contracts.invoicing import InvoiceDraft
from argus.domain.business.fiscal_identity import (
    CONSUMER_FINAL_LIMIT,
    normalized_taxpayer_id,
    type_requires_client,
)
from argus.domain.business.workspace import DETAIL_LIMITS

from .calculation import (
    EXEMPT,
    INDICATORS,
    InvoiceCalculation,
    calculate_invoice,
    decimal_input,
)
from .geography import fiscal_location
from .issuance_policy import NUMBER_EXPIRES
from .store import InvoiceError
from .validation import draft_errors, fiscal_blockers

NAME_LIMIT = 150
DESCRIPTION_LIMIT = 80
TERMS_LIMIT = 15
NOTE_LIMIT = 250
_RATES = frozenset(rate for rate, _ in INDICATORS)


def number(value: str | Decimal) -> int | float:
    exact = Decimal(value)
    wire = float(exact)
    if Decimal(str(wire)) != exact:
        raise InvoiceError("invalid_input", "invoice_amount_precision")
    return int(exact) if exact == exact.to_integral_value() else wire


def _not_ready(errors: dict[str, str]) -> InvoiceError:
    return InvoiceError("invalid_input", "invoice_not_ready", field_errors=errors)


def _printed_texts(data: InvoiceDraft) -> dict[str, str]:
    """The texts of the printed note. Terms too long for their own field are one."""
    terms = data.terms if len(data.terms) > TERMS_LIMIT else ""
    texts = {"notes": data.notes, "terms": terms, "instructions": data.instructions}
    return {field: text for field, text in texts.items() if text}


def _printed_note(data: InvoiceDraft) -> str:
    return "\n\n".join(_printed_texts(data).values())


def checked_calculation(data: InvoiceDraft) -> InvoiceCalculation:
    """The totals to send, or every reason the draft cannot be sent yet."""

    errors = {
        field: reason
        for field, reason in draft_errors(data).items()
        # Nothing is emailed yet, so an address for it stops nothing.
        if not field.startswith("delivery.")
    }
    for blocker in fiscal_blockers(data):
        errors["currency"] = blocker
    if data.tax_inclusion == "included":
        errors["tax_inclusion"] = "excluded_required"
    if data.payment_type == "free":
        errors["payment_type"] = "unsupported_payment_type"
    if len(_printed_note(data)) > NOTE_LIMIT:
        reason = f"provider_combined_max_{NOTE_LIMIT}"
        errors |= dict.fromkeys(_printed_texts(data), reason)
    if len(data.customer_input.name) > NAME_LIMIT:
        errors["customer_input.name"] = f"provider_max_{NAME_LIMIT}"
    if len(data.customer_input.address) > DETAIL_LIMITS["address"]:
        errors["customer_input.address"] = f"provider_max_{DETAIL_LIMITS['address']}"
    for item in data.items:
        prefix = f"items.{item.id}."
        if len(item.description) > DESCRIPTION_LIMIT:
            errors[prefix + "description"] = f"provider_max_{DESCRIPTION_LIMIT}"
        rate = decimal_input(item.tax)
        if rate is not None and rate not in _RATES:
            errors[prefix + "tax"] = "unsupported_tax_rate"
        elif rate and item.tax_treatment == "exempt":
            errors[prefix + "tax_treatment"] = "exempt_requires_zero"
    calculated = calculate_invoice(data)
    if (
        calculated is not None
        and type_requires_client(data.document_type, calculated.amounts.total)
        and normalized_taxpayer_id(data.customer_input.tax_id) is None
    ):
        # A tax credit invoice, and an ID with a mistake, already have a reason.
        reason = f"required_from_{CONSUMER_FINAL_LIMIT}"
        errors.setdefault("customer_input.tax_id", reason)
    if errors or calculated is None:
        raise _not_ready(errors)
    return calculated


def _sender(seller: InvoiceIssuer, issued_on: str, reference: str) -> dict[str, Any]:
    fields = {
        "rnc": seller.rnc,
        "companyName": seller.legal_name,
        "tradename": seller.trade_name,
        "branchOffice": seller.branch,
        "address": seller.address,
        **fiscal_location("DO", seller.province_code, seller.municipality_code),
        "internalInvoiceNumber": reference,
        "stampDate": issued_on,
    }
    return {key: value for key, value in fields.items() if value}


def _lines(invoice: InvoiceRepresentation, data: InvoiceDraft) -> list[dict[str, Any]]:
    lines = []
    for position, (line, item) in enumerate(
        zip(invoice.lines, data.items, strict=True), 1
    ):
        detail = {
            "lineNumber": position,
            "itemName": line.description,
            "goodServiceIndicator": 1 if item.classification == "goods" else 2,
            "billingIndicator": line.indicator,
            "quantityItem": number(line.quantity),
            "unitPriceItem": number(line.unit_price),
            "itemAmount": number(line.net),
        }
        if line.unit is not None:
            detail["unitMeasure"] = line.unit
        if Decimal(line.discount):
            detail["discountAmount"] = number(line.discount)
            detail["subDiscounts"] = [
                {"subDiscountRate": "$", "subDiscountAmount": number(line.discount)}
            ]
        lines.append(detail)
    return lines


def _totals(invoice: InvoiceRepresentation) -> dict[str, Any]:
    totals = {"totalAmount": number(invoice.totals.total)}
    for bucket in invoice.tax_buckets:
        code = bucket.indicator
        if code == EXEMPT:
            totals["exemptAmount"] = number(bucket.base)
            continue
        totals["totalTaxedAmount"] = number(invoice.totals.taxable)
        totals["itbisTotal"] = number(invoice.totals.tax)
        totals[f"i{code}AmountTaxed"] = number(bucket.base)
        totals[f"itbisS{code}"] = number(bucket.rate)
        totals[f"itbis{code}Total"] = number(bucket.tax)
    return totals


def issue_payload(
    invoice: InvoiceRepresentation, data: InvoiceDraft, *, reference: str
) -> dict[str, Any]:
    """The request for a reviewed invoice that already holds its number. Its
    amounts are the reviewed ones, and it carries no contact detail."""

    id_doc: dict[str, Any] = {
        "encf": invoice.number,
        "incomeType": invoice.income_type,
        "paymentType": {"cash": 1, "credit": 2}[invoice.payment_type],
        "taxAmountIndicator": 0,
    }
    if invoice.payment_type == "credit":
        id_doc["paymentDeadline"] = invoice.due_on
    if 0 < len(data.terms) <= TERMS_LIMIT:
        id_doc["paymentTerm"] = data.terms
    if invoice.document_type in NUMBER_EXPIRES:
        expiry = invoice.sequence_expires_on
        if expiry is None or expiry.isoformat() < invoice.issued_on:
            raise _not_ready({"document_type": "sequence_expiry"})
        id_doc["sequenceDueDate"] = expiry.isoformat()
    named = {
        "companyName": invoice.buyer.name,
        "rnc": invoice.buyer.tax_id,
        "address": invoice.buyer.address,
    }
    buyer = {key: value for key, value in named.items() if value}
    return {
        "config": {"pdf": {"type": "generic", "note": _printed_note(data)}},
        "idDoc": id_doc,
        "sender": _sender(invoice.seller, invoice.issued_on, reference),
        **({"buyer": buyer} if buyer else {}),
        "itemDetails": _lines(invoice, data),
        "totals": _totals(invoice),
    }
