from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any, get_args
from uuid import UUID

from loguru import logger
from psycopg.rows import dict_row
from pydantic import TypeAdapter

from argus.domain.business import receipt_documents as document_evidence
from argus.domain.business.actions import accepted_edit, document_ledger
from argus.domain.business.actions.duplicate_comparison import (
    compare_many,
    duplicate_revisions,
)
from argus.domain.business.actions.facts import facts_of
from argus.domain.business.actions.fiscal import (
    Twin,
    last_choices,
    repeat,
    repeated_comprobantes,
)
from argus.domain.business.actions.marks import draft_marks, fiscal_inclusion_available
from argus.domain.business.actions.refunds import refund_candidates
from argus.domain.business.amount_inheritance import (
    APPROVED,
    LinkedSources,
    inheritance_state,
    links_of,
    original_ncf,
    source_owned,
    written_from,
)
from argus.domain.business.annotations import (
    OWN_SOURCE_SQL,
    annotation_available,
    current_note,
)
from argus.domain.business.approved_facts import (
    APPROVAL_REVISION_VERSION,
    approved_revision_sql,
)
from argus.domain.business.authority import ActionError, Authorization
from argus.domain.business.bandeja_group import (
    BandejaReason,
    DraftStanding,
    confirmable_gaps,
    group_of,
    listo_gaps,
    refusing,
    upload_day,
    year_suggestion,
)
from argus.domain.business.config import (
    business_settlement_enabled,
    ecf_checks_panel_enabled,
)
from argus.domain.business.contracts.actions import APPROVAL_ACTION, DuplicateDecision
from argus.domain.business.contracts.authority import PersonName
from argus.domain.business.contracts.deletion import deletion
from argus.domain.business.contracts.dgii import (
    DeclarationSuggestions,
    DgiiDeclaration,
    PurchaseDeclaration,
    SalePaymentForm,
    SalesDeclaration,
    SuggestedAnswer,
    SuggestedField,
    SuggestionSource,
)
from argus.domain.business.contracts.dossier import (
    AccountChoice,
    ApprovalResult,
    AttachmentSource,
    BandejaStanding,
    Blocker,
    BusinessDossier,
    DetailReadiness,
    DraftRevision,
    DuplicateCandidate,
    EditableField,
    ReceiptDocumentList,
    ReceiptDocumentOrigin,
    ReceiptDocumentRow,
    RecordContext,
    RecordedApproval,
    ReviewQuestion,
    SourceEvidence,
    UnsettledApproval,
)
from argus.domain.business.contracts.facts import (
    BusinessAccountFunding,
    BusinessFacts,
    BusinessResolution,
    Known,
)
from argus.domain.business.dgii_form import sale_fields
from argus.domain.business.dgii_snapshot import account_types
from argus.domain.business.dgii_validation import purchase_calculated
from argus.domain.business.document_type import (
    SALE,
    DocumentType,
    direction,
    kind_disagrees,
)
from argus.domain.business.fact_blockers import (
    account_blocker,
    blockers,
    comprobante_type,
    record_note,
)
from argus.domain.business.fiscal_identity import identity_digits
from argus.domain.business.people import (
    actor_ids,
    actor_view,
    named,
    named_deletion,
    people,
)
from argus.domain.business.purchase_review import (
    AMOUNT_SIDES,
    blank_answer,
    declaration_from_facts,
    kept_off_606_purchase,
    net_amount,
    paying_account_type,
    read_side,
    sale_payment,
    states_declaration,
    takes_payment_split,
    takes_purchase_declaration,
)
from argus.domain.business.receipts import draft_row, record_title
from argus.domain.business.record_attachments import retained_source_ids
from argus.domain.business.record_origin import (
    OriginUpload,
    UploadIntake,
    dossier_parts,
    draft_arrivals,
    part_read_gap,
    record_origins,
    with_source_channels,
)
from argus.domain.business.review_flags import (
    NumberWitness,
    amounts_check,
    read_number,
    review_flags,
)
from argus.domain.business.rnc_registry import (
    DgiiRncRegistry,
    RncRegistrySnapshot,
    RncRegistryStatus,
)
from argus.domain.business.sent_by import member_sender
from argus.domain.business.transactions import ActionTransaction
from argus.domain.ingestion.documents.extractor import normalize_receipt_amounts
from argus.domain.ingestion.documents.store_postgres import reading_sql
from argus.domain.ingestion.receipt_review import duplicate_warning
from argus.domain.ingestion.reconcile.model import EventNotFound, ImportEvent
from argus.domain.request_reads import once

SOURCE = TypeAdapter(SourceEvidence)


def record_context(tx: ActionTransaction) -> RecordContext:
    """The Business's accounts and what the caller may do, read once in a
    request that only reads."""

    return once(record_key(tx.authorization), lambda: _record_context(tx))


def record_key(live: Authorization) -> tuple:
    """What ``record_context`` keeps its answer under for this proof."""

    return ("record_context", live.context.actor.space_id, live.context.owner_id, live.capabilities)


def _record_context(tx: ActionTransaction) -> RecordContext:
    rows = tx.rows(
        "select id,nickname,type,currency from public.financial_accounts"
        " where owner_space_id=%s and user_id=%s and not archived order by created_at,id",
        (tx.context.actor.space_id, tx.context.owner_id),
    )
    return RecordContext(
        space_id=tx.context.actor.space_id,
        space_name=tx.context.space_name,
        accounts=tuple(AccountChoice.model_validate(row) for row in rows),
        capabilities=tx.authorization.capabilities,
    )


