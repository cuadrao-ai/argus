from __future__ import annotations

import json
from decimal import Decimal
from importlib.resources import files

from argus.domain.business.contracts.invoicing import (
    CustomerInput,
    InvoiceDraft,
    InvoiceItem,
)
from argus.domain.business.fiscal_identity import normalized_taxpayer_id
from argus.domain.business.phone import PhoneRefused, display_phone
from argus.domain.business.workspace import DETAIL_LIMITS
from argus.domain.calendar_date import calendar_date
from argus.domain.email_address import email_valid

from .calculation import decimal_input, invoice_amounts, line_base, quantity_fits

_LIMITS = json.loads(
    files("cuadrao_shared").joinpath("invoice_text_limits.json").read_text("utf-8")
)
#: The longest of each text that a send takes. A draft and a customer save
#: longer ones. The app reads the same file.
NAME_LIMIT: int = _LIMITS["customer"]["name_sent"]
DESCRIPTION_LIMIT: int = _LIMITS["line"]["description_sent"]
PAYMENT_TERM_LIMIT: int = _LIMITS["invoice"]["payment_term_sent"]
NOTE_LIMIT: int = _LIMITS["invoice"]["printed_note_sent"]


def customer_errors(data: CustomerInput, *, fiscal: bool = False) -> dict[str, str]:
    errors = {}
    if not data.name.strip():
        errors["name"] = "required"
    if len(data.name) > NAME_LIMIT:
        errors["name"] = f"provider_max_{NAME_LIMIT}"
    if len(data.address) > DETAIL_LIMITS["address"]:
        errors["address"] = f"provider_max_{DETAIL_LIMITS['address']}"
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
        errors = {
            field: reason
            for field, reason in errors.items()
            if getattr(data, field) != getattr(stored, field)
        }
    return data.model_copy(update={"tax_id": tax_id, "phone": phone}), errors


def payment_term(data: InvoiceDraft) -> str:
    """The terms that go in their own field of a send. Longer ones are printed."""
    return data.terms if len(data.terms) <= PAYMENT_TERM_LIMIT else ""


def printed_texts(data: InvoiceDraft) -> dict[str, str]:
    """The texts of the printed note. Terms too long for their own field are one."""
    terms = "" if payment_term(data) else data.terms
    texts = {"notes": data.notes, "terms": terms, "instructions": data.instructions}
    return {field: text for field, text in texts.items() if text}


def printed_note(data: InvoiceDraft) -> str:
    return "\n\n".join(printed_texts(data).values())


def _number_errors(item: InvoiceItem) -> dict[str, str]:
    """What is wrong in the numbers of a line. The app holds the same rules, and
    ``invoice_ready_cases.json`` is the table that both run."""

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
    # Only a credit has a due date. The one that an older draft kept is not read.
    dated = ("issued_on", "due_on") if data.payment_type == "credit" else ("issued_on",)
    dates = {}
    for key in dated:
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
        if len(item.description) > DESCRIPTION_LIMIT:
            errors[prefix + "description"] = f"provider_max_{DESCRIPTION_LIMIT}"
        for field, reason in _number_errors(item).items():
            errors[prefix + field] = reason
        if item.classification is None:
            errors[prefix + "classification"] = "required"
        if item.tax_treatment is None:
            errors[prefix + "tax_treatment"] = "required"
    for field in ("payment_type", "income_type", "tax_inclusion"):
        if getattr(data, field) is None:
            errors[field] = "required"
    if len(printed_note(data)) > NOTE_LIMIT:
        reason = f"provider_combined_max_{NOTE_LIMIT}"
        errors |= dict.fromkeys(printed_texts(data), reason)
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
