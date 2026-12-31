from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from loguru import logger
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter, ValidationError

from argus.domain.business.accepted_dates import reader_date_reason
from argus.domain.business.actions import dossier, plans, sources
from argus.domain.business.actions.declaration_links import (
    saved_declaration_links,
    written_declaration,
)
from argus.domain.business.actions.facts import (
    facts_of,
    patched_facts,
    reviewed_amount_facts,
    validate_facts,
)
from argus.domain.business.amount_inheritance import (
    APPROVED,
    INHERITANCE,
    PAID_BILL_MARK,
    edited_side,
    links_of,
    submitted_side,
)
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.actions import (
    Applied,
    Ask,
    AttachSource,
    BusinessAction,
    ExistingDraft,
    ProposeActivity,
    ProposeAllocation,
)
from argus.domain.business.contracts.authority import ActorProvenance
from argus.domain.business.contracts.checks import DgiiQr, EcfVerification
from argus.domain.business.contracts.dgii import (
    DgiiDeclaration,
    FiscalReview,
    PurchaseDeclaration,
    PurchaseReview,
    SalePaymentForm,
    SalePaymentSplit,
)
from argus.domain.business.contracts.dossier import RevisionReason
from argus.domain.business.contracts.facts import (
    BusinessFactPatch,
    BusinessFacts,
    BusinessResolution,
    DueOnInput,
    Known,
    KnownInput,
    MontosReview,
    ReadPurchase,
    Unknown,
    fiscal_value,
    read_fills,
)
from argus.domain.business.contracts.parts import PartChange
from argus.domain.business.document_type import (
    PRINTED_PARTIES,
    TYPE_OF_KIND,
    DocumentType,
    Party,
    Side,
    buyer_tax_id,
    counterparty,
    direction,
    issuer_tax_id,
    kind_disagrees,
    kind_follows_type,
    require_type_kind,
    resolved_document_type,
    typed_facts,
    with_parties,
)
from argus.domain.business.fiscal_identity import (
    normalized_ncf,
    printed_ncf,
    printed_tax_id,
)
from argus.domain.business.purchase_review import (
    AMOUNT_SIDES,
    amount_is_derived,
    apply_payment_split,
    apply_purchase,
    gives_606_answer,
    shown_answers,
    takes_payment_split,
    takes_purchase_declaration,
    whole_payment,
)
from argus.domain.business.receipt_amounts import (
    read_amount,
    read_amount_facts,
    read_lines,
)
from argus.domain.business.transactions import ActionTransaction
from argus.domain.ingestion.documents.dgii_qr import fill_from_qr, record_qr_checks
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    ExtractionBatch,
    ReceiptDetails,
)
from argus.domain.ingestion.reconcile.model import EventNotFound, ImportEvent

if TYPE_CHECKING:
    from argus.domain.recording.service import FinancialAccountService


def event_at(
    tx: ActionTransaction, ref: ExistingDraft, recorded_ok: bool = False
) -> ImportEvent:
    """The draft at the version the caller saw. Open, or also approved when
    the caller changes only what stays open after approval."""

    try:
        event = tx.imports.event(str(ref.draft_id))
    except EventNotFound:
        raise ActionError("not_found", "business_record_not_found") from None
    from argus.domain.business.receipt_documents import require_record

    require_record(tx, event.id)
    if event.version != ref.version:
        raise ActionError("stale_version", "stale_version")
    if event.state == "accepted" and not recorded_ok:
        raise ActionError("invalid_input", "recorded_correction_unsupported")
    if event.state not in ("open", "accepted"):
        raise ActionError("invalid_input", "business_draft_not_open")
    return event


def new_candidate(owner_id: str, now: datetime) -> ImportEvent:
    return ImportEvent(
        str(uuid4()),
        owner_id,
        "open",
        "transaction",
        None,
        None,
        None,
        (),
        {},
        None,
        None,
        now,
        now,
        1,
    )