def rnc_registry(tx: ActionTransaction) -> DgiiRncRegistry:
    return DgiiRncRegistry.for_connection(tx.connection)


def review_questions(
    tx: ActionTransaction, draft_ids: Sequence[UUID]
) -> dict[str, tuple[ReviewQuestion, ...]]:
    """The questions of each draft by id, oldest first. A draft with none has
    no entry."""

    rows = tx.rows(
        "select id,draft_id,field,asked_of,channel,state,prompt,allowed_answers,"
        " answer_source_id,created_at from public.business_questions"
        " where space_id=%s and draft_id=any(%s) order by created_at,id",
        (tx.context.actor.space_id, list(draft_ids)),
    )
    found: dict[str, list[ReviewQuestion]] = {}
    for row in rows:
        question = ReviewQuestion.model_validate(row)
        found.setdefault(str(question.draft_id), []).append(question)
    return {draft_id: tuple(questions) for draft_id, questions in found.items()}


def _fiscal_records(tx: ActionTransaction, activities: list[dict[str, Any]]):  # noqa: ANN202
    """The approved records as the 606 validation reads its originals."""

    from argus.domain.business.dgii_snapshot import fiscal_snapshot

    with tx.connection.cursor(row_factory=dict_row) as cursor:
        records, _rnc, _name = fiscal_snapshot(cursor, tx.context, activities)
    return records


def approval_of(
    receipt: Mapping[str, Any] | None,
    activity_id: UUID | None,
    approved_revision: Callable[[int], int],
    found: Mapping[str, PersonName | None],
) -> ApprovalResult | None:
    """What the latest approval receipt says: recorded once the draft holds its
    activity, else the unsettled outcome it left, else nothing to show.
    ``approved_revision`` reads the revision approved at a reviewed version;
    ``found`` names the receipt's people."""

    if receipt is None:
        return None
    version = receipt["command"]["request"]["version"]
    outcome = receipt["outcome"] or {}
    if activity_id:
        return RecordedApproval(
            activity_id=activity_id,
            reviewed_version=version,
            approved_revision=approved_revision(version),
            approved_at=receipt["created_at"],
            actor=actor_view(receipt["actor"], found),
        )
    if outcome.get("outcome") == "outcome_unknown":
        return UnsettledApproval(
            status="outcome_unknown", reviewed_version=version, code=outcome["code"]
        )
    if outcome.get("outcome") not in {None, "applied", "replayed"}:
        return UnsettledApproval(
            status="failed",
            reviewed_version=version,
            code=outcome.get("code", "approval_failed"),
        )
    return None


#: The receipts of a draft's approvals, in a Business and draft given in that order.
_APPROVAL_ACTION = "a.command->>'action' in ('approve_expense','approve_income','approve_refund')"
_APPROVAL_RECEIPTS = (
    " from public.business_action_receipts a where a.space_id=%s and "
    + _APPROVAL_ACTION + " and a.command->>'draft_id'=%s"
)


def approval_receipts(tx: ActionTransaction, event: ImportEvent) -> list[dict[str, Any]]:
    """The draft's latest approval receipt: the one it points at, else the
    newest one that names it."""

    pointer = event.resolution.get("approval_receipt")
    approval_filter = "" if pointer is None else " and a.actor_id=%s and a.idempotency_key=%s"
    approval_params = () if pointer is None else (pointer["actor_id"], pointer["key"])
    return tx.rows(
        "select a.actor,a.command,a.outcome,a.created_at"
        + _APPROVAL_RECEIPTS
        + approval_filter
        + " order by a.created_at desc limit 1",
        (tx.context.actor.space_id, event.id, *approval_params),
    )


def approval_revisions(tx: ActionTransaction, draft_id: UUID) -> frozenset[int]:
    """The versions at which this draft's approvals may have written their own
    revision. An approval refused before its claim wrote none, and a person's
    write that took that version carries the evidence of its command."""

    rows = tx.rows(
        f"select {APPROVAL_REVISION_VERSION} as version" + _APPROVAL_RECEIPTS,
        (tx.context.actor.space_id, str(draft_id)),
    )
    return frozenset(row["version"] for row in rows)


def _approval_dates(tx: ActionTransaction, events: Sequence[ImportEvent]) -> dict[str, datetime]:
    accepted = [event for event in events if event.state == "accepted"]
    if not accepted:
        return {}
    pointers = [event.resolution.get("approval_receipt") or {} for event in accepted]
    return {
        row["draft_id"]: row["created_at"] for row in tx.rows(
            "select distinct on (wanted.draft_id) wanted.draft_id,a.created_at"
            " from public.business_action_receipts a join"
            " unnest(%s::text[],%s::uuid[],%s::text[]) wanted(draft_id,actor,key)"
            " on a.command->>'draft_id'=wanted.draft_id"
            " where a.space_id=%s and " + _APPROVAL_ACTION
            + " and (wanted.actor is null or (a.actor_id=wanted.actor and a.idempotency_key=wanted.key))"
            " order by wanted.draft_id,a.created_at desc",
            ([event.id for event in accepted], [p.get("actor_id") for p in pointers],
             [p.get("key") for p in pointers], tx.context.actor.space_id),
        )
    }


