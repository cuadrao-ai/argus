"""A receipt as the Business owner sees it, composed from the facts its owners hold.

``receipt_review`` decides status, fields and the recorded expense. This module
only shapes that review for the Business wire and derives updates from it. It
stores nothing.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, TypedDict

from argus.domain.business.bandeja_group import Attention, bandeja_label
from argus.domain.business.config import business_receipt_documents_enabled
from argus.domain.business.contracts.deletion import DeletedDocument, deletion
from argus.domain.business.contracts.dossier import RecordOrigin
from argus.domain.business.contracts.facts import BusinessResolution, Known
from argus.domain.ingestion.documents.failures import (
    ANSWER_CUT_OFF,
    READ_DEADLINE_PASSED,
    UNREADABLE_FILE,
    repeats,
)
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    ExtractionBatch,
    ListedRead,
)
from argus.domain.ingestion.documents.service import entered_by_owner
from argus.domain.ingestion.receipt_review import (
    ReceiptReview,
    ReceiptStatus,
    receipt_review,
)
from argus.domain.ingestion.reconcile.model import ListedDocument

REVIEW_FIELDS = (
    "merchant",
    "occurred_on",
    "amount",
    "currency",
    "category_id",
    "account_id",
)
CLOSED: frozenset[ReceiptStatus] = frozenset({"confirmed", "dismissed"})
# What a receipt nobody has read needs before the owner can save it by hand.
UNREAD_NEEDS = ("account_id", "amount", "currency", "occurred_on")
# Preparation failures with nothing read, by the code the draft records.
_UNREAD_ATTENTION: Mapping[str, Attention] = {
    **dict.fromkeys(UNREADABLE_FILE, "unreadable"),
    **dict.fromkeys(
        (
            "missing_vision_model",
            "missing_api_key",
            "document_tools_unavailable",
            "document_extraction_disabled",
            "document_extraction_unavailable",
            "extraction_unavailable",
            "extraction_provider_failed",
            "document_extraction_failed",
            "document_invalid_extraction",
            "document_preparation_timeout",
            "document_rate_limited",
        ),
        "ai_unavailable",
    ),
    **dict.fromkeys(
        (
            "document_preparation_interrupted",
            "document_delivery_failed",
            "document_lease_lost",
            "document_storage_unavailable",
            "document_version_conflict",
            "document_busy",
            "document_attempt_superseded",
        ),
        "interrupted",
    ),
    "document_preparation_outcome_unknown": "outcome_unknown",
    "document_source_unavailable": "source_unavailable",
    # The Business read budget was spent; a person asks again once it allows.
    "business_read_budget_day": "read_budget_day",
    "business_read_budget_month": "read_budget_month",
    # The read waited past its deadline with the service unavailable: not a
    # failure of the receipt, and the owner may ask for the read again.
    READ_DEADLINE_PASSED: "read_deadline_passed",
    # The reader's answer reached its output cap. It is not the service being
    # unavailable, and the owner is offered no other read of the file.
    ANSWER_CUT_OFF: "answer_cut_off",
}
# A read the model answered that still cannot become a record.
READ_REFUSAL_ATTENTION: Mapping[str, Attention] = {
    "unreadable_document": "unreadable",
    "not_a_receipt": "not_a_receipt",
    "receipt_requires_review": "check_details",
}


def _legacy_purchase_attention() -> Attention:
    # Observation lists stay reviewable but never identify a receipt-document parent.
    return "check_details" if business_receipt_documents_enabled() else "several_purchases"


class RecordTitle(TypedDict):
    title: str | None
    title_is_file_name: bool


def record_title(counterparty: str | None, filename: str | None) -> RecordTitle:
    return {"title": counterparty or filename, "title_is_file_name": bool(filename and not counterparty)}


def failure_attention(code: str) -> Attention | None:
    """The owner's reason for a read that ended on ``code``; None when no
    reason names it."""

    return READ_REFUSAL_ATTENTION.get(code) or _UNREAD_ATTENTION.get(code)


def cant_read(code: str | None) -> bool:
    """The Bandeja labels a read that ended on ``code`` as one it could not read."""

    return (
        code is not None
        and bandeja_label("attention", failure_attention(code)) == "cant_read"
    )


_UPDATE_KINDS: Mapping[str, str] = {
    "review_ready": "receipt_ready",
    "needs_attention": "receipt_needs_attention",
    "confirmed": "expense_confirmed",
}


@dataclass(frozen=True)
class Receipt:
    draft: DocumentDraft
    review: ReceiptReview
    read_pending: bool
    entered_by_owner: bool = False
    # Deliveries this document arrived in; set at the API boundary from the email queue.
    email_delivery_ids: tuple[str, ...] = ()
    # The whole message of an email whose attachment is already a receipt: it
    # is context for that receipt, never a second one to prepare or approve.
    email_original: bool = False
    # The upload that produced this view found the same bytes already saved.
    replayed: bool = False
    deleted: DeletedDocument | None = None
    # Why the hand-off refuses the saved read. Another read replays that read.
    refusal: str | None = None

    @property
    def id(self) -> str:
        return self.draft.connection_id

    @property
    def status(self) -> ReceiptStatus:
        if self.review.status == "saved" and self.draft.error_code is not None:
            return "needs_attention"
        # Prepared, yet with no single purchase to confirm: the owner must look.
        if self.review.status == "review_ready" and self.review.blocker is not None:
            return "needs_attention"
        # Queued, yet nothing will read it (the owner's reading is off): it is
        # saved and waits for a person, and the view says so.
        if self.review.status == "queued" and not self.read_pending:
            return "saved"
        return self.review.status

    @property
    def error_code(self) -> str | None:
        if self.status == "needs_attention" and self.review.error_code is None:
            return self.review.blocker
        return self.review.error_code

    @property
    def version(self) -> int:
        """The import event's version; 0 while there is no purchase to review."""

        return self.review.event_version or 0

    @property
    def enterable(self) -> bool:
        """The owner may fill it in by hand: there is no single purchase to
        review, nothing is reading it, and no read purchase is being recorded."""

        return (
            self.status not in CLOSED
            and not self.email_original
            and self.review.blocker is not None
            and self.review.blocker != "possible_duplicate"
            and not self.read_pending
            and all(
                read.state in ("open", "dismissed") for read in self.review.read_purchases
            )
        )

    @property
    def preparable(self) -> bool:
        """The owner may ask for an AI read: nothing was read or entered, the
        source is stored, and another read could succeed."""

        return (
            self.status not in CLOSED
            and not self.email_original
            and self.review.blocker == "not_prepared"
            and self.draft.source_available
            and not self.read_pending
            and self.refusal is None
            and not repeats(self.draft.error_code)
        )

    @property
    def attention(self) -> Attention | None:
        """Why the owner must look; ``enterable`` and ``preparable`` say what
        they can do about it."""

        if self.status != "needs_attention":
            return None
        if self.refusal is not None:
            return READ_REFUSAL_ATTENTION[self.refusal]
        blocker = self.review.blocker
        if blocker is None:
            return "check_details"
        if blocker == "not_prepared":
            if not self.draft.source_available:
                return "source_unavailable"
            if self.review.evidence is not None:
                # The read is saved; only the hand-off to a record failed.
                return "interrupted"
            return _UNREAD_ATTENTION.get(self.draft.error_code or "", "other")
        if self.entered_by_owner:
            # The owner's entry stopped before it reached review.
            return "other"
        if self.draft.error_code == "unreadable_document":
            return "unreadable"
        if blocker == "no_purchase_found":
            return "no_purchase_found"
        if blocker == "possible_duplicate":
            return "duplicate"
        return _legacy_purchase_attention()

    @property
    def missing_fields(self) -> list[str]:
        if self.enterable:
            return list(UNREAD_NEEDS)
        return [name for name in self.review.missing if name in REVIEW_FIELDS]

    def summary(self, origin: RecordOrigin) -> dict[str, Any]:
        read = (self.review.evidence or {}).get("receipt")
        return {
            "id": self.id,
            **record_title(read.get("merchant") if read else None, origin.filename),
            **origin.model_dump(),
            "email_delivery_ids": list(self.email_delivery_ids),
            "email_original": self.email_original,
            "source_text": self.draft.source_text,
            "media_type": self.draft.media_type,
            "status": self.status,
            "deleted": self.deleted,
            "delete_available": all(
                purchase.state in ("open", "dismissed")
                for purchase in self.review.read_purchases
            ),
            "error_code": self.error_code,
            "attention": self.attention,
            "duplicate_of": self.review.duplicate_of,
            "replayed": self.replayed,
            "read_pending": self.read_pending,
            "preparable": self.preparable,
            "enterable": self.enterable,
            "document_type": self.draft.document_type or "recibo",
            "expense_id": self.review.expense_id,
            **review_fields(self.review),
        }

    def detail(self, origin: RecordOrigin) -> dict[str, Any]:
        return {
            **self.summary(origin),
            "version": self.version,
            "draft_id": self.review.event_id,
            "evidence": None if self.entered_by_owner else evidence(self.review),
            "missing_fields": self.missing_fields,
            "due_on": None,
        }