def save_revision(
    tx: ActionTransaction,
    event: ImportEvent,
    before: BusinessFacts | None,
    after: BusinessFacts,
    source_ids: tuple[UUID, ...],
    actor: ActorProvenance,
    turn_key: str | None,
    read_purchases: tuple[ReadPurchase, ...] | None = None,
    read_total: str | None = None,
    ecf_checks: EcfVerification | None = None,
    dgii_qr: DgiiQr | None = None,
    bill_mark: str | None = None,
    dgii: DgiiDeclaration | None = None,
    clear_dgii: bool = False,
    shown_dgii: DgiiDeclaration | None = None,
    amount_derived: bool | None = None,
    fiscal_overrides: tuple[str, ...] | None = None,
    side_edited: bool = False,
    document_type: DocumentType | None = None,
    document_type_detected: bool = False,
    due_on: DueOnInput | None = None,
    reason: RevisionReason | None = None,
    accepted_accounts: FinancialAccountService | None = None,
    unchanged_version: int | None = None,
    part_change: PartChange | None = None,
    source_proof: sources.AttachmentProof | None = None,
    printed: tuple[Party, Party] | None = None,
) -> Applied:
    if before is None:
        after = first_read(after, source_ids)
    if accepted_accounts is None:
        validate_facts(tx, after)
    resolution = (
        dict(event.resolution)
        if printed is None
        else with_parties(event.resolution, printed)
    )
    previous = resolution.get("business") or {}
    if read_purchases is None:
        # A later revision keeps the evidence the read left on the draft.
        read_purchases = tuple(
            ReadPurchase.model_validate(item)
            for item in previous.get("read_purchases") or ()
        )
        read_total = previous.get("read_total")
    if ecf_checks is None:
        # A later document (a photo beside the e-CF) or a person's revision
        # brings no verification; the one the e-CF gave stays on the draft.
        kept = previous.get("ecf_checks")
        ecf_checks = EcfVerification.model_validate(kept) if kept else None
    if dgii_qr is None:
        kept_qr = previous.get("dgii_qr")
        dgii_qr = DgiiQr.model_validate(kept_qr) if kept_qr else None
    if bill_mark is None:
        bill_mark = previous.get("bill_mark")
    if document_type is None:
        document_type = previous.get("document_type", "recibo")
        document_type_detected = previous.get("document_type_detected", False)
    if document_type == "venta":
        # An issued invoice is never a bill the business owes.
        bill_mark = None
    kept_due_on = previous.get("due_on")
    before_due_on = date.fromisoformat(kept_due_on) if kept_due_on else None
    after_due_on = before_due_on if due_on is None else due_on.value
    declaration = (
        None if clear_dgii else dgii if dgii is not None else previous.get("dgii")
    )
    # Every path that moves a fact lands here, so the amount follows all of them.
    if amount_derived is None:
        amount_derived = not clear_dgii and previous.get("amount_derived", False)
    if declaration is not None:
        declaration = TypeAdapter(DgiiDeclaration).validate_python(declaration)
    declaration, fiscal_overrides = saved_declaration_links(
        before or after, after, declaration,
        previous.get("fiscal_overrides"), previous.get("bill_mark"), fiscal_overrides,
        # A suggestion is not saved: what is stored follows a person's answers alone.
        lambda facts, saved: dossier.linked_original(tx, event.state, facts, saved),
        written=dgii is not None,
        side_edited=side_edited,
        venta=document_type == "venta",
        amount_derived=bool(amount_derived),
    )
    amount_derived = isinstance(declaration, PurchaseDeclaration) and not set(fiscal_overrides).intersection(AMOUNT_SIDES)
    resolution["business"] = BusinessResolution(
        facts=after,
        read_purchases=read_purchases,
        read_total=read_total,
        ecf_checks=ecf_checks,
        dgii_qr=dgii_qr,
        bill_mark=bill_mark,
        remainder_settled=bool(previous.get("remainder_settled", False)),
        dgii=declaration,
        amount_derived=amount_derived,
        fiscal_overrides=fiscal_overrides,
        document_type=document_type,
        document_type_detected=document_type_detected,
        due_on=after_due_on,
    ).model_dump(mode="json")
    # Normalize older omitted defaults; repeated human answers write no revision.
    if unchanged_version is not None and resolution["business"] == BusinessResolution.model_validate(previous).model_dump(mode="json"):
        return Applied(outcome="applied", draft_id=event.id, version=unchanged_version)
    activity_id = None
    if accepted_accounts is not None:
        from argus.domain.business.actions.accepted_edit import revise_activity

        assert before is not None
        adjusted, activity_id = revise_activity(
            tx, event, before, after, document_type, declaration, accepted_accounts
        )
        if adjusted is not None:
            resolution["accepted"] = adjusted
        resolution["accepted_edit_version"] = event.version
    # A declaration write is read against the one the review showed
    # (``shown_dgii``), so the revision holds only what it changed. A type
    # change is read against the other form's declaration it replaces.
    held = previous.get("dgii")
    shown = shown_dgii.model_dump(mode="json") if dgii is not None and shown_dgii is not None else None
    before_dgii = shown if shown is not None and (held is None or held.get("form") == shown["form"]) else held
    day = after.occurred_on.value
    if reader_date_reason(day) is not None:
        logger.info("business_post_read_rule draft_id={} rule=read_date_review", event.id)
        day = None
    event = replace(event, resolution=resolution, anchor_on=day)
    tx.imports.put_event(event)
    sources.attach(tx, event.id, source_ids, source_proof)
    tx.rows(
        "insert into public.business_draft_revisions"
        " (space_id,draft_id,version,actor,before_facts,after_facts,source_ids,turn_key,"
        "before_dgii,after_dgii,before_due_on,after_due_on,reason,before_document_type,after_document_type,part_change)"
        " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            tx.context.actor.space_id,
            event.id,
            event.version,
            Jsonb(actor.model_dump(mode="json")),
            Jsonb(before.model_dump(mode="json")) if before is not None else None,
            Jsonb(after.model_dump(mode="json")),
            list(source_ids),
            turn_key,
            Jsonb(before_dgii) if before_dgii else None,
            Jsonb(resolution["business"].get("dgii"))
            if resolution["business"].get("dgii")
            else None,
            before_due_on,
            after_due_on,
            reason,
            previous.get("document_type", "recibo") if before is not None else None,
            document_type,
            Jsonb(part_change.model_dump(mode="json")) if part_change else None,
        ),
    )
    return Applied(outcome="applied", draft_id=event.id, version=event.version, activity_id=activity_id)


def first_read(facts: BusinessFacts, source_ids: tuple[UUID, ...]) -> BusinessFacts:
    """The facts of a document's first reading as a record holds them."""

    if isinstance(facts.legal_tip, Unknown) and facts.legal_tip.origin is None:
        return facts.model_copy(
            update={"legal_tip": Unknown(origin="matched", source_ids=source_ids)}
        )
    return facts