def duplicate_candidates(
    tx: ActionTransaction,
    event: ImportEvent,
    pending: tuple[str, ...],
    repeated: tuple[Twin, ...],
    *,
    can_prepare: bool,
    can_delete: bool,
    intake: UploadIntake,
) -> tuple[DuplicateCandidate, ...]:
    """The documents this open draft may repeat, each with why and what the
    reader may decide. ``pending`` are the read-facts warnings still open; a
    read-facts pair settled as different purchases is none until its evidence
    changes. A shared RNC and fiscal number is one comprobante: it is the
    stronger reason when both hold, no answer settles it, and keeping one is
    the only decision."""

    if event.state != "open":
        return ()
    warned = event.attention in (None, "possible_duplicate") and bool(
        (event.attention_detail or {}).get("basis") == "read_facts"
        or event.resolution.get("different_purchases")
    )
    read = pending if warned else ()
    fiscal = tuple(str(twin.id) for twin in repeated)
    ids = list(dict.fromkeys((*read, *fiscal)))
    if not ids:
        return ()
    found = {
        other.id: other for other in tx.imports.events_of(("open", "accepted"), ids, [])
        if "business" in other.resolution
    }
    others = [found[other_id] for other_id in ids if other_id in found]
    comparisons = compare_many(tx, event, others, _approval_dates(tx, others), intake)
    candidates = []
    for other in others:
        other_id = other.id
        decisions: tuple[DuplicateDecision, ...] = ()
        if other_id in read and other_id not in fiscal and can_prepare:
            decisions += ("different_purchase",)
        if can_delete:
            decisions += ("same_purchase",)
        candidates.append(
            DuplicateCandidate(
                draft_id=other.id,
                version=other.version,
                basis="fiscal_number" if other_id in fiscal else "read_facts",
                decisions=decisions,
                comparison=comparisons[other_id],
            )
        )
    return tuple(candidates)


def bandeja_standing(
    row: Mapping[str, Any], standing: DraftStanding | None, *, accepting: bool
) -> tuple[BandejaStanding, tuple[BandejaReason, ...], tuple[BandejaReason, ...]]:
    """The draft's Bandeja standing, every gap behind it and the ones a person
    may accept over, by the rule the receipt list reads. A record in attention
    that no row of the rule finds, such as a read that failed, has its reason
    as its one gap. ``row`` is the receipt row linked to this draft alone:
    what ``receipts.draft_row`` gives it, its deleted mark and its read."""

    found = group_of(row, standing, accepting=accepting)
    group = BandejaStanding(
        group=found["group"], reason=found["reason"], label=found["label"]
    )
    if standing is None or found["group"] != "attention":
        return group, (), ()
    reason = found["reason"]
    gaps = listo_gaps(standing) or ((reason,) if reason else ())
    return group, gaps, confirmable_gaps(standing)


def supplier_registry_read(
    tx: ActionTransaction, facts: BusinessFacts
) -> tuple[RncRegistrySnapshot, RncRegistryStatus | None]:
    """What the DGII register says of the supplier RNC the draft holds."""

    rnc = facts.fiscal.rnc if facts.fiscal else None
    digits = identity_digits(rnc.value) if isinstance(rnc, Known) else None
    if not digits:
        return RncRegistrySnapshot(), None
    answer = rnc_registry(tx).read(digits)
    return RncRegistrySnapshot({digits: answer.record}), answer.status


def pending_receipt_duplicates(tx: ActionTransaction, event: ImportEvent) -> tuple[str, ...]:
    """The pending repeats with the current Business attachment evidence."""

    from argus.domain.business.actions.duplicate_resolution import (
        pending_receipt_duplicates_for,
    )

    return pending_receipt_duplicates_for(tx, [event]).get(event.id, ())


def workflow_blockers(
    tx: ActionTransaction,
    event: ImportEvent,
    facts: BusinessFacts,
    accounts: tuple[AccountChoice, ...],
    questions: tuple[ReviewQuestion, ...],
    *,
    pending: tuple[str, ...] | None = None,
) -> tuple[list[Blocker], tuple[str, ...]]:
    """Shared fact, question and duplicate readiness, independent of reader role."""
    blocked = blockers(facts, accounts)
    if event.state == "open" and kind_disagrees(
        (event.resolution.get("business") or {}).get("document_type", "recibo"), facts
    ):
        blocked.append(Blocker(code="activity_kind_unsupported", field="kind"))
    expense = isinstance(facts.kind, Known) and facts.kind.value == "expense"
    if event.state == "open" and expense:
        # Only an open expense waits for an account approval may record on: a
        # recorded one keeps the account it was written to.
        held = account_blocker(facts, accounts)
        if held is not None:
            blocked.append(held)
    if any(
        q.state in {"open", "owner_does_not_know", "waiting_for_window"}
        for q in questions
    ):
        blocked.append(Blocker(code="business_questions_unresolved"))
    if event.state != "open":
        blocked.append(Blocker(code="business_draft_not_open"))
    duplicate_ids = pending_receipt_duplicates(tx, event) if pending is None else pending
    if (
        duplicate_warning(
            event.attention, event.possible_duplicates, lambda: duplicate_ids
        )
        or duplicate_ids
    ):
        # Settled only by a person: the draft stays reviewable, never approvable.
        blocked.append(Blocker(code="possible_duplicate"))
    return blocked, tuple(duplicate_ids)


def _approved_facts(tx: ActionTransaction) -> Callable[[str], BusinessFacts | None]:
    def read(activity_id: str) -> BusinessFacts | None:
        rows = tx.rows(
            "select resolution->'business'->'facts' as facts"
            " from public.financial_import_events where user_id=%s and owner_space_id=%s"
            " and activity_id=%s and state='accepted'",
            (tx.context.owner_id, tx.context.actor.space_id, activity_id),
        )
        return BusinessFacts.model_validate(rows[0]["facts"]) if rows else None

    return read


def _paying_account_type(tx: ActionTransaction, facts: BusinessFacts) -> str | None:
    """The type of the Business account a person stated paid the record."""

    if not isinstance(facts.funding, Known) or not isinstance(facts.funding.value, BusinessAccountFunding):
        return None
    return paying_account_type(facts, account_types(tx.connection, tx.context))


