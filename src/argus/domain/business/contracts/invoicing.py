from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from argus.domain.business.accepted_dates import DueDate, PastBusinessDate
from argus.domain.business.contracts.invoice_issuance import InvoiceIssuance
from argus.domain.business.fiscal_sandbox.contracts import FiscalOperation, Strict

Currency = Literal["DOP", "USD", "EUR"]
MeasurementUnit = Literal[19, 43]


class CustomerInput(Strict):
    name: str = Field(default="", max_length=200)
    email: str = Field(default="", max_length=254)
    tax_id: str = Field(default="", max_length=32)
    address: str = Field(default="", max_length=500)
    phone: str = Field(default="", max_length=40)
    notes: str = Field(default="", max_length=500)


class CustomerWrite(Strict):
    data: CustomerInput
    archived: bool = False
    expected_version: int | None = Field(default=None, ge=1)


class Customer(Strict):
    id: UUID
    business_id: UUID
    version: int
    data: CustomerInput
    archived: bool
    created_at: datetime
    updated_at: datetime


class InvoiceItem(Strict):
    id: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=160)
    quantity: str = Field(default="", max_length=32)
    price: str = Field(default="", max_length=32)
    tax: str = Field(default="", max_length=32)
    discount: str = Field(default="", max_length=32)
    unit_measure: MeasurementUnit | None = None
    classification: Literal["goods", "services"] | None = None
    tax_treatment: Literal["taxable", "exempt"] | None = None


class DeliveryPreparation(Strict):
    to: str = Field(default="", max_length=254)
    cc: tuple[str, ...] = Field(default=(), max_length=5)
    message: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def bounded_recipients(self) -> DeliveryPreparation:
        if any(len(value) > 254 for value in self.cc):
            raise ValueError("invoice_recipient_length")
        return self


class InvoiceDraft(Strict):
    customer_id: UUID | None = None
    customer_input: CustomerInput = CustomerInput()
    document_type: Literal["E31", "E32"] = "E32"
    currency: Currency = "DOP"
    issued_on: str = Field(default="", max_length=10)
    due_on: str = Field(default="", max_length=10)
    items: tuple[InvoiceItem, ...] = Field(default=(), max_length=50)
    terms: str = Field(default="", max_length=500)
    instructions: str = Field(default="", max_length=500)
    notes: str = Field(default="", max_length=500)
    delivery: DeliveryPreparation = DeliveryPreparation()
    payment_type: Literal["cash", "credit", "free"] | None = None
    income_type: Literal[1, 2, 3, 4, 5, 6] | None = None
    tax_inclusion: Literal["excluded", "included"] | None = None

    @model_validator(mode="after")
    def stable_items(self) -> InvoiceDraft:
        if len({item.id for item in self.items}) != len(self.items):
            raise ValueError("invoice_item_identity_duplicate")
        return self


class InvoiceDateInput(Strict):
    issued_on: PastBusinessDate | None
    due_on: DueDate | None


class InvoiceWrite(Strict):
    data: InvoiceDraft
    expected_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def accepted_dates(self) -> InvoiceWrite:
        InvoiceDateInput(
            issued_on=self.data.issued_on or None, due_on=self.data.due_on or None
        )
        return self


class InvoicePrepare(Strict):
    expected_version: int = Field(ge=1)


class InvoiceAmounts(Strict):
    subtotal: str
    discount: str
    tax: str
    total: str


class CalculatedLine(Strict):
    id: str
    quantity: str
    unit_price: str
    subtotal: str
    discount: str
    net: str
    tax: str
    indicator: int
    rate: str
    unit_measure: MeasurementUnit | None


class TaxBucket(Strict):
    indicator: int
    rate: str
    base: str
    tax: str


class InvoiceCalculation(Strict):
    lines: tuple[CalculatedLine, ...]
    tax_buckets: tuple[TaxBucket, ...]
    taxable_subtotal: str
    exempt_subtotal: str
    amounts: InvoiceAmounts


class Invoice(Strict):
    id: UUID
    business_id: UUID
    version: int
    revision_id: UUID
    data: InvoiceDraft
    field_errors: dict[str, str]
    # Why issue is refused while the draft itself stays valid and saved.
    fiscal_blockers: list[Literal["foreign_currency_pending_rate"]] = []
    amounts: InvoiceAmounts | None
    operation: FiscalOperation | None = None
    issuance: InvoiceIssuance | None = None
    payment_state: Literal["unknown"] = "unknown"
    paid_amount: None = None
    outstanding_amount: None = None
    delivery_state: Literal["not_sent"] = "not_sent"
    created_at: datetime
    updated_at: datetime


class InvoiceSummary(Strict):
    currency: Currency
    billed: str
    collected: None = None
    outstanding: None = None


class InvoicePage(Strict):
    items: tuple[Invoice, ...]
    total: int
    page: int
    page_size: Literal[25, 50, 100]
    stage_counts: dict[str, int]
    summaries: tuple[InvoiceSummary, ...]
    query_version: str
    issuance_available: bool


class CustomerPage(Strict):
    items: tuple[Customer, ...]
    total: int
    page: int
    page_size: Literal[25, 50, 100]