def revise(
    tx: ActionTransaction,
    ref: ExistingDraft | None,
    patch: BusinessFactPatch | None,
    source_ids: tuple[UUID, ...],
    actor: ActorProvenance,
    *,
    turn_key: str | None = None,
    answer_id: UUID | None = None,
    fiscal_review: FiscalReview | None = None,
    purchase: PurchaseReview | None = None,
    payment_split: SalePaymentSplit | None = None,
    sale_payment_form: SalePaymentForm | None = None,
    document_type: DocumentType | None = None,
    document_type_detected: bool = False,
    due_on: DueOnInput | None = None,
    montos: MontosReview | None = None,
    reason: RevisionReason | None = None,
    web_accounts: FinancialAccountService | None = None,
) -> Applied:
    sources.require_sources(tx, source_ids)
    named_type = document_type is not None
    stated = patch.kind if patch is not None else None
    stated_type = None
    if isinstance(stated, KnownInput):
        stated_type = TYPE_OF_KIND.get(stated.value)
        if stated_type is None or document_type not in (None, stated_type):
            raise ActionError("invalid_input", "activity_kind_unsupported")
    now = datetime.now(timezone.utc)
    if ref is None:
        event = new_candidate(tx.context.owner_id, now)
        before = None
    else:
        event = (
            _open_for_type(tx, ref)
            if named_type and web_accounts is None
            else event_at(tx, ref, web_accounts is not None)
        )
        if event.state == "accepted":
            tx.authorization.require("approve")
        before = facts_of(event)
        if event.state == "accepted" and patch is not None and any(
            requested is not None and requested.value != held.value
            for requested, held in ((patch.funding, before.funding), (patch.category_id, before.category_id))
        ):
            raise ActionError("invalid_input", "recorded_correction_unsupported")
        event = replace(event, version=event.version + 1, updated_at=now)
    origin = {
        "member": "member_set",
        "owner_via_agent": "owner_stated",
        "extractor": "extracted",
    }[actor.actor_kind]
    previous_type = (event.resolution.get("business") or {}).get(
        "document_type", "recibo"
    )
    if stated_type is not None and document_type is None:
        # A stated kind states the type: income makes a receipt a Venta. A
        # Venta is an issued invoice; only a named type change moves it.
        if previous_type == "venta" and stated_type != "venta":
            raise ActionError("invalid_input", "activity_kind_unsupported")
        document_type = stated_type
    retyped = document_type is not None and document_type != previous_type
    current_type = document_type or previous_type
    base, printed = before, None
    if (retyped or reason == "business_rnc_set") and before is not None:
        base, printed = _retyped_parties(tx, event, before, current_type)
        if not retyped and _party_values(base) == _party_values(before):
            return Applied(outcome="applied", draft_id=event.id, version=ref.version)
    if document_type is not None and base is not None:
        base = typed_facts(base, document_type, source_ids, origin, business_tax_id(tx))
    uploaded = None
    if before is not None and patch is not None and patch.occurred_on is not None:
        from argus.domain.business.actions.listos import _upload_years

        uploaded = next(iter(_upload_years(tx, (event.id,)).values()), None)
    try:
        after = (
            patched_facts(base, patch, source_ids, origin=origin, upload_year=uploaded)
            if patch is not None
            else base
        )
        if fiscal_review is not None:
            from argus.domain.business.actions.fiscal import reviewed_fiscal_facts

            after = reviewed_fiscal_facts(after, fiscal_review, source_ids, origin)
    except ValidationError:
        raise ActionError("invalid_input", "business_fact_provenance_invalid") from None
    if montos is not None:
        if not set((*montos.override_inherited, *montos.restore_inherited)) <= INHERITANCE.keys():
            raise ActionError("invalid_input", "business_amount_inheritance_invalid")
        after = reviewed_amount_facts(after, montos, source_ids, origin=origin)
    if event.state == "accepted" and retyped and current_type == "venta" and after.category_id.value is not None:
        after = after.model_copy(update={"category_id": Unknown(origin=origin, source_ids=source_ids)})
    if document_type is not None or not kind_disagrees(previous_type, after):
        # A kind saved before the type owned it stays blocked until a person
        # states the kind or the type; an edit that states neither leaves it.
        require_type_kind(current_type, after)
    if answer_id is not None:
        answer_question(tx, event.id, answer_id, patch, source_ids[-1])
    elif actor.actor_kind == "member" and patch is not None:
        for question in tx.rows(
            "select id,field from public.business_questions where space_id=%s"
            " and draft_id=%s and state in ('open','owner_does_not_know','waiting_for_window')",
            (tx.context.actor.space_id, event.id),
        ):
            value = getattr(patch, question["field"])
            if value is not None and value.state in {"known", "owner_does_not_know"}:
                answer_question(tx, event.id, question["id"], patch, source_ids[-1])
    current_form = direction(current_type).form
    reviewed = fiscal_review.declaration if fiscal_review else None
    if reviewed is not None and reviewed.form != current_form:
        raise ActionError("invalid_input", "fiscal_direction_unsupported")
    stored = _stored_declaration(event, retyped, current_form)
    previous_resolution = event.resolution.get("business") or {}
    linked = links_of(event.state)
    if any(
        change is not None
        for change in (fiscal_review, purchase, payment_split, sale_payment_form, montos)
    ):
        # A write to the declaration is read against what the person was shown.
        linked = dossier.review_sources(
            tx, event.id, event.state, before or after, stored, current_type
        )
    # With none saved, the amounts a review starts from are the server's: an
    # open one, and an approved one whose line its facts state.
    unsaved = stored is None and linked is not APPROVED
    amount_derived = unsaved or bool(previous_resolution.get("amount_derived"))

    def declare(stored: DgiiDeclaration | None) -> DgiiDeclaration | None:
        written = reviewed
        if purchase is not None:
            current = written or stored
            if not takes_purchase_declaration(current_type, after):
                raise ActionError("invalid_input", "fiscal_direction_unsupported")
            previous = current if isinstance(current, PurchaseDeclaration) else None
            written = apply_purchase(previous, purchase)
        if payment_split is not None:
            current = written or stored
            if not takes_payment_split(current_type):
                raise ActionError("invalid_input", "fiscal_direction_unsupported")
            written = apply_payment_split(current, payment_split)
        if sale_payment_form is not None:
            if not takes_payment_split(current_type):
                raise ActionError("invalid_input", "fiscal_direction_unsupported")
            total = after.amount.value
            if total is None:
                raise ActionError("invalid_input", "fact_required", context={"field": "amount"})
            written = whole_payment(written or stored, sale_payment_form, total)
            if written is None:
                raise ActionError("invalid_input", "fiscal_amount_precision_or_limit")
        if gives_606_answer(current_type, after, stored, written):
            raise ActionError("invalid_input", "business_606_not_applicable")
        return written

    # A repeated answer is no write, but a linked field a person types leaves
    # its source even at the same value. Only a saved 606 holds purchase
    # answers; a 607's purchase write is refused in declare.
    saved_purchase = stored if isinstance(stored, PurchaseDeclaration) else None
    written = ()
    if purchase is not None:
        side = submitted_side(purchase, purchase.model_fields_set)
        written = tuple(
            name for name in purchase.model_fields_set
            if (name not in AMOUNT_SIDES or name == side)
            and (saved_purchase is None or name in INHERITANCE or getattr(purchase, name) != getattr(saved_purchase, name))
        )
    if montos:
        written += montos.override_inherited
    stored, declared, fiscal_overrides = written_declaration(
        before or after, stored, declare,
        previous_resolution.get("fiscal_overrides"), previous_resolution.get("bill_mark"), linked,
        retyped=retyped,
        written=written,
        restore=montos.restore_inherited if montos else (),
        amount_derived=amount_derived,
        unsaved=unsaved,
    )
    dossier.log_changed_suggestions(tx, event.id, stored, declared)
    return save_revision(
        tx,
        event,
        before,
        after,
        source_ids,
        actor,
        turn_key,
        dgii=declared,
        shown_dgii=shown_answers(stored, linked.suggestions, declared),
        fiscal_overrides=fiscal_overrides,
        side_edited=edited_side(stored, declared, written, unsaved=unsaved) is not None,
        # A declaration filled under the other type no longer applies.
        clear_dgii=retyped and declared is None,
        amount_derived=amount_is_derived(
            declared,
            stored,
            amount_derived,
            purchase,
        ),
        document_type=document_type,
        document_type_detected=document_type_detected,
        due_on=due_on,
        reason=reason,
        accepted_accounts=web_accounts if event.state == "accepted" else None,
        unchanged_version=ref.version if ref is not None and web_accounts is not None else None,
        printed=None if PRINTED_PARTIES in event.resolution else printed,
    )