def linked_original(
    tx: ActionTransaction,
    state: str,
    facts: BusinessFacts,
    declaration: DgiiDeclaration | None,
) -> LinkedSources:
    """What a stored declaration follows: the credit note's original, and
    never a suggestion or the account's Forma de pago, which a person's write
    or an approval saves. Once the draft is not open, the amounts alone."""

    if links_of(state) is APPROVED:
        return APPROVED
    return replace(links_of(state), original_ncf=original_ncf(facts, declaration, _approved_facts(tx)))


def review_sources(
    tx: ActionTransaction,
    draft_id: UUID | str,
    state: str,
    facts: BusinessFacts,
    stored: DgiiDeclaration | None,
    document_type: DocumentType,
    shown: DeclarationSuggestions | None = None,
) -> LinkedSources:
    """What ``written_from`` reads beyond the draft to show its declaration:
    the one reader behind the dossier, a write to the declaration and the
    approval. An open expense the 606 takes starts from the declaration its
    facts state, and an answer the server suggests stays a suggestion until
    the approval. A draft that is not open keeps what was saved.

    ``shown`` is the suggestions a person approving saw, in place of the
    server's own read now. One is refused when its answer is no longer blank
    or the approval saves no 606 declaration: the record changed.

    An approved expense saved with no declaration reports the one its facts
    state, as the 606 does (``fiscal_snapshot``)."""

    stated = states_declaration(document_type, facts)
    reviewing = state == "open" and stated
    unsaved = state == "accepted" and stored is None and stated
    built = (
        declaration_from_facts(facts, _paying_account_type(tx, facts))
        if reviewing or unsaved
        else None
    )
    if state == "accepted":
        return replace(APPROVED, built=built, approved_type=document_type)
    if links_of(state) is APPROVED:
        return APPROVED
    purchase = stored if isinstance(stored, PurchaseDeclaration) else None
    # A suggestion shows only where the approval saves it: on a declaration
    # the person saved, or on the one built from the facts, and never on a
    # purchase the 606 never lists, which has no 606 answers.
    offers = (
        reviewing
        and (purchase is not None or built is not None)
        and not kept_off_606_purchase(document_type, facts)
    )
    sale = direction(document_type) is SALE and state == "open"
    sale_payment_available = sale and record_note(facts, stored) != "credit"
    if shown is None:
        if sale:
            shown = offered_suggestions(
                tx, draft_id, stored, sale=True, sale_payment_available=sale_payment_available
            )
        else:
            shown = offered_suggestions(tx, draft_id, stored) if offers else DeclarationSuggestions()
    elif any(
        getattr(shown, field) is not None
        and not (
            (sale if field in _SALE_FIELDS else offers)
            and (field != "sale_payment" or sale_payment_available)
            and _takes_suggestion(stored, field)
        )
        for field in get_args(SuggestedField)
    ):
        raise ActionError("invalid_input", "suggestion_stale")
    return replace(
        links_of(state),
        suggestions=shown,
        original_ncf=original_ncf(facts, stored, _approved_facts(tx)),
        built=built,
        sale=sale,
    )


def shown_bill_mark(resolution: BusinessResolution) -> str | None:
    """The due-notice mark a person sees. Factura por pagar and Factura pagada
    are settlement state, so none shows while settlement is off; the draft
    keeps the mark the read gave it."""

    return resolution.bill_mark if business_settlement_enabled() else None


#: Where each suggested answer comes from, best first. A read is ``receipt``
#: when the receipt prints the answer and ``reading`` when the reader works it out.
_SUGGESTION_SOURCES: dict[SuggestedField, tuple[SuggestionSource, ...]] = {
    "payment_method": ("receipt", "last_choice"),
    "category": ("last_choice", "reading"),
    "amount_side": ("last_choice", "reading"),
    "income_type": ("last_choice",),
    "sale_payment": ("receipt", "last_choice"),
}
#: The read's own name for each answer.
_READ_FIELD: dict[SuggestedField, str] = {
    "payment_method": "payment_form",
    "category": "expense_type",
    "amount_side": "receipt_kind",
}


_SALE_FIELDS = ("income_type", "sale_payment")
_READ_SALE_PAYMENT = {
    "01": "cash",
    "02": "bank",
    "03": "card",
    "04": "credit",
    "05": "barter",
}


def _takes_suggestion(declaration: DgiiDeclaration | None, field: SuggestedField) -> bool:
    """Whether the draft takes a suggestion for ``field``: its answer is
    blank. The side always does, since a typed amount holds its own side
    apart from the suggested one."""

    if field == "income_type":
        return (
            not isinstance(declaration, SalesDeclaration)
            or declaration.income_type is None
        )
    if field == "sale_payment":
        return not isinstance(declaration, SalesDeclaration) or not any(
            getattr(declaration, bucket) is not None
            for bucket in get_args(SalePaymentForm)
        )
    purchase = declaration if isinstance(declaration, PurchaseDeclaration) else None
    return field == "amount_side" or blank_answer(purchase, field)


def best_suggestion(
    field: SuggestedField, read: str | None, remembered: Callable[[], str | None]
) -> dict[str, str] | None:
    """The answer to suggest with its source. ``read`` is what the reader read
    on this draft's receipt; ``remembered`` reads the last choice for its RNC."""

    for source in _SUGGESTION_SOURCES[field]:
        value = remembered() if source == "last_choice" else read
        if value:
            return {"value": value, "source": source}
    return None


