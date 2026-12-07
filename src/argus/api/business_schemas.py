"""Wire shapes for ``/api/v1/business``, matching ``web/lib/business-api.ts``."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
)

from argus.api.schemas import Language
from argus.domain.business.bandeja_group import (
    BandejaGroupName,
    BandejaLabel,
    BandejaReason,
)
from argus.domain.business.contracts.authority import PersonName
from argus.domain.business.contracts.deletion import (
    DeletedDocument,
    DocumentActionResult,
)
from argus.domain.business.contracts.dossier import (
    BusinessDossier,
    DetailReadiness,
    RecordContext,
)
from argus.domain.business.contracts.listos import ListosApproved
from argus.domain.business.country import CountryCode, OfferedCountryCode
from argus.domain.business.document_type import DocumentType
from argus.domain.business.invite_sends import ResendRefusal
from argus.domain.business.receipt_consent import SCOPE_VERSION
from argus.domain.business.receipt_preview import ReceiptPreview
from argus.domain.business.receipts import Attention
from argus.domain.business.reporting_query import Purchase606
from argus.domain.business.roles import BusinessRole, Permission
from argus.domain.business.search import SearchKind
from argus.domain.business.search_index import IndexKind
from argus.domain.business.sent_by import SentBy
from argus.domain.business.space_name import GivenName
from argus.domain.business.spaces import MAX_NAME_LENGTH
from argus.domain.financial_search import query_text
from argus.domain.ingestion.receipt_review import ReceiptStatus
from argus.domain.profile_images.appearance import AvatarTheme

ExpenseAccountType = Literal["cash", "checking", "savings", "credit_card"]


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


SpaceName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME_LENGTH),
]


class BusinessSpaceInfo(_Wire):
    id: str
    name: GivenName
    country: str
    currency: str
    logo_url: str | None = Field(
        default=None,
        description="A signed URL to the 256 px logo, valid for about an hour; null without one.",
    )


class BusinessNamingState(BusinessSpaceInfo):
    name_required: bool


class BusinessNameTarget(_Wire):
    space_id: UUID


class SaveBusinessName(BusinessNameTarget):
    name: SpaceName


class GrantedSpaceInfo(_Wire):
    """One Business the caller may enter through one live grant of theirs."""

    space_id: str
    name: GivenName
    logo_url: str | None = None
    grant_id: str
    role: Literal["owner", "accountant"]
    business_role: BusinessRole = BusinessRole.EDITOR
    permissions: list[Permission] = Field(default_factory=list)
    capabilities: list[Literal["read", "prepare", "approve"]]
    #: Whether the one-time "you now have access" line was dismissed; always true for the own Business.
    access_seen: bool


class BusinessSpaces(_Wire):
    spaces: list[GrantedSpaceInfo]
    invitations_available: bool = False
    # Whether the caller may start a Business of their own.
    can_start_business: bool = False
    # Whether the caller's bell is on: the notices addressed to them by name.
    notifications_available: bool = False
    # The countries a new Business can be started in.
    countries: list[CountryCode] = Field(default_factory=list)


class StartBusinessSpace(_Wire):
    """No name starts the space with the default name in ``language``."""

    name: SpaceName | None = None
    language: Language | None = None
    country: OfferedCountryCode | None = None


class RenameBusinessSpace(_Wire):
    name: SpaceName


#: Names one wording of the Business consent screen; the web derives it from the copy.
ConsentVersion = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]


class AcceptBusinessConsent(_Wire):
    version: ConsentVersion


class BusinessConsent(_Wire):
    """The caller's acceptance of one wording; ``accepted_at`` is null until then."""

    version: ConsentVersion
    accepted_at: datetime | None


class BusinessAccount(_Wire):
    id: str
    nickname: str | None
    type: str
    currency: str


class ReceiptLimits(_Wire):
    max_bytes: int
    media_types: list[str]


class ReceivingChannel(_Wire):
    available: bool


class WhatsAppReceivingChannel(ReceivingChannel):
    #: The acting person's own linked number, as `GET /whatsapp/link` states it. Stated only while `available`.
    linked: bool
    last4: str | None


class ReceivingChannels(_Wire):
    email: ReceivingChannel
    whatsapp: WhatsAppReceivingChannel


class ReceiptReading(_Wire):
    available: bool
    can_change: bool
    consent_id: str | None
    consented_at: datetime | None
    disclosure: str
    disclosure_token: str | None
    enabled: bool
    revoked_at: datetime | None
    route: dict[str, Any] | None
    scope_version: int


