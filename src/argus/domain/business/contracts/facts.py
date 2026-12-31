from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Generic, Literal, TypeVar
from uuid import UUID

from loguru import logger
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StringConstraints,
    model_serializer,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema
from typing_extensions import TypeAliasType

from argus.domain.business.accepted_dates import DueDate, PastBusinessDate
from argus.domain.business.contracts.checks import DgiiQr, EcfVerification
from argus.domain.business.contracts.dgii import DgiiDeclaration
from argus.domain.business.document_type import DocumentType

T = TypeVar("T")


def _canonical_amount(value: str) -> str:
    return value.rstrip("0").rstrip(".") if "." in value else value


MAX_AMOUNT_LENGTH = 40
Amount = Annotated[
    str,
    StringConstraints(
        pattern=r"^(?:0|[1-9]\d*)(?:\.\d+)?$", max_length=MAX_AMOUNT_LENGTH
    ),
    AfterValidator(_canonical_amount),
]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]


def rnc_has_number(value: str) -> bool:
    return any(character in "123456789" for character in value)


def _some_nonzero_digit(value: str) -> str:
    if not rnc_has_number(value):
        raise ValueError("an RNC has a nonzero digit")
    return value


#: A taxpayer number as a receipt or a person gives it. One with no nonzero
#: digit (000000000, 000-00000-0) is no number: a person who types it is
#: refused, and a machine read of it holds no RNC.
Rnc = TypeAliasType("Rnc", Annotated[str, AfterValidator(_some_nonzero_digit)])
#: Origins of a value read or decoded by a machine rather than given by a person.
MACHINE_ORIGINS = frozenset({"extracted", "qr_decoded", "matched"})
FactOrigin = Literal[
    "extracted", "qr_decoded", "owner_stated", "member_set", "matched", "default"
]
ActivityKind = Literal[
    "expense",
    "income",
    "transfer",
    "refund",
    "owner_contribution",
    "owner_withdrawal",
    "credit_purchase",
    "payable_payment",
    "loan_received",
    "loan_payment",
]
FactField = Literal[
    "kind",
    "amount",
    "currency",
    "occurred_on",
    "counterparty",
    "funding",
    "business_share",
    "receipt_state",
    "category_id",
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class NetAmount(Contract):
    amount: str | None
    source: Literal["read", "calculated", "edited"] | None
    #: The amount the server calculates from the total and its parts, whatever
    #: ``source`` is: what a read or edited Subtotal goes back to.
    calculated: str | None = None


class InheritedValue(Contract):
    #: What the field follows. ``receipt_lines`` is the receipt's own lines by
    #: kind, and ``net_amount_remainder`` the net less the amount a person
    #: typed on the paired side.
    field: Literal[
        "net_amount",
        "itbis",
        "legal_tip",
        "occurred_on",
        "rnc",
        "original_ncf",
        "receipt_lines",
        "net_amount_remainder",
    ]
    value: str | None
    inherited: bool
    #: The other fields that follow or leave their source together with this one.
    paired_with: tuple[str, ...]


class Known(Contract, Generic[T]):
    state: Literal["known"] = "known"
    value: T
    origin: FactOrigin
    verified: bool = False
    source_ids: tuple[UUID, ...]

    @model_validator(mode="after")
    def provenance(self) -> Known[T]:
        if self.origin == "default":
            if self.verified or self.source_ids:
                raise ValueError("default facts are unverified and have no source")
        elif not self.source_ids:
            raise ValueError("known facts require a source")
        return self


class Unknown(Contract):
    state: Literal["unknown"] = "unknown"
    value: None = None
    origin: Literal["extracted", "owner_stated", "member_set", "matched"] | None = None
    verified: Literal[False] = False
    source_ids: tuple[UUID, ...] = ()


class OwnerDoesNotKnow(Contract):
    state: Literal["owner_does_not_know"] = "owner_does_not_know"
    value: None = None
    origin: Literal["owner_stated", "member_set"]
    verified: Literal[False] = False
    source_ids: tuple[UUID, ...] = Field(min_length=1)


Fact = TypeAliasType(
    "Fact",
    Annotated[Known[T] | Unknown | OwnerDoesNotKnow, Field(discriminator="state")],
    type_params=(T,),
)


class BusinessAccountFunding(Contract):
    kind: Literal["business_account"] = "business_account"
    account_id: UUID


class OwnerFunding(Contract):
    kind: Literal["owner_funds"] = "owner_funds"


Funding = Annotated[BusinessAccountFunding | OwnerFunding, Field(discriminator="kind")]


class WholeBusinessShare(Contract):
    kind: Literal["all", "none"]


class PartialBusinessShare(Contract):
    kind: Literal["partial"] = "partial"
    amount: Amount


BusinessShare = Annotated[
    WholeBusinessShare | PartialBusinessShare, Field(discriminator="kind")
]
ReceiptState = Literal["fiscal_receipt", "informal_receipt", "no_receipt"]


class FiscalFacts(Contract):
    rnc: Fact[Rnc] = Unknown()
    ncf: Fact[str] = Unknown()
    ecf: Fact[str] = Unknown()
    itbis: Fact[Amount] = Unknown()
    # The accountant's answer to "¿Incluir en 606?" for a personal receipt that
    # carries a fiscal number; never the app's and never the model's.
    include_606: Fact[bool] = Unknown()

    @model_validator(mode="before")
    @classmethod
    def machine_read_without_rnc(cls, data: Any) -> Any:
        """A machine read whose RNC has no nonzero digit, new or already
        saved, holds no RNC: the fact is unknown and keeps its sources. A
        person's all-zero RNC is not rewritten and fails the Rnc type."""

        if not isinstance(data, dict) or not isinstance(data.get("rnc"), dict):
            return data
        rnc = data["rnc"]
        value = rnc.get("value")
        if (
            rnc.get("state") != "known"
            or rnc.get("origin") not in MACHINE_ORIGINS
            or not isinstance(value, str)
            or rnc_has_number(value)
        ):
            return data
        logger.info("business_rnc_without_number origin={}", rnc.get("origin"))
        origin = rnc["origin"] if rnc["origin"] != "qr_decoded" else None
        return {
            **data,
            "rnc": {
                "state": "unknown",
                "value": None,
                "origin": origin,
                "verified": False,
                "source_ids": rnc.get("source_ids", ()),
            },
        }

    @model_validator(mode="after")
    def no_fiscal_defaults(self) -> FiscalFacts:
        for name in type(self).model_fields:
            fact = getattr(self, name)
            if fact.origin == "default":
                raise ValueError("fiscal facts cannot default")
        return self


#: Facts only a person reviews.
HUMAN_AMOUNT_FIELDS = ("net_amount", "legal_tip", "discount")
#: Facts no model reads: the dossier and the read context both drop them on
#: the way to a model.
UNMEASURED_FACTS = (*HUMAN_AMOUNT_FIELDS, "lines")


class ReceiptLine(Contract):
    """One printed line of a receipt, as the read left it."""

    kind: Literal["good", "service"]
    #: The printed line total.
    amount: Amount
    #: The ITBIS rate printed on the line; None when the receipt states none.
    itbis_rate: Literal["18", "16", "exento"] | None = None


class BusinessFacts(Contract):
    kind: Fact[ActivityKind] = Unknown()
    amount: Fact[Amount] = Unknown()
    net_amount: Fact[Amount] = Unknown()
    legal_tip: Fact[Amount] = Unknown()
    discount: Fact[Amount] = Unknown()
    #: The lines of a read that printed both goods and services, each with its
    #: kind and amount: what splits a receipt read as mixed. Unknown for any
    #: other receipt.
    lines: Fact[tuple[ReceiptLine, ...]] = Unknown()
    currency: Fact[Currency] = Unknown()
    occurred_on: Fact[date] = Unknown()
    counterparty: Fact[str] = Unknown()
    funding: Fact[Funding] = Unknown()
    business_share: Fact[BusinessShare] = Unknown()
    receipt_state: Fact[ReceiptState] = Unknown()
    category_id: Fact[str] = Unknown()
    fiscal: FiscalFacts | None = None

    @model_validator(mode="after")
    def currency_only_default(self) -> BusinessFacts:
        for name in type(self).model_fields:
            if name == "fiscal":
                continue
            fact = getattr(self, name)
            if fact.origin == "default" and (name != "currency" or fact.value != "DOP"):
                raise ValueError("only DOP currency may default")
        return self


class ReadPurchase(Contract):
    """One purchase a document read showed, kept as evidence on the draft when
    the read found more than one, or none it could settle."""

    index: int = Field(ge=1)
    amount: str | None = None
    currency: str | None = None
    occurred_on: date | None = None
    merchant: str | None = None
    kind_hint: str | None = None


class BusinessResolution(Contract):
    schema_version: Literal[1] = 1
    document_type: DocumentType = "recibo"
    #: The read set the type because the upload named none; false once a person sets it.
    document_type_detected: bool = Field(
        default=False, exclude_if=lambda value: value is False
    )
    facts: BusinessFacts
    dgii: DgiiDeclaration | None = None
    #: The server worked out the 606 services or goods amount from the Tipo de
    #: gasto, so it follows the total. False once a person types one.
    amount_derived: bool = Field(default=False, exclude_if=lambda value: value is False)
    fiscal_overrides: tuple[str, ...] | None = None
    #: Empty for a single clean read. Several entries mean the read showed
    #: several purchases; the facts above hold only what they all share.
    read_purchases: tuple[ReadPurchase, ...] = ()
    #: The receipt total the read showed when it could not settle on one purchase.
    read_total: str | None = None
    #: What the e-CF file proved when the draft came from one; kept on later revisions.
    ecf_checks: EcfVerification | None = None
    #: The DGII QR the receipt carried, kept with the draft for the person to open.
    dgii_qr: DgiiQr | None = None
    #: One NCF due notice is one expense. Unpaid it is marked payable. Paid,
    #: the same record takes the paid mark. A later read does not open another.
    bill_mark: Literal["Factura por pagar", "Factura pagada"] | None = None
    #: A person settled the read purchases this draft does not record.
    remainder_settled: bool = False
    #: The due date a person set in review. None is unknown: never read from
    #: the document and never defaulted.
    due_on: date | None = Field(default=None, exclude_if=lambda value: value is None)

    def unrecorded_purchases(self) -> int:
        """Read purchases this draft's amount does not account for. One read
        purchase with the draft's amount is the one this draft records; the
        count is 0 once a person settled the rest."""

        if self.remainder_settled:
            return 0
        remaining = list(self.read_purchases)
        amount = self.facts.amount
        if isinstance(amount, Known):
            recorded = _decimal(amount.value)
            for purchase in remaining:
                if recorded is not None and _decimal(purchase.amount) == recorded:
                    remaining.remove(purchase)
                    break
        return len(remaining)


def _decimal(value: str | None) -> Decimal | None:
    try:
        return None if value is None else Decimal(value)
    except InvalidOperation:
        return None


class KnownInput(Contract, Generic[T]):
    state: Literal["known"] = "known"
    value: T


class UncertainInput(Contract):
    state: Literal["unknown", "owner_does_not_know"]
    value: None = None


FactInput = TypeAliasType(
    "FactInput",
    Annotated[KnownInput[T] | UncertainInput, Field(discriminator="state")],
    type_params=(T,),
)


class UnknownInput(Contract):
    state: Literal["unknown"]
    value: None = None


#: A due date a person states, or takes back to unknown.
DueOnInput = Annotated[KnownInput[DueDate] | UnknownInput, Field(discriminator="state")]


class MontosReview(Contract):
    net_amount: FactInput[Amount] | None = None
    legal_tip: FactInput[Amount] | None = None
    discount: FactInput[Amount] | None = None
    override_inherited: tuple[str, ...] = ()
    restore_inherited: tuple[str, ...] = ()

    @model_validator(mode="after")
    def has_change(self) -> MontosReview:
        if all(getattr(self, name) is None for name in HUMAN_AMOUNT_FIELDS) and not (
            self.override_inherited or self.restore_inherited
        ):
            raise ValueError("supply an amount or an inheritance change")
        if set(self.override_inherited) & set(self.restore_inherited):
            raise ValueError("a field cannot be overridden and restored together")
        return self


def _patch_json_schema(schema: dict[str, Any]) -> None:
    schema["minProperties"] = 1
    for field in schema["properties"].values():
        field.pop("default", None)


class BusinessFactPatch(Contract):
    model_config = ConfigDict(json_schema_extra=_patch_json_schema)

    kind: FactInput[ActivityKind] | SkipJsonSchema[None] = None
    amount: FactInput[Amount] | SkipJsonSchema[None] = None
    currency: FactInput[Currency] | SkipJsonSchema[None] = None
    occurred_on: FactInput[PastBusinessDate] | SkipJsonSchema[None] = None
    counterparty: FactInput[str] | SkipJsonSchema[None] = None
    funding: FactInput[Funding] | SkipJsonSchema[None] = None
    business_share: FactInput[BusinessShare] | SkipJsonSchema[None] = None
    receipt_state: FactInput[ReceiptState] | SkipJsonSchema[None] = None
    category_id: FactInput[str] | SkipJsonSchema[None] = None

    @model_serializer(mode="wrap")
    def serialize_patch(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, object]:
        return {name: value for name, value in handler(self).items() if value is not None}

    @model_validator(mode="after")
    def explicit_fact_states(self) -> BusinessFactPatch:
        if not self.model_fields_set:
            raise ValueError("supply at least one fact")
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("use an explicit unknown state instead of null")
        return self


def legacy_projection(facts: BusinessFacts) -> dict[str, object]:
    names = {
        "kind": "kind",
        "amount": "amount",
        "currency": "currency",
        "occurred_on": "occurred_on",
        "counterparty": "note",
        "category_id": "category_id",
    }
    values = facts.model_dump(mode="json")
    projected = {target: values[source]["value"] for source, target in names.items()}
    projected["direction"] = {"expense": "outflow", "income": "inflow"}.get(
        values["kind"]["value"]
    )
    funding = facts.funding
    projected["account_id"] = (
        str(funding.value.account_id)
        if isinstance(funding, Known)
        and isinstance(funding.value, BusinessAccountFunding)
        else None
    )
    return projected


FiscalValue = Literal["ncf", "ecf"]


def fiscal_value(facts: BusinessFacts) -> FiscalValue | None:
    """Whether the receipt carries a fiscal number today: an NCF or an e-CF the
    draft knows, of any origin. The e-CF check state comes later."""

    if facts.fiscal is None:
        return None
    return fiscal_number_field(ncf=facts.fiscal.ncf.value, ecf=facts.fiscal.ecf.value)


def fiscal_number_field(*, ncf: str | None, ecf: str | None) -> FiscalValue | None:
    """The stored number's field, from its values. Only Known facts have a value."""
    if ecf is not None:
        return "ecf"
    if ncf is not None:
        return "ncf"
    return None


def read_fills(fact: Mapping[str, Any]) -> bool:
    """Whether a later read of the document puts its value in this fact's
    place: an unknown no person and no match settled, or the defaulted currency."""

    if fact["state"] == "unknown":
        return fact.get("origin") not in {"owner_stated", "member_set", "matched"}
    return (
        fact.get("origin") == "default"
        and fact.get("value") == "DOP"
        and not fact.get("source_ids")
    )


def is_personal(facts: BusinessFacts) -> bool:
    """Marked by a person as no part of the Business: business_share is none
    and the owner or a prepare-holder stated it. A none of any other origin (a
    model's reading, a match, a default) is not a mark and excludes nothing."""

    share = facts.business_share
    return personal_share(
        share.value.kind if isinstance(share, Known) else None, share.origin
    )


def personal_share(kind: str | None, origin: str | None) -> bool:
    return kind == "none" and origin in ("owner_stated", "member_set")


#: Receipt states that say the record has no comprobante fiscal.
NO_COMPROBANTE = frozenset({"informal_receipt", "no_receipt"})


def is_sin_comprobante(facts: BusinessFacts) -> bool:
    """Stated to have no comprobante fiscal, and no fiscal number on the draft.

    The receipt state is the person's answer, never inferred from a missing
    number. A draft that carries an NCF or an e-CF has a comprobante whatever
    the state says.
    """

    state = facts.receipt_state
    return (
        isinstance(state, Known)
        and state.value in NO_COMPROBANTE
        and fiscal_value(facts) is None
    )


def fiscal_question_applies(facts: BusinessFacts) -> bool:
    """Whether "¿Incluir en 606?" is a question on this record: a personal
    receipt that carries a fiscal number. The 606 is the purchases report, so
    a sale never gets the question. The answer and the dossier's
    ``fiscal_inclusion_available`` both start here."""

    return fiscal_question_for(is_personal(facts), fiscal_value(facts), facts.kind.value)


def fiscal_question_for(
    personal: bool, fiscal: FiscalValue | None, kind: str | None
) -> bool:
    return personal and fiscal is not None and kind != "income"


def fiscal_inclusion(facts: BusinessFacts) -> bool | None:
    """The accountant's 606 answer when one applies, else None."""

    return include_606_for(
        is_personal(facts), fiscal_value(facts), facts.kind.value,
        facts.fiscal.include_606.value if facts.fiscal is not None else None,
    )


def include_606_for(
    personal: bool, fiscal: FiscalValue | None, kind: str | None, answer: bool | None
) -> bool | None:
    return answer if fiscal_question_for(personal, fiscal, kind) else None


def personal_mark_admits(
    personal: bool, include_606: bool | None, *, sale: bool = False
) -> bool:
    """Whether a record counts for the Business: not marked Personal, or a
    personal purchase the accountant answered "¿Incluir en 606?" yes. The
    606 is the purchases report, so the answer never admits a personal sale.
    Month close, the DGII summary, Registros totals and the export handoff all
    decide here."""

    return not personal or (not sale and include_606 is True)
