from __future__ import annotations

import json
from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field, model_validator

from argus.domain.business.bandeja_group import (
    BandejaGroupName,
    BandejaLabel,
    BandejaReason,
)
from argus.domain.business.contracts.deletion import DeletedDocument
from argus.domain.business.document_type import DocumentType, SideProblem
from argus.domain.business.fiscal_identity import NoteKind
from argus.domain.business.receipt_preview import ReceiptPreview
from argus.domain.business.rnc_registry import RncRegistryStatus
from argus.domain.business.space_name import GivenName
from argus.domain.document_geometry import ReceiptArea, ReceiptPage

from .actions import SUPPORTING_FILE_LIMIT, ApprovalAction, DuplicateDecision
from .authority import ActorView, Capability, PersonName, SentBy
from .checks import DgiiQr, EcfVerification
from .dgii import (
    DeclarationSuggestions,
    DgiiDeclaration,
    FiscalField,
    PurchaseCalculated,
    SalePayment,
)
from .facts import (
    UNMEASURED_FACTS,
    BusinessFacts,
    Contract,
    FactField,
    InheritedValue,
    NetAmount,
    ReadPurchase,
)
from .parts import PartChange


class MessageSource(Contract):
    id: UUID
    kind: Literal["message", "agent_proposal"]
    channel: Literal["web", "whatsapp"]
    received_at: datetime
    text: str = Field(min_length=1, max_length=20000)


class WebActionSource(Contract):
    id: UUID
    kind: Literal["web_action"] = "web_action"
    channel: Literal["web"] = "web"
    received_at: datetime
    text: str = Field(min_length=1, max_length=20000)


