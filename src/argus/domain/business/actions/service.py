from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from argus.domain.business.actions import captures, mutations, plans, related, sources
from argus.domain.business.actions import dossier as views
from argus.domain.business.annotations import supporting_uploads
from argus.domain.business.authority import (
    ActionContext,
    ActionError,
    BusinessAuthority,
    authorize,
)
from argus.domain.business.contracts.actions import (
    ActionOutcome,
    Applied,
    ApproveExpense,
    ApproveIncome,
    ApproveRefund,
    AttachmentPreparationBinding,
    CaptureNote,
    DecideFiscalInclusion,
    DecideFiscalInclusionCommand,
    ExistingDraft,
    ExplainStatus,
    FindRelated,
    MarkPersonal,
    MarkPersonalCommand,
    PrepareAttachmentCommand,
    ReadContext,
    RebindAttachmentCommand,
    ResolveDuplicate,
    ReviewCommand,
    ReviewDraft,
    SettleRemainder,
    SettleRemainderCommand,
    TurnPlan,
    canonical_input_hash,
)
from argus.domain.business.contracts.amounts import AmountsPreview, AmountsPreviewRequest
from argus.domain.business.contracts.authority import ActorProvenance, TrustedActor
from argus.domain.business.contracts.dossier import (
    BusinessDossier,
    RecordContext,
    SourceEvidence,
    WebActionSource,
    web_action_text,
)
from argus.domain.business.contracts.facts import UNMEASURED_FACTS
from argus.domain.business.contracts.listos import ApproveListos, ListosApproved
from argus.domain.business.contracts.recovery import SenderLease
from argus.domain.business.duplicates import flag_receipt_duplicates
from argus.domain.business.history_review import review_evidence
from argus.domain.business.receipt_consent import BusinessReceiptConsentStore
from argus.domain.business.roles import Permission
from argus.domain.business.transactions import (
    Acting,
    ActionTransaction,
    GrantImportStore,
    reading,
    transaction,
    transaction_as,
    trusted,
)
from argus.domain.ingestion.documents.models import DocumentDraft, ExtractionBatch
from argus.domain.ingestion.email_intake import sender_policy
from argus.domain.ingestion.email_intake.store import email_connection_standing
from argus.domain.ingestion.reconcile.service import ReconciliationService
from argus.domain.owner_scope import OwnerScope, space_id
from argus.domain.request_reads import once

if TYPE_CHECKING:
    from argus.domain.business.bandeja_group import BandejaReason

#: What a take of a file's read is checked against. The stored file answers
#: with its digest, never with its bytes.
_CHECKED = (
    "d.draft,d.preparation_binding,d.preparation_job,d.source_path,d.source_sha256,"
    "encode(sha256(d.source_bytes),'hex') as inline_sha256"
)
#: What a file's read saved: its own reading and the one made with its pair.
_SAVED = "d.batch,d.pair_read"