def read_attention(event, *, document_parent: bool = False) -> dict:  # noqa: ANN001
    """Why a prepared receipt still needs a person, from what the read left on
    the draft: several purchases, none it could settle, or purchases the
    recorded expense does not cover (until a person records or settles them)."""

    business = event.resolution.get("business")
    if business is None:
        return {}
    resolution = BusinessResolution.model_validate(business)
    if event.state == "open" and (document_parent or resolution.read_purchases):
        attention = "several_purchases" if document_parent else _legacy_purchase_attention()
        return {
            "status": "needs_attention",
            "attention": attention,
            "error_code": (
                "several_purchases_found" if attention == "several_purchases"
                else "receipt_candidate_ambiguous"
            ),
        }
    if (
        event.state == "open"
        and resolution.read_total is not None
        and not isinstance(resolution.facts.amount, Known)
    ):
        return {
            "status": "needs_attention",
            "attention": "no_purchase_found",
            "error_code": "no_purchase_found",
        }
    if event.state == "accepted" and resolution.unrecorded_purchases():
        return {"attention": _legacy_purchase_attention(), "error_code": "purchases_unrecorded"}
    return {}


#: The receipt status a draft gives the row linked to it alone.
_DRAFT_STATUS = {
    "open": "review_ready",
    "accepting": "review_ready",
    "accepted": "confirmed",
    "dismissed": "dismissed",
}