def _stored_declaration(
    event: ImportEvent, retyped: bool, form: str
) -> DgiiDeclaration | None:
    """The draft's saved declaration on the type's own ``form``. One filled
    under another type is gone, and one saved for the other form is no
    declaration of this record: a write starts its own form's afresh."""

    raw = (event.resolution.get("business") or {}).get("dgii")
    if retyped or not raw or raw.get("form") != form:
        return None
    return TypeAdapter(DgiiDeclaration).validate_python(raw)


def _open_for_type(tx: ActionTransaction, ref: ExistingDraft) -> ImportEvent:
    """The draft whose document type a person sets: still open."""

    try:
        event = event_at(tx, ref)
    except ActionError as error:
        if error.code == "recorded_correction_unsupported":
            raise ActionError("invalid_input", "document_type_locked") from None
        raise
    return event


def answer_question(
    tx: ActionTransaction,
    draft_id: str,
    question_id: UUID,
    patch: BusinessFactPatch,
    source_id: UUID,
) -> None:
    questions = tx.rows(
        "select field,state,asked_of from public.business_questions"
        " where id=%s and draft_id=%s and space_id=%s for update",
        (question_id, draft_id, tx.context.actor.space_id),
    )
    if not questions:
        raise ActionError("not_found", "business_record_not_found")
    question = questions[0]
    if question["state"] not in {"open", "owner_does_not_know", "waiting_for_window"}:
        raise ActionError("invalid_input", "business_question_closed")
    if question["asked_of"] == "accountant" and tx.context.actor.actor_kind != "member":
        raise ActionError("permission_denied", "business_question_requires_member")
    answer = getattr(patch, question["field"])
    if answer is None or answer.state == "unknown":
        raise ActionError("invalid_input", "business_question_answer_missing")
    unknown = answer.state == "owner_does_not_know"
    tx.rows(
        "update public.business_questions set state=%s,asked_of=%s,channel=%s,"
        " answer_source_id=%s where id=%s",
        (
            "owner_does_not_know" if unknown else "answered",
            "accountant" if unknown else question["asked_of"],
            "web" if unknown or question["asked_of"] == "accountant" else "whatsapp",
            source_id,
            question_id,
        ),
    )


def apply(
    tx: ActionTransaction,
    action: BusinessAction,
    actor: ActorProvenance,
    key: str,
    index: int,
) -> Applied:
    draft = getattr(action, "draft", None)
    ref = plans.reference(tx, draft, key, index) if draft is not None else None
    if isinstance(action, (ProposeActivity, ProposeAllocation)):
        patch = (
            action.facts
            if isinstance(action, ProposeActivity)
            else BusinessFactPatch(
                funding=action.funding, business_share=action.business_share
            )
        )
        return revise(
            tx,
            ref,
            patch,
            action.source_ids,
            actor,
            turn_key=key,
            answer_id=action.answers_question_id,
        )
    if isinstance(action, AttachSource):
        event = event_at(tx, ref)
        facts = facts_of(event)
        event = replace(
            event, version=event.version + 1, updated_at=datetime.now(timezone.utc)
        )
        return save_revision(tx, event, facts, facts, (action.source_id,), actor, key)
    if isinstance(action, Ask):
        event = event_at(tx, ref)
        facts_of(event)
        existing = tx.rows(
            "select id,field,asked_of,state from public.business_questions"
            " where space_id=%s and draft_id=%s and field=%s"
            " and state in ('open','owner_does_not_know','waiting_for_window')",
            (tx.context.actor.space_id, event.id, action.field),
        )
        if existing:
            question_id = existing[0]["id"]
        else:
            if action.asked_of == "owner" and tx.rows(
                "select id from public.business_questions where space_id=%s"
                " and asked_of='owner' and state in ('open','waiting_for_window') limit 1",
                (tx.context.actor.space_id,),
            ):
                raise ActionError("invalid_input", "business_owner_question_pending")
            question_id = uuid4()
            tx.rows(
                "insert into public.business_questions"
                " (id,space_id,draft_id,field,asked_of,channel,state,prompt,allowed_answers)"
                " values (%s,%s,%s,%s,%s,%s,'open',%s,ARRAY['known','owner_does_not_know'])",
                (
                    question_id,
                    tx.context.actor.space_id,
                    event.id,
                    action.field,
                    action.asked_of,
                    "whatsapp" if action.asked_of == "owner" else "web",
                    action.prompt,
                ),
            )
        return Applied(
            outcome="applied",
            draft_id=event.id,
            version=event.version,
            question_id=question_id,
        )
    draft_id = getattr(action, "draft_id", None)
    if draft_id is None:
        return Applied(outcome="applied")
    try:
        event = tx.imports.event(str(draft_id))
    except EventNotFound:
        raise ActionError("not_found", "business_record_not_found") from None
    return Applied(outcome="applied", draft_id=event.id, version=event.version)


def prepare_attachment(
    tx: ActionTransaction,
    target: ExistingDraft | None,
    batch: ExtractionBatch,
    draft: DocumentDraft,
    actor: ActorProvenance,
) -> Applied:
    source_id = receipt_source(tx, draft)
    now = datetime.now(timezone.utc)
    if target is None:
        event, before = new_candidate(tx.context.owner_id, now), None
    else:
        event = event_at(tx, target)
        before = facts_of(event)
        event = replace(event, version=event.version + 1, updated_at=now)
    # Only a new read clears its old stamp; human revisions keep it.
    event = replace(
        event,
        resolution={key: value for key, value in event.resolution.items() if key != "read_group"},
    )
    from argus.domain.business.receipt_documents import parent_read

    if parent_read(batch):
        return save_revision(
            tx, event, before, BusinessFacts(), (source_id,), actor, None,
            read_purchases=(),
        )
    read = project_read(event, before, source_id, batch, draft, read_tax_id=lambda: business_tax_id(tx))
    return save_revision(
        tx, event, before, read.facts, (source_id,), actor, None, read.purchases,
        read.total, read.checks, batch.dgii_qr, read.bill_mark,
        document_type=read.document_type, document_type_detected=read.detected,
        printed=read.printed,
    )


