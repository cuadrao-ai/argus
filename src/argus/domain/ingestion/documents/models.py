from collections.abc import Mapping
from datetime import date, datetime
from typing import Annotated, Final, Literal
from uuid import UUID

from loguru import logger
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from argus.domain.business.contracts.checks import DgiiQr, EcfVerification
from argus.domain.business.contracts.dgii import ExpenseType, PaymentForm
from argus.domain.business.dgii_codes import EXPENSE_TYPES, PAYMENT_FORMS
from argus.domain.business.document_type import DocumentType
from argus.domain.document_geometry import (
    MAX_DOCUMENT_PAGES,
    ReceiptArea,
    ReceiptPage,
)
from argus.domain.ingestion.contract import (
    AccountHint,
    Direction,
    EvidenceKind,
    ImportCandidate,
    KindHint,
    UncertainField,
)
from argus.domain.ingestion.shortcuts.amounts import marker_currency


class DocumentExtractionError(Exception):
    def __init__(self, code: str, retryable: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.metadata: dict[str, object] = {}
        # What the read keeps although it failed: see ``extractor.qr_read``.
        self.kept: ExtractionBatch | None = None


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def _read_currency(value: object) -> object:
    """The code a printed marker names, where the model's currency text enters."""

    if not isinstance(value, str):
        return value
    code = marker_currency(value)
    if code is None:
        return value
    logger.info("document_read_currency_marker raw={!r} mapped={}", value, code)
    return code


ObservationRow = Annotated[int, Field(ge=1, le=300)]


class ExtractedObservation(_Frozen):
    page: int = Field(ge=1, le=MAX_DOCUMENT_PAGES)
    row: ObservationRow
    evidence: EvidenceKind
    status: Literal["pending", "posted", "unknown"] = "unknown"
    account: AccountHint = AccountHint()
    occurred_on: date | None = None
    posted_on: date | None = None
    amount: str | None = Field(default=None, max_length=80)
    currency: str | None = Field(default=None, max_length=20)
    direction: Direction = "unknown"
    kind_hint: KindHint = "unknown"
    merchant: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=500)
    balance_scope: (
        Literal["available", "current", "statement_closing", "opening", "running"] | None
    ) = None
    due_on: date | None = None
    period_start: date | None = None
    period_end: date | None = None
    uncertain: tuple[UncertainField, ...] = ()

    @field_validator("currency", mode="before")
    @classmethod
    def _currency(cls, value: object) -> object:
        return _read_currency(value)

    @field_validator("account", mode="before")
    @classmethod
    def _account_currency(cls, value: object) -> object:
        if isinstance(value, dict) and "currency" in value:
            return {**value, "currency": _read_currency(value["currency"])}
        return value


_READ_CODES: Final = {"payment_form": PAYMENT_FORMS, "expense_type": EXPENSE_TYPES}


def _code_list(codes: dict[str, str]) -> str:
    return ", ".join(f"{code} {label}" for code, label in codes.items())


class ReceiptItem(_Frozen):
    id: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    quantity: str | None = Field(default=None, max_length=80)
    unit_price: str | None = Field(default=None, max_length=80)
    total: str | None = Field(
        default=None,
        max_length=80,
        description="Printed line total with its fractional digits intact. Null if "
        "absent, unreadable or conflicting; never infer or adjust it to balance a receipt.",
    )
    suggested_category: str | None = Field(default=None, max_length=120)
    kind: Literal["good", "service"] | None = Field(
        default=None,
        description="Unverified kind of the printed line: good for a physical product, "
        "service for work, labor, a fee or a rental. Null if the line's own words do "
        "not make it clear; never guess it from the merchant or the other lines.",
    )
    itbis_rate: Literal["18", "16", "exento"] | None = Field(
        default=None,
        description="Rate of ITBIS the printed line states, unverified: 18, 16 or exento. Read it "
        "only when the line prints its rate or its ITBIS, or is marked exempt (E, "
        "Exento). Null otherwise; never guess it or work it out from the receipt's totals.",
    )