def draft_status(state: str) -> ReceiptStatus:
    """The status a draft in ``state`` gives its row before what its read
    left. Only an open draft's read changes it."""

    return _DRAFT_STATUS.get(state, "review_ready")


def live_upload(source: str, status: str) -> bool:
    """An upload that can be a receipt: a document nobody disconnected."""

    return source == "statement" and status != "disconnected"


@dataclass(frozen=True)
class ReceiptHead:
    """A receipt one linked draft owns, as the heads read holds it. No
    row of its upload, its read or its draft's event was read."""

    upload_id: str
    draft: ListedDocument
    #: The upload is the second part of its receipt.
    receipt_part: bool
    #: The stored upload arrival when the reader asks for a day or latest arrival.
    saved_at: datetime | None = None


@dataclass(frozen=True)
class ReceiptDateHead:
    """The month-close day of a receipt one unambiguous bridge draft owns."""

    receipt: ReceiptHead
    day: date | None
    currency: str | None
    read_day: str | None


@dataclass(frozen=True)
class ReceiptHeads:
    """What one read of every upload's head says of a Business's receipts."""

    #: The receipts read by their head alone.
    closed: tuple[ReceiptHead, ...]
    #: Every other receipt's upload: its rows are read whole.
    whole: tuple[str, ...]
    #: The uploads that are supporting files and nothing else.
    supporting: frozenset[str]
    #: The acting person's seen mark by upload.
    seen: Mapping[str, str | None]
    #: The drafts of ``closed`` that no upload of ``whole`` links.
    unread: tuple[str, ...]
    #: Unambiguous open receipts read by date for the month close or preview.
    dates: tuple[ReceiptDateHead, ...] = ()

    @classmethod
    def of(cls, rows: Iterable[Mapping[str, Any]], *, dates: bool = False) -> ReceiptHeads:
        """From the heads read: one row for each draft an upload links, or
        one with no draft."""

        linked: dict[str, list[Mapping[str, Any]]] = {}
        for row in rows:
            linked.setdefault(row["upload_id"], []).append(row)
        supporting = frozenset(
            upload for upload, found in linked.items() if found[0]["supporting"]
        )
        single = {
            upload: head
            for upload, found in linked.items()
            if upload not in supporting
            and (dates or draft_status(found[0]["state"]) in CLOSED)
            and (head := _single_head(found)) is not None
        }
        closed = {
            upload: head for upload, head in single.items()
            if draft_status(head.draft.state) in CLOSED
        }
        by_date = {
            upload: ReceiptDateHead(
                head,
                date.fromisoformat(day) if (day := linked[upload][0]["draft_day"]) is not None else None,
                linked[upload][0]["draft_currency"], linked[upload][0]["read_day"],
            )
            for upload, head in single.items() if dates and upload not in closed
        }
        whole = tuple(
            upload for upload in linked
            if upload not in closed and upload not in by_date and upload not in supporting
        )
        held = {row["draft_id"] for upload in whole for row in linked[upload]}
        unread = {head.draft.id for head in closed.values()} | {
            head.receipt.draft.id for head in by_date.values()
        }
        return cls(
            tuple(closed.values()),
            whole,
            supporting,
            {upload: found[0]["completion_cursor"] for upload, found in linked.items()},
            tuple(sorted(unread - held)),
            tuple(by_date.values()),
        )