@dataclass(frozen=True)
class AttachmentProjection:
    facts: BusinessFacts
    document_type: DocumentType
    detected: bool
    purchases: tuple[ReadPurchase, ...]
    total: str | None
    checks: EcfVerification | None
    bill_mark: str | None
    #: The issuer and the buyer the read printed, before the QR's numbers.
    printed: tuple[Party, Party]


def receipt_source(tx: ActionTransaction, draft: DocumentDraft) -> UUID:
    from argus.domain.business.contracts.dossier import AttachmentSource

    return sources.record_source(
        tx,
        f"attachment:{draft.connection_id}",
        AttachmentSource(
            id=uuid4(),
            channel="web",
            received_at=draft.created_at,
            connection_id=draft.connection_id,
            filename=draft.filename,
            media_type=draft.media_type,
        ),
    )


def project_read(
    event: ImportEvent, before: BusinessFacts | None, source_id: UUID,
    batch: ExtractionBatch, draft: DocumentDraft, *,
    read_tax_id: Callable[[], str | None], selected_document: bool = False,
    current: BusinessFacts | None = None,
) -> AttachmentProjection:
    """The original reading, by the same projection a newly captured file uses.
    ``current``: the record's facts when this reading replaces them whole. The
    fiscal number a person set there still says what the document is."""
    from argus.domain.ingestion.documents.extractor import (
        fiscal_facts_from_receipt,
        kept_from_qr,
    )

    candidates = [
        candidate for candidate in batch.candidates if candidate.evidence == "transaction"
    ]
    refusal = None if selected_document else read_refusal(batch)
    if refusal is not None:
        raise ActionError("invalid_input", refusal)
    if any(
        candidate.source.connection_id != draft.connection_id for candidate in candidates
    ):
        raise ActionError("invalid_input", "business_preparation_source_changed")
    read = _purchase_read(batch)
    purchases, chosen, ambiguous = read.purchases, read.chosen, read.ambiguous
    read_purchases = (
        tuple(
            ReadPurchase(
                index=index,
                amount=candidate.amount,
                currency=candidate.currency,
                occurred_on=candidate.occurred_on,
                merchant=candidate.merchant,
                kind_hint=_kind(candidate.kind_hint),
            )
            for index, candidate in enumerate(purchases, 1)
        )
        if ambiguous
        else ()
    )
    read_total = batch.receipt.total if ambiguous and batch.receipt is not None else None
    candidate = read.candidate
    values = {
        "amount": _read_amount(candidate.amount),
        "currency": candidate.currency,
        "occurred_on": candidate.occurred_on,
        "kind": _kind(candidate.kind_hint),
    }
    if candidate.amount is not None and values["amount"] is None:
        logger.info(
            "business_post_read_rule draft_id={} rule=read_amount_unknown", event.id
        )
    uncertain = set(candidate.uncertain)
    _fill_unknown_currency(values, uncertain, batch)
    issuer, buyer = printed_parties(batch)
    number = _read_number(batch, current or before)
    own = read_tax_id()
    document_type, detected = _read_document_type(
        event, draft, batch, issuer, buyer, own, number
    )
    receipt = batch.receipt
    other = counterparty(
        document_type, issuer=issuer, buyer=buyer, business_tax_id=own,
        number=number, qr=batch.dgii_qr,
    )
    values["counterparty"] = other.name
    uncertain.discard("counterparty")
    if "direction" in uncertain:
        uncertain.add("kind")
    facts = BusinessFacts().model_dump(mode="json")
    # The amount of a read cut off is the QR's total, not a read of it.
    amount_origin = "qr_decoded" if kept_from_qr(batch) else "extracted"
    for name, value in values.items():
        known = value is not None and name not in uncertain
        facts[name] = {
            "state": "known" if known else "unknown",
            "value": value if known else None,
            "origin": amount_origin if name == "amount" else "extracted",
            "verified": False,
            "source_ids": [str(source_id)],
        }
    if chosen is not None and (amount := _read_amount(chosen.amount)) is not None:
        facts = _mark_unverified_review(facts, amount)
    if not ambiguous or read.unpriced is not None:
        for name, fact in read_amount_facts(batch.receipt, source_id).items():
            facts[name] = fact.model_dump(mode="json")
            values[name] = fact.value
        facts["lines"] = read_lines(batch.receipt, source_id).model_dump(mode="json")
    facts["fiscal"] = fiscal_facts_from_receipt(
        _side_read(receipt, other.side), source_id=source_id
    ).model_dump(mode="json")
    # The typed merge after decode and read: what the QR carries replaces what
    # the reader found, with the QR's RNC for the same side. A Venta never
    # keeps the Business's own number: ``typed_facts`` clears it below.
    # With several purchases no one amount is the document's total.
    amount_is_total = len(purchases) <= 1
    facts = fill_from_qr(
        facts,
        batch.dgii_qr,
        source_id,
        fill_amount=amount_is_total,
        rnc_side=other.qr_side or other.side,
    )
    read_facts = BusinessFacts.model_validate(facts)
    facts = read_facts.model_dump(mode="json")
    default_currency = fiscal_default_currency(batch)
    if (
        default_currency is not None
        and not values["currency"]
        and not isinstance(read_facts.currency, Known)
    ):
        facts["currency"] = Known(
            value=default_currency, origin="default", source_ids=()
        ).model_dump(mode="json")
        logger.info(
            "business_post_read_rule draft_id={} rule=fiscal_receipt_currency_default",
            event.id,
        )
    if before is not None:
        merged = before.model_dump(mode="json")
        # Every fact the read states, by the facts' own list: a new read fact
        # reaches an existing draft with no name to add here.
        for name in BusinessFacts.model_fields:
            if name == "fiscal":
                continue
            merged[name] = _retain_or_fill(
                merged[name], facts[name], currency=name == "currency", first_kept=name == "lines"
            )
        if merged["fiscal"] is None:
            merged["fiscal"] = facts["fiscal"]
        else:
            for name, incoming in facts["fiscal"].items():
                merged["fiscal"][name] = _retain_or_fill(merged["fiscal"][name], incoming)
        facts = merged
    after = BusinessFacts.model_validate(facts)
    typed_origin = "extracted" if detected else "owner_stated"
    if document_type == "venta":
        read_rnc = after.fiscal.rnc if after.fiscal is not None else None
        after = typed_facts(
            after, "venta", (source_id,), typed_origin, own
        )
        if isinstance(read_rnc, Known) and not isinstance(after.fiscal.rnc, Known):
            logger.info("business_venta_issuer_rnc_cleared detected={}", detected)
    after = kind_follows_type(after, document_type, (source_id,), typed_origin)
    require_type_kind(document_type, after)
    return AttachmentProjection(
        after, document_type, detected, read_purchases, read_total,
        record_qr_checks(
            batch.ecf_checks, batch.dgii_qr, after, read_total,
            amount_is_total=amount_is_total, rnc_side=other.qr_side or other.side,
        ),
        _due_notice_mark(batch, bill=read.bill, booked_from_bill=read.booked_from_bill),
        (issuer, buyer),
    )


