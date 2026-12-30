from __future__ import annotations

import json
from datetime import datetime
from importlib.resources import files
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from argus.domain.business.accepted_dates import DueDate, PastBusinessDate
from argus.domain.business.contracts.facts import Contract
from argus.domain.business.contracts.invoice_issuance import (
    IncomeKind,
    InvoiceAttempt,
    InvoiceIssuance,
    PrintTaxBucket,
)
from argus.domain.business.invoicing.issuance_policy import Stage
from argus.domain.business.invoicing.line_facts import UNIT_CODES
from argus.domain.email_address import MAX_EMAIL_LENGTH

# The longest each text may be, and the most lines. The app reads the same file.
_LIMITS: dict[str, dict[str, int]] = json.loads(
    files("cuadrao_shared").joinpath("invoice_text_limits.json").read_text("utf-8")
)
_CUSTOMER, _LINE, _INVOICE = _LIMITS["customer"], _LIMITS["line"], _LIMITS["invoice"]

Currency = Literal["DOP", "USD", "EUR"]
InvoiceUnit = Literal[UNIT_CODES]  # type: ignore[valid-type]
Processing = Literal[
    "unreported", "REGISTERED", "TO_SEND", "WAITING_RESPONSE", "TO_NOTIFY", "FINISHED"
]
Legal = Literal["unreported", "ACCEPTED", "ACCEPTED_WITH_OBSERVATIONS", "REJECTED"]
ArtifactState = Literal["unreported", "available", "unavailable", "retrieval_failed"]


class CustomerInput(Contract):
    name: str = Field(default="", max_length=_CUSTOMER["name"])
    email: str = Field(default="", max_length=MAX_EMAIL_LENGTH)
    tax_id: str = Field(default="", max_length=_CUSTOMER["tax_id"])
    address: str = Field(default="", max_length=_CUSTOMER["address"])
    phone: str = Field(default="", max_length=_CUSTOMER["phone"])
    notes: str = Field(default="", max_length=_CUSTOMER["notes"])


class CustomerWrite(Contract):
    data: CustomerInput
    archived: bool = False
    expected_version: int | None = Field(default=None, ge=1)


class Customer(Contract):
    id: UUID
    business_id: UUID
    version: int
    data: CustomerInput
    archived: bool
    created_at: datetime
    updated_at: datetime


class CustomerLastInvoice(Contract):
    number: str
    issued_on: str


class ListedCustomer(Customer):
    # The latest issued invoice of the customer, by issue date.
    last_invoice: CustomerLastInvoice | None


class InvoiceItem(Contract):
    id: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=_LINE["description"])
    quantity: str = Field(default="", max_length=32)
    # No unit is no key: the app reads a line with a strict schema.
    unit: InvoiceUnit | None = Field(default=None, exclude_if=lambda value: value is None)
    price: str = Field(default="", max_length=32)
    tax: str = Field(default="", max_length=32)
    discount: str = Field(default="", max_length=32)
    classification: Literal["goods", "services"] | None = None
    tax_treatment: Literal["taxable", "exempt"] | None = None


class DeliveryPreparation(Contract):
    to: str = Field(default="", max_length=MAX_EMAIL_LENGTH)
    cc: tuple[str, ...] = Field(default=(), max_length=5)
    message: str = Field(default="", max_length=_INVOICE["message"])

    @model_validator(mode="after")
    def bounded_recipients(self) -> DeliveryPreparation:
        if any(len(value) > MAX_EMAIL_LENGTH for value in self.cc):
            raise ValueError("invoice_recipient_length")
        return self


class InvoiceDraft(Contract):
    customer_id: UUID | None = None
    customer_input: CustomerInput = CustomerInput()
    document_type: Literal["E31", "E32"] = "E32"
    currency: Currency = "DOP"
    issued_on: str = Field(default="", max_length=10)
    due_on: str = Field(default="", max_length=10)
    items: tuple[InvoiceItem, ...] = Field(default=(), max_length=_INVOICE["lines"])
    terms: str = Field(default="", max_length=_INVOICE["terms"])
    instructions: str = Field(default="", max_length=_INVOICE["instructions"])
    notes: str = Field(default="", max_length=_INVOICE["notes"])
    delivery: DeliveryPreparation = DeliveryPreparation()
    payment_type: Literal["cash", "credit", "free"] | None = None
    income_type: IncomeKind | None = None
    tax_inclusion: Literal["excluded", "included"] | None = None

    @model_validator(mode="after")
    def stable_items(self) -> InvoiceDraft:
        if len({item.id for item in self.items}) != len(self.items):
            raise ValueError("invoice_item_identity_duplicate")
        return self


