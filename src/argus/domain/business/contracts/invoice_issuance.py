"""What a person reviews before an invoice is sent, and what came back."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field

from argus.domain.business.contracts.facts import Contract
from argus.domain.business.invoicing.income_types import INCOME_TYPES
from argus.domain.business.invoicing.issuance_policy import SendState
from argus.domain.email_address import MAX_EMAIL_LENGTH

InvoiceKind = Literal["E31", "E32"]
PaymentKind = Literal["cash", "credit"]
IncomeKind = Literal[INCOME_TYPES]  # type: ignore[valid-type]
InvoiceLedgerAction = Literal[
    "invoice_setup_saved",
    "invoice_certificate_saved",
    "invoice_range_added",
    "invoice_sent",
    "invoice_accepted",
]


class InvoiceIssuer(Contract):
    rnc: str = ""
    legal_name: str = ""
    trade_name: str = ""
    branch: str = ""
    address: str = ""
    province_code: str = ""
    municipality_code: str = ""
    province_name: str = ""
    municipality_name: str = ""


class InvoiceBuyer(Contract):
    name: str = ""
    tax_id: str = ""
    address: str = ""


class PrintLine(Contract):
    description: str
    quantity: str
    #: Null for a service, and in a copy from before the units.
    unit: int | None = None
    unit_price: str
    subtotal: str
    discount: str
    net: str
    rate: str
    tax: str
    indicator: int


class PrintTaxBucket(Contract):
    indicator: int
    rate: str
    base: str
    tax: str


class PrintTotals(Contract):
    subtotal: str
    taxable: str
    exempt: str
    discount: str
    tax: str
    total: str


class PrintVerification(Contract):
    qr_url: str
    qr_data_url: str
    security_code: str
    signed_on: str


class InvoiceRepresentation(Contract):
    document_type: InvoiceKind
    currency: Literal["DOP"] = "DOP"
    number: str | None = None
    issued_on: str
    due_on: str | None
    sequence_expires_on: date | None = None
    seller: InvoiceIssuer
    buyer: InvoiceBuyer
    payment_type: PaymentKind
    income_type: IncomeKind
    lines: tuple[PrintLine, ...]
    totals: PrintTotals
    tax_buckets: tuple[PrintTaxBucket, ...] = ()
    verification: PrintVerification | None = None


class InvoiceReview(Contract):
    digest: str
    representation: InvoiceRepresentation


class InvoiceIssue(Contract):
    expected_version: int = Field(ge=1)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class InvoiceAttempt(Contract):
    """The latest attempt to send an invoice, as a list shows it."""

    state: SendState
    number: str
    diagnostic: str | None = None


class AuthorityReason(Contract):
    """The code of a decision and its sentence, as the authority wrote them."""

    code: str
    message: str


class SentTexts(Contract):
    """What the revision that was sent says and its printed copy leaves out."""

    customer_email: str = ""
    notes: str = ""
    terms: str = ""
    instructions: str = ""


class InvoiceIssuance(InvoiceAttempt):
    """The latest attempt, with the printed copy of what was sent."""

    representation: InvoiceRepresentation
    texts: SentTexts
    artifacts_ready: bool = False
    #: Only of a rejection, or of an acceptance with observations.
    authority_reason: AuthorityReason | None = None


class InvoiceSetupWrite(Contract):
    branch: str = Field(default="", max_length=20)


class InvoiceSetupPermissions(Contract):
    configure: bool
    issue: bool


class InvoiceCertificate(Contract):
    expires_on: date


class InvoiceDelivery(Contract):
    email: str = Field(min_length=3, max_length=MAX_EMAIL_LENGTH)