def _read_document_type(
    event: ImportEvent,
    draft: DocumentDraft,
    batch: ExtractionBatch,
    issuer: Party,
    buyer: Party,
    own: str | None,
    number: str | None = None,
) -> tuple[DocumentType, bool]:
    """The type the upload named wins. A later document on a draft keeps the
    draft's type. Otherwise the fiscal number and the side the Business is on
    decide, ``issuer`` and ``buyer`` as ``printed_parties`` reads them from
    ``batch``, by the one rule typed entry follows."""

    previous = event.resolution.get("business")
    if draft.document_type is None and previous is not None:
        return previous.get("document_type", "recibo"), previous.get(
            "document_type_detected", False
        )
    qr = batch.dgii_qr
    document_type, detected = resolved_document_type(
        draft.document_type, issuer_tax_id(qr, issuer.tax_id), own,
        buyer_tax_id=buyer_tax_id(qr, buyer.tax_id), number=number,
    )
    if detected:
        logger.info(
            "business_document_type_detected type={} issuer_from_qr={}"
            " business_rnc_missing={}",
            document_type,
            qr is not None,
            own is None,
        )
    return document_type, detected


def _printed(value: str | None) -> str | None:
    return (value or "").strip() or None


#: The origins of a value the read gave, which a later rule over the read may
#: replace; any other value a person or a match settled.
READ_ORIGINS = (None, "extracted", "qr_decoded")


def _number_fact(facts: BusinessFacts | None) -> Known[str] | None:
    field = fiscal_value(facts) if facts is not None else None
    return getattr(facts.fiscal, field) if field is not None else None


def saved_number(facts: BusinessFacts | None) -> str | None:
    """The fiscal number a record holds, as ``fiscal_value`` names it."""

    number = _number_fact(facts)
    return number.value if number is not None else None


def _read_number(batch: ExtractionBatch, held: BusinessFacts | None) -> str | None:
    """The fiscal number a read goes by: the QR's, else the one a person set
    on the record, else the one the read found."""

    if batch.dgii_qr is not None:
        return batch.dgii_qr.encf
    number = _number_fact(held)
    if number is not None and number.origin not in READ_ORIGINS:
        return number.value
    receipt = batch.receipt
    found = (receipt.ecf or receipt.ncf) if receipt is not None else None
    return printed_ncf(found) if found else None


def printed_parties(batch: ExtractionBatch) -> tuple[Party, Party]:
    """The issuer and the buyer one stored read prints, before its QR, the one
    source for a first read and for a type change. The issuer's name is the
    purchase row's, else the receipt's."""

    receipt = batch.receipt
    return (
        Party(_issuer_name(batch), printed_tax_id(receipt.rnc) if receipt else None),
        Party(_printed(receipt.buyer_name) if receipt else None,
              printed_tax_id(receipt.buyer_rnc) if receipt else None),
    )


def _issuer_name(batch: ExtractionBatch) -> str | None:
    """The supplier the read names: the purchase's, else the receipt's when
    the purchase left it unknown or unsure."""

    candidate = _purchase_read(batch).candidate
    unsure = bool({"counterparty", "merchant"} & set(candidate.uncertain))
    printed = batch.receipt.merchant if batch.receipt is not None else None
    if (candidate.merchant is None or unsure) and printed:
        logger.info("business.receipt_filled_purchase fields={}", ["counterparty"])
        return printed
    return None if unsure else candidate.merchant


def _side_read(receipt: ReceiptDetails | None, side: Side) -> ReceiptDetails | None:
    """The read with the RNC printed for the side the record names as its RNC."""

    if receipt is None or side == "issuer":
        return receipt
    return receipt.model_copy(update={"rnc": receipt.buyer_rnc if side == "buyer" else None})


def _retyped_parties(
    tx: ActionTransaction,
    event: ImportEvent,
    facts: BusinessFacts,
    document_type: DocumentType,
) -> tuple[BusinessFacts, tuple[Party, Party] | None]:
    """A type change or the first tax id names the record's other party again by
    the read's rule, from the draft's newest stored read.
    A name or RNC a person gave stays, and so do the parties of a draft no
    read reaches. Beside the facts, the two parties that read printed."""

    from argus.domain.ingestion.documents.extractor import fiscal_facts_from_receipt

    stored = dossier.newest_read(tx, event.id, with_receipt=False)
    if stored is None:
        return facts, None
    source_id, batch = stored[0], ExtractionBatch.model_validate(stored[1])
    receipt, qr = batch.receipt, batch.dgii_qr
    issuer, buyer = printed_parties(batch)
    other = counterparty(
        document_type, issuer=issuer, buyer=buyer, business_tax_id=business_tax_id(tx),
        number=saved_number(facts), qr=qr,
    )
    read = BusinessFacts().model_dump(mode="json")
    read["counterparty"] = {
        "state": "unknown" if other.name is None else "known",
        "value": other.name,
        "origin": "extracted",
        "verified": False,
        "source_ids": [str(source_id)],
    }
    read["fiscal"] = fiscal_facts_from_receipt(
        _side_read(receipt, other.side), source_id=source_id
    ).model_dump(mode="json")
    read = fill_from_qr(read, qr, source_id, fill_amount=False, rnc_side=other.qr_side or other.side)
    data = facts.model_dump(mode="json")
    if data["counterparty"].get("origin") in READ_ORIGINS:
        data["counterparty"] = read["counterparty"]
    fiscal = data["fiscal"]
    if fiscal is not None and fiscal["rnc"].get("origin") in READ_ORIGINS:
        fiscal["rnc"] = read["fiscal"]["rnc"]
    logger.info(
        "business_retype_counterparty draft_id={} type={} side={}",
        event.id,
        document_type,
        other.side,
    )
    return BusinessFacts.model_validate(data), (issuer, buyer)