def newest_read(
    tx: ActionTransaction, draft_id: UUID | str, *, with_receipt: bool
) -> tuple[UUID, dict] | None:
    """The draft's newest stored read, its whole batch as saved, and the
    source it came from. With ``with_receipt`` only a read that kept receipt
    details counts; without it, the newest read of all, the one the draft's
    last preparation used. None for a draft no such read reaches. The read of
    two joined files is the record's once it landed, and until then the read
    the record had."""

    child = document_evidence.child_read(tx, draft_id)
    reading = reading_sql("d")
    kept = f"{reading}->'receipt'" if with_receipt else reading
    rows = tx.rows(
        f"select s.id as source_id,{reading} as batch"
        " from public.business_draft_sources l join public.business_sources s"
        " on s.id=l.source_id and s.space_id=l.space_id"
        " join public.financial_document_extractions d on d.connection_id=s.connection_id"
        " join public.financial_source_connections c on c.id=s.connection_id"
        " and c.owner_space_id=s.space_id"
        " where l.space_id=%s and l.draft_id=%s and s.kind='attachment' and c.user_id=%s"
        f" and {OWN_SOURCE_SQL}"
        f" and jsonb_typeof({kept})='object'"
        " and (d.pair_read is null or d.pair_read ? 'landed')"
        + (" and l.receipt_part" if child else "")
        + " order by l.receipt_part desc,s.received_at desc,s.id desc limit 1",
        (tx.context.actor.space_id, draft_id, tx.context.owner_id),
    )
    if rows:
        return rows[0]["source_id"], rows[0]["batch"]
    if child:
        return child.source_id, document_evidence.child_batch(child.evidence).model_dump(
            mode="json"
        )
    return None


def _read_answers(tx: ActionTransaction, draft_id: UUID) -> Mapping[str, str | None]:
    """What the reader read for each answer on the draft's newest receipt."""

    read = newest_read(tx, draft_id, with_receipt=True)
    if read is None:
        return {}
    answers = {field: read[1]["receipt"].get(name) for field, name in _READ_FIELD.items()}
    return {
        **answers,
        "amount_side": read_side(answers["amount_side"]),
        "sale_payment": _READ_SALE_PAYMENT.get(answers["payment_method"]),
    }


def offered_suggestions(
    tx: ActionTransaction,
    draft_id: UUID,
    declaration: DgiiDeclaration | None,
    *,
    sale: bool = False,
    sale_payment_available: bool = False,
) -> DeclarationSuggestions:
    """The suggestion for each answer the draft has not got, from what the
    reader read and the last choice for this RNC: what the dossier shows and
    what a bulk approval saves."""

    blank: tuple[SuggestedField, ...] = tuple(
        field
        for field in get_args(SuggestedField)
        if (field in _SALE_FIELDS) == sale
        and (field != "sale_payment" or sale_payment_available)
        and _takes_suggestion(declaration, field)
    )
    read = _read_answers(tx, draft_id)
    remembered = last_choices(tx, draft_id, blank)
    return DeclarationSuggestions.model_validate(
        {
            field: best_suggestion(
                field, read.get(field), lambda field=field: remembered.get(field)
            )
            for field in blank
        }
    )


def log_changed_suggestions(
    tx: ActionTransaction,
    draft_id: UUID | str,
    stored: DgiiDeclaration | None,
    declared: DgiiDeclaration | None,
) -> None:
    """The accuracy signal: a write over ``stored`` gives an answer other
    than the one the server suggested, whether or not an approval saved it."""

    if not isinstance(declared, PurchaseDeclaration):
        return
    before = stored if isinstance(stored, PurchaseDeclaration) else None
    answered = {
        field: answer
        for field in get_args(SuggestedAnswer)
        if (answer := getattr(declared, field)) is not None
        and answer != getattr(before, field, None)
    }
    typed = [
        side
        for side in AMOUNT_SIDES
        if (amount := getattr(declared, side)) is not None
        and amount != getattr(before, side, None)
    ]
    if not answered and not typed:
        return
    offered = offered_suggestions(tx, draft_id, before)
    side = offered.amount_side
    if typed and side is not None and typed != [f"{side.value}_amount"]:
        logger.info("business_suggestion_changed field=amount_side source={}", side.source)
    for field, answer in answered.items():
        shown = getattr(offered, field)
        if shown is not None:
            source = shown.source if shown.value != answer else None
        else:
            source = before.suggestion_sources.get(field) if before else None
        if source is not None:
            logger.info("business_suggestion_changed field={} source={}", field, source)


def _editable_fields(
    tx: ActionTransaction,
    event: ImportEvent,
    link: document_ledger.LinkReason | None,
    resolution: BusinessResolution,
    facts: BusinessFacts,
) -> tuple[EditableField, ...]:
    fields: tuple[EditableField, ...] = (
        "business_share", "receipt_state", "rnc", "itbis", "net_amount", "legal_tip", "discount", "due_on"
    )
    if event.state == "open" or (
        isinstance(resolution.dgii, PurchaseDeclaration)
        and resolution.dgii.actual_refund
        and facts.kind.value == "expense"
    ):
        fields += ("actual_refund",)
    if link != "sale_credit":
        fields += ("fiscal_number", "modified_ncf")
    if event.state == "open":
        return fields + (
            "kind", "amount", "currency", "occurred_on", "counterparty", "funding",
            "category_id", "document_type",
        )
    return fields + accepted_edit.editable_posting_fields(tx, event, link)


