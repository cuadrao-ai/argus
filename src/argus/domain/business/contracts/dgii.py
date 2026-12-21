from __future__ import annotations

import re
import string
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

from argus.domain.business.space_name import GivenName

MONEY_PATTERN = r"^(?:0|[1-9]\d{0,8})(?:\.\d{1,2})?$"
Money = Annotated[str, StringConstraints(pattern=MONEY_PATTERN)]
#: The first amount the Money shape cannot hold.
MONEY_LIMIT = Decimal("1000000000")
_CENT = Decimal("0.01")

_ASCII_UPPER = str.maketrans(string.ascii_lowercase, string.ascii_uppercase)
_PRINTED_SEPARATOR = re.compile(r"(?<=[0-9])[-\s]+(?=[0-9])")


def printed_identifier(value: object) -> object:
    """An RNC, cédula or NCF as a person keys it or a read kept it: the
    dashes and spaces printed between its digit groups go, and a to z become
    upper case. Nothing else is folded, so a letter that upper-cases to two
    and a word typed into the field still fail the shape. The one place that
    cleans fiscal input; every reader after it sees digits."""

    if not isinstance(value, str):
        return value
    return _PRINTED_SEPARATOR.sub("", value.strip()).translate(_ASCII_UPPER)


Identifier = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Z0-9]{1,19}$"),
    BeforeValidator(printed_identifier),
]


class FiscalInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rnc: Identifier | None
    ncf: Identifier | None
    itbis: Money | None


class Declaration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id_type: Literal["1", "2", "3"] | None
    modified_ncf: Identifier | None
    selective_tax: Money | None
    other_taxes: Money | None
    legal_tip: Money | None
    itbis: Money | None = Field(default=None, exclude_if=lambda value: value is None)


ExpenseType = Literal["01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11"]
PaymentForm = Literal["01", "02", "03", "04", "05", "06", "07"]
IsrWithholding = Literal["01", "02", "03", "04", "05", "06", "07", "08", "09"]
#: Where a purchase's net goes on the 606: Bienes, Servicios, or both by the
#: receipt's lines.
AmountSide = Literal["goods", "services", "mixed"]
#: The 606 answers the server may suggest.
SuggestedField = Literal[
    "category", "payment_method", "amount_side", "income_type", "sale_payment"
]
#: The suggested answers a declaration saves under their own name. The side
#: is saved as the amounts it gives.
SuggestedAnswer = Literal["category", "payment_method"]
#: Where a suggested 606 answer came from: the last one a person gave for this
#: RNC in this Business, what the receipt shows, or the AI reading's pick.
SuggestionSource = Literal["last_choice", "receipt", "reading"]


class ExpenseTypeSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    value: ExpenseType
    source: SuggestionSource


class PaymentFormSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    value: PaymentForm
    source: SuggestionSource


class AmountSideSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    value: AmountSide
    source: SuggestionSource


class SaleIncomeSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    value: Literal["1", "2", "3", "4", "5", "6"]
    source: SuggestionSource


class SalePaymentSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    value: SalePaymentForm
    source: SuggestionSource


class DeclarationSuggestions(BaseModel):
    """One suggestion per 606 answer a person gives, under the declaration's
    own field name. Null where the server has none or the draft has its own.

    ``amount_side`` is the side Servicios and Bienes follow while linked. A
    person answers it by typing an amount, which holds that side apart."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    category: ExpenseTypeSuggestion | None = None
    payment_method: PaymentFormSuggestion | None = None
    amount_side: AmountSideSuggestion | None = None
    #: Sale suggestions are present only when offered.
    income_type: SaleIncomeSuggestion | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    sale_payment: SalePaymentSuggestion | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class PurchaseDeclaration(Declaration):
    form: Literal["606"]
    id_type: Literal["1", "2"] | None
    category: ExpenseType | None
    #: A prefilled expense type the owner has not confirmed. Export treats it as missing.
    category_suggested: bool = False
    paid_on: date | None
    services_amount: Money | None
    goods_amount: Money | None
    itbis_withheld: Money | None
    itbis_proportionality: Money | None
    itbis_cost: Money | None
    itbis_perceived: Money | None
    income_withholding_type: IsrWithholding | None
    income_withheld: Money | None
    income_perceived: Money | None
    payment_method: PaymentForm | None
    actual_refund: bool = False
    purchase_activity_id: UUID | None = None
    #: The suggestion each answer an approval saved came from. A person's
    #: change to that answer drops its source; nobody writes one by hand, so
    #: a write's own value (null included) is replaced by the stored one.
    suggestion_sources: Annotated[
        dict[SuggestedAnswer, SuggestionSource],
        BeforeValidator(lambda value: {} if value is None else value),
    ] = Field(default_factory=dict, exclude_if=lambda value: not value)


class PurchaseReview(BaseModel):
    """The 606 fields a person confirms, before or after approval: every field
    of PurchaseDeclaration but its form. Absent fields stay as they were. After
    approval actual_refund and purchase_activity_id keep their recorded values."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id_type: Literal["1", "2"] | None = None
    modified_ncf: Identifier | None = None
    selective_tax: Money | None = None
    other_taxes: Money | None = None
    legal_tip: Money | None = None
    itbis: Money | None = None
    category: ExpenseType | None = None
    category_suggested: bool = False
    paid_on: date | None = None
    services_amount: Money | None = None
    goods_amount: Money | None = None
    itbis_withheld: Money | None = None
    itbis_proportionality: Money | None = None
    itbis_cost: Money | None = None
    itbis_perceived: Money | None = None
    income_withholding_type: IsrWithholding | None = None
    income_withheld: Money | None = None
    income_perceived: Money | None = None
    payment_method: PaymentForm | None = None
    actual_refund: bool = False
    purchase_activity_id: UUID | None = None


