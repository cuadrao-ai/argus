from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, time, timezone
from typing import TYPE_CHECKING, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from loguru import logger
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter

from argus.domain.business import analytics as business_analytics
from argus.domain.business.actions import dossier, mutations, plans
from argus.domain.business.actions.facts import facts_of, validate_facts
from argus.domain.business.actions.fiscal import (
    PURCHASE_COMPROBANTE_INDEX,
    SALE_NCF_INDEX,
    colliding_purchase_record,
    refund_reference,
    require_distinct_fiscal_document,
)
from argus.domain.business.amount_inheritance import approved_from, written_from
from argus.domain.business.approved_facts import APPROVAL_REVISION_VERSION
from argus.domain.business.authority import ActionContext, ActionError
from argus.domain.business.bandeja_group import BandejaReason, refusing
from argus.domain.business.contracts.actions import (
    ActionOutcome,
    Applied,
    ApprovalCommand,
    ApproveExpense,
    ApproveIncome,
    ApproveRefund,
    ExistingDraft,
    IncomeApprovalCommand,
    OutcomeUnknown,
    RefundApprovalCommand,
    Refused,
)
from argus.domain.business.contracts.dgii import (
    DeclarationSuggestions,
    DgiiDeclaration,
)
from argus.domain.business.contracts.facts import (
    BusinessAccountFunding,
    BusinessFacts,
    Known,
    OwnerFunding,
)
from argus.domain.business.contracts.listos import (
    ApproveListos,
    ListoApproval,
    ListoItem,
    ListosApproved,
)
from argus.domain.business.document_type import require_type_kind
from argus.domain.business.record_origin import part_read_gap
from argus.domain.business.transactions import (
    ActionTransaction,
    reading,
    transaction,
)
from argus.domain.ingestion.reconcile.model import EventNotFound, ImportEvent
from argus.domain.ingestion.reconcile.recording import _NOT_WRITTEN
from argus.domain.recording.money_schemas import (
    MoneyRequest,
    OwnerFunds,
    UnstatedFunding,
)

if TYPE_CHECKING:
    from argus.domain.business.actions.service import BusinessActions


def _reviewed_facts(
    tx: ActionTransaction,
    draft_id: UUID,
    version: int,
    kind: Literal["expense", "income", "refund"],
    accept_gaps: tuple[BandejaReason, ...] = (),
) -> tuple[ImportEvent, BusinessFacts]:
    """The draft and its facts, once the Listos rule admits the accept, as the
    dossier shows it: ``approval_available``, and every gap confirmable and
    named in ``accept_gaps``. A refusal names the gaps to resolve, or the
    record its comprobante repeats."""

    event = mutations.event_at(tx, ExistingDraft(draft_id=draft_id, version=version))
    view = dossier.dossier(tx, draft_id)
    refused = refusing(view.listo_gaps, view.confirmable, accept_gaps)
    if not view.approval_available or refused:
        if "duplicate" in refused:
            require_distinct_fiscal_document(tx, event, view.facts)
        # A read that has not landed holds the record whatever its gaps.
        reading = "reading" if view.bandeja_group.group == "reading" else None
        waiting = part_read_gap(view.parts) or reading
        raise ActionError(
            "invalid_input",
            "not_listo",
            gaps=(waiting,) if waiting else view.listo_gaps,
            confirmable=() if waiting else view.confirmable,
        )
    if not isinstance(view.facts.kind, Known) or view.facts.kind.value != kind:
        raise ActionError("invalid_input", "activity_kind_unsupported")
    require_type_kind(
        (event.resolution.get("business") or {}).get("document_type", "recibo"),
        view.facts,
    )
    validate_facts(tx, view.facts)
    require_distinct_fiscal_document(tx, event, view.facts)
    return event, view.facts


def _money_request(
    facts: BusinessFacts,
    space_id: UUID,
    kind: Literal["expense", "income", "refund"],
    purchase_activity_id: str | None = None,
) -> MoneyRequest:
    if not isinstance(facts.kind, Known) or facts.kind.value != kind:
        raise ActionError("invalid_input", "activity_kind_unsupported")
    funding = facts.funding.value if isinstance(facts.funding, Known) else None
    if funding is None and kind == "refund":
        raise ActionError("invalid_input", "fact_required")
    if kind != "expense" and isinstance(funding, OwnerFunding):
        raise ActionError("invalid_input", "business_funding_unsupported")
    return MoneyRequest(
        kind=kind,
        purchase_activity_id=purchase_activity_id,
        owner_funding=OwnerFunds(owner_space_id=space_id, currency=facts.currency.value)
        if isinstance(funding, OwnerFunding)
        else None,
        unstated_funding=UnstatedFunding(
            owner_space_id=space_id, currency=facts.currency.value
        )
        if funding is None
        else None,
        account_id=str(funding.account_id)
        if isinstance(funding, BusinessAccountFunding)
        else None,
        amount=facts.amount.value,
        occurred_at=datetime.combine(
            facts.occurred_on.value, time(0), tzinfo=ZoneInfo("America/Santo_Domingo")
        ),
        note=facts.counterparty.value[:200]
        if facts.counterparty.value is not None
        else None,
        category_id=facts.category_id.value,
    )


