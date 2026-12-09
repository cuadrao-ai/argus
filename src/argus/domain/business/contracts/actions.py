from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from argus.domain.business.accepted_dates import PastBusinessDate
from argus.domain.business.bandeja_group import BandejaReason
from argus.domain.business.document_type import DocumentType

from .authority import ActorProvenance
from .deletion import DocumentCommand
from .dgii import (
    DeclarationSuggestions,
    FiscalReview,
    Money,
    PurchaseReview,
    SalePaymentForm,
    SalePaymentSplit,
)
from .facts import (
    BusinessFactPatch,
    BusinessShare,
    Contract,
    DueOnInput,
    FactField,
    FactInput,
    Funding,
    MontosReview,
)


class ExistingDraft(Contract):
    draft_id: UUID
    version: int = Field(ge=1)


class PlannedDraft(Contract):
    from_action: int = Field(ge=0)


class BoundDraft(Contract):
    draft_id: UUID
    base_version: int = Field(ge=1, strict=True)


DraftReference = ExistingDraft | PlannedDraft | BoundDraft
MAX_TURN_ACTIONS = 8


class ReadContext(Contract):
    action: Literal["business_read_context"] = "business_read_context"


class ProposeActivity(Contract):
    action: Literal["business_propose_activity"] = "business_propose_activity"
    draft: DraftReference | None = None
    facts: BusinessFactPatch
    source_ids: tuple[UUID, ...] = Field(min_length=1)
    answers_question_id: UUID | None = None


class AttachSource(Contract):
    action: Literal["business_attach_source"] = "business_attach_source"
    draft: DraftReference
    source_id: UUID


class ProposeAllocation(Contract):
    action: Literal["business_propose_allocation"] = "business_propose_allocation"
    draft: DraftReference
    funding: FactInput[Funding]
    business_share: FactInput[BusinessShare]
    source_ids: tuple[UUID, ...] = Field(min_length=1)
    answers_question_id: UUID | None = None


class FindRelated(Contract):
    action: Literal["business_find_related"] = "business_find_related"
    draft_id: UUID


class Ask(Contract):
    action: Literal["business_ask"] = "business_ask"
    draft: DraftReference
    field: FactField
    asked_of: Literal["owner", "accountant"]
    prompt: str = Field(min_length=1, max_length=500)


class ExplainStatus(Contract):
    action: Literal["business_explain_status"] = "business_explain_status"
    draft_id: UUID


BusinessAction = Annotated[
    ReadContext
    | ProposeActivity
    | AttachSource
    | ProposeAllocation
    | FindRelated
    | Ask
    | ExplainStatus,
    Field(discriminator="action"),
]


class TurnPlan(Contract):
    schema_version: Literal[1] = 1
    actions: tuple[BusinessAction, ...] = Field(max_length=MAX_TURN_ACTIONS)

    @model_validator(mode="after")
    def earlier_draft_references(self) -> TurnPlan:
        for index, action in enumerate(self.actions):
            draft = getattr(action, "draft", None)
            if isinstance(draft, PlannedDraft):
                if draft.from_action >= index:
                    raise ValueError("draft references must name an earlier action")
                producer = self.actions[draft.from_action]
                if (
                    not isinstance(producer, ProposeActivity)
                    or producer.draft is not None
                ):
                    raise ValueError("draft references must name a draft creation")
        return self

    @model_validator(mode="after")
    def consistent_draft_bindings(self) -> TurnPlan:
        targets: dict[UUID, ExistingDraft | BoundDraft] = {}
        for action in self.actions:
            draft = getattr(action, "draft", None)
            if isinstance(draft, (ExistingDraft, BoundDraft)):
                prior = targets.get(draft.draft_id)
                if prior is not None and (
                    isinstance(prior, BoundDraft) or isinstance(draft, BoundDraft)
                ):
                    if prior != draft:
                        raise ValueError("a plan requires one captured draft binding")
                targets[draft.draft_id] = draft
        return self


class ReviewDraft(Contract):
    version: int = Field(ge=1)
    facts: BusinessFactPatch | None = None
    dgii: FiscalReview | None = None
    #: The 606 fields a person confirms; absent ones stay as they were. Here
    #: and not on the facts patch, which the interpreter fills.
    purchase: PurchaseReview | None = None
    #: The 607 payment split a person writes on a sale; absent buckets stay.
    payment_split: SalePaymentSplit | None = None
    #: The one way a sale was paid. The server puts the whole total in that
    #: bucket of the 607 payment split and clears the others.
    sale_payment_form: SalePaymentForm | None = None
    #: Sets the uploaded document's type.
    document_type: DocumentType | None = None
    #: Sets the due date or takes it back to unknown.
    due_on: DueOnInput | None = None
    montos: MontosReview | None = None

    @model_validator(mode="after")
    def some_review_input(self):
        if (
            self.facts is None
            and self.dgii is None
            and self.purchase is None
            and self.payment_split is None
            and self.sale_payment_form is None
            and self.document_type is None
            and self.due_on is None
            and self.montos is None
        ):
            raise ValueError(
                "supply review facts, a fiscal declaration, 606 fields, a 607"
                " payment split or form, a document type or a due date"
            )
        return self