def web_action_text(command: dict[str, Any]) -> str:
    """The canonical text a web action source records for its command."""
    return json.dumps(command, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class AttachmentSource(ReceiptPreview, Contract):
    id: UUID
    kind: Literal["attachment"] = "attachment"
    #: The upload channel resolved from the stored intake history.
    channel: Literal["web", "whatsapp", "email"]
    received_at: datetime
    connection_id: UUID
    filename: str | None
    media_type: str
    email_delivery_ids: tuple[str, ...] = ()


SourceEvidence = Annotated[
    MessageSource | WebActionSource | AttachmentSource, Field(discriminator="kind")
]
QuestionState = Literal[
    "open", "answered", "owner_does_not_know", "waiting_for_window", "withdrawn"
]


class ReviewQuestion(Contract):
    id: UUID
    draft_id: UUID
    field: FactField
    asked_of: Literal["owner", "accountant"]
    channel: Literal["whatsapp", "web"]
    state: QuestionState
    prompt: str = Field(min_length=1, max_length=500)
    allowed_answers: tuple[Literal["known", "owner_does_not_know"], ...] = Field(
        min_length=1
    )
    answer_source_id: UUID | None = None
    created_at: datetime

    @model_validator(mode="after")
    def answer_provenance(self) -> ReviewQuestion:
        if (
            self.state in {"answered", "owner_does_not_know"}
            and self.answer_source_id is None
        ):
            raise ValueError("answered questions require their answer source")
        if self.state == "owner_does_not_know" and self.asked_of != "accountant":
            raise ValueError("owner uncertainty moves the question to the accountant")
        return self


# Why a revision no person and no read made exists, as
# business_draft_revisions.reason stores it.
RevisionReason = Literal["business_rnc_set"]
SupportingChange = Literal["appended", "unlinked", "restored"]


class DuplicateRevision(Contract):
    """The revision a person's duplicate decision wrote, read from the command
    its web action source recorded; the other document as it reads now."""

    decision: Literal["different_purchase"]
    other_draft_id: UUID
    other_counterparty: str | None = None
    other_filename: str | None = None


class DraftRevision(Contract):
    draft_id: UUID
    version: int = Field(ge=1)
    actor: ActorView
    before: BusinessFacts | None
    after: BusinessFacts
    source_ids: tuple[UUID, ...]
    turn_key: str | None = None
    created_at: datetime
    before_dgii: DgiiDeclaration | None = None
    after_dgii: DgiiDeclaration | None = None
    before_current_note: str | None = None
    after_current_note: str | None = None
    before_due_on: date | None = None
    after_due_on: date | None = None
    before_document_type: DocumentType | None = None
    after_document_type: DocumentType | None = None
    reason: RevisionReason | None = None
    duplicate: DuplicateRevision | None = None
    part_change: PartChange | None = None
    part_other_filename: str | None = None
    #: What the revision did to the one supporting file in ``source_ids``, and
    #: the file's name then. The name stays after the file's bytes are erased.
    supporting_change: SupportingChange | None = None
    supporting_filename: str | None = None
    reviewed_fact_fields: tuple[str, ...] | None = None
    reviewed_declaration_fields: tuple[str, ...] | None = None
    inherited_declaration_fields: tuple[Literal["services_amount", "goods_amount"], ...] = ()
    before_net_amount: NetAmount | None = None
    after_net_amount: NetAmount | None = None
    #: An approval wrote this revision. It saves the declaration the review
    #: showed, the answers the app filled in included, so it holds no edit of
    #: the person's: history shows the approval in its place.
    approval: bool = False

    @model_validator(mode="after")
    def historical_subtotals(self) -> DraftRevision:
        from argus.domain.business.purchase_review import net_amount

        object.__setattr__(self, "before_net_amount", net_amount(self.before, self.before_dgii) if self.before is not None else None)
        object.__setattr__(self, "after_net_amount", net_amount(self.after, self.after_dgii))
        return self


class Blocker(Contract):
    code: str
    field: FactField | None = None
    min_date: str | None = Field(default=None, exclude_if=lambda value: value is None)
    today: str | None = Field(default=None, exclude_if=lambda value: value is None)


class ReviewFlag(Contract):
    """A read value to check again. Each is a Listos gap an accept names to go
    over it; the 606 export still refuses the ``confirm`` ones."""

    code: Literal[
        "rnc_check_digit",
        "ncf_malformed",
        "ncf_type_differs",
        "itbis_high",
        "amounts_mismatch",
    ]
    field: Literal["rnc", "ncf", "itbis", "amount"]
    confirm: bool
    difference: str | None = Field(default=None, exclude_if=lambda value: value is None)
    computed_sum: str | None = Field(default=None, exclude_if=lambda value: value is None)
    includes_extra_charges: bool | None = Field(default=None, exclude_if=lambda value: value is None)


class AmountsCheck(Contract):
    """Whether the Total is the Subtotal plus its taxes and tip. ``difference``
    is what the Total leaves over, and is set on ``difference`` alone."""

    state: Literal["adds_up", "difference", "unchecked"]
    difference: str | None = None

    @model_validator(mode="after")
    def difference_goes_with_its_state(self) -> AmountsCheck:
        if (self.state == "difference") != (self.difference is not None):
            raise ValueError("difference is set exactly on a difference")
        return self


class RecordedApproval(Contract):
    status: Literal["recorded"] = "recorded"
    activity_id: UUID
    reviewed_version: int = Field(ge=1)
    #: The facts revision the person approved: the latest history version at or
    #: below reviewed_version, which also counts approvals and settlements.
    approved_revision: int = Field(ge=1)
    approved_at: datetime
    actor: ActorView


class UnsettledApproval(Contract):
    status: Literal["outcome_unknown", "failed"]
    code: str
    reviewed_version: int = Field(ge=1)


ApprovalResult = Annotated[
    RecordedApproval | UnsettledApproval, Field(discriminator="status")
]


class AccountChoice(Contract):
    id: UUID
    nickname: str | None
    type: str
    currency: str


class RecordContext(Contract):
    space_id: UUID
    space_name: GivenName
    accounts: tuple[AccountChoice, ...]
    capabilities: frozenset[Capability]


class RefundCandidate(Contract):
    """An approved purchase a credit note may refund; ``id`` is the activity
    the declaration's ``purchase_activity_id`` names."""

    id: str
    merchant: str | None
    occurred_on: date
    amount: str
    currency: str


class ComparedFile(ReceiptPreview, Contract):
    connection_id: UUID
    filename: str | None
    media_type: str
    #: Where and when the file arrived, as ``AttachmentSource`` says it: the
    #: stored row says ``web``; the API boundary sets ``whatsapp`` and ``email``.
    channel: Literal["web", "whatsapp", "email"]
    received_at: datetime


class ComparedDocument(Contract):
    """The main data of one document of a possible repeat, as its draft
    holds it now. An unknown value is null."""

    draft_id: UUID
    counterparty: str | None = None
    occurred_on: date | None = None
    amount: str | None = None
    currency: str | None = None
    #: The NCF, else the e-CF number.
    fiscal_number: str | None = None
    file: ComparedFile | None = None
    received_at: datetime | None = None
    approved_at: datetime | None = None
    #: ``accepted`` once approved. The reviewed document is always ``open``.
    state: Literal["open", "accepted"]


ComparedField = Literal[
    "counterparty", "occurred_on", "amount", "currency", "fiscal_number", "file"
]


class DuplicateComparison(Contract):
    """The reviewed document beside the one it may repeat. The server owns
    which values differ and what it recommends; a client renders both."""

    document: ComparedDocument
    other: ComparedDocument
    differences: tuple[ComparedField, ...] = ()
    #: By the fiscal number alone: ``same_purchase`` when both carry the same
    #: one, ``different_purchase`` when they differ, null when either has none.
    recommendation: DuplicateDecision | None = None


#: Why two documents look like one: the read gave both the same merchant,
#: date, amount and currency, or both carry one supplier RNC and fiscal number.
DuplicateBasis = Literal["read_facts", "fiscal_number"]


class DuplicateCandidate(Contract):
    draft_id: UUID
    version: int = Field(ge=1)
    basis: DuplicateBasis
    #: What this reader may decide for the pair now. ``same_purchase`` deletes
    #: the reviewed document and is the owner's alone; ``different_purchase``
    #: settles only a ``read_facts`` warning.
    decisions: tuple[DuplicateDecision, ...] = ()
    comparison: DuplicateComparison


class SupportingFile(ReceiptPreview, Contract):
    """A supporting file of a record: on it now (``linked``), or taken off and
    still restorable (``unlinked``). An erased file is not listed."""

    source_id: UUID
    receipt_id: UUID
    filename: str | None
    media_type: str | None
    size_bytes: int | None
    state: Literal["linked", "unlinked"]
    #: When an unlinked file's bytes are erased. Restore is refused from then on.
    purge_at: datetime | None = None
    #: What the caller may do with this file now.
    unlink_available: bool = False
    restore_available: bool = False


class BandejaStanding(Contract):
    """Where a record stands in the Bandeja: the group, reason and label
    ``bandeja_group.group_of`` gives its row in the receipt list."""

    group: BandejaGroupName | None
    reason: BandejaReason | None
    label: BandejaLabel | None


EditableField = FactField | Literal[
    "actual_refund",
    "document_type",
    "due_on",
    "rnc",
    "fiscal_number",
    "itbis",
    "net_amount",
    "legal_tip",
    "discount",
    "modified_ncf",
]


class ReasonParty(Contract):
    name: str | None
    tax_id: str


class ReasonDetails(Contract):
    field: str | None
    words: str
    #: Who the document names instead of the Business, for the two reasons that
    #: say somebody else is there.
    party: ReasonParty | None = Field(default=None, exclude_if=lambda value: value is None)


class DetailReadiness(Contract):
    missing: tuple[str, ...] = ()
    reasons: dict[str, ReasonDetails] = Field(default_factory=dict)

    @classmethod
    def from_codes(
        cls,
        missing: tuple[str, ...],
        gaps: tuple[BandejaReason, ...] = (),
        side: SideProblem | None = None,
    ) -> DetailReadiness:
        from argus.domain.business.missing_reasons import REASONS

        named = (
            {side.reason: ReasonParty(name=side.party.name, tax_id=side.party.tax_id)}
            if side is not None and side.party is not None
            else {}
        )
        return cls(
            missing=missing,
            reasons={
                code: ReasonDetails(
                    field=REASONS[code].field,
                    words=REASONS[code].words,
                    party=named.get(code),
                )
                for code in dict.fromkeys((*missing, *gaps))
            },
        )


class RecordOrigin(Contract):
    channel: Literal["web", "whatsapp", "email", "note"]
    sent_by: SentBy | None
    received_at: datetime
    filename: str | None
    size_bytes: int | None


ReceiptPartDisplayField = Literal["channel", "sent_by", "filename", "size_bytes"]


class ReceiptPartOrigin(Contract):
    channel: Literal["web", "whatsapp", "email"]
    sent_by: SentBy | None
    #: First occurrence of each value among the parts, in arrival order.
    display_fields: tuple[ReceiptPartDisplayField, ...]


class ReceiptPart(ReceiptPartOrigin):
    receipt_id: UUID
    filename: str | None
    media_type: str
    size_bytes: int
    received_at: datetime
    #: How the one read of two joined files stands, on the file that carries
    #: it; ``read`` on the other file and once the read is the record's.
    read_state: Literal[
        "reading", "read", "cant_read", "held_day", "held_month", "not_read"
    ]
    #: The caller may ask for that read again (``POST /business/receipts/{id}/prepare``).
    retry_available: bool = False


class ReceiptDocumentRow(Contract):
    index: int = Field(ge=1)
    page: ReceiptPage
    merchant: str | None = None
    occurred_on: date | None = None
    amount: str | None = None
    currency: str | None = None
    draft_id: UUID | None = None
    bandeja_group: BandejaStanding | None = None


class ReceiptDocumentList(Contract):
    create_available: bool
    converted: bool
    documents: tuple[ReceiptDocumentRow, ...]


class ReceiptDocumentSibling(Contract):
    draft_id: UUID
    name: str | None
    page: ReceiptPage
    area: ReceiptArea | None


class ReceiptDocumentOrigin(Contract):
    parent_draft_id: UUID
    index: int = Field(ge=1)
    count: int = Field(ge=2)
    page: ReceiptPage
    area: ReceiptArea | None = None
    siblings: tuple[ReceiptDocumentSibling, ...]


class BusinessDossier(RecordContext, DetailReadiness):
    document_list: ReceiptDocumentList | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    document_origin: ReceiptDocumentOrigin | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    add_part_available: bool = False
    separate_available: bool = False
    hand_edits: bool = False
    parts: tuple[ReceiptPart, ...] = ()
    retained_source_ids: tuple[UUID, ...] = ()
    original_connection_id: UUID | None = None
    origin: RecordOrigin | None = None
    title: str | None = None
    title_is_file_name: bool = False
    deleted: DeletedDocument | None = None
    delete_available: bool = False
    restore_available: bool = False
    current_note: str | None = None
    #: "No pudimos verificar este remitente." when the draft came from email
    #: whose sender is authorized but did not verify; null otherwise. The same
    #: string the email inbox row carries, shown beside Aprobar.
    review_note: str | None = None
    note_edit_available: bool = False
    supporting_append_available: bool = False
    #: The record's supporting files, oldest first, and its cap. A record at
    #: the cap takes no new file and no restore until one is unlinked.
    supporting_files: tuple[SupportingFile, ...] = ()
    supporting_file_limit: int = SUPPORTING_FILE_LIMIT
    supporting_limit_reached: bool = False
    annotation_unavailable_reason: str | None = None
    dgii: DgiiDeclaration | None = None
    #: What the 606 calculates from ``dgii`` for a purchase, as its line
    #: writes it; null for a sale and for a record with no 606 declaration.
    dgii_calculated: PurchaseCalculated | None = None
    draft_id: UUID
    version: int = Field(ge=1)
    review_state: Literal["open", "accepting", "accepted", "dismissed"]
    facts: BusinessFacts
    net_amount: NetAmount = NetAmount(amount=None, source=None)
    inheritance: dict[str, InheritedValue] = Field(default_factory=dict)
    sources: tuple[SourceEvidence, ...]
    questions: tuple[ReviewQuestion, ...]
    history: tuple[DraftRevision, ...]
    blockers: tuple[Blocker, ...]
    review_flags: tuple[ReviewFlag, ...] = ()
    #: The Montos check, by the rule behind the ``amounts_mismatch`` flag.
    amounts_check: AmountsCheck = AmountsCheck(state="unchecked")
    #: The note this record is, credit (04, 34) or debit (03, 33); null for a
    #: regular purchase or sale. See ``fact_blockers.record_note``.
    note_kind: NoteKind | None = None
    #: The comprobante type the record's own number names, B02 or E31, when
    #: DGII defines it; null with no number, a malformed one or an unlisted
    #: code. Derived on every read, never stored. See ``fact_blockers.comprobante_type``.
    comprobante_type: str | None = None
    #: A purchase on a consumer comprobante (B02, E32) the 606 never lists: it
    #: has no 606 answers, so the dossier shows no Reporte 606 card. See
    #: ``purchase_review.kept_off_606_purchase``.
    kept_off_606: bool = False
    #: The declaration fields of this record that always follow their source
    #: (see ``amount_inheritance.source_owned``): the server drops a write or
    #: an override of one, so a review shows it read-only.
    source_owned_fields: tuple[str, ...] = ()
    approval_available: bool
    duplicate_candidates: tuple[DuplicateCandidate, ...] = ()
    #: The approve action this draft takes once ``approval_available``, by its
    #: kind; null while approval is not available.
    approval_action: ApprovalAction | None = None
    approval_result: ApprovalResult | None = None
    #: The purchases a document read showed when it could not settle on one,
    #: the receipt total it showed, and how many of them this draft leaves
    #: unrecorded (0 once a person settled the rest).
    read_purchases: tuple[ReadPurchase, ...] = ()
    read_total: str | None = None
    unrecorded_purchases: int = Field(default=0, ge=0)
    #: The local checks on the e-CF the draft came from; None for any other source.
    ecf_checks: EcfVerification | None = None
    #: The DGII QR the receipt carried: the link a person opens on DGII's page.
    dgii_qr: DgiiQr | None = None
    #: Review shows the e-CF checks card: the server switch
    #: ``CUADRAO_ECF_CHECKS_PANEL_ENABLED``. ``ecf_checks`` and ``dgii_qr``
    #: come either way.
    ecf_checks_panel_available: bool = False
    #: The due-notice mark on this one expense. Unpaid is "Factura por pagar".
    #: Paid, the same record becomes "Factura pagada".
    bill_mark: Literal["Factura por pagar", "Factura pagada"] | None = None
    #: The record's marks, read by the same function every list uses: Personal,
    #: who last changed that mark when it was not the owner, whether the fiscal
    #: reading is settled, the fiscal number the draft carries (ncf, ecf), and
    #: the accountant's 606 answer with who gave it, and whether the record is
    #: sin comprobante.
    personal: bool = False
    personal_marked_by: PersonName | None = None
    fiscal_known: bool = False
    fiscal_value: Literal["ncf", "ecf"] | None = None
    fiscal_question_applies: bool = False
    include_606: bool | None = None
    include_606_by: PersonName | None = None
    sin_comprobante: bool = False
    #: The document type: a receipt (recibo) or an invoice the business issued
    #: (venta). Detected when no person named it.
    document_type: DocumentType = "recibo"
    document_type_detected: bool = False
    document_type_editable: bool = False
    facts_editable: bool = False
    #: Fields a person can correct through review, subject to validation of the new value.
    editable_fields: tuple[EditableField, ...] = ()
    #: Prepare holders can edit an open draft. Only the owner can edit an accepted one.
    declaration_editable: bool = False
    #: What the server offers for each 606 answer this open expense lacks, with
    #: where it came from. The approval saves it, so only an approval takes one.
    declaration_suggestions: DeclarationSuggestions = DeclarationSuggestions()
    #: The fiscal catalog with the sale's own selectable options.
    fiscal_fields: tuple[FiscalField, ...] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    #: The caller may write the 607 payment split now, on the same terms as
    #: declaration_editable, on a sale.
    payment_split_editable: bool = False
    #: How a sale was paid, as the one pick the review offers; null for any
    #: other record. ``payment_split_editable`` says whether the caller may pick.
    sale_payment: SalePayment | None = None
    #: The due date a person set in review; null while unknown. Never read
    #: from the document or defaulted.
    due_on: date | None = None
    #: The caller may answer "¿Incluir en 606?" now: the same gate the
    #: fiscal-inclusion action enforces (a prepare-holder other than the
    #: owner, an open or accepted draft, a personal receipt with a fiscal number).
    fiscal_inclusion_available: bool = False
    #: The purchases this draft may refund, chosen on the server (see
    #: ``actions/refunds.py``); empty unless the draft is a refund or a credit note.
    refund_candidates: tuple[RefundCandidate, ...] = ()
    #: The Business year in which the first source arrived, whether the reader
    #: likely wrote the wrong year, and the date the review calendar offers
    #: instead, null when there is none to check (``bandeja_group.year_suggestion``).
    upload_year: int | None = None
    year_to_check: bool = False
    year_suggestion: date | None = None
    #: Where the record stands in the Bandeja, by the one rule the receipt
    #: list reads. ``label`` is ``accepted`` once the record is recorded.
    bandeja_group: BandejaStanding = Field(
        default_factory=lambda: BandejaStanding(group=None, reason=None, label=None)
    )
    #: Every reason a record that needs attention is not Listos, in the rule's
    #: order; empty for any other record. ``bandeja_group.reason`` is one of them.
    listo_gaps: tuple[BandejaReason, ...] = ()
    #: The gaps in listo_gaps a person may name to accept this record.
    confirmable: tuple[BandejaReason, ...] = ()
    #: What the DGII register says of the supplier RNC: its mapped status, or
    #: ``not_found`` when the register does not list it. Null when the record
    #: has no RNC or no register is loaded.
    rnc_registry_status: RncRegistryStatus | None = None

    @model_validator(mode="after")
    def human_history(self) -> BusinessDossier:
        from argus.domain.business.history_review import human_review

        sources = {source.id: source for source in self.sources if isinstance(source, WebActionSource)}
        history = tuple(human_review(revision, sources) for revision in self.history)
        object.__setattr__(self, "history", history)
        return self

    def model_facing(self) -> dict[str, Any]:
        """The dossier as every model reads it: the JSON dump without the
        facts no scorecard has measured yet."""
        view = self.model_dump(mode="json", exclude=_UNMEASURED_DOSSIER_FIELDS)
        view["sources"] = [_unmeasured_removed(source) for source in view["sources"]]
        return view


#: The due date a person sets in review, wherever the dossier carries it.
_UNMEASURED_DOSSIER_FIELDS = {
    "sources": {"__all__": {"preview_media_type"}},
    "retained_source_ids": True,
    "original_connection_id": True,
    "origin": True,
    "title": True,
    "net_amount": True,
    "inheritance": True,
    "facts": set(UNMEASURED_FACTS),
    "dgii": {"itbis", "suggestion_sources"},
    "dgii_calculated": True,
    "amounts_check": True,
    "note_kind": True,
    "comprobante_type": True,
    "kept_off_606": True,
    "source_owned_fields": True,
    "deleted": True,
    "delete_available": True,
    "restore_available": True,
    "current_note": True,
    "note_edit_available": True,
    "supporting_append_available": True,
    "supporting_files": True,
    "supporting_file_limit": True,
    "supporting_limit_reached": True,
    "annotation_unavailable_reason": True,
    "due_on": True,
    "facts_editable": True,
    "editable_fields": True,
    "declaration_editable": True,
    "declaration_suggestions": True,
    "fiscal_fields": True,
    "payment_split_editable": True,
    "sale_payment": True,
    "approval_action": True,
    "fiscal_inclusion_available": True,
    "refund_candidates": True,
    "duplicate_candidates": True,
    "review_flags": True,
    "upload_year": True,
    "year_to_check": True,
    "year_suggestion": True,
    "bandeja_group": True,
    "listo_gaps": True,
    "missing": True,
    "reasons": True,
    "confirmable": True,
    "rnc_registry_status": True,
    "history": {
        "__all__": {
            "reviewed_fact_fields": True,
            "reviewed_declaration_fields": True,
            "inherited_declaration_fields": True,
            "before_net_amount": True,
            "after_net_amount": True,
            "approval": True,
            "before_due_on": True,
            "after_due_on": True,
            "before_document_type": True,
            "after_document_type": True,
            "before_current_note": True,
            "after_current_note": True,
            "supporting_change": True,
            "supporting_filename": True,
            "before": set(UNMEASURED_FACTS),
            "after": set(UNMEASURED_FACTS),
            "before_dgii": {"itbis", "suggestion_sources"},
            "after_dgii": {"itbis", "suggestion_sources"},
        }
    },
}


_UNMEASURED_REVIEW_INPUT = ("due_on", "payment_split", "sale_payment_form", "montos")


def _unmeasured_removed(source: dict[str, Any]) -> dict[str, Any]:
    from argus.domain.business.history_review import CLEARED_KEPT, legacy_evidence

    if source["kind"] != "web_action" or not any(
        f'"{name}"' in source["text"] for name in (*_UNMEASURED_REVIEW_INPUT, "itbis", CLEARED_KEPT)
    ):
        return source
    command = legacy_evidence(json.loads(source["text"]))
    for name in _UNMEASURED_REVIEW_INPUT:
        command.get("request", {}).pop(name, None)
    request = command.get("request", {})
    for declaration in ((request.get("dgii") or {}).get("declaration"), request.get("purchase")):
        if isinstance(declaration, dict):
            declaration.pop("itbis", None)
    return {**source, "text": web_action_text(command)}