def _approval_declaration(
    tx: ActionTransaction,
    event: ImportEvent,
    facts: BusinessFacts,
    failed: dict | None,
    shown: DeclarationSuggestions | None,
) -> tuple[DgiiDeclaration | None, DgiiDeclaration | None]:
    """The declaration an approval writes, and the one its review showed.

    It writes the shown one, which ``approved_from`` owns, with the
    suggestions the person was ``shown`` or for a bulk approval (None) the
    server's own, read now. It writes None when there is none, or the draft
    already holds it with its overrides recorded.

    After a ``failed`` approval whose revision was never undone, the person's
    declaration is the one stored before that revision, and it is written back.
    """

    business = event.resolution.get("business") or {}
    saved = failed["saved_dgii"] if failed is not None else business.get("dgii")
    held = _declaration(saved) if saved else None
    overrides = business.get("fiscal_overrides")
    bill_mark = business.get("bill_mark")
    linked = dossier.review_sources(
        tx, event.id, event.state, facts, held, business.get("document_type", "recibo"), shown=shown
    )
    reviewed = approved_from(facts, held, overrides, bill_mark, linked)
    if failed is None and (reviewed is None or reviewed == held and overrides is not None):
        return None, None
    return reviewed, written_from(facts, held, overrides, bill_mark, linked)


def _declaration(stored: dict) -> DgiiDeclaration:
    return TypeAdapter(DgiiDeclaration).validate_python(stored)


def _failed_approval_revision(tx: ActionTransaction, event: ImportEvent) -> dict | None:
    """The last approval of this open draft, while its revision is still the
    draft's declaration: that approval's money write failed and its revision
    was never undone. None otherwise.

    ``saved_dgii`` is the declaration stored before that approval, the one to
    put back: the revision before the approval's holds it, because every write
    of a declaration is a revision.

    The approval writes its revision at the version its claim took (request
    version + 1); a person's saved declaration is never there.
    """

    dgii = (event.resolution.get("business") or {}).get("dgii")
    pointer = event.resolution.get("approval_receipt")
    if event.state != "open" or not dgii or not pointer:
        return None
    built = tx.rows(
        "select r.after_dgii,("
        "select p.after_dgii from public.business_draft_revisions p"
        " where p.space_id=r.space_id and p.draft_id=r.draft_id and p.version<r.version"
        " order by p.version desc limit 1) as saved_dgii"
        " from public.business_action_receipts a"
        " join public.business_draft_revisions r on r.space_id=a.space_id"
        f" and r.draft_id=%s and r.version={APPROVAL_REVISION_VERSION}"
        " where a.space_id=%s and a.actor_id::text=%s and a.idempotency_key=%s",
        (event.id, tx.context.actor.space_id, pointer["actor_id"], pointer["key"]),
    )
    return built[0] if built and built[0]["after_dgii"] == dgii else None


def _clear_approval_declaration(
    service: BusinessActions, context: ActionContext, draft_id: UUID
) -> None:
    """After a failed approval returns the draft to open, restore the declaration
    the person had saved, if any.

    A failure here leaves it for the next approval to undo and never stops
    the refusal from being stored.
    """

    try:
        with transaction(service.authority, context, "approve") as tx:
            event = tx.imports.event(str(draft_id))
            failed = _failed_approval_revision(tx, event)
            if failed is None:
                return
            saved = failed["saved_dgii"]
            facts = facts_of(event)
            mutations.save_revision(
                tx,
                replace(
                    event,
                    version=event.version + 1,
                    updated_at=datetime.now(timezone.utc),
                ),
                facts,
                facts,
                (),
                tx.authorization.provenance,
                None,
                dgii=_declaration(saved) if saved else None,
                clear_dgii=not saved,
            )
    except ActionError as error:
        logger.warning("business.approval_declaration_not_cleared code={}", error.code)