class BusinessActions:
    def __init__(self, pool: ConnectionPool, imports: ReconciliationService) -> None:
        self.authority = BusinessAuthority(pool)
        self.imports = imports

    def resolve_actor(
        self, actor: TrustedActor, *, grant_id: UUID | None = None
    ) -> ActionContext:
        return self.authority.resolve_actor(actor, grant_id=grant_id)

    def context_for_draft(
        self,
        actor_id: UUID,
        draft_id: UUID,
        *,
        space_id: UUID | str | None = None,
        grant_id: UUID | None = None,
    ) -> ActionContext:
        return self.authority.for_record(
            actor_id, draft_id, receipt=False, space_id=space_id, grant_id=grant_id
        )

    def context_for_receipt(
        self,
        actor_id: UUID,
        connection_id: UUID,
        *,
        space_id: UUID | str | None = None,
        grant_id: UUID | None = None,
    ) -> ActionContext:
        return self.authority.for_record(
            actor_id, connection_id, receipt=True, space_id=space_id, grant_id=grant_id
        )

    def record_source(
        self, context: ActionContext, source_key: str, evidence: SourceEvidence
    ) -> UUID:
        with transaction(self.authority, context, "prepare") as tx:
            return sources.record_source(tx, source_key, evidence)

    def capture(
        self, context: ActionContext, request: CaptureNote, key: str
    ) -> ActionOutcome:
        return captures.capture(self, context, request, key)

    def captures(
        self,
        context: ActionContext,
        *,
        query: str = "",
        limit: int = 20,
        view: str = "all",
        offset: int = 0,
    ) -> list[dict]:
        return captures.entries(
            self, context, query=query, limit=limit, view=view, offset=offset
        )

    def captures_page(
        self,
        context: ActionContext,
        *,
        query: str = "",
        limit: int = 20,
        view: str = "all",
        offset: int = 0,
    ) -> dict:
        return captures.page(
            self, context, query=query, limit=limit, view=view, offset=offset
        )

    def persist_plan(
        self,
        context: ActionContext,
        turn_key: str,
        plan: TurnPlan,
        *,
        lease: SenderLease | None = None,
    ) -> TurnPlan:
        with transaction(self.authority, context, "prepare", lease) as tx:
            return plans.persist(tx, turn_key, plan, lease)

    def plan_for_turn(
        self, context: ActionContext, turn_key: str, *, lease: SenderLease
    ) -> TurnPlan | None:
        with transaction(self.authority, context, lease=lease) as tx:
            row = plans.turn(tx, turn_key, lease)
            if row["plan"] is None:
                if row["model_state"] == "unknown":
                    raise ActionError("invalid_input", "business_model_outcome_unknown")
                return None
            actor = ActorProvenance.model_validate(row["plan_actor"])
            if not plans.same_authority(tx, actor):
                raise ActionError("permission_denied", "business_plan_authority_changed")
            return TurnPlan.model_validate(row["plan"])

    def mark_turn_waiting_for_window(
        self, context: ActionContext, turn_key: str, *, lease: SenderLease
    ) -> None:
        with transaction(self.authority, context, "prepare", lease) as tx:
            row = plans.turn(tx, turn_key, lease)
            if row["plan"] is None:
                raise ActionError("invalid_input", "business_plan_required")
            actor = ActorProvenance.model_validate(row["plan_actor"])
            if not plans.same_authority(tx, actor):
                raise ActionError("permission_denied", "business_plan_authority_changed")
            tx.rows(
                "update public.business_questions q set state='waiting_for_window'"
                " where q.space_id=%s and q.state='open' and q.asked_of='owner'"
                " and q.channel='whatsapp' and exists("
                " select 1 from public.business_action_receipts r where r.turn_key=%s"
                " and r.space_id=q.space_id and r.actor_id=%s"
                " and r.outcome->>'question_id'=q.id::text"
                " and r.outcome->>'outcome' in ('applied','replayed'))",
                (context.actor.space_id, turn_key, context.actor.actor_id),
            )

    def execute(
        self,
        context: ActionContext,
        turn_key: str,
        action_index: int,
        *,
        lease: SenderLease | None = None,
    ) -> ActionOutcome:
        try:
            with transaction(self.authority, context, lease=lease) as tx:
                row = plans.turn(tx, turn_key, lease)
                if row["plan"] is None:
                    raise ActionError("invalid_input", "business_plan_required")
                plan = TurnPlan.model_validate(row["plan"])
                actor = ActorProvenance.model_validate(row["plan_actor"])
                if not plans.same_authority(tx, actor):
                    raise ActionError(
                        "permission_denied", "business_plan_authority_changed"
                    )
                if not 0 <= action_index < len(plan.actions):
                    raise ActionError("invalid_input", "business_action_index_invalid")
                action = plan.actions[action_index]
                key = plans.action_key(turn_key, action_index)
                saved = plans.receipt(tx, key, action)
                if saved is not None:
                    return plans.replay(saved)
                prior = tx.rows(
                    "select action_index,outcome from public.business_action_receipts"
                    " where turn_key=%s and action_index<%s order by action_index",
                    (turn_key, action_index),
                )
                if len(prior) != action_index or any(
                    row["outcome"] is None
                    or row["outcome"]["outcome"] == "outcome_unknown"
                    for row in prior
                ):
                    raise ActionError("invalid_input", "business_prior_action_unsettled")
                plans.start_receipt(
                    tx, key, action, actor=actor, turn_key=turn_key, index=action_index
                )
                try:
                    with tx.connection.transaction():
                        if not isinstance(
                            action, (ReadContext, FindRelated, ExplainStatus)
                        ):
                            tx.authorization.require("prepare")
                        result = mutations.apply(
                            tx, action, actor, turn_key, action_index
                        )
                except ActionError as error:
                    result = error.result
                return plans.finish_receipt(tx, key, result)
        except ActionError as error:
            return error.result

    def dossier(self, context: ActionContext, draft_id: UUID) -> BusinessDossier:
        with reading(self.authority, context) as tx:
            return views.dossier(
                tx, draft_id, ledger=lambda: self._activities(context, tx.connection)
            )

    def preview_amounts(self, context: ActionContext, draft_id: UUID, request: AmountsPreviewRequest) -> AmountsPreview:
        from argus.domain.business.actions.amounts_preview import (
            DraftSources,
            preview_amounts,
        )
        from argus.domain.business.amount_inheritance import links_of
        from argus.domain.business.contracts.facts import BusinessResolution

        with reading(self.authority, context) as tx:
            tx.authorization.require("prepare")
            if context.actor.actor_kind != "member":
                raise ActionError("permission_denied", "business_human_command_required")
            event = mutations.event_at(tx, ExistingDraft(draft_id=draft_id, version=request.version), True)
            if event.state == "accepted":
                tx.authorization.require("approve")
            mutations.facts_of(event)
            resolution = BusinessResolution.model_validate(event.resolution.get("business"))
            sources = DraftSources(
                review=lambda facts, stored: views.review_sources(
                    tx, draft_id, event.state, facts, stored, resolution.document_type
                ),
                stored=lambda facts, stored: views.linked_original(tx, event.state, facts, stored),
            )
            return preview_amounts(resolution, request, links_of(event.state), sources)

    def _activities(self, context: ActionContext, connection: Connection) -> list[dict]:
        """The Business's current money activities, as the Resumen reads them,
        in the caller's snapshot."""

        from argus.domain.recording.money_reads import current_activities

        return current_activities(
            self.imports.money.accounts.list_accounts(
                user_id=context.owner_id, scope=context.scope, connection=connection
            )
        )

    def record_context(self, context: ActionContext) -> RecordContext:
        """Read in a ``reading``, unless the request already holds it for the
        proof that reading would trust."""

        def read() -> RecordContext:
            with reading(self.authority, context) as tx:
                return views.record_context(tx)

        live = trusted(context)
        return read() if live is None else once(views.record_key(live), read)

    def read_context(self, context: ActionContext) -> dict:
        with reading(self.authority, context) as tx:
            drafts = tx.rows(
                "select id,version,(resolution->'business'->'facts') - %s::text[] as facts"
                " from public.financial_import_events where owner_space_id=%s and user_id=%s"
                " and state='open' and resolution ? 'business' order by updated_at desc,id limit 20",
                (list(UNMEASURED_FACTS), context.actor.space_id, context.owner_id),
            )
            questions = tx.rows(
                "select id,draft_id,field,asked_of,channel,state,prompt,allowed_answers,"
                " answer_source_id,created_at from public.business_questions where space_id=%s"
                " and state in ('open','owner_does_not_know','waiting_for_window')"
                " order by created_at,id limit 20",
                (context.actor.space_id,),
            )
            return {
                **views.record_context(tx).model_dump(mode="json"),
                "drafts": [{**row, "id": str(row["id"])} for row in drafts],
                "questions": [
                    views.ReviewQuestion.model_validate(row).model_dump(mode="json")
                    for row in questions
                ],
            }

    def find_related(self, context: ActionContext, draft_id: UUID) -> dict:
        with reading(self.authority, context) as tx:
            views.dossier(tx, draft_id)
            candidates = related.candidate_ids(tx, tx.imports.event(str(draft_id)))
        scoped = ReconciliationService(
            GrantImportStore(self.authority, context, "read"),
            self.imports.money,
            self.imports.clock,
        )
        detail = scoped.detail(
            user_id=context.owner_id, event_id=str(draft_id), scope=context.scope
        )
        return {
            "draft_ids": sorted(
                set(
                    candidates
                    + detail["possible_duplicates"]
                    + detail["recorded_duplicates"]
                )
            )[:20],
            "activity_ids": detail["existing_activity_matches"],
        }

    def review(
        self,
        context: ActionContext,
        draft_id: UUID,
        request: ReviewDraft,
        key: str,
    ) -> ActionOutcome:
        command = ReviewCommand(draft_id=draft_id, request=request)
        try:
            with transaction(self.authority, context, "prepare") as tx:
                saved = plans.receipt(tx, key, command)
                if saved is not None:
                    return plans.replay(saved)
                plans.start_receipt(tx, key, command)
                try:
                    with tx.connection.transaction():
                        if context.actor.actor_kind != "member":
                            raise ActionError(
                                "permission_denied", "business_human_command_required"
                            )
                        evidence = WebActionSource(
                            id=uuid4(),
                            received_at=datetime.now(timezone.utc),
                            text=web_action_text(review_evidence(command)),
                        )
                        source_id = sources.record_source(
                            tx, f"web:{context.actor.actor_id}:{key}", evidence
                        )
                        result = mutations.revise(
                            tx,
                            ExistingDraft(draft_id=draft_id, version=request.version),
                            request.facts,
                            (source_id,),
                            tx.authorization.provenance,
                            fiscal_review=request.dgii,
                            purchase=request.purchase,
                            payment_split=request.payment_split,
                            sale_payment_form=request.sale_payment_form,
                            document_type=request.document_type,
                            due_on=request.due_on,
                            montos=request.montos,
                            web_accounts=self.imports.money.accounts,
                        )
                except ActionError as error:
                    result = error.result
                return plans.finish_receipt(tx, key, result)
        except ActionError as error:
            return error.result

    def resolve_duplicate(
        self,
        context: ActionContext,
        draft_id: UUID,
        request: ResolveDuplicate,
        key: str,
    ) -> ActionOutcome:
        from argus.domain.business.actions.duplicate_resolution import resolve

        return resolve(self.authority, context, draft_id, request, key)

    def settle_remainder(
        self,
        context: ActionContext,
        draft_id: UUID,
        request: SettleRemainder,
        key: str,
    ) -> ActionOutcome:
        """A person with approval permission settles the read purchases a
        recorded draft does not cover: the receipt stops asking for them. One
        ledger row; the facts and the recorded money do not change."""

        from argus.domain.business.contracts.facts import BusinessResolution
        from argus.domain.ingestion.reconcile.model import EventNotFound

        command = SettleRemainderCommand(draft_id=draft_id, request=request)
        try:
            with transaction(self.authority, context, "approve") as tx:
                saved = plans.receipt(tx, key, command)
                if saved is not None:
                    return plans.replay(saved)
                plans.start_receipt(tx, key, command)
                try:
                    with tx.connection.transaction():
                        tx.authorization.require("approve")
                        if context.actor.actor_kind != "member":
                            raise ActionError(
                                "permission_denied", "business_human_command_required"
                            )
                        try:
                            event = tx.imports.event(str(draft_id))
                        except EventNotFound:
                            raise ActionError(
                                "not_found", "business_record_not_found"
                            ) from None
                        if event.version != request.version:
                            raise ActionError("stale_version", "stale_version")
                        if event.state != "accepted":
                            raise ActionError(
                                "invalid_input", "business_draft_not_recorded"
                            )
                        resolution = BusinessResolution.model_validate(
                            event.resolution["business"]
                        )
                        if not resolution.unrecorded_purchases():
                            raise ActionError("invalid_input", "business_remainder_none")
                        settled = dict(event.resolution)
                        settled["business"] = resolution.model_copy(
                            update={"remainder_settled": True}
                        ).model_dump(mode="json")
                        event = replace(
                            event,
                            resolution=settled,
                            version=event.version + 1,
                            updated_at=datetime.now(timezone.utc),
                        )
                        tx.imports.put_event(event)
                        result = Applied(
                            outcome="applied", draft_id=event.id, version=event.version
                        )
                except ActionError as error:
                    result = error.result
                return plans.finish_receipt(tx, key, result)
        except ActionError as error:
            return error.result

    def mark_personal(
        self,
        context: ActionContext,
        draft_id: UUID,
        request: MarkPersonal,
        key: str,
    ) -> ActionOutcome:
        """Anyone holding prepare through a live grant marks an open receipt as
        personal (business_share none) or takes the mark back. An approved draft
        leaves the Business totals with the mark, so there it needs approve. A
        new revision each way and one ledger row naming the actor, the grant
        used and its issuer. The owner's mark is
        owner_stated, anyone else's member_set, so the record says who."""

        from argus.domain.business.contracts.facts import (
            BusinessShare,
            Known,
            WholeBusinessShare,
        )

        command = MarkPersonalCommand(draft_id=draft_id, request=request)

        def change(facts, source_id, acting_owner, document_type):  # noqa: ANN001, ANN202
            return facts.model_copy(
                update={
                    "business_share": Known[BusinessShare](
                        value=WholeBusinessShare(
                            kind="none" if request.personal else "all"
                        ),
                        origin="owner_stated" if acting_owner else "member_set",
                        verified=True,
                        source_ids=(source_id,),
                    )
                }
            )

        return self._mark(
            context,
            draft_id,
            request.version,
            key,
            command,
            change,
            owner=None,
            accepted_needs="approve",
        )

    def decide_606(
        self,
        context: ActionContext,
        draft_id: UUID,
        request: DecideFiscalInclusion,
        key: str,
    ) -> ActionOutcome:
        """A prepare-holder other than the owner answers whether a personal
        receipt that carries a fiscal number goes into the 606. The app never
        decides; the owner reads the answer. A record the question does not
        apply to (``question_606_applies``) is refused."""

        from argus.domain.business.actions.marks import question_606_applies
        from argus.domain.business.contracts.facts import FiscalFacts, Known

        command = DecideFiscalInclusionCommand(draft_id=draft_id, request=request)

        def change(facts, source_id, acting_owner, document_type):  # noqa: ANN001, ANN202
            if not question_606_applies(document_type, facts):
                raise ActionError("invalid_input", "business_606_not_applicable")
            fiscal = facts.fiscal or FiscalFacts()
            return facts.model_copy(
                update={
                    "fiscal": fiscal.model_copy(
                        update={
                            "include_606": Known[bool](
                                value=request.include,
                                origin="member_set",
                                verified=True,
                                source_ids=(source_id,),
                            )
                        }
                    )
                }
            )

        return self._mark(
            context, draft_id, request.version, key, command, change, owner=False
        )

    def _mark(  # noqa: ANN202
        self,
        context: ActionContext,
        draft_id: UUID,
        version: int,
        key: str,
        command,  # noqa: ANN001
        change,  # noqa: ANN001
        *,
        owner: bool | None,
        accepted_needs: Permission = "prepare",
    ) -> ActionOutcome:
        """One person's fact on a draft, open or approved: a revision row that
        says who, through which grant, and a ledger row for the command.
        ``owner`` True admits only the owner, False only someone else, None
        anyone; every one of them needs prepare, and ``accepted_needs`` on an
        approved draft."""

        from argus.domain.business.actions.mutations import (
            event_at,
            facts_of,
            save_revision,
        )

        try:
            with transaction(self.authority, context, "prepare") as tx:
                saved = plans.receipt(tx, key, command)
                if saved is not None:
                    return plans.replay(saved)
                plans.start_receipt(tx, key, command)
                try:
                    with tx.connection.transaction():
                        if context.actor.actor_kind != "member":
                            raise ActionError(
                                "permission_denied", "business_human_command_required"
                            )
                        acting_owner = "assign_owner" in tx.authorization.permissions
                        if owner is not None and acting_owner != owner:
                            raise ActionError(
                                "permission_denied", "business_permission_denied"
                            )
                        event = event_at(
                            tx, ExistingDraft(draft_id=draft_id, version=version),
                            recorded_ok=True,
                        )
                        if event.state == "accepted":
                            tx.authorization.require(accepted_needs)
                        evidence = WebActionSource(
                            id=uuid4(),
                            received_at=datetime.now(timezone.utc),
                            text=web_action_text(
                                command.model_dump(mode="json", exclude_none=True)
                            ),
                        )
                        source_id = sources.record_source(
                            tx, f"web:{context.actor.actor_id}:{key}", evidence
                        )
                        before = facts_of(event)
                        document_type = (event.resolution.get("business") or {}).get(
                            "document_type", "recibo"
                        )
                        after = change(before, source_id, acting_owner, document_type)
                        event = replace(
                            event,
                            version=event.version + 1,
                            updated_at=datetime.now(timezone.utc),
                        )
                        result = save_revision(
                            tx,
                            event,
                            before,
                            after,
                            (source_id,),
                            tx.authorization.provenance,
                            None,
                        )
                except ActionError as error:
                    result = error.result
                return plans.finish_receipt(tx, key, result)
        except ActionError as error:
            return error.result

    def approve(
        self,
        context: ActionContext,
        draft_id: UUID,
        request: ApproveExpense,
        key: str,
    ) -> ActionOutcome:
        from argus.domain.business.actions.approval import approve

        return approve(self, context, draft_id, request, key)

    def approve_income(
        self,
        context: ActionContext,
        draft_id: UUID,
        request: ApproveIncome,
        key: str,
    ) -> ActionOutcome:
        from argus.domain.business.actions.approval import approve

        return approve(self, context, draft_id, request, key)

    def approve_refund(
        self, context: ActionContext, draft_id: UUID, request: ApproveRefund, key: str
    ) -> ActionOutcome:
        from argus.domain.business.actions.approval import approve

        return approve(self, context, draft_id, request, key)

    def approve_listos(
        self,
        context: ActionContext,
        resolve: Callable[[UUID], ActionContext],
        request: ApproveListos,
        key: str,
    ) -> ListosApproved:
        from argus.domain.business.actions.approval import approve_listos

        return approve_listos(self, context, resolve, request, key)

    def capture_attachment_preparation(
        self,
        context: ActionContext,
        connection_id: UUID,
        *,
        target: ExistingDraft | None,
    ) -> AttachmentPreparationBinding:
        actor = context.actor.model_copy(update={"actor_kind": "extractor"})
        original = self.resolve_actor(actor, grant_id=context.grant_id)
        with transaction(self.authority, original, "prepare") as tx:
            row = self._attachment_row(tx, connection_id, "d.draft,d.preparation_binding")
            draft = DocumentDraft.model_validate(row["draft"])
            self._require_email_read(tx, connection_id)
            if not draft.consent or not draft.source_available:
                raise ActionError("invalid_input", "document_extraction_consent_required")
            if row["preparation_binding"] is not None:
                binding = AttachmentPreparationBinding.model_validate(
                    row["preparation_binding"]
                )
                if binding.target != target:
                    raise ActionError(
                        "idempotency_conflict", "business_preparation_binding_conflict"
                    )
                # A read whose grant still works stays with it, whoever asks
                # again; a read whose grant is gone becomes the asker's.
                if plans.same_authority(tx, binding.actor) or self._binding_live(
                    tx, binding
                ):
                    return binding
                return self._move_binding(tx, binding, context)
            if target is not None:
                mutations.event_at(tx, target)
            binding = AttachmentPreparationBinding(
                binding_id=uuid4(),
                space_id=actor.space_id,
                owner_id=context.owner_id,
                connection_id=connection_id,
                source_sha256=draft.sha256,
                actor=tx.authorization.provenance,
                target=target,
                consent=True,
                captured_at=datetime.now(timezone.utc),
            )
            tx.rows(
                "update public.financial_document_extractions set preparation_binding=%s,"
                " draft=jsonb_set(draft,'{status}','\"queued\"'::jsonb) where connection_id=%s",
                (Jsonb(binding.model_dump(mode="json")), connection_id),
            )
            return binding

    def rebind_attachment_preparation(
        self, context: ActionContext, connection_id: UUID
    ) -> AttachmentPreparationBinding:
        """Owner action: a receipt bound to a grant that is no longer live is
        bound again to the owner's current grant, with one ledger row.

        A binding whose grant is still live is left alone (``binding_live``),
        so this never silently moves authority that still works."""

        if context.actor.actor_kind != "member":
            raise ActionError("permission_denied", "business_human_command_required")
        with transaction(self.authority, context) as tx:
            if "assign_owner" not in tx.authorization.permissions:
                raise ActionError("permission_denied", "business_owner_required")
            row = self._attachment_row(tx, connection_id, "d.preparation_binding")
            if row["preparation_binding"] is None:
                raise ActionError("invalid_input", "business_preparation_binding_missing")
            binding = AttachmentPreparationBinding.model_validate(
                row["preparation_binding"]
            )
            if self._binding_live(tx, binding):
                raise ActionError("invalid_input", "business_preparation_binding_live")
            return self._move_binding(tx, binding, context)

    @staticmethod
    def _binding_live(
        tx: ActionTransaction, binding: AttachmentPreparationBinding
    ) -> bool:
        try:
            authorize(
                tx.connection,
                TrustedActor(
                    actor_id=binding.actor.actor_id,
                    actor_kind="extractor",
                    space_id=binding.space_id,
                ),
                binding.actor.grant_id,
            )
        except ActionError:
            return False
        return True

    @staticmethod
    def _move_binding(
        tx: ActionTransaction,
        binding: AttachmentPreparationBinding,
        mover: ActionContext,
    ) -> AttachmentPreparationBinding:
        """The one way a receipt's read changes hands: it is bound to the live
        grant of this transaction, with one ledger row naming the binding and
        grant it left. The row is ``mover``'s, who asked; the ledger takes it
        only from a person."""

        rebound = binding.model_copy(
            update={
                "binding_id": uuid4(),
                "actor": tx.authorization.provenance.model_copy(
                    update={"actor_kind": "extractor"}
                ),
                "captured_at": datetime.now(timezone.utc),
            }
        )
        command = RebindAttachmentCommand(
            previous_binding_id=binding.binding_id,
            previous_grant_id=binding.actor.grant_id,
            binding=rebound,
        )
        key = f"rebind:{rebound.binding_id}"
        asked = tx.authorization.provenance.model_copy(
            update={"actor_kind": mover.actor.actor_kind}
        )
        plans.start_receipt(tx, key, command, actor=asked)
        tx.rows(
            "update public.financial_document_extractions set preparation_binding=%s"
            " where connection_id=%s",
            (Jsonb(rebound.model_dump(mode="json")), binding.connection_id),
        )
        plans.finish_receipt(tx, key, Applied(outcome="applied"))
        return rebound

    @staticmethod
    def _attachment_row(tx: ActionTransaction, connection_id: UUID, columns: str) -> dict:
        """``columns`` of a receipt's stored file, with its lease as it stands now."""

        found = tx.ask(
            f"select {columns},c.lease_holder,c.lease_until,clock_timestamp() as checked_at from public.financial_source_connections c"
            " join public.financial_document_extractions d on d.connection_id=c.id and d.user_id=c.user_id"
            " where c.id=%s and c.user_id=%s and c.owner_space_id=%s"
            " and c.source='statement' and c.status<>'disconnected'"
            + ("" if tx.read_only else " for update of c,d"),
            (connection_id, tx.context.owner_id, tx.context.actor.space_id),
        )
        # A supporting file's upload is never prepared: it is not a receipt.
        supporting = supporting_uploads(
            tx.rows, tx.context.actor.space_id, [connection_id]
        )
        rows = found()
        if not rows or supporting:
            raise ActionError("not_found", "business_record_not_found")
        return rows[0]

    @staticmethod
    def _binding(
        connection: Connection, user_id: str, connection_id: str, scope: OwnerScope
    ) -> tuple[AttachmentPreparationBinding, TrustedActor]:
        """The binding a file's read runs under, and the actor it names."""

        row = connection.execute(
            "select d.preparation_binding from public.financial_document_extractions d"
            " join public.financial_source_connections c on c.id=d.connection_id"
            " where d.connection_id=%s and d.user_id=%s and c.user_id=d.user_id"
            " and c.owner_space_id=%s and c.status<>'disconnected'",
            (connection_id, user_id, space_id(scope)),
        ).fetchone()
        if not row or row[0] is None:
            raise ActionError("invalid_input", "business_preparation_binding_missing")
        binding = AttachmentPreparationBinding.model_validate(row[0])
        return binding, TrustedActor(
            actor_id=binding.actor.actor_id,
            actor_kind="extractor",
            space_id=binding.space_id,
        )

    @staticmethod
    def _require_bound(
        binding: AttachmentPreparationBinding, user_id: str, connection_id: str
    ) -> None:
        if (
            str(binding.owner_id) != user_id
            or str(binding.connection_id) != connection_id
        ):
            raise ActionError("not_found", "business_record_not_found")

    def _attachment_context(
        self, user_id: str, connection_id: str, scope: OwnerScope
    ) -> tuple[AttachmentPreparationBinding, ActionContext]:
        with self.authority.pool.connection() as connection:
            binding, actor = self._binding(connection, user_id, connection_id, scope)
        context = self.resolve_actor(actor, grant_id=binding.actor.grant_id)
        self._require_bound(binding, user_id, connection_id)
        return binding, context

    @contextmanager
    def _attachment_write(
        self, user_id: str, connection_id: str, scope: OwnerScope
    ) -> Iterator[tuple[AttachmentPreparationBinding, ActionTransaction]]:
        """One write of a file's read, as the actor its binding names. The
        binding is read and its authority proved once, inside the write."""

        binding: AttachmentPreparationBinding | None = None

        def named(connection: Connection) -> Acting:
            nonlocal binding
            binding, actor = self._binding(connection, user_id, connection_id, scope)
            return Acting(actor, binding.actor.grant_id, user_id)

        with transaction_as(self.authority, named, "prepare", together=True) as tx:
            assert binding is not None
            self._require_bound(binding, user_id, connection_id)
            yield binding, tx

    def preparation_context(
        self, *, user_id: str, connection_id: str, scope: OwnerScope
    ) -> ActionContext:
        """The authority this receipt's read is bound to, as every take of the
        read resolves it: a read started again with no person runs under it."""

        return self._attachment_context(user_id, connection_id, scope)[1]

    @staticmethod
    def _require_email_read(tx: ActionTransaction, connection_id: UUID) -> None:
        standing = email_connection_standing(
            tx.connection,
            str(tx.context.actor.space_id),
            str(connection_id),
            hold=not tx.read_only,
        )
        if refusal := sender_policy.sender_refusal(standing):
            raise ActionError("permission_denied", refusal)

    def _checked_attachment(
        self,
        tx: ActionTransaction,
        binding: AttachmentPreparationBinding,
        holder: str,
        attempt_id: str | None,
        *,
        with_reading: bool = False,
    ) -> tuple[dict, DocumentDraft]:
        columns = f"{_CHECKED},{_SAVED}" if with_reading else _CHECKED
        row = self._attachment_row(tx, binding.connection_id, columns)
        draft = DocumentDraft.model_validate(row["draft"])
        self._require_email_read(tx, binding.connection_id)
        if draft.business_reading_consent_id is not None:
            if not BusinessReceiptConsentStore().enabled(
                str(tx.context.actor.space_id),
                tx.context.owner_id,
                draft.business_reading_consent_id,
                db=tx.connection,
                held=not tx.read_only,
            ):
                raise ActionError("permission_denied", "document_reading_not_allowed")
        if row["preparation_binding"] != binding.model_dump(
            mode="json"
        ) or not plans.same_authority(tx, binding.actor):
            raise ActionError(
                "permission_denied", "business_preparation_authority_changed"
            )
        if (
            (row["source_path"] is None and row["inline_sha256"] is None)
            or not draft.consent
            or not draft.source_available
            or draft.sha256 != binding.source_sha256
            or row["source_sha256"] not in (None, binding.source_sha256)
            or row["inline_sha256"] not in (None, binding.source_sha256)
        ):
            raise ActionError("invalid_input", "business_preparation_source_changed")
        if (
            row["lease_holder"] != holder
            or row["lease_until"] is None
            or row["lease_until"] <= row["checked_at"]
        ):
            raise ActionError("permission_denied", "document_lease_lost")
        job = row["preparation_job"]
        if (job is not None and job.get("attempt_id") != attempt_id) or (
            job is None and attempt_id is not None
        ):
            raise ActionError("invalid_input", "document_attempt_superseded")
        return row, draft

    def check_attachment_preparation(
        self,
        *,
        user_id: str,
        connection_id: str,
        scope: OwnerScope,
        holder: str,
        attempt_id: str | None,
    ) -> None:
        """Whether the file's read may go on, asked before a paid call. The
        write that saves the read checks again, under its locks."""

        binding, context = self._attachment_context(user_id, connection_id, scope)
        with reading(self.authority, context) as tx:
            tx.authorization.require("prepare")
            self._checked_attachment(tx, binding, holder, attempt_id)

    def review_gaps(
        self, *, user_id: str, connection_id: str, scope: OwnerScope, draft_id: UUID
    ) -> tuple[BandejaReason, ...]:
        """Why the draft a read prepared is not Listos yet, read after the read
        settled; empty when it is Listos. The draft's standing is read as it is,
        so a recorded draft still reports its gaps; no caller asks after that."""

        from argus.domain.business.actions.listos import draft_standings
        from argus.domain.business.bandeja_group import listo_gaps

        _, context = self._attachment_context(user_id, connection_id, scope)
        with reading(self.authority, context) as tx:
            event = tx.imports.event(str(draft_id))
            standing = draft_standings(tx, [event], every_gap=True).get(event.id)
        return listo_gaps(standing) if standing is not None else ()

    def prepare_attachment(
        self,
        *,
        user_id: str,
        connection_id: str,
        scope: OwnerScope,
        holder: str,
        attempt_id: str | None,
        expected_batch_sha256: str,
    ) -> ActionOutcome:
        with self._attachment_write(user_id, connection_id, scope) as (binding, tx):
            row, draft = self._checked_attachment(
                tx, binding, holder, attempt_id, with_reading=True
            )
            pair = row["pair_read"]
            batch = self._reading(row)
            if batch is None:
                raise ActionError("invalid_input", "draft_not_prepared")
            if batch.metadata.get("sha256") != binding.source_sha256 or any(
                candidate.source.connection_id != str(binding.connection_id)
                or candidate.source.source != "statement"
                or not candidate.attachments
                or any(
                    attachment.sha256 != binding.source_sha256
                    for attachment in candidate.attachments
                )
                for candidate in batch.candidates
            ):
                raise ActionError("invalid_input", "business_preparation_source_changed")
            saved_digest = canonical_input_hash(batch)
            if expected_batch_sha256 != saved_digest:
                raise ActionError(
                    "idempotency_conflict", "business_preparation_batch_changed"
                )
            command = PrepareAttachmentCommand(binding=binding, batch_sha256=saved_digest)
            # A file's own read lands once under its binding. Each joining of
            # two files lands its one reading once more, under its own id.
            key = str(binding.binding_id) if pair is None else pair["id"]
            saved = plans.receipt(tx, key, command)
            if saved is not None:
                result = plans.replay(saved)
                if result.outcome not in {"applied", "replayed"}:
                    raise ActionError("invalid_input", "business_preparation_unsettled")
                return result
            if binding.target is not None:
                mutations.event_at(tx, binding.target)
            plans.start_receipt(tx, key, command)
            if pair is None:
                result = mutations.prepare_attachment(
                    tx, binding.target, batch, draft, binding.actor
                )
            else:
                from argus.domain.business.actions import part_upload

                result = part_upload.land(tx, binding, batch, draft)
            # The read is saved; a repeat of another receipt is marked on this
            # draft's event before the command settles.
            from argus.domain.business.actions.duplicate_resolution import (
                attachment_signature,
            )
            from argus.domain.business.receipt_documents import parent_read

            if pair is not None or not parent_read(batch):
                flag_receipt_duplicates(
                    tx.imports,
                    str(result.draft_id),
                    lambda event_id: attachment_signature(tx, event_id),
                )
            live = authorize(tx.connection, tx.context.actor, binding.actor.grant_id)
            live.require("prepare")
            final_tx = replace(tx, authorization=live)
            final_row, _ = self._checked_attachment(
                final_tx, binding, holder, attempt_id, with_reading=True
            )
            final = self._reading(final_row)
            if (
                (final_row["pair_read"] or {}).get("id") != (pair or {}).get("id")
                or final is None
                or canonical_input_hash(final) != command.batch_sha256
            ):
                raise ActionError(
                    "idempotency_conflict", "business_preparation_batch_changed"
                )
            return plans.finish_receipt(tx, key, result)

    @staticmethod
    def _reading(row: dict) -> ExtractionBatch | None:
        """The reading the file's current read saved: the one made with the
        other file while the file is joined to it, its own otherwise. The
        document store owns that choice (``reading_sql``)."""

        pair = row["pair_read"]
        saved = row["batch"] if pair is None else pair.get("batch")
        return ExtractionBatch.model_validate(saved) if saved is not None else None

    def complete_attachment_read(
        self,
        *,
        user_id: str,
        connection_id: str,
        scope: OwnerScope,
        holder: str,
        attempt_id: str | None,
        document_version: int,
        prepared: Applied,
    ) -> None:
        """Stamp only the read's unchanged draft after its completed status is saved."""

        from argus.domain.business.actions.listos import draft_standings
        from argus.domain.business.bandeja_group import draft_group, listo_reason

        with self._attachment_write(user_id, connection_id, scope) as (_, tx):
            row = self._attachment_row(tx, UUID(connection_id), "d.draft,d.preparation_job")
            document, job = row["draft"], row["preparation_job"]
            if (
                document["version"] != document_version
                or document["status"] not in {"review_ready", "needs_attention"}
                or row["lease_holder"] != holder
                or row["lease_until"] is None
                or row["lease_until"] <= row["checked_at"]
                or (job.get("attempt_id") if job else None) != attempt_id
            ):
                return
            event = tx.imports.event(str(prepared.draft_id))
            # The owner lock keeps review and another read out until this commits.
            if (
                event.state != "open"
                or event.version != prepared.version
                or "read_group" in event.resolution
            ):
                return
            standing = draft_standings(tx, (event,))[event.id]
            tx.imports.put_event(
                replace(
                    event,
                    resolution={**event.resolution, "read_group": draft_group(listo_reason(standing))},
                )
            )