class BusinessWorkspace(_Wire):
    country: str
    currency: str
    accounts: list[BusinessAccount]
    currencies: list[str]
    assistant_available: bool
    chat_available: bool
    #: The server's one answer on Facturación; the client shows no entry point while false.
    invoicing_available: bool
    #: The server's one answer on Por cobrar and Por pagar; the client shows none of it while false.
    settlement_available: bool
    #: The server's one answer on starting a draft from a typed note; the client offers no entry while false.
    typed_notes_available: bool
    receiving_channels: ReceivingChannels
    receipt_limits: ReceiptLimits
    receipt_reading: ReceiptReading | None
    records_default_currency: Literal["DOP", "USD", "EUR"]
    logo_url: str | None = None


class BusinessAccessGrant(_Wire):
    id: str
    email: str | None
    #: The profile name, null without one: the row shows the email (#2219).
    display_name: str | None
    avatar_theme: AvatarTheme | None = None
    photo_url: str | None = Field(
        default=None,
        description="A signed URL to the member's selected photo, valid for about an hour; null when not selected or not visible under the access_seen rule.",
    )
    photo_version: str | None = Field(
        default=None,
        description="Names the photo `photo_url` downloads: it changes only when the photo does, never with the signature. Null exactly when `photo_url` is.",
    )
    capabilities: list[Literal["read", "prepare", "approve"]]
    created_at: datetime
    #: The owner's own grant; it cannot be revoked here.
    owner: bool
    business_role: BusinessRole = BusinessRole.EDITOR
    permissions: list[Permission] = Field(default_factory=list)


class BusinessAccessInvite(_Wire):
    id: str
    email: str
    created_at: datetime
    expires_at: datetime
    state: Literal["pending", "expired"]
    requested_role: BusinessRole = BusinessRole.EDITOR
    resend_refusal: ResendRefusal | None = None
    resend_wait_seconds: int = 0


class BusinessAccess(_Wire):
    grants: list[BusinessAccessGrant]
    invites: list[BusinessAccessInvite]
    invite_delivery: (
        Literal["not_configured", "accepted", "failed", "uncertain"] | None
    ) = None
    invitations_available: bool = False


class BusinessInvitationAcceptance(_Wire):
    space_id: str
    grant_id: str


class BusinessInvitationResult(_Wire):
    command_key: str
    email: str
    invite_id: str | None = None
    state: Literal[
        "already_member", "accepted", "revoked", "pending", "expired", "refused"
    ]
    delivery: (
        Literal["pending", "accepted", "failed", "not_configured", "uncertain"] | None
    ) = None
    code: str | None = None


class BusinessInvitationBatchResult(_Wire):
    results: list[BusinessInvitationResult]


class GiveBusinessAccess(_Wire):
    role: BusinessRole = BusinessRole.EDITOR
    email: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=3, max_length=254)
    ]


class CreateBusinessAccount(_Wire):
    nickname: str = Field(min_length=1, max_length=200)
    type: ExpenseAccountType
    currency: str = Field(min_length=3, max_length=3)


class ReceiptActivity(_Wire):
    state: Literal[
        "saved_unread", "reading", "ready", "read_failed", "blocked", "inactive"
    ]
    unread: bool
    completion_cursor: str | None


class BandejaMembership(_Wire):
    # Which Bandeja buckets this receipt sits in, from the same predicates the
    # counts sum: "por revisar", "con problema" and "leyendo". A closed receipt
    # and the email itself sit in none.
    por_revisar: bool
    con_problema: bool
    leyendo: bool


class BandejaGroup(_Wire):
    # The one group of a Bandeja row, from ``bandeja_group``: a receipt, a
    # typed note and an email carry the same shape. Null for a closed row, the
    # email saved as a receipt's context and an email that is no row of its own.
    group: BandejaGroupName | None
    # Why a receipt is not Listos: one plain word, null for ``listo``, and
    # ``reading`` for a ``reading`` row. Null too for an email that brought no
    # receipt, whose cause is its ``no_receipt_reason``. Any open receipt can
    # still be approved alone.
    reason: BandejaReason | None
    # The one word the list shows for the row, from ``bandeja_label``:
    # ``reading`` for the ``reading`` group, a read the read limit holds
    # included; ``cant_read`` for an ``attention`` row whose read failed;
    # ``needs_attention`` for every other ``attention`` row; ``ready`` for
    # ``listo``, a row being approved now included; ``accepted`` for a recorded
    # row. Null for a deleted row and one that is no row.
    label: BandejaLabel | None
    # What an approval of this row names: its open draft and the version this
    # list saw. Null while the row has no open draft, so a row being approved
    # names nothing a second approval could take.
    draft_id: UUID | None
    version: int | None