def reviewed_request(
    service: BusinessActions,
    context: ActionContext,
    draft_id: UUID,
    version: int,
    kind: Literal["expense", "income", "refund"],
    accept_gaps: tuple[BandejaReason, ...] = (),
) -> MoneyRequest:
    with transaction(service.authority, context, "approve") as tx:
        event, facts = _reviewed_facts(tx, draft_id, version, kind, accept_gaps)
        purchase = refund_reference(event) if kind == "refund" else None
    draft = _money_request(facts, context.actor.space_id, kind, purchase)
    preview = service.imports.money.preview(
        user_id=context.owner_id, request=draft, scope=context.scope
    )
    if not preview["ready"]:
        raise ActionError("invalid_input", "balance_coverage_required")
    return MoneyRequest.model_validate(preview["reviewed_request"]).model_copy(
        update={"preview_token": preview["preview_token"]}
    )


def _approval_command(
    tx: ActionTransaction,
    draft_id: UUID,
    requested: ApproveExpense | ApproveIncome | ApproveRefund | ListoItem,
    saved: dict | None,
) -> ApprovalCommand | IncomeApprovalCommand | RefundApprovalCommand:
    if isinstance(requested, ListoItem):
        if saved is None:
            kind = facts_of(tx.imports.event(str(draft_id))).kind
            income = isinstance(kind, Known) and kind.value == "income"
        else:
            income = saved["command"]["action"] == "approve_income"
        requested = (
            ApproveIncome(version=requested.version, action="record_income")
            if income
            else ApproveExpense(version=requested.version, action="record_expense")
        )
    if isinstance(requested, ApproveRefund):
        return RefundApprovalCommand(draft_id=draft_id, request=requested)
    if isinstance(requested, ApproveIncome):
        return IncomeApprovalCommand(draft_id=draft_id, request=requested)
    return ApprovalCommand(draft_id=draft_id, request=requested)


