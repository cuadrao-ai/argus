from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from argus.domain.business.contracts.invoicing import (
    CustomerInput,
    InvoiceAmounts,
    InvoiceDraft,
)
from argus.domain.business.fiscal_identity import (
    buyer_required_for_type,
    normalized_taxpayer_id,
)
from argus.domain.business.workspace import DETAIL_LIMITS

from .calculation import calculate_invoice, calculate_line


def email_valid(value: str) -> bool:
    return bool(re.fullmatch(r"[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+", value.strip()))


def customer_errors(
    data: CustomerInput, *, fiscal: bool = False, name_required: bool = True
) -> dict[str, str]:
    errors = {}
    if name_required and not data.name.strip():
        errors["name"] = "required"
    if data.email and not email_valid(data.email):
        errors["email"] = "email"
    if data.tax_id and normalized_taxpayer_id(data.tax_id) != data.tax_id:
        errors["tax_id"] = "tax_id"
    if fiscal and not data.tax_id:
        errors["tax_id"] = "required"
    return errors


def amounts(data: InvoiceDraft) -> InvoiceAmounts | None:
    result = calculate_invoice(data)
    return result.amounts if result else None


def draft_errors(data: InvoiceDraft) -> dict[str, str]:
    total = amounts(data)
    needs_buyer = buyer_required_for_type(
        data.document_type, total.total if total else None
    )
    errors = {
        "customer_input." + k: v
        for k, v in customer_errors(
            data.customer_input,
            fiscal=needs_buyer,
            name_required=needs_buyer or bool(data.customer_input.tax_id),
        ).items()
    }
    if len(data.customer_input.name) > 150:
        errors["customer_input.name"] = "provider_max_150"
    address_limit = DETAIL_LIMITS["address"]
    if len(data.customer_input.address) > address_limit:
        errors["customer_input.address"] = f"provider_max_{address_limit}"
    dates = {}
    for key in ("issued_on", "due_on"):
        if key == "due_on" and not data.due_on and data.payment_type != "credit":
            continue
        try:
            dates[key] = date.fromisoformat(getattr(data, key))
        except ValueError:
            errors[key] = "date"
    if len(dates) == 2 and dates["due_on"] < dates["issued_on"]:
        errors["due_on"] = "due_date"
    if not data.items:
        errors["items"] = "required"
    for item in data.items:
        prefix = "items." + item.id + "."
        if not item.description.strip():
            errors[prefix + "description"] = "required"
        elif len(item.description) > 80:
            errors[prefix + "description"] = "provider_max_80"
        _, bad = calculate_line(item)
        errors.update({prefix + k: v for k, v in bad.items()})
        if item.classification is None:
            errors[prefix + "classification"] = "required"
    for field in ("payment_type", "income_type", "tax_inclusion"):
        if getattr(data, field) is None:
            errors[field] = "required"
    if data.payment_type == "free":
        errors["payment_type"] = "unsupported_payment_type"
    if data.tax_inclusion == "included":
        errors["tax_inclusion"] = "excluded_required"
    if len(data.terms) > 15:
        errors["terms"] = "provider_max_15"
    if len(pdf_note(data)) > 250:
        errors["notes"] = errors["instructions"] = "provider_combined_max_250"
    if data.delivery.to and not email_valid(data.delivery.to):
        errors["delivery.to"] = "email"
    if any(not email_valid(value) for value in data.delivery.cc):
        errors["delivery.cc"] = "email"
    if total is not None and Decimal(total.total) <= 0:
        errors["items"] = "total"
    return errors


def pdf_note(data: InvoiceDraft) -> str:
    return "\n\n".join(value for value in (data.notes, data.instructions) if value)


def fiscal_blockers(data: InvoiceDraft) -> list[str]:
    return ["foreign_currency_pending_rate"] if data.currency != "DOP" else []