def _document_list(
    tx: ActionTransaction, parent: ImportEvent, source: document_evidence.ReceiptDocumentSource
) -> ReceiptDocumentList:
    from argus.domain.business.actions.duplicate_resolution import (
        pending_receipt_duplicates_for,
    )
    from argus.domain.business.actions.listos import bandeja_draft_standings

    links = document_evidence.creations(tx, parent.id)
    children = {
        UUID(event.id): event
        for event in tx.imports.events_of(
            ("open", "accepting", "accepted", "dismissed"),
            list(map(str, links.values())),
            [],
        )
    } if links else {}
    opened = {key: event for key, event in children.items() if event.state == "open"}
    pending = pending_receipt_duplicates_for(tx, children.values())
    standings = bandeja_draft_standings(
        tx, opened.values(), draft_arrivals(tx, list(opened)), pending=pending
    )

    def child_group(child: ImportEvent | None) -> BandejaStanding | None:
        if child is None:
            return None
        group, _, _ = bandeja_standing(
            {
                **draft_row(child, duplicate=duplicate_warning(
                    child.attention, child.possible_duplicates, lambda: pending.get(child.id, ())
                )),
                "deleted": deletion(child.state, child.resolution),
            },
            standings.get(child.id),
            accepting=child.state == "accepting",
        )
        return group

    observations = (
        document_evidence.document_observation(document, normalize_receipt_amounts(document.receipt))
        for document in source.read.receipt_documents
    )
    return ReceiptDocumentList(
        create_available=document_evidence.create_available(
            tx, parent.id, source,
            open_parent=parent.state == "open", remaining=len(links) < len(source.read.receipt_documents),
        ),
        converted=bool(links),
        documents=tuple(
            ReceiptDocumentRow(
                index=index, page=entry.page, merchant=entry.merchant,
                occurred_on=entry.occurred_on, amount=entry.amount,
                currency=entry.currency, draft_id=links.get(index),
                bandeja_group=child_group(children.get(links.get(index))),
            )
            for index, entry in enumerate(observations, 1)
        ),
    )