def approve(
    service: BusinessActions,
    context: ActionContext,
    draft_id: UUID,
    requested: ApproveExpense | ApproveIncome | ApproveRefund | ListoItem,
    key: str,
) -> ActionOutcome:
    """The Listos rule admits the draft, read again in the transaction that
    claims it. A bulk item takes the server's own declaration suggestions."""

    try:
        with transaction(service.authority, context) as tx:
            tx.authorization.require("approve")
            if context.actor.actor_kind != "member":
                raise ActionError("permission_denied", "business_human_command_required")
            command, old = plans.resolve_receipt(
                tx, key, lambda saved: _approval_command(tx, draft_id, requested, saved)
            )
            if (
                old is not None
                and old["outcome"]
                and old["outcome"]["outcome"] != "outcome_unknown"
            ):
                return plans.replay(old)
    except ActionError as error:
        return error.result

    def refuse(refusal: Refused) -> ActionOutcome:
        with transaction(service.authority, context, "approve") as tx:
            old = plans.receipt(tx, key, command)
            if old is not None:
                return plans.replay(old)
            plans.start_receipt(tx, key, command)
            return plans.finish_receipt(tx, key, refusal)

    try:
        request = command.request
        kind: Literal["expense", "income", "refund"] = (
            "refund"
            if isinstance(request, ApproveRefund)
            else "income"
            if isinstance(request, ApproveIncome)
            else "expense"
        )
        shown = (
            request.suggestions if isinstance(request, (ApproveExpense, ApproveIncome)) else None
        ) or DeclarationSuggestions()
        if isinstance(requested, ListoItem):
            shown = None
        try:
            money_request = (
                None
                if old is not None
                else reviewed_request(
                    service,
                    context,
                    draft_id,
                    request.version,
                    kind,
                    request.accept_gaps,
                )
            )
        except (ActionError, *_NOT_WRITTEN) as error:
            return refuse(
                error.result
                if isinstance(error, ActionError)
                else Refused(
                    outcome="invalid_input",
                    code=getattr(error, "code", "activity_invalid"),
                )
            )
        try:
            with transaction(service.authority, context, "approve") as tx:
                old = plans.receipt(tx, key, command)
                if old is not None:
                    if old["outcome"] and old["outcome"]["outcome"] != "outcome_unknown":
                        return plans.replay(old)
                    event = tx.imports.event(str(draft_id))
                    pointer = event.resolution.get("approval_receipt")
                    if pointer != {"actor_id": str(context.actor.actor_id), "key": key}:
                        return OutcomeUnknown(
                            code="business_approval_reconciliation_required"
                        )
                else:
                    plans.start_receipt(tx, key, command)
                    try:
                        event, facts = _reviewed_facts(
                            tx,
                            draft_id,
                            request.version,
                            kind,
                            request.accept_gaps,
                        )
                        failed = _failed_approval_revision(tx, event)
                        declared, shown_dgii = _approval_declaration(
                            tx, event, facts, failed, shown
                        )
                    except ActionError as error:
                        return plans.finish_receipt(tx, key, error.result)
                    claim_key = hashlib.sha256(
                        f"{context.actor.actor_id}:{key}".encode()
                    ).hexdigest()
                    event = replace(
                        event,
                        state="accepting",
                        accept_key=claim_key,
                        version=event.version + 1,
                        updated_at=datetime.now(timezone.utc),
                        resolution={
                            **event.resolution,
                            "pending_request": money_request.model_dump(mode="json"),
                            "approval_receipt": {
                                "actor_id": str(context.actor.actor_id),
                                "key": key,
                            },
                        },
                    )
                    if declared is None and failed is None:
                        tx.imports.put_event(event)
                    else:
                        # Revisions are immutable, so the declaration is the
                        # approval's own revision, at the version the accepting
                        # record takes.
                        mutations.save_revision(
                            tx,
                            event,
                            facts,
                            facts,
                            (),
                            tx.authorization.provenance,
                            None,
                            dgii=declared,
                            clear_dgii=declared is None,
                            shown_dgii=shown_dgii,
                        )
                        event = tx.imports.event(str(draft_id))
                    plans.finish_receipt(
                        tx, key, OutcomeUnknown(code="business_recording_unsettled")
                    )
        except UniqueViolation as error:
            if error.diag.constraint_name == SALE_NCF_INDEX:
                return refuse(
                    ActionError("invalid_input", "fiscal_duplicate_document").result
                )
            if error.diag.constraint_name != PURCHASE_COMPROBANTE_INDEX:
                raise
            with service.authority.pool.connection() as connection:
                existing = colliding_purchase_record(
                    connection, context.actor.space_id, draft_id
                )
            return refuse(
                ActionError(
                    "invalid_input",
                    "duplicate_comprobante",
                    existing_record_id=UUID(existing) if existing else None,
                ).result
            )
        try:
            recorded = service.imports._write(
                context.owner_id,
                event,
                None,
                service.imports.clock(),
                scope=context.scope,
            )
        except _NOT_WRITTEN as error:
            _clear_approval_declaration(service, context, draft_id)
            result = Refused(
                outcome="invalid_input", code=getattr(error, "code", "activity_invalid")
            )
        except EventNotFound:
            raise
        except Exception:
            return OutcomeUnknown(code="business_recording_unsettled")
        else:
            result = Applied(
                outcome="applied",
                draft_id=draft_id,
                version=request.version,
                activity_id=recorded["activity"]["activity_id"],
            )
        # Requests racing under one key all finish the idempotent write; the
        # receipt settles for one of them, and only that one reports it.
        with service.authority.pool.connection() as connection, connection.transaction():
            settled = connection.execute(
                "update public.business_action_receipts set outcome=%s"
                " where space_id=%s and actor_id=%s and idempotency_key=%s"
                " and (outcome is null or outcome->>'outcome'='outcome_unknown')",
                (
                    Jsonb(result.model_dump(mode="json")),
                    context.actor.space_id,
                    context.actor.actor_id,
                    key,
                ),
            ).rowcount
        if settled and isinstance(result, Applied):
            business_analytics.record_approved(
                service, context, draft_id, request.version, datetime.now(timezone.utc)
            )
        return result
    except EventNotFound:
        return Refused(outcome="not_found", code="business_record_not_found")
    except ActionError as error:
        return error.result


def _approve_listo(
    service: BusinessActions,
    resolve: Callable[[UUID], ActionContext],
    item: ListoItem,
    request_key: str,
) -> ListoApproval:
    """One receipt of a list, on the approval path, under a key of its own, so
    a replay of the request settles or repeats each item alone. Whatever goes
    wrong here stays with this item."""

    key = hashlib.sha256(f"listos:{request_key}:{item.draft_id}".encode()).hexdigest()
    try:
        context = resolve(item.draft_id)
        outcome = approve(service, context, item.draft_id, item, key)
    except ActionError as error:
        outcome = error.result
    except Exception:
        logger.exception("business.approve_listos_item_failed")
        outcome = OutcomeUnknown(code="business_recording_unsettled")
    return ListoApproval.of(item.draft_id, outcome)


def approve_listos(
    service: BusinessActions,
    context: ActionContext,
    resolve: Callable[[UUID], ActionContext],
    request: ApproveListos,
    key: str,
) -> ListosApproved:
    """Each named receipt in turn. ``context`` is the working Business, which
    only someone holding approve may act on; ``resolve`` finds the context of a
    named draft, as the single approval does, so a draft of another Business
    is missing and leaves no ledger row."""

    with reading(service.authority, context) as tx:
        tx.authorization.require("approve")
    return ListosApproved(
        results=tuple(
            _approve_listo(service, resolve, item, key) for item in request.items
        )
    )