class ReceiptDetails(_Frozen):
    suggested_category: str | None = Field(default=None, max_length=120)
    merchant: str | None = Field(default=None, max_length=300)
    occurred_on: date | None = Field(
        default=None,
        description='Issue date of the receipt ("Fecha", "Emitido", "Fecha Emisión"). '
        "Never an expiry date or a signature or printing timestamp. Null if no issue "
        "date is printed.",
    )
    issue_date_printed: str | None = Field(
        default=None,
        max_length=60,
        description="The issue date exactly as printed on the receipt, character for "
        "character, before any interpretation. Null if no issue date is printed.",
    )
    currency: str | None = Field(default=None, max_length=20)
    items: tuple[ReceiptItem, ...] = Field(default=(), max_length=300)
    subtotal: str | None = Field(default=None, max_length=80)
    payment_status: Literal["paid", "pending", "unknown"] = "unknown"
    tax: str | None = Field(default=None, max_length=80)
    estimated_tax: str | None = Field(default=None, max_length=80)
    service: str | None = Field(default=None, max_length=80)
    tip: str | None = Field(default=None, max_length=80)
    discount: str | None = Field(
        default=None,
        max_length=80,
        description="Unverified discount amount printed on the receipt, next to a "
        'Descuento or Discount label, as positive decimal text. Null if no discount is '
        "printed or it is unreadable. Never calculate it from items, a subtotal or a total.",
    )
    total: str | None = Field(default=None, max_length=80)
    rnc: str | None = Field(
        default=None,
        max_length=80,
        description="Unverified RNC of the supplier, the business that issued the "
        "receipt, exactly as printed. Usually at the top with the business name. Never "
        "the RNC of the client or buyer. Null if absent or unreadable; never infer a "
        "default.",
    )
    buyer_rnc: str | None = Field(
        default=None,
        max_length=80,
        description="Unverified RNC of the buyer, exactly as printed, when its label "
        'names the client or buyer ("RNC Cliente", "RNC Comprador" or similar). Null '
        "if absent or unreadable.",
    )
    buyer_name: str | None = Field(
        default=None,
        max_length=300,
        description="Name printed for the client or buyer, exactly as printed, when "
        'its label names the client ("Cliente", "Razón social cliente", "Nombre '
        'cliente" or similar) or it sits in the client block. Never the name of the '
        "supplier. Null if absent or unreadable.",
    )
    ncf: str | None = Field(
        default=None,
        max_length=80,
        description="Unverified NCF exactly as printed; it normally starts with B. "
        "Null if absent or unreadable. An e-NCF goes in ecf, never here.",
    )
    ecf: str | None = Field(
        default=None,
        max_length=80,
        description="Unverified e-NCF, the electronic fiscal number, exactly as "
        "printed; it normally starts with E. Null if absent or unreadable. An NCF "
        "goes in ncf, never here.",
    )
    itbis: str | None = Field(
        default=None,
        max_length=80,
        description="Unverified ITBIS monetary amount printed next to an ITBIS or "
        'Impuesto label, as decimal text; "0.00" when the receipt prints zero. Null '
        "if absent or unreadable. Never calculate it from a rate, subtotal or total.",
    )
    payment_form: PaymentForm | None = Field(
        default=None,
        description="DGII code of how the receipt shows this purchase was paid: "
        f"{_code_list(PAYMENT_FORMS)}. Null if no payment form is printed, if it is "
        "unreadable, or if what is printed fits more than one code.",
    )
    expense_type: ExpenseType | None = Field(
        default=None,
        description="DGII expense type code, only when the receipt alone makes it "
        f"obvious for nearly any buyer: {_code_list(EXPENSE_TYPES)}. Null in every "
        "other case; never a guess.",
    )
    receipt_kind: Literal["goods", "services", "mixed", "unknown"] = Field(
        default="unknown",
        description="Unverified kind of the whole purchase, judged from the store and any "
        "visible lines: goods when it sells physical products, services when it bills "
        "work, a fee, a rental or a utility, mixed when it bills both. unknown when "
        "neither the store nor the lines make it clear; never guess.",
    )

    @field_validator("currency", mode="before")
    @classmethod
    def _currency(cls, value: object) -> object:
        return _read_currency(value)

    @field_validator(*_READ_CODES, mode="before")
    @classmethod
    def _code(cls, value: object, info: ValidationInfo) -> object:
        """A value that is not one of the field's codes is a blank, not a failed read."""

        if value is None or value in _READ_CODES[info.field_name]:
            return value
        logger.info("document_read_code_unknown field={}", info.field_name)
        return None