class ReceiptActivityCounts(_Wire):
    # Receipts being read, plus emails still being read with nothing saved yet.
    reading_count: int
    # New activity this person has not opened: the badge's dot, not its number.
    unread_count: int
    presentation: Literal["working", "unread", "none"]
    # Every row the Bandeja lists, opened or not: receipts not yet saved or
    # dismissed (never the email itself), notes no receipt carries and each
    # email that is a row of its own (being read, or brought no receipt).
    pending_review_count: int
    # "Por revisar": the receipts a person can review now (not being read,
    # not unreadable) plus those notes. An email never counts here.
    ready_to_review_count: int
    # The Bandeja's Listos tab: the rows whose ``bandeja_group`` is ``listo``.
    bandeja_listo_count: int
    # The Bandeja's Necesitan atención tab: every other row it lists outside
    # the ``reading`` group, notes and emails included. A row the read limit
    # holds is in that group and in no tab; ``reading_count`` leaves it out,
    # since nothing is reading it, so only ``pending_review_count`` counts it.
    bandeja_attention_count: int
    # Transacciones "Por igualar": every movement and document still to
    # igualar, from any period. Null while bank matching is off.
    por_igualar_count: int | None
    # Receipts that left the Bandeja each way, whichever view is read: saved as
    # a record, or dismissed. The email itself never counts.
    confirmed_count: int = 0
    dismissed_count: int = 0
    bandeja_eliminados_count: int = 0


# An action that moves a row of the Bandeja answers with ``inbox_counts``, the
# counts ``GET /business/receipt-activity`` gives right after it. They are read
# when the answer is made, so a replayed key answers with the counts of then.
class DocumentActionCounted(DocumentActionResult):
    inbox_counts: ReceiptActivityCounts
    purge_at: datetime | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Expiration of the restore window for a soft-deleted document.",
    )
    registros_count: int | None = Field(
        default=None,
        ge=0,
        exclude_if=lambda count: count is None,
        description="Unfiltered Registros row count after deleting or restoring an accepted record.",
    )


class ListosApprovedCounted(ListosApproved):
    inbox_counts: ReceiptActivityCounts


class DossierApprovedCounted(BusinessDossier):
    inbox_counts: ReceiptActivityCounts


class ReceiptReadingBody(_Wire):
    enabled: bool = Field(strict=True)
    scope_version: int = Field(strict=True, ge=1, le=SCOPE_VERSION)
    disclosure_token: str | None = Field(default=None, min_length=64, max_length=64)
    language: Literal["en", "es-419"] = "en"


class ReceiptReadBody(_Wire):
    completion_cursor: str = Field(min_length=64, max_length=64, pattern="^[a-f0-9]{64}$")