class InvoiceDateInput(Contract):
    issued_on: PastBusinessDate | None
    due_on: DueDate | None


class InvoiceWrite(Contract):
    data: InvoiceDraft
    expected_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def accepted_dates(self) -> InvoiceWrite:
        InvoiceDateInput(issued_on=self.data.issued_on or None, due_on=self.data.due_on or None)
        return self


class InvoicePrepare(Contract):
    expected_version: int = Field(ge=1)


class InvoiceAmounts(Contract):
    subtotal: str
    discount: str
    tax: str
    total: str


class InvoiceLineAmounts(Contract):
    """One line after its discount: before its tax, its tax, and with it."""

    id: str
    net: str
    tax: str
    total: str


class InvoiceDraftAmounts(Contract):
    """The amounts of a draft. A line with no amount yet is not in the list, and
    the last three are empty while a line cannot be sent."""

    amounts: InvoiceAmounts | None
    line_amounts: tuple[InvoiceLineAmounts, ...]
    taxable: str | None
    exempt: str | None
    tax_buckets: tuple[PrintTaxBucket, ...]


class Observation(Contract):
    source: Literal["response", "callback", "poll", "artifact", "unknown", "conflict"]
    provider_id: str | None = Field(
        default=None, max_length=120, pattern=r"^[A-Za-z0-9_-]+$"
    )
    issuer: str | None = Field(default=None, max_length=11)
    number: str | None = Field(default=None, max_length=13)
    processing: Processing = "unreported"
    legal: Legal = "unreported"
    xml: ArtifactState = "unreported"
    pdf: ArtifactState = "unreported"
    code: str | None = Field(default=None, max_length=80, pattern=r"^[A-Za-z0-9_.:-]+$")
    evidence_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    # URLs are private credentials; excluded from public projection.
    xml_url: str | None = Field(default=None, max_length=4096)
    pdf_url: str | None = Field(default=None, max_length=4096)


class FiscalState(Contract):
    submission: Literal["prepared", "contacted", "unknown", "identified"]
    processing: Processing = "unreported"
    legal: Legal = "unreported"
    xml: ArtifactState = "unreported"
    pdf: ArtifactState = "unreported"
    delivery: Literal["not_requested"] = "not_requested"
    reconciliation: Literal[
        "not_needed", "pending", "identity_missing", "exhausted", "conflict"
    ] = "not_needed"
    diagnostics: tuple[str, ...] = ()
    needs_review: bool = False


class FiscalOperation(Contract):
    invoice_id: UUID | None = None
    invoice_revision_id: UUID | None = None
    id: UUID
    business_id: UUID
    case_id: str
    kind: Literal["E31", "E32"]
    number: str
    payload_digest: str
    provider_id: str | None
    state: FiscalState


class InvoiceRow(Contract):
    """What the row of an invoice shows: what the DGII rejected, and otherwise the
    saved draft. Search and the date and currency filters read the same facts."""

    number: str | None
    customer_name: str
    issued_on: str
    due_on: str | None
    total: str | None
    currency: Currency


class ListedInvoice(Contract):
    id: UUID
    business_id: UUID
    version: int
    revision_id: UUID
    stage: Stage
    data: InvoiceDraft
    field_errors: dict[str, str]
    row: InvoiceRow
    amounts: InvoiceAmounts | None
    operation: FiscalOperation | None = None
    issuance: InvoiceAttempt | None = None
    payment_state: Literal["unknown"] = "unknown"
    paid_amount: None = None
    outstanding_amount: None = None
    delivery_state: Literal["not_sent"] = "not_sent"
    created_at: datetime
    updated_at: datetime


class Invoice(ListedInvoice):
    line_amounts: tuple[InvoiceLineAmounts, ...] = ()
    taxable: str | None = None
    exempt: str | None = None
    tax_buckets: tuple[PrintTaxBucket, ...] = ()
    issuance: InvoiceIssuance | None = None


class InvoiceSummary(Contract):
    currency: Currency
    billed: str
    collected: None = None
    outstanding: None = None


class InvoicePage(Contract):
    items: tuple[ListedInvoice, ...]
    total: int
    page: int
    page_size: Literal[25, 50, 100]
    stage_counts: dict[str, int]
    summaries: tuple[InvoiceSummary, ...]


class CustomerPage(Contract):
    items: tuple[ListedCustomer, ...]
    total: int
    page: int
    page_size: Literal[25, 50, 100]