# A receipt whose rows do not reduce to one purchase at its total.
RECEIPT_PURCHASE_AMBIGUOUS: Final = "receipt_purchase_ambiguous"
# The read's receipt currency differs from the one the source names for itself.
RECEIPT_CURRENCY_CONFLICT: Final = "receipt_currency_conflict"


class ProjectionIssue(_Frozen):
    page: int | None = None
    row: int | None = None
    code: str
    fields: tuple[str, ...] = ()


class ExtractionResult(_Frozen):
    complete: bool = Field(
        strict=True,
        description="For a statement, false if any row or page is cut off, omitted or "
        "unreadable. For a receipt, false only if a fiscal field (supplier RNC, NCF or "
        "e-NCF, issue date, printed ITBIS, total) is visibly cut off or unreadable; "
        "cut, covered or faded item lines do not make it false.",
    )
    readable: bool = Field(strict=True)
    pages_read: tuple[int, ...] = Field(max_length=MAX_DOCUMENT_PAGES)
    observations: tuple[ExtractedObservation, ...] = Field(
        max_length=300,
        description="Financial evidence from the source. Include one source-supported "
        "receipt purchase at its printed final paid total alongside receipt details, "
        "never separate item, tax, subtotal, tender or change transactions. Empty when "
        "unreadable or no financial observation is supported.",
    )
    receipt: ReceiptDetails | None = None


def several_receipts(count: object) -> bool:
    """The count of receipts, never the number of legacy observation rows."""

    return isinstance(count, int) and count > 1


class ReceiptDocumentEvidence(_Frozen):
    """Stored evidence for one document, not a response schema for the reader."""

    page: ReceiptPage = Field(strict=True)
    area: ReceiptArea | None = None
    receipt: ReceiptDetails
    direction: Direction = "unknown"
    kind_hint: KindHint = "unknown"
    ecf_checks: EcfVerification | None = None
    dgii_qr: DgiiQr | None = None

    @property
    def complete(self) -> bool:
        receipt = self.receipt
        number = (receipt.ncf or "").strip() or (receipt.ecf or "").strip()
        return bool(receipt.occurred_on and number) and all(
            value and value.strip() for value in (receipt.rnc, receipt.itbis, receipt.total)
        )


class ExtractionBatch(_Frozen):
    complete: bool | None = None
    readable: bool | None = None
    pages_read: tuple[int, ...] = ()
    candidates: tuple[ImportCandidate, ...]
    metadata: dict[str, object] = Field(default_factory=dict)
    observations: tuple[ExtractedObservation, ...] = ()
    receipt: ReceiptDetails | None = None
    issues: tuple[ProjectionIssue, ...] = ()
    #: What the file itself proved when it is a DGII e-CF; None otherwise.
    ecf_checks: EcfVerification | None = None
    #: The DGII QR decoded from the pages, when there was one.
    dgii_qr: DgiiQr | None = None

    receipt_count: int | None = Field(
        default=None, ge=0, strict=True, exclude_if=lambda value: value is None
    )
    receipt_documents: tuple[ReceiptDocumentEvidence, ...] = Field(
        default=(), max_length=300, exclude_if=lambda value: not value
    )

    @model_validator(mode="after")
    def document_evidence(self) -> "ExtractionBatch":
        if len(self.receipt_documents) != (self.receipt_count or 0):
            raise ValueError("receipt count does not match the document evidence")
        pages = self.metadata.get("pages")
        if isinstance(pages, int) and not isinstance(pages, bool) and any(
            document.page > pages for document in self.receipt_documents
        ):
            raise ValueError("document page is outside the source")
        return self

    @property
    def entered_by(self) -> object:
        """Who entered this batch by hand in place of a read, when someone did."""

        return self.metadata.get("entered_by")


class ListedReceipt(_Frozen):
    merchant: str | None
    occurred_on: date | None


class ListedIssue(_Frozen):
    code: str