def _single_head(linked: Sequence[Mapping[str, Any]]) -> ReceiptHead | None:
    """One listed bridge draft owns a live receipt. Read whole if a rule
    needs more than the head holds: there is no stored receipt, more than
    one linked draft, an unlisted event, or a legacy review as the event
    a file observed or a possible duplicate an event names."""

    if len(linked) != 1:
        return None
    row = linked[0]
    if (
        not row["saved"]
        or not live_upload(row["source"], row["status"])
        or not row["listed"]
        or row["observed"]
        or row["named"]
    ):
        return None
    return ReceiptHead(
        row["upload_id"],
        ListedDocument(
            row["draft_id"], row["state"], row["created_at"], row["deleted"], row["facts"]
        ),
        bool(row["receipt_part"]),
        row.get("saved_at"),
    )


def draft_row(event, *, duplicate: bool, document_parent: bool = False) -> dict[str, Any]:  # noqa: ANN001
    """The status, attention and error code a draft gives the receipt row
    linked to it alone. The receipt list and the dossier both read the row
    here. ``duplicate``: the draft carries a duplicate warning nobody settled;
    an open draft says that before anything its read left."""

    row = {
        "status": draft_status(event.state),
        "attention": None,
        "error_code": None,
        **read_attention(event, document_parent=document_parent),
    }
    if event.state == "open" and duplicate:
        row.update(
            status="needs_attention",
            attention="duplicate",
            error_code="possible_duplicate",
        )
    return row


def review_fields(review: ReceiptReview) -> dict[str, str | None]:
    """The review's proposal under the Business wire names.

    The only reader of ``ReceiptFields``, so a rename there changes one place.
    """

    fields = review.fields
    if fields is None:
        return dict.fromkeys(REVIEW_FIELDS)
    return {
        "merchant": fields.note,
        "occurred_on": fields.occurred_on,
        "amount": fields.amount,
        "currency": fields.currency,
        "category_id": fields.category_id,
        "account_id": fields.account_id,
    }


def compose(
    draft: DocumentDraft,
    batch: ExtractionBatch | ListedRead | None,
    events: Iterable[Mapping[str, Any]],
    *,
    read_pending: bool,
) -> Receipt:
    """From a ``ListedRead`` the receipt has its summary and no detail."""

    # Lazy: the action package imports this module.
    from argus.domain.business.actions.mutations import read_refusal

    events = tuple(events)
    review = receipt_review(draft, batch, events)
    entered = entered_by_owner(batch)
    # A saved read, not an entry by hand, that is still waiting for its hand-off.
    waiting = batch is not None and not entered and review.blocker == "not_prepared"
    event = next((event for event in events if event["id"] == review.event_id), None)
    marker = deletion(draft.status, draft.resolution)
    if marker is None and event is not None:
        marker = deletion(event["state"], event["resolution"])
    return Receipt(
        draft,
        review,
        read_pending=read_pending,
        entered_by_owner=entered,
        deleted=marker,
        refusal=read_refusal(batch) if waiting else None,
    )


def read_date(review: ReceiptReview) -> str | None:
    """The date the receipt's own read found, kept even when the proposal
    has no fields (an ambiguous purchase)."""

    read = (review.evidence or {}).get("receipt")
    return None if read is None else read.get("occurred_on")


def evidence(review: ReceiptReview) -> dict[str, Any] | None:
    """What the receipt itself says. Review corrections never change it."""

    read = (review.evidence or {}).get("receipt")
    if read is None:
        return None
    return {
        "merchant": read["merchant"],
        "occurred_on": read["occurred_on"],
        "total": read["total"],
        "currency": read["currency"],
        "tax": read["tax"],
        "tip": read["tip"],
        "service": read["service"],
        "lines": [
            {"description": item["description"] or "", "amount": item["total"]}
            for item in read["items"]
        ],
    }


def updates(
    receipts: Iterable[Receipt],
    confirmed_at: Mapping[str, datetime],
    views: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Newest first. ``confirmed_at`` maps an expense id to when it was recorded.
    ``views`` are the receipts' overlaid summaries by id: when a receipt has
    one, its status, expense, cause and label come from there."""

    items = []
    for receipt in receipts:
        if receipt.id not in views:
            continue
        view = views[receipt.id]
        kind = _UPDATE_KINDS.get(view["status"])
        if kind is None:
            continue
        expense_id = view["expense_id"]
        items.append(
            {
                "id": f"{kind}:{receipt.id}",
                "kind": kind,
                "occurred_at": confirmed_at.get(
                    expense_id or "", receipt.draft.updated_at
                ),
                "receipt_id": receipt.id,
                "expense_id": expense_id,
                "error_code": view["error_code"],
                "attention": view["attention"],
                "label": view["title"],
            }
        )
    return sorted(items, key=lambda item: item["occurred_at"], reverse=True)