class SalePaymentSplit(BaseModel):
    """The 607 payment split a person writes on a sale, before or after
    approval. Absent fields stay as they were."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cash: Money | None = None
    bank: Money | None = None
    card: Money | None = None
    credit: Money | None = None
    gift: Money | None = None
    barter: Money | None = None
    other_payment: Money | None = None


#: The ways a sale is paid: the buckets of its split, by name.
SalePaymentForm = Literal[tuple(SalePaymentSplit.model_fields)]  # type: ignore[valid-type]


class SalePayment(BaseModel):
    """How a sale was paid, as one pick: the one bucket of its split that
    holds the sale's whole total, null with no split, one across several or
    one bucket that is not the total, and the forms a person may pick."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    form: SalePaymentForm | None
    options: tuple[SalePaymentForm, ...]


class SalesDeclaration(Declaration):
    form: Literal["607"]
    income_type: Literal["1", "2", "3", "4", "5", "6"] | None
    withheld_on: date | None
    billed_amount: Money | None
    itbis_withheld_by_third_parties: Money | None
    itbis_perceived: Money | None
    income_withheld_by_third_parties: Money | None
    income_perceived: Money | None
    cash: Money | None
    bank: Money | None
    card: Money | None
    credit: Money | None
    gift: Money | None
    barter: Money | None
    other_payment: Money | None

    @field_validator("income_type", mode="before")
    @classmethod
    def numeric_income_code(cls, value):
        return (
            value[1:]
            if isinstance(value, str) and value in {"01", "02", "03", "04", "05", "06"}
            else value
        )


DgiiDeclaration = Annotated[
    PurchaseDeclaration | SalesDeclaration, Field(discriminator="form")
]


class FiscalReview(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fiscal: FiscalInput
    declaration: DgiiDeclaration


class TaxId(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    type: Literal["rnc", "cedula"]
    value: str


class LegalName(BaseModel):
    """The Business's razón social, as a person who manages it confirmed it
    against the registry row for the stored tax id."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    value: str
    confirmed_at: datetime


class FiscalProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: GivenName
    tax_id: TaxId | None
    legal_name: LegalName | None
    can_edit: bool


class FiscalProfileSaved(FiscalProfile):
    """The profile after a save, and how many open drafts that save moved to
    Ventas. Only the save that stores the first tax id moves any."""

    retyped_drafts: int = Field(ge=0)


class RegistryRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    rnc: str
    name: str
    trade_name: str | None
    #: The registry's own status text, as published.
    status: str
    file_date: date | None


class RegistryAnswer(BaseModel):
    """What the registry says of one tax id: the same verification words a
    counterparty's RNC gets."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    tax_id: TaxId
    verification: Literal["verificado", "no_activo", "sin_verificar"]
    record: RegistryRecord | None
    checked_at: datetime


class FiscalField(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    label: str
    kind: Literal["select", "date", "text", "money"]
    options: tuple[str, ...]
    #: The label of each option that has one, by code; empty for a field
    #: whose codes carry no label.
    labels: dict[str, str] = Field(default_factory=dict)


def decimal_money(value: str) -> Decimal:
    return Decimal(value)


def to_cents(
    value: Decimal, *, digits: int = 2, rounding: str = ROUND_HALF_UP
) -> Decimal:
    """Round half up by default. Month close uses each currency's minor unit."""

    unit = _CENT if digits == 2 else Decimal(1).scaleb(-digits)
    if value.same_quantum(unit):
        return value
    # A read can exceed the default precision. Allow a carry before checking limits.
    with localcontext() as context:
        context.prec = max(context.prec, value.adjusted() + digits + 2)
        return value.quantize(unit, rounding=rounding)


def money_text(value: Decimal) -> str:
    return format(to_cents(value), "f")


def date_cell(value: date) -> str:
    """A date as a 606 or 607 cell, ``YYYYMMDD``. The one place a date becomes
    DGII text: ``strftime`` leaves a year below 1000 unpadded on Linux."""

    return f"{value.year:04d}{value.month:02d}{value.day:02d}"


def cell_date(text: str) -> date | None:
    """The date ``date_cell`` wrote, or None for an empty cell."""

    return date(int(text[:4]), int(text[4:6]), int(text[6:])) if text else None


def period_text(value: date) -> str:
    """The month a date is filed in, ``YYYYMM``."""

    return date_cell(value)[:6]


def printed_date(value: date) -> str:
    """A date as a person reads it, ``DD/MM/YYYY``."""

    return f"{value.day:02d}/{value.month:02d}/{value.year:04d}"


def amount_or_zero(value: str | None) -> Decimal:
    return Decimal("0" if value is None else value)


class PurchaseCalculated(BaseModel):
    """The two amounts the 606 calculates and no person enters, as its line
    writes them. ``itbis_advance`` is null while the purchase has no ITBIS:
    the export writes no line for it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    billed_amount: str
    itbis_advance: str | None
