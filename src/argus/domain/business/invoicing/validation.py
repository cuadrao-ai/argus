from __future__ import annotations

from decimal import Decimal

from argus.domain.business.contracts.invoicing import (
    CustomerInput,
    InvoiceDraft,
    InvoiceItem,
)
from argus.domain.business.fiscal_identity import normalized_taxpayer_id
from argus.domain.business.phone import PhoneRefused, display_phone
from argus.domain.calendar_date import calendar_date
from argus.domain.email_address import email_valid

from .calculation import decimal_input, invoice_amounts, line_base, quantity_fits


def customer_errors(data: CustomerInput, *, fiscal: bool = False) -> dict[str, str]:
    errors = {}
    if not data.name.strip():
        errors["name"] = "required"
    if data.email and not email_valid(data.email):
        errors["email"] = "email"
    if data.tax_id and normalized_taxpayer_id(data.tax_id) is None:
        errors["tax_id"] = "tax_id"
    if fiscal and not data.tax_id:
        errors["tax_id"] = "required"
    return errors


def customer_to_save(
    data: CustomerInput, stored: CustomerInput | None
) -> tuple[CustomerInput, dict[str, str]]:
    """The customer in its saved form, and why it is refused.

    A value saved before a rule existed stays saveable while nobody changes it.
    """

    errors = customer_errors(data)
    tax_id = normalized_taxpayer_id(data.tax_id) or data.tax_id
    phone = data.phone.strip()
    if phone:
        try:
            phone = display_phone(phone)
        except PhoneRefused as refused:
            errors["phone"] = f"phone_{refused.reason}"
    if stored:
        for field in ("email", "phone", "tax_id"):
            if getattr(data, field) == getattr(stored, field):
                errors.pop(field, None)
    return data.model_copy(update={"tax_id": tax_id, "phone": phone}), errors


def _number_errors(item: InvoiceItem) -> dict[str, str]:
    """What is wrong in the numbers of a line. The app holds the same rules, and
    ``invoice_line_cases.json`` is the table that both run."""

    quantity, price, rate, discount = (
        decimal_input(text)
        for text in (item.quantity, item.price, item.tax, item.discount or "0")
    )
    errors: dict[str, str] = {}
    if quantity is None:
        errors["quantity"] = "decimal"
    elif not quantity_fits(quantity):
        errors["quantity"] = "quantity"
    if not item.price.strip():
        errors["price"] = "required"
    elif price is None:
        errors["price"] = "decimal"
    elif price == 0:
        errors["price"] = "zero"
    if rate is None:
        errors["tax"] = "decimal"
    elif rate > 100:
        errors["tax"] = "tax"
    if discount is None:
        errors["discount"] = "decimal"
    elif not errors and line_base(item) is None:
        errors["discount"] = "amount"
    return errors


def draft_errors(data: InvoiceDraft) -> dict[str, str]:
    errors = {
        "customer_input." + k: v
        for k, v in customer_errors(
            data.customer_input, fiscal=data.document_type == "E31"
        ).items()
    }
    dates = {}
    for key in ("issued_on", "due_on"):
        try:
            dates[key] = calendar_date(getattr(data, key))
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
        for field, reason in _number_errors(item).items():
            errors[prefix + field] = reason
        if item.classification is None:
            errors[prefix + "classification"] = "required"
        if item.tax_treatment is None:
            errors[prefix + "tax_treatment"] = "required"
    for field in ("payment_type", "income_type", "tax_inclusion"):
        if getattr(data, field) is None:
            errors[field] = "required"
    if data.delivery.to and not email_valid(data.delivery.to):
        errors["delivery.to"] = "email"
    if any(not email_valid(value) for value in data.delivery.cc):
        errors["delivery.cc"] = "email"
    total = invoice_amounts(data)
    if total is not None and Decimal(total.total) <= 0:
        errors["items"] = "total"
    return errors


def fiscal_blockers(data: InvoiceDraft) -> list[str]:
    """Reasons a saved draft cannot be issued yet, shown before issue."""

    return ["foreign_currency_pending_rate"] if data.currency != "DOP" else []