def _party_values(facts: BusinessFacts) -> tuple[str | None, str | None]:
    return facts.counterparty.value, facts.fiscal and facts.fiscal.rnc.value


def business_tax_id(tx: ActionTransaction) -> str | None:
    [space] = tx.rows(
        "select business_rnc from public.spaces where id=%s",
        (tx.context.actor.space_id,),
    )
    return space["business_rnc"]


KINDS = frozenset({"expense", "income", "transfer", "refund"})
PAYABLE_BILL_MARK = "Factura por pagar"


def _due_notice_mark(
    batch: ExtractionBatch, *, bill: bool, booked_from_bill: bool
) -> str | None:
    """The mark on the one expense an NCF due notice books.

    A normal paid purchase keeps its own merchant and gets no mark. Paying
    the same due notice later replaces the payable mark on that record.
    """

    if not bill or batch.receipt is None:
        return None
    due = any(row.evidence == "due_notice" for row in batch.observations)
    if not due and not booked_from_bill:
        return None
    if batch.receipt.payment_status == "paid":
        return PAID_BILL_MARK
    return PAYABLE_BILL_MARK


def fiscal_default_currency(batch: ExtractionBatch) -> str | None:
    """The one owner of "a fiscal receipt that names no currency is in DOP".

    Fiscal means an NCF or e-CF on the receipt, or the e-NCF of its DGII QR.
    The currency scan covers rows, accounts and receipt details: disagreeing
    currencies are conflicting evidence, not absence, and get no default.
    """

    from argus.domain.ingestion.documents.extractor import named_currencies

    receipt, qr = batch.receipt, batch.dgii_qr
    numbers = [qr.encf] if qr is not None else []
    if receipt is not None:
        numbers += [receipt.ecf, printed_ncf(receipt.ncf) if receipt.ncf else None]
    if not any(normalized_ncf(number) for number in numbers):
        return None
    return None if named_currencies(batch) else "DOP"


def _total_without_currency(batch: ExtractionBatch) -> SimpleNamespace | None:
    """The receipt's positive total on a readable read that names no currency.

    ``priced_amounts`` leaves it unpriced. It is still an amount a person can
    review: a fiscal receipt takes DOP by default, any other keeps the
    currency unknown.
    """

    from argus.domain.ingestion.documents.extractor import named_currencies

    receipt = batch.receipt
    if batch.readable is not True or receipt is None:
        return None
    amount = _read_amount(receipt.total)
    if amount is None or named_currencies(batch):
        return None
    return SimpleNamespace(
        amount=amount,
        currency=None,
        merchant=receipt.merchant,
        occurred_on=receipt.occurred_on,
    )


def read_refusal(batch: ExtractionBatch) -> str | None:
    """The one owner of why a saved read cannot become a draft. The hand-off
    raises it, and the receipt shows it instead of offering a new read, since
    a new read replays the same saved read.

    An unreadable file is refused. A readable read with an amount a person can
    review is not: a fiscal bill, a positive priced amount, a positive receipt
    total that names no currency, or a positive purchase row. It becomes a
    review draft. Otherwise a read with no receipt is not a receipt, an
    incomplete receipt that names no supplier RNC, NCF or e-NCF is refused for
    review, and a receipt with only notice rows is not a receipt. Any other
    receipt becomes a draft, with the amount left for a person.
    """

    from argus.domain.ingestion.documents.extractor import ncf_bill, review_amount

    if batch.readable is not True:
        return "unreadable_document"
    rows = _booked_rows(batch)
    if (
        ncf_bill(batch)
        or review_amount(batch) is not None
        or _total_without_currency(batch) is not None
        or any(_read_amount(row.amount) is not None for row in rows)
    ):
        return None
    receipt = batch.receipt
    if receipt is None:
        return "not_a_receipt"
    names_supplier = any(
        number and number.strip() for number in (receipt.rnc, receipt.ncf, receipt.ecf)
    )
    if batch.complete is not True and not names_supplier:
        return "receipt_requires_review"
    if not rows and _notice_only(batch):
        return "not_a_receipt"
    return None


def _read_amount(text: str | None) -> str | None:
    """A read amount that books a purchase: the one parse, and positive.

    Zero is no purchase amount: a person enters it.
    """

    amount = read_amount(text)
    return amount if amount is not None and Decimal(amount) > 0 else None


@dataclass(frozen=True)
class _PurchaseRead:
    """The purchases a read books, the priced amount a person reviews, and
    whether the receipt's own total booked the one purchase."""

    purchases: list
    chosen: object | None
    bill: bool
    booked_from_bill: bool
    ambiguous: bool
    #: The receipt's date and supplier with no amount, when the read books no
    #: purchase and is not flagged ambiguous. None otherwise.
    unpriced: SimpleNamespace | None

    @property
    def candidate(self) -> SimpleNamespace:
        """One clean purchase becomes the draft's facts. Several purchases, or
        an ambiguous read, still become one draft: it keeps only what every
        read purchase shares, leaves the amount for a person, and carries each
        read purchase as evidence, so there is always something to review. A
        read that books no purchase keeps what its receipt printed."""

        if self.unpriced is not None:
            return self.unpriced
        return _consensus(self.purchases) if self.ambiguous else self.purchases[0]


