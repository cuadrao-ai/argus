from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field

from argus.domain.business.fiscal_sandbox.contracts import Strict
from argus.domain.business.invoicing.issuance_policy import SendState

InvoiceKind = Literal["E31", "E32"]
PaymentKind = Literal["cash", "credit"]
InvoiceLedgerAction = Literal[
    "invoice_setup_saved",
    "invoice_certificate_saved",
    "invoice_range_added",
    "invoice_sent",
    "invoice_accepted",
]


class InvoiceIssuer(Strict):
    rnc: str = ""
    legal_name: str = ""
    trade_name: str = ""
    branch: str = ""
    address: str = ""
    province_code: str = ""
    municipality_code: str = ""
    province_name: str = ""
    municipality_name: str = ""
    logo_url: str | None = None


class InvoiceBuyer(Strict):
    name: str = ""
    tax_id: str = ""
    address: str = ""


class PrintLine(Strict):
    description: str
    quantity: str
    unit_measure: int | None
    unit_price: str
    subtotal: str
    discount: str
    net: str
    rate: str
    tax: str
    indicator: int


class PrintTotals(Strict):
    subtotal: str
    taxable: str
    exempt: str
    discount: str
    tax: str
    total: str


class PrintVerification(Strict):
    qr_url: str
    qr_data_url: str
    security_code: str
    signed_on: str


class PrintTaxBucket(Strict):
    indicator: int
    rate: str
    base: str
    tax: str


class InvoiceRepresentation(Strict):
    document_type: InvoiceKind
    currency: Literal["DOP"] = "DOP"
    number: str | None = None
    issued_on: str
    due_on: str | None
    sequence_expires_on: date | None = None
    seller: InvoiceIssuer
    buyer: InvoiceBuyer
    payment_type: PaymentKind
    income_type: Literal[1, 2, 3, 4, 5, 6]
    lines: tuple[PrintLine, ...]
    totals: PrintTotals
    tax_buckets: tuple[PrintTaxBucket, ...] = ()
    verification: PrintVerification | None = None


class InvoiceReview(Strict):
    digest: str
    representation: InvoiceRepresentation


class InvoiceIssue(Strict):
    expected_version: int = Field(ge=1)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class InvoiceIssuance(Strict):
    state: SendState
    number: str
    diagnostic: str | None = None
    representation: InvoiceRepresentation
    artifacts_ready: bool = False


class InvoiceDefaults(Strict):
    income_type: Literal[1, 2, 3, 4, 5, 6] = 1
    payment_type: PaymentKind = "cash"


class InvoiceSetupWrite(InvoiceDefaults):
    branch: str = Field(default="", max_length=20)


class InvoiceSetupPermissions(Strict):
    configure: bool
    issue: bool


class InvoiceCertificate(Strict):
    expires_on: date


class InvoiceDelivery(Strict):
    email: str = Field(min_length=3, max_length=254)