class ReceiptSummary(ReceiptPreview, _Wire):
    deleted: DeletedDocument | None = None
    delete_available: bool = False
    restore_available: bool = False
    id: str
    title: str | None
    activity: ReceiptActivity | None = None
    bandeja: BandejaMembership | None = None
    bandeja_group: BandejaGroup | None = None
    # ``email`` is decided at the API boundary from the email queue.
    channel: Literal["web", "whatsapp", "email"]
    filename: str | None
    # The sender's own words sent with the file (a WhatsApp caption), verbatim.
    source_text: str | None = None
    # Who brought it in, whatever the channel; null when nothing stored says.
    sent_by: SentBy | None = None
    media_type: str
    size_bytes: int
    received_at: datetime
    status: ReceiptStatus
    error_code: str | None
    # Why a needs_attention receipt needs the owner; null otherwise.
    attention: Attention | None
    # With attention ``duplicate``: the receipt this one may repeat.
    duplicate_of: str | None = None
    # The upload found the same bytes already saved; this is that receipt.
    replayed: bool = False
    # A read is in flight or will start: queued with consent and the owner's
    # reading allowed now. False for a queued receipt nothing will read.
    read_pending: bool = False
    # The owner may ask for a consented AI read now.
    preparable: bool
    # The owner may fill in the one purchase by hand from version 0.
    enterable: bool
    # Email deliveries this document arrived in, if any.
    email_delivery_ids: list[str] = Field(default_factory=list)
    # The whole message of an email whose attachment is already a receipt. It
    # cannot be prepared or approved; its attachment is the receipt.
    email_original: bool = False
    document_type: DocumentType = "recibo"
    # The read set the type because the upload named none.
    document_type_detected: bool = Field(
        default=False, exclude_if=lambda value: value is False
    )
    # The caller may change the type now: its draft is open and they hold prepare.
    document_type_editable: bool = Field(
        default=False, exclude_if=lambda value: value is False
    )
    expense_id: str | None
    merchant: str | None
    occurred_on: str | None
    amount: str | None
    currency: str | None
    category_id: str | None
    account_id: str | None
    # Marked by a person as no part of the Business: left out of the totals, kept visible.
    personal: bool = Field(default=False, exclude_if=lambda value: value is False)
    # Who marked it, when that was someone other than the owner; absent otherwise.
    personal_marked_by: PersonName | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # The receipt's facts exist (a draft owns it), so an absent fiscal_value
    # means no fiscal number; absent while nothing is read yet.
    fiscal_known: bool = Field(default=False, exclude_if=lambda value: value is False)
    # The fiscal number the draft carries today (NCF or e-CF), absent without one or before a read.
    fiscal_value: Literal["ncf", "ecf"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # The accountant's 606 answer for a personal receipt with a fiscal number; absent until given or not applicable.
    include_606: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    # Who gave that answer; absent while there is none.
    include_606_by: PersonName | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # Marked in review as having no comprobante fiscal; absent otherwise.
    sin_comprobante: bool = Field(default=False, exclude_if=lambda value: value is False)
    # Whether the caller may mark or unmark it: anyone holding prepare.
    personal_editable: bool = Field(
        default=False, exclude_if=lambda value: value is False
    )


class ReceiptEvidenceLine(_Wire):
    description: str
    amount: str | None


class ReceiptEvidence(_Wire):
    merchant: str | None
    occurred_on: str | None
    total: str | None
    currency: str | None
    tax: str | None
    tip: str | None
    service: str | None
    lines: list[ReceiptEvidenceLine]


ReviewField = Literal[
    "merchant", "occurred_on", "amount", "currency", "category_id", "account_id"
]


class ReceiptDetail(ReceiptSummary):
    draft_id: UUID | None = None
    record_context: RecordContext | None = None
    version: int
    evidence: ReceiptEvidence | None
    missing_fields: list[ReviewField]
    # The due date its draft holds; null while unknown or without a draft.
    due_on: date | None = None


class ReceiptPage(_Wire):
    items: list[ReceiptSummary]
    activity: ReceiptActivityCounts | None = None
    due_at: datetime | None = None


class ConfirmBody(_Wire):
    version: int = Field(ge=0)


class BusinessExpense(_Wire):
    id: str
    merchant: str | None
    amount: str
    currency: str
    category_id: str | None
    account_id: str | None
    funding: Literal["owner_funds"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    occurred_on: date
    receipt_id: str | None
    # The bridge draft that recorded it, when one did: the record to open when
    # the expense names no single receipt.
    draft_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    personal: bool = Field(default=False, exclude_if=lambda value: value is False)
    personal_marked_by: PersonName | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # A saved expense's fiscal standing is settled on the server: the number it
    # carries, or none, the same split the overview's totals make.
    fiscal_known: bool = True
    fiscal_value: Literal["ncf", "ecf"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    include_606: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    include_606_by: PersonName | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    sin_comprobante: bool = Field(default=False, exclude_if=lambda value: value is False)


class _Answers606(_Wire):
    # The 606 answers its approved record's Registros row shows: null for a
    # record the 606 never lists (a sale, a Personal record the accountant did
    # not admit, a purchase with no comprobante) and while nothing is approved.
    dgii_606: Purchase606 | None = None


class ExpenseDetail(BusinessExpense, _Answers606, DetailReadiness):
    # When the activity was recorded and its current revision; null when the
    # money read does not say.
    recorded_at: datetime | None = None
    revision: int | None = None


class ExpenseHit(BusinessExpense, _Answers606):
    pass


class ReceiptHit(ReceiptSummary, _Answers606):
    pass


class ExpensePage(_Wire):
    items: list[BusinessExpense]


class ExpenseInput(_Wire):
    account_id: UUID
    amount: str = Field(min_length=1, max_length=40)
    occurred_on: date
    merchant: str | None = Field(default=None, max_length=200)
    category_id: str | None = None


class CurrencyTotal(_Wire):
    currency: str
    amount: str
    count: int


class BusinessOverview(_Wire):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    from_: date = Field(alias="from")
    to: date
    # The server's day in the recording time zone: the one clock for "today".
    today: date
    country: str
    currency: str
    #: "Gastos reales": every approved expense of the period that is not personal.
    totals: list[CurrencyTotal]
    #: "Con valor fiscal": those that carry an NCF or an e-CF.
    fiscal_totals: list[CurrencyTotal] = Field(default_factory=list)
    #: "Sin comprobante fiscal": real minus fiscal, per currency; what does not go into the 606.
    without_fiscal_totals: list[CurrencyTotal] = Field(default_factory=list)
    #: "Por revisar": the Bandeja's ``ready_to_review_count``.
    ready_to_review_count: int
    #: The same ``bandeja_listo_count`` and ``bandeja_attention_count`` the
    #: Bandeja's counts carry.
    bandeja_listo_count: int
    bandeja_attention_count: int
    #: "Por igualar": the same ``por_igualar_count`` the Bandeja counts carry.
    por_igualar_count: int | None = None
    last_received_at: datetime | None
    last_confirmed_at: datetime | None
    # Saved expenses the chosen period leaves out, so none looks vanished.
    outside_period_count: int = 0
    outside_period_latest_on: date | None = None


class BusinessUpdate(_Wire):
    id: str
    kind: Literal["receipt_ready", "receipt_needs_attention", "expense_confirmed"]
    occurred_at: datetime
    receipt_id: str | None
    expense_id: str | None
    error_code: str | None
    attention: Attention | None
    label: str | None


class UpdatePage(_Wire):
    items: list[BusinessUpdate]


class EmailDeliveryHit(_Wire):
    """One email delivery; ``/business/email/deliveries/{id}`` opens it."""

    id: str
    sender: str | None
    subject: str | None
    received_at: datetime
    state: Literal["received", "processing", "partial", "captured", "rejected"]
    inbox_group: Literal["bandeja", "remitentes_nuevos"] | None


class EmailSenderHit(_Wire):
    """One sender rule, as ``/business/email/senders`` lists it."""

    id: str
    kind: Literal["address", "domain"]
    value: str
    status: Literal["authorized", "blocked", "pending"]


class SearchCursors(_Wire):
    """Per list, the cursor to its next page; null when it has no more."""

    expenses: str | None
    ventas: str | None
    receipts: str | None
    accounts: str | None
    email_deliveries: str | None
    email_senders: str | None


class BusinessSearch(_Wire):
    """A page of each list, or only of the ``kind`` asked for."""

    expenses: list[ExpenseHit]
    # Saved ventas (income); ``merchant`` is the client, as on a venta's receipt.
    ventas: list[ExpenseHit]
    receipts: list[ReceiptHit]
    accounts: list[BusinessAccount]
    email_deliveries: list[EmailDeliveryHit]
    email_senders: list[EmailSenderHit]
    next_cursors: SearchCursors


class SearchHighlight(_Wire):
    """Character offsets into the note as written: ``end`` is exclusive."""

    start: int
    end: int


class NoteSnippet(_Wire):
    """The record's note, as written, and where the query's words are in it."""

    text: str
    highlights: list[SearchHighlight]


class SearchRow(_Wire):
    """One record a group shows, with what its row draws and the ids that
    open it. ``label`` is the Bandeja label, on a document only."""

    id: str
    kind: IndexKind
    title: str | None
    label: BandejaLabel | None
    amount: str | None
    currency: str | None
    date: date | None
    received_at: datetime | None
    dgii_606: Purchase606 | None
    media_type: str | None
    note_snippet: NoteSnippet | None
    receipt_id: str | None
    draft_id: str | None
    expense_id: str | None


class SearchGroup(_Wire):
    kind: IndexKind
    total: int
    rows: list[SearchRow]


class BusinessSearchGroups(_Wire):
    """Each kind with a match, in a fixed order: its total and first rows."""

    groups: list[SearchGroup]


def _searchable(value: str) -> str:
    if not query_text(value):
        raise ValueError("a search needs a letter, a digit or a sign")
    return value


class RememberSearch(_Wire):
    q: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=512),
        AfterValidator(_searchable),
    ]


class RecentSearch(_Wire):
    id: str
    q: str
    searched_at: datetime


class RecentSearches(_Wire):
    """The member's newest distinct searches in this Business, newest first."""

    items: list[RecentSearch]


class OpenSearchResult(_Wire):
    """A record the member opened from a search result."""

    kind: SearchKind
    id: UUID