def _purchase_read(batch: ExtractionBatch) -> _PurchaseRead:
    from argus.domain.ingestion.documents.extractor import (
        ncf_bill,
        priced_amounts,
        review_amount,
    )

    bill = ncf_bill(batch)
    purchases = _booked_rows(batch)
    booked_from_bill = False
    if not purchases and bill and batch.receipt is not None:
        purchases = [_bill_purchase(batch.receipt)]
        booked_from_bill = True
    priced = () if purchases else priced_amounts(batch)
    chosen = review_amount(batch) if priced else None
    if chosen is not None:
        purchases = [_review_purchase(item) for item in priced]
    elif not purchases and (chosen := _total_without_currency(batch)) is not None:
        purchases = [_review_purchase(chosen)]
    flagged = any(issue.code == "receipt_purchase_ambiguous" for issue in batch.issues)
    unpriced = None
    if not purchases and not flagged and batch.receipt is not None:
        unpriced = _bill_purchase(
            ReceiptDetails(
                merchant=batch.receipt.merchant, occurred_on=batch.receipt.occurred_on
            )
        )
    ambiguous = len(purchases) != 1 or flagged
    return _PurchaseRead(purchases, chosen, bill, booked_from_bill, ambiguous, unpriced)


def _booked_rows(batch: ExtractionBatch) -> list:
    """The purchase rows the hand-off books: the projected transaction
    candidates, else the transaction rows the read showed."""

    candidates = [
        candidate for candidate in batch.candidates if candidate.evidence == "transaction"
    ]
    return candidates or _observed_purchases(batch)


def _notice_only(batch: ExtractionBatch) -> bool:
    """Rows that name a balance, a period, or an amount due, and no purchase."""

    if not batch.observations:
        return False
    return not any(row.evidence == "transaction" for row in batch.observations)


def _review_purchase(priced) -> SimpleNamespace:  # noqa: ANN001
    """One expense from a priced amount. The amount stays off the draft
    until the review mark places it unverified."""

    purchase = _bill_purchase(
        ReceiptDetails(
            merchant=priced.merchant,
            occurred_on=priced.occurred_on,
            currency=priced.currency,
            total=priced.amount,
        )
    )
    purchase.uncertain = frozenset(set(purchase.uncertain) | {"amount"})
    return purchase


def _mark_unverified_review(facts: dict, amount: str) -> dict:
    """Publish the priced amount as a known value a person still has to review."""

    facts["amount"] = {
        **facts["amount"],
        "state": "known",
        "value": amount,
        "verified": False,
    }
    return facts


def _bill_purchase(receipt: ReceiptDetails) -> SimpleNamespace:
    """One expense from the fiscal bill's own total. The notice row is not it."""

    uncertain: set[str] = set()
    if receipt.currency is None:
        uncertain.add("currency")
    if receipt.occurred_on is None:
        uncertain.add("occurred_on")
    if not receipt.merchant:
        uncertain.add("merchant")
    return SimpleNamespace(
        amount=receipt.total,
        currency=receipt.currency,
        occurred_on=receipt.occurred_on,
        merchant=receipt.merchant,
        kind_hint="expense",
        uncertain=frozenset(uncertain),
    )


def _observed_purchases(batch: ExtractionBatch) -> list[SimpleNamespace]:
    """The transaction rows a read showed. The projection delivers no
    candidate for a receipt it could not settle on one purchase, so the rows
    themselves are the evidence, read the way the projection reads a row."""

    from argus.domain.ingestion.documents.extractor import plain_amount

    rows = []
    seen: set[tuple[int, int]] = set()
    for row in batch.observations:
        identity = (row.page, row.row)
        # The projection's own skips: a repeated identity or an amount that is
        # not plain decimal text is never a purchase.
        if row.evidence != "transaction" or identity in seen:
            continue
        seen.add(identity)
        if row.amount is not None and not plain_amount(row.amount):
            continue
        uncertain = set(row.uncertain)
        for name in ("amount", "currency", "occurred_on"):
            if getattr(row, name) is None:
                uncertain.add(name)
        if row.direction == "unknown":
            uncertain.add("direction")
        rows.append(
            SimpleNamespace(
                amount=row.amount,
                currency=row.currency,
                occurred_on=row.occurred_on,
                merchant=row.merchant,
                kind_hint=row.kind_hint,
                uncertain=frozenset(uncertain),
            )
        )
    return rows


def _kind(hint: str | None) -> str | None:
    """A read kind the facts accept; anything else is left unknown."""

    return hint if hint in KINDS else None


def _consensus(purchases: list) -> SimpleNamespace:  # noqa: ANN001
    """What every read purchase agrees on; the amount is never shared."""

    def shared(values: set) -> object | None:
        return values.pop() if len(values) == 1 and None not in values else None

    uncertain: set[str] = set()
    for candidate in purchases:
        uncertain |= set(candidate.uncertain)
    return SimpleNamespace(
        amount=None,
        currency=shared({c.currency for c in purchases}),
        occurred_on=shared({c.occurred_on for c in purchases}),
        merchant=shared({c.merchant for c in purchases}),
        kind_hint=shared({_kind(c.kind_hint) for c in purchases}),
        uncertain=frozenset(uncertain),
    )


def _fill_unknown_currency(
    values: dict, uncertain: set[str], batch: ExtractionBatch
) -> None:
    """A candidate that left the currency unknown takes the receipt's.

    The currency is the one every part of the read names, never a raw symbol.
    A later merge still runs ``_retain_or_fill``, so a member or owner value stays.
    """

    from argus.domain.ingestion.documents.extractor import _agreed_currency

    currency = _agreed_currency(batch) if batch.receipt is not None else None
    if values["currency"] is None and currency:
        values["currency"] = currency
        uncertain.discard("currency")
        logger.info("business.receipt_filled_purchase fields={}", ["currency"])


def _retain_or_fill(
    prior: dict, incoming: dict, *, currency: bool = False, first_kept: bool = False
) -> dict:
    """``prior`` unless the read may fill it. A read that disagrees with a
    known value asks for review; with ``first_kept`` the first read's value
    stays, for a fact two photos of one receipt rarely read alike."""

    if incoming["state"] != "known":
        return prior
    if prior["state"] == "unknown":
        return incoming if read_fills(prior) else prior
    if first_kept:
        return prior
    if currency and incoming.get("origin") == "default":
        return prior
    if currency and read_fills(prior):
        return incoming
    if prior["state"] == "known" and prior["value"] == incoming["value"]:
        return prior
    raise ActionError("invalid_input", "receipt_requires_review")