def dossier(
    tx: ActionTransaction,
    draft_id: UUID,
    ledger: Callable[[], list[dict[str, Any]]] | None = None,
) -> BusinessDossier:
    """The draft as a person reviews it. ``ledger`` reads the Business's money
    activities when the draft may refund a purchase; without it the dossier
    names no refund candidates."""

    try:
        event = tx.imports.event(str(draft_id))
    except EventNotFound:
        raise ActionError("not_found", "business_record_not_found") from None
    marker = deletion(event.state, event.resolution)
    if marker:
        marker.require_available()
    parent = document_evidence.parent_source(tx, draft_id)
    document_list = _document_list(tx, event, parent) if parent else None
    child = document_evidence.child_read(tx, draft_id, with_siblings=True) if parent is None else None
    facts = facts_of(event)
    questions = review_questions(tx, [draft_id]).get(str(draft_id), ())
    history = tx.rows(
        "select draft_id,version,actor,before_facts as before,after_facts as after,"
        " source_ids,turn_key,created_at,before_dgii,after_dgii,before_due_on,after_due_on,before_current_note,after_current_note,reason,"
        " supporting_change,supporting_filename,before_document_type,after_document_type,part_change,"
        " (select d.draft->>'filename' from public.financial_document_extractions d"
        " join public.financial_source_connections c on c.id=d.connection_id and c.user_id=d.user_id"
        " where c.owner_space_id=r.space_id and d.connection_id=(r.part_change->>'other_receipt_id')::uuid)"
        " as part_other_filename"
        " from public.business_draft_revisions r"
        " where space_id=%s and draft_id=%s order by version",
        (tx.context.actor.space_id, draft_id),
    )
    allow_siblings = (
        " and not argus_private.business_receipt_document_siblings("
        "l.space_id,s.connection_id,l.draft_id,{other})" if child else ""
    )
    source_rows = tx.rows(
        "select s.id,s.kind,s.channel,s.received_at,s.text_content,s.connection_id,d.draft,c.lease_until,"
        f" {OWN_SOURCE_SQL} as own,l.receipt_part,"
        " case when l.receipt_part then d.pair_read end as pair_read,"
        " exists (select 1 from public.business_draft_sources l2"
        " join public.business_sources s2 on s2.id=l2.source_id and s2.space_id=l2.space_id"
        " where l2.space_id=l.space_id and s2.connection_id=s.connection_id and l2.draft_id<>l.draft_id"
        + allow_siblings.format(other="l2.draft_id")
        + " union select 1 from public.financial_import_observations o"
        " where o.connection_id=s.connection_id and o.event_id<>l.draft_id"
        + allow_siblings.format(other="o.event_id") + ") as shared"
        " from public.business_draft_sources l join public.business_sources s"
        " on s.id=l.source_id and s.space_id=l.space_id"
        " left join public.financial_document_extractions d on d.connection_id=s.connection_id"
        " left join public.financial_source_connections c on c.id=d.connection_id and c.user_id=d.user_id"
        " where l.space_id=%s and l.draft_id=%s order by s.received_at,s.id",
        (tx.context.actor.space_id, draft_id),
    )
    evidence = []
    for row in source_rows:
        value = {name: row[name] for name in ("id", "kind", "channel", "received_at")}
        if row["kind"] == "attachment":
            metadata = row["draft"]
            if metadata is None:
                raise ActionError("invalid_input", "document_source_unavailable")
            value.update(
                connection_id=row["connection_id"],
                filename=metadata.get("filename"),
                media_type=metadata["media_type"],
                received_at=metadata["created_at"],
            )
        else:
            value["text"] = row["text_content"]
        evidence.append(SOURCE.validate_python(value))
    context = record_context(tx)
    blocked, duplicate_ids = workflow_blockers(
        tx, event, facts, context.accounts, questions
    )
    approvals = approval_receipts(tx, event)
    decided = duplicate_revisions(tx, evidence)
    found = people(
        tx.connection,
        tx.authorization,
        actor_ids([row["actor"] for row in (*history, *approvals)]),
    )
    approved = approval_revisions(tx, draft_id)
    revisions = tuple(
        DraftRevision.model_validate(
            {
                **row,
                "actor": actor_view(row["actor"], found),
                "duplicate": next(
                    (decided[i] for i in row["source_ids"] if i in decided), None
                ),
                "approval": row["version"] in approved and not row["source_ids"],
            }
        )
        for row in history
    )

    def approved_revision(reviewed: int) -> int:
        [row] = tx.rows(
            approved_revision_sql("%s", "%s", "%s"),
            (draft_id, tx.context.actor.space_id, reviewed),
        )
        return row["version"]

    approval = approval_of(
        approvals[0] if approvals else None,
        event.activity_id if event.accept_key else None,
        approved_revision,
        found,
    )
    resolution = BusinessResolution.model_validate(event.resolution["business"])
    registry, registry_status = supplier_registry_read(tx, facts)
    linked = review_sources(
        tx, draft_id, event.state, facts, resolution.dgii, resolution.document_type
    )
    declaration = written_from(
        facts, resolution.dgii, resolution.fiscal_overrides, resolution.bill_mark, linked
    )
    can_prepare = "prepare" in tx.authorization.capabilities
    can_annotate = parent is None and annotation_available(tx.authorization, event)
    facts_editable = parent is None and can_prepare and (
        event.state == "open"
        or (event.state == "accepted" and "approve" in tx.authorization.capabilities)
    )
    declaration_editable = facts_editable and takes_purchase_declaration(
        resolution.document_type, facts
    )
    from argus.domain.business.actions.document_deletion import reading_uploads
    from argus.domain.business.supporting_files import supporting_state

    deleted = named_deletion(
        marker,
        people(tx.connection, tx.authorization, [marker and marker.actor.actor_id]),
    )
    link = (
        document_ledger.linked_reason(tx, event, UUID(event.activity_id))
        if event.state == "accepted" and "approve" in tx.authorization.capabilities
        else None
    )
    editable_fields = (
        _editable_fields(tx, event, link, resolution, facts)
        if facts_editable and tx.context.actor.actor_kind == "member"
        else ()
    )
    pending = reading_uploads(tx, source_rows)
    in_flight = event.state in ("open", "accepted") and bool(pending)
    reading = event.state == "open" and in_flight
    delete_available = (
        "approve" in tx.authorization.capabilities
        and not any(row["shared"] for row in source_rows)
        and not in_flight
        and not (document_list and document_list.converted)
        and (
            event.state == "open"
            or (
                event.state == "accepted"
                and link is None
            )
        )
    )
    repeated = (
        repeated_comprobantes(tx, [event]).get(draft_id, ())
        if event.state == "open" else ()
    )
    retained = retained_source_ids(tx, [draft_id])
    has_files = any(isinstance(item, AttachmentSource) for item in evidence)
    intake = (
        UploadIntake.stored(tx)
        if has_files or duplicate_ids or repeated
        else UploadIntake(frozenset(), {})
    )
    arrival = draft_arrivals(tx, [draft_id], intake).get(draft_id)
    uploaded = upload_day(arrival.received_at if arrival else None)
    suggestion = year_suggestion(facts, uploaded)
    from argus.domain.business.actions.listos import (
        AttachmentRead,
        attachment_reads,
        draft_standing,
    )

    witness = NumberWitness(
        qr=resolution.dgii_qr,
        read=read_number(
            (row["actor"]["actor_kind"], (row["after"] or {}).get("fiscal"))
            for row in history
        ),
    )
    flags = review_flags(facts, registry, declaration=resolution.dgii, witness=witness)
    standing = None
    if parent is None and event.state == "open" and not reading:
        standing = draft_standing(
            tx, event, resolution,
            blocked=blocked,
            flags=flags,
            read=attachment_reads(tx, [draft_id]).get(draft_id, AttachmentRead()).state,
            repeated=repeat(repeated),
            uploaded=uploaded,
            every_gap=True,
        )
    from argus.domain.business.reporting_store import read_record_detail

    row = (
        read_record_detail(tx, event.activity_id)
        if event.state == "accepted" and event.activity_id
        else None
    )
    primary = next((row for row in source_rows if arrival and row["id"] == arrival.file_source_id), None)
    source = None
    message_senders = {}
    if primary:
        source = OriginUpload.model_validate(primary["draft"])
    elif evidence:
        source = next((item for item in evidence if arrival and item.id == arrival.first_source_id), None)
        if source:
            actor = next(
                (entry["actor"] for entry in history if source.id in entry["source_ids"]),
                None,
            )
            if actor and actor["actor_kind"] == "member":
                actor_id = actor["actor_id"]
                message_senders[str(source.id)] = member_sender(actor_id, named(found, actor_id))
    # The record's original files, as the part commands load them.
    originals = [row for row in source_rows if row["own"] and row["kind"] == "attachment"]
    uploads = [OriginUpload.model_validate(row["draft"]) for row in originals]
    origins = record_origins(
        tx, [*uploads, *([source] if source and not primary else [])], intake, message_senders
    )
    origin = None
    if source:
        key = source.connection_id if isinstance(source, OriginUpload) else str(source.id)
        origin = origins[key].model_copy(update={"received_at": arrival.received_at})
    from argus.domain.business.actions import parts

    add_part_available = parent is None and event.state == "open" and event.id in parts.joinable(
        tx, {event.id: facts}, adding=True
    )
    separate_available = parent is None and parts.separable(
        tx, event.state, [row["receipt_part"] for row in originals]
    )
    record_parts = dossier_parts(
        originals,
        origins,
        reading=pending,
        may_read_again=lambda: parent is None and parts.may_read_again(tx, event.state),
    )
    group, gaps, confirmable = bandeja_standing(
        {
            **draft_row(
                event,
                document_parent=parent is not None,
                duplicate=parent is None and duplicate_warning(
                    event.attention, event.possible_duplicates, lambda: duplicate_ids
                ),
            ),
            "deleted": deleted,
            "read_pending": reading,
        },
        standing,
        accepting=event.state == "accepting",
    )
    # An accept goes through now: as the record is, or naming every gap.
    approvable = (
        parent is None
        and event.state == "open"
        and "approve" in tx.authorization.capabilities
        and group.group in ("listo", "attention")
        and part_read_gap(record_parts) is None
        and not refusing(gaps, confirmable, gaps)
    )
    if document_list and document_list.converted:
        group = BandejaStanding(group=None, reason=None, label=None)
    dossier = BusinessDossier(
        document_list=document_list,
        document_origin=ReceiptDocumentOrigin(
            parent_draft_id=child.parent_draft_id,
            index=child.index,
            count=child.count,
            page=child.evidence.page,
            area=child.evidence.area,
            siblings=child.siblings,
        ) if child else None,
        add_part_available=add_part_available,
        separate_available=separate_available,
        hand_edits=separate_available and parts.hand_edits_since_link(tx, draft_id),
        **DetailReadiness.from_codes(
            row.missing if row else (), gaps, standing.side if standing else None
        ).model_dump(),
        origin=origin,
        parts=record_parts,
        **record_title(facts.counterparty.value, origin.filename if origin else None),
        original_connection_id=(primary["connection_id"] if primary and str(primary["id"]) in retained else None),
        retained_source_ids=tuple(item.id for item in evidence if str(item.id) in retained),
        deleted=deleted,
        delete_available=delete_available,
        restore_available=not (document_list and document_list.converted)
        and deleted is not None
        and deleted.can_restore()
        and "approve" in tx.authorization.capabilities,
        **context.model_dump(),
        current_note=current_note(event),
        note_edit_available=can_annotate,
        **supporting_state(tx, draft_id, can_annotate),
        annotation_unavailable_reason=None
        if can_annotate
        else "business_annotation_unavailable",
        draft_id=draft_id,
        version=event.version,
        review_state=event.state,
        facts=facts,
        net_amount=net_amount(facts, declaration),
        inheritance=inheritance_state(facts, declaration, resolution.fiscal_overrides, linked),
        sources=tuple(evidence),
        questions=questions,
        history=tuple(sorted(revisions, key=lambda row: (row.created_at, row.version))),
        blockers=tuple(blocked),
        review_flags=flags,
        amounts_check=amounts_check(facts, resolution.dgii),
        note_kind=record_note(facts, declaration),
        comprobante_type=comprobante_type(facts),
        kept_off_606=kept_off_606_purchase(resolution.document_type, facts),
        source_owned_fields=tuple(
            sorted(source_owned(facts, direction(resolution.document_type).form))
        ),
        approval_available=approvable,
        duplicate_candidates=duplicate_candidates(
            tx,
            event,
            duplicate_ids,
            repeated,
            can_prepare=can_prepare,
            can_delete=delete_available,
            intake=intake,
        ),
        approval_action=APPROVAL_ACTION[facts.kind.value] if approvable else None,
        approval_result=approval,
        fiscal_inclusion_available=parent is None and fiscal_inclusion_available(
            tx, resolution.document_type, facts, event.state
        ),
        refund_candidates=refund_candidates(
            facts, lambda: _fiscal_records(tx, ledger() if ledger else [])
        ),
        read_purchases=resolution.read_purchases,
        read_total=resolution.read_total,
        unrecorded_purchases=resolution.unrecorded_purchases(),
        ecf_checks=resolution.ecf_checks,
        dgii_qr=resolution.dgii_qr,
        ecf_checks_panel_available=parent is None and ecf_checks_panel_enabled(),
        bill_mark=shown_bill_mark(resolution),
        dgii=declaration.model_dump(mode="json") if declaration else None,
        dgii_calculated=purchase_calculated(facts, declaration, resolution.fiscal_overrides),
        document_type=resolution.document_type,
        document_type_detected=resolution.document_type_detected,
        document_type_editable=(
            facts_editable if event.state == "open" else "document_type" in editable_fields
        ),
        facts_editable=facts_editable,
        editable_fields=editable_fields,
        declaration_editable=declaration_editable,
        declaration_suggestions=linked.suggestions
        if declaration_editable or facts_editable and direction(resolution.document_type) is SALE
        else DeclarationSuggestions(),
        fiscal_fields=sale_fields(facts) if direction(resolution.document_type) is SALE else None,
        payment_split_editable=facts_editable
        and takes_payment_split(resolution.document_type),
        sale_payment=sale_payment(resolution.document_type, declaration, facts.amount.value),
        due_on=resolution.due_on,
        upload_year=uploaded.year if uploaded else None,
        year_to_check=suggestion is not None,
        year_suggestion=suggestion,
        bandeja_group=group,
        listo_gaps=gaps,
        confirmable=confirmable,
        rnc_registry_status=registry_status,
        **draft_marks(tx, draft_id, resolution.document_type, facts),
    )
    return with_source_channels(dossier, intake)