#: The gaps the person saw and accepts the record over: every one of them, and
#: only those ``bandeja_group.CONFIRMABLE`` lists. Kept on the stored approve
#: command, so the decision is in the action receipt.
AcceptedGaps = Annotated[
    tuple[BandejaReason, ...], Field(default=(), exclude_if=lambda value: not value)
]


class ApproveExpense(Contract):
    version: int = Field(ge=1)
    accept_gaps: AcceptedGaps
    action: Literal["record_expense"]
    #: The dossier's suggestions the person saw filled in. The approval saves
    #: each into its 606 answer, with its source, while that answer is blank.
    suggestions: DeclarationSuggestions | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class ApproveIncome(Contract):
    version: int = Field(ge=1, strict=True)
    accept_gaps: AcceptedGaps
    action: Literal["record_income"]


class ApproveRefund(Contract):
    version: int = Field(ge=1, strict=True)
    accept_gaps: AcceptedGaps
    action: Literal["record_refund"]


ApprovalAction = Literal["record_expense", "record_income", "record_refund"]
#: The approve action each kind of draft takes: what the dossier names as
#: ``approval_action`` and what the approve route's body discriminates on.
APPROVAL_ACTION: dict[str, ApprovalAction] = {
    "expense": "record_expense",
    "income": "record_income",
    "refund": "record_refund",
}


class SettleRemainder(Contract):
    """A person settles the read purchases a recorded draft does not cover."""

    version: int = Field(ge=1)


class SettleRemainderCommand(Contract):
    action: Literal["settle_remainder"] = "settle_remainder"
    draft_id: UUID
    request: SettleRemainder


class MarkPersonal(Contract):
    """The owner or a prepare-holder marks a receipt as personal (no part of
    it is the Business's) or takes the mark back. Reversible, a new revision
    each way."""

    version: int = Field(ge=1)
    personal: bool


class MarkPersonalCommand(Contract):
    action: Literal["mark_personal"] = "mark_personal"
    draft_id: UUID
    request: MarkPersonal


class DecideFiscalInclusion(Contract):
    """A prepare-holder other than the owner answers whether a personal receipt
    that carries a fiscal number goes into the 606."""

    version: int = Field(ge=1)
    include: bool


class DecideFiscalInclusionCommand(Contract):
    action: Literal["decide_606"] = "decide_606"
    draft_id: UUID
    request: DecideFiscalInclusion


DuplicateDecision = Literal["different_purchase", "same_purchase"]


class ResolveDuplicate(Contract):
    version: int = Field(ge=1, strict=True)
    other_draft_id: UUID
    other_version: int = Field(ge=1, strict=True)
    #: ``same_purchase`` deletes the reviewed document as a duplicate and is
    #: the owner's alone, like any delete.
    decision: DuplicateDecision


class ResolveDuplicateCommand(Contract):
    action: Literal["resolve_duplicate"] = "resolve_duplicate"
    draft_id: UUID
    request: ResolveDuplicate


class ReviewCommand(Contract):
    action: Literal["review_draft"] = "review_draft"
    draft_id: UUID
    request: ReviewDraft


class ApprovalCommand(Contract):
    action: Literal["approve_expense"] = "approve_expense"
    draft_id: UUID
    request: ApproveExpense


#: The most of a typed purchase's text a record's supplier line holds.
TYPED_PURCHASE_TEXT_LIMIT = 200


class TypedPurchase(Contract):
    """What a person types for a purchase with no paper. The note's text is its
    supplier or description."""

    amount: Money
    occurred_on: PastBusinessDate


#: The longest note a person writes, typed or on a record, in characters.
NOTE_MAX_LENGTH = 500
#: How many supporting files a record holds at once. An unlinked file does not count.
SUPPORTING_FILE_LIMIT = 3


class CaptureNote(Contract):
    text: str = Field(min_length=1, max_length=NOTE_MAX_LENGTH)
    draft: ExistingDraft | None = None
    #: The type of the new draft this note starts; a review changes it later.
    document_type: DocumentType | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    #: Starts the draft as this purchase, saved sin comprobante, for a person
    #: to review. Nothing else is filled.
    purchase: TypedPurchase | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @field_validator("draft", mode="before")
    @classmethod
    def exact_target_version(cls, value: object) -> object:
        if isinstance(value, dict):
            version = value.get("version")
            if not isinstance(version, int) or isinstance(version, bool):
                raise ValueError("capture target version must be an integer")
        return value

    @model_validator(mode="after")
    def original_text(self) -> CaptureNote:
        if not self.text.strip():
            raise ValueError("capture text must not be blank")
        if "\x00" in self.text:
            raise ValueError("capture text must not contain NUL")
        if self.draft is not None and self.document_type is not None:
            raise ValueError("a document type names a new capture only")
        if self.purchase is not None and (
            self.draft is not None
            or self.document_type == "venta"
            or len(self.text) > TYPED_PURCHASE_TEXT_LIMIT
        ):
            raise ValueError("a typed purchase is a new, short, non-sale capture")
        return self