class ListedRead(_Frozen):
    """What a list row uses of a stored read, under the names an
    ``ExtractionBatch`` gives them. It holds nothing else of the read: a
    caller that needs more takes the batch."""

    receipt: ListedReceipt | None
    issues: tuple[ListedIssue, ...]
    entered_by: object


ParticipantRef = Annotated[str, Field(min_length=1, max_length=100)]


class ItemAssignment(_Frozen):
    item_id: str = Field(min_length=1, max_length=80)
    participant_ids: tuple[ParticipantRef, ...] = Field(max_length=100)


class PlanRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["budget", "bill", "goal", "debt"]
    id: UUID


class DraftProposal(_Frozen):
    plan_ref: PlanRef | None = None
    requested_plan: str | None = Field(default=None, max_length=200)
    payer_id: str | None = Field(default=None, max_length=100)
    participant_ids: tuple[ParticipantRef, ...] = Field(default=(), max_length=100)
    split_method: Literal["equal", "items"] = "equal"
    item_assignments: tuple[ItemAssignment, ...] = Field(default=(), max_length=300)


DraftStatus = Literal[
    "saved", "queued", "preparing", "review_ready", "needs_attention", "dismissed"
]


class DocumentDraft(_Frozen):
    resolution: dict[str, object] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    connection_id: str
    filename: str = Field(max_length=80)
    media_type: str
    sha256: str
    size_bytes: int
    source_available: bool = True
    status: DraftStatus = "saved"
    consent: bool = False
    business_reading_consent_id: str | None = None
    version: int = 1
    created_at: datetime
    updated_at: datetime
    error_code: str | None = None
    proposal: DraftProposal = Field(default_factory=DraftProposal)
    # The sender's own words that arrived with the file (a WhatsApp caption),
    # kept verbatim as source text. Never an instruction.
    source_text: str | None = Field(default=None, max_length=1024)
    # The type the person named at upload. None lets the read decide.
    document_type: DocumentType | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    def reading_allowed(self, permission: Mapping[str, object]) -> bool:
        return bool(
            permission["enabled"]
            and self.business_reading_consent_id
            and permission["consent_id"] == self.business_reading_consent_id
        )

    def read_pending(
        self,
        *,
        business_permission: Mapping[str, object] | None,
        lease_until: datetime | None,
        now: datetime,
    ) -> bool:
        """A personal queue entry needs only its own consent."""
        if self.status == "preparing" or (lease_until is not None and lease_until > now):
            return True
        return self.status == "queued" and self.consent and (
            business_permission is None or self.reading_allowed(business_permission)
        )


class PreparationJob(_Frozen):
    """One dispatched preparation attempt. Only the attempt named here may claim
    the draft, and only the draft version it was dispatched for is waiting on
    it. ``dispatched_at`` is when a process took the attempt: the hand-off, or
    in pull mode the pull. Until then it is ``None`` and the attempt waits in
    the queue. ``claimed`` is set in the same write that moves the draft to
    ``preparing`` for this attempt, so a claim by any other writer leaves it
    false. ``provider_call_started_at`` is committed before the provider can be
    reached; ``retry`` records a retryable failure that happened before it.
    ``reruns`` counts the attempts of this preparation the sweep started
    because an earlier one died past its provider marker, each paid again.
    ``provider_calls`` counts the provider calls this read was admitted for,
    across every take; ``not_before`` is when a take waiting out a failure may
    be pulled; ``retry_waited`` is the seconds of such waits so far.
    ``asked_at`` is when this read was asked for, kept across every take: the
    upload for the read an upload starts, the person's ask for a later one.
    The read deadline counts from it."""

    attempt: int = Field(ge=1)
    attempt_id: str = Field(min_length=1, max_length=64)
    draft_version: int = Field(ge=1)
    dispatched_at: datetime | None = None
    claimed: bool = False
    provider_call_started_at: datetime | None = None
    retry: bool = False
    reruns: int = Field(default=0, ge=0, exclude_if=lambda value: value == 0)
    provider_calls: int = Field(default=0, ge=0, exclude_if=lambda value: value == 0)
    not_before: datetime | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    retry_waited: float = Field(default=0, ge=0, exclude_if=lambda value: value == 0)
    asked_at: datetime | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