class CaptureCommand(Contract):
    action: Literal["capture_note"] = "capture_note"
    request: CaptureNote


class IncomeApprovalCommand(Contract):
    action: Literal["approve_income"] = "approve_income"
    draft_id: UUID
    request: ApproveIncome


class RefundApprovalCommand(Contract):
    action: Literal["approve_refund"] = "approve_refund"
    draft_id: UUID
    request: ApproveRefund


class AttachmentPreparationBinding(Contract):
    schema_version: Literal[1] = 1
    binding_id: UUID
    space_id: UUID
    owner_id: UUID
    connection_id: UUID
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    actor: ActorProvenance
    target: ExistingDraft | None
    # Reads of an added part use its custody revision, not an explicit target.
    receipt_part: Literal[True] | None = None
    consent: Literal[True]
    captured_at: AwareDatetime

    @model_serializer(mode="wrap")
    def explicit_target(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, object]:
        payload = handler(self)
        if self.target is None:
            payload["target"] = None
        if self.receipt_part is None:
            payload.pop("receipt_part", None)
        return payload

    @field_validator("target", mode="before")
    @classmethod
    def exact_target_version(cls, value: object) -> object:
        if isinstance(value, dict):
            version = value.get("version")
            if not isinstance(version, int) or isinstance(version, bool):
                raise ValueError("attachment target version must be an integer")
        return value

    @field_validator("consent", mode="before")
    @classmethod
    def affirmative_consent(cls, value: object) -> object:
        if value is not True:
            raise ValueError("attachment preparation requires explicit consent")
        return value

    @model_validator(mode="after")
    def original_preparer(self) -> AttachmentPreparationBinding:
        if self.actor.actor_kind != "extractor":
            raise ValueError("attachment preparation requires extractor provenance")
        if self.receipt_part and self.target is not None:
            raise ValueError("part preparation cannot have an explicit target")
        return self


class PrepareAttachmentCommand(Contract):
    action: Literal["prepare_attachment"] = "prepare_attachment"
    binding: AttachmentPreparationBinding
    batch_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class RebindAttachmentCommand(Contract):
    """The owner moved a receipt's preparation binding from a grant that is
    no longer live to their current one. The ledger row of that move."""

    action: Literal["rebind_attachment"] = "rebind_attachment"
    previous_binding_id: UUID
    previous_grant_id: UUID
    binding: AttachmentPreparationBinding


Command = (
    BusinessAction
    | ReviewCommand
    | ResolveDuplicateCommand
    | ApprovalCommand
    | CaptureCommand
    | IncomeApprovalCommand
    | RefundApprovalCommand
    | PrepareAttachmentCommand
    | SettleRemainderCommand
    | RebindAttachmentCommand
    | MarkPersonalCommand
    | DecideFiscalInclusionCommand
    | DocumentCommand
)


class Applied(Contract):
    outcome: Literal["applied", "replayed"]
    draft_id: UUID | None = None
    version: int | None = Field(default=None, ge=1)
    question_id: UUID | None = None
    activity_id: UUID | None = None
    purge_at: SkipJsonSchema[AwareDatetime | None] = Field(
        default=None, exclude_if=lambda value: value is None
    )


class Refused(Contract):
    outcome: Literal[
        "stale_version",
        "not_found",
        "permission_denied",
        "invalid_input",
        "idempotency_conflict",
    ]
    code: str
    # The approved record a duplicate_comprobante refusal points at.
    existing_record_id: UUID | None = None
    # Every gap a not_listo refusal found between the record and Listos.
    gaps: tuple[str, ...] = ()
    # Read back only: the review flags an approval_confirmation_required
    # refusal stored before an accept named its gaps.
    flags: tuple[str, ...] = ()
    context: dict[str, str] | None = None

    @model_serializer(mode="wrap")
    def omit_absent_record(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, object]:
        payload = handler(self)
        if self.existing_record_id is None:
            payload.pop("existing_record_id", None)
        if self.context is None:
            payload.pop("context", None)
        if not self.gaps:
            payload.pop("gaps", None)
        if not self.flags:
            payload.pop("flags", None)
        return payload


class OutcomeUnknown(Contract):
    outcome: Literal["outcome_unknown"] = "outcome_unknown"
    code: str


ActionOutcome = Annotated[
    Applied | Refused | OutcomeUnknown, Field(discriminator="outcome")
]


def canonical_input_hash(command: Contract) -> str:
    encoded = json.dumps(
        command.model_dump(mode="json", exclude_none=True),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
