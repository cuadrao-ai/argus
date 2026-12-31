from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from copy import copy
from dataclasses import dataclass, replace
from datetime import date, datetime
from types import SimpleNamespace
from typing import Annotated, Literal, TypeVar
from uuid import UUID

from fastapi import Depends, HTTPException, Request

from argus.api import state as api_state
from argus.api.business import (
    BusinessContext,
    _captured,
    require_business_surface,
    unavailable_problem,
    working_scope,
)
from argus.api.business_spaces import (
    business_spaces,
    space_missing_problem,
)
from argus.api.dependencies import problem
from argus.api.documents import NO_STORE
from argus.api.ingestion import IngestionContext, require_ingestion_context
from argus.domain.business.actions import BusinessActions
from argus.domain.business.actions.listos import events_among
from argus.domain.business.actions.marks import (
    MARKER_COLUMNS,
    MARKER_JOIN,
    marker_people,
    record_marks,
)
from argus.domain.business.actions.receipts import draft_for_receipt
from argus.domain.business.annotations import (
    OWN_SOURCE_SQL,
    own_source_sql,
    supporting_uploads,
)
from argus.domain.business.authority import ActionContext, ActionError, authorize
from argus.domain.business.contracts.actions import Refused
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.deletion import DeletedDocument, deletion
from argus.domain.business.contracts.dossier import (
    AccountChoice,
    BusinessDossier,
    RecordContext,
)
from argus.domain.business.contracts.facts import (
    BusinessAccountFunding,
    BusinessResolution,
    Known,
    fiscal_number_field,
    include_606_for,
    personal_mark_admits,
    personal_share,
)
from argus.domain.business.people import named_deletion, people
from argus.domain.business.receipt_consent import RECEIPT_READING_PERMISSION
from argus.domain.business.receipts import (
    Receipt,
    ReceiptHead,
    draft_row,
    draft_status,
    record_title,
)
from argus.domain.business.record_origin import (
    DraftArrival,
    OriginUpload,
    UploadIntake,
    draft_arrivals,
    record_origins,
)
from argus.domain.business.roles import Permission, legacy_capabilities, legacy_role
from argus.domain.business.scope import BusinessScope, resolve_business_scope
from argus.domain.business.service import BusinessService, ReceiptRows
from argus.domain.business.transactions import (
    GrantImportStore,
    LegacyAction,
    one_read,
    reading,
    record_legacy_action,
)
from argus.domain.ingestion.connections import ConnectionNotFound
from argus.domain.ingestion.receipt_review import RECEIPT_EVENT_STATES, duplicate_warning
from argus.domain.ingestion.reconcile.model import ImportEvent
from argus.domain.ingestion.reconcile.service import ReconciliationService
from argus.domain.recording.repository import InMemoryFinancialAccountRepository

SEARCH_MEMORY_PATH = "/api/v1/business/search/"
#: What a linked draft row holds of its import event, beside its id.
_EVENT_COLUMNS = (
    "state",
    "version",
    "updated_at",
    "attention",
    "possible_duplicates",
    "activity_id",
    "resolution",
)
_EVENT_COLUMNS_SQL = ", ".join(f"e.{name}" for name in _EVENT_COLUMNS)
Also = TypeVar("Also")


def action_problem(request: Request, refusal: Refused) -> HTTPException:
    status = {
        "not_found": 404,
        "permission_denied": 403,
        "stale_version": 409,
        "idempotency_conflict": 409,
        "invalid_input": 422,
    }[refusal.outcome]
    if refusal.code in ("draft_not_prepared", "business_606_not_applicable"):
        status = 409
    return problem(
        request,
        status_code=status,
        code=refusal.code,
        title=refusal.code.replace("_", " ").capitalize(),
        detail=refusal.code,
        context=refusal.context or ({"existing_record_id": str(refusal.existing_record_id)}
        if refusal.existing_record_id
        else {
            "gaps": list(refusal.gaps),
            "confirmable": list(refusal.confirmable),
        }
        if refusal.gaps
        else None),
        headers=NO_STORE,
    )


@dataclass(frozen=True)
class DraftContext:
    service: BusinessActions
    actor_id: UUID
    # The Business the caller is working in, proven per request: the chosen
    # grant's, else their own. A record of any other Business is missing.
    space_id: str | None = None
    grant_id: UUID | None = None

    def for_draft(self, draft_id: UUID) -> ActionContext:
        return self.service.context_for_draft(
            self.actor_id, draft_id, space_id=self.space_id, grant_id=self.grant_id
        )

    def for_space(self, request: Request, spaces=None) -> ActionContext:  # noqa: ANN001
        """The working Business itself, for routes that name no record: the
        chosen grant's, else the caller's own open space."""

        space_id = self.space_id
        if space_id is None and spaces is not None:
            own = resolve_business_scope(spaces, str(self.actor_id))
            space_id = own.owner.space_id if own else None
        if space_id is None:
            raise space_missing_problem(request)
        return self.service.resolve_actor(
            TrustedActor(
                actor_id=self.actor_id, actor_kind="member", space_id=UUID(space_id)
            ),
            grant_id=self.grant_id,
        )


def trusted_actor(context: DraftContext) -> TrustedActor:
    """The person behind a request, in the Business they work in."""
    if context.space_id is None:
        raise HTTPException(404, detail="business_record_not_found", headers=NO_STORE)
    return TrustedActor(
        actor_id=context.actor_id, space_id=UUID(context.space_id), actor_kind="member"
    )


def require_drafts(
    request: Request,
    _surface: Annotated[None, Depends(require_business_surface)],
    ingestion: Annotated[IngestionContext, Depends(require_ingestion_context)],
) -> DraftContext:
    pool = getattr(request.app.state, "financial_accounts_pool", None)
    spaces = business_spaces()
    if (
        pool is None
        or spaces is None
        or not isinstance(ingestion.hub.sink, ReconciliationService)
    ):
        raise unavailable_problem(request)
    scope = working_scope(request, spaces, ingestion.user_id)
    if scope is None:
        # No chosen grant and no own Business: nothing is in scope, by id either.
        raise space_missing_problem(request)
    return DraftContext(
        BusinessActions(pool, ingestion.hub.sink),
        UUID(ingestion.user_id),
        scope.owner.space_id,
        UUID(scope.grant_id) if scope.grant_id else None,
    )


def stored_drafts(
    request: Request,
    _surface: Annotated[None, Depends(require_business_surface)],
    ingestion: Annotated[IngestionContext, Depends(require_ingestion_context)],
) -> DraftContext | None:
    """``require_drafts`` for a read whose answer without a store is nothing:
    None when the in-memory app keeps no Business store, once the caller's
    Business is in scope. Durable mode refuses exactly as ``require_drafts``."""

    pool = getattr(request.app.state, "financial_accounts_pool", None)
    spaces = business_spaces()
    if pool is not None or api_state.PERSISTENCE_MODE == "supabase" or spaces is None:
        return require_drafts(request, _surface, ingestion)
    if working_scope(request, spaces, ingestion.user_id) is None:
        raise space_missing_problem(request)
    return None


def legacy_action(request) -> LegacyAction | None:  # noqa: ANN001
    """The name a legacy receipt write leaves in the ledger, from the route."""

    path = request.url.path
    if request.method == "POST" and path.endswith("/confirm"):
        return "receipt_confirm"
    return None


def request_key(request) -> str:  # noqa: ANN001
    """What names this request in the ledger: its idempotency key, else a
    one-off, so a replay repeats its row and a plain second write gets its own."""

    from uuid import uuid4

    return (request.headers.get("Idempotency-Key") or "").strip() or uuid4().hex


def bind_to_grant(documents, hub, actions, context, capability, action=None, key=None):  # noqa: ANN001, ANN201
    """The one place a documents service is bound to a person's Business grant:
    the same hub with an import sink that acts only as that grant, for a request
    or for a delivery that has none. Returns the bound service and its sink."""

    imports = ReconciliationService(
        GrantImportStore(actions.authority, context, capability, action, key),
        hub.sink.money,
        hub.sink.clock,
        connections=hub.sink.connections,
    )
    scoped_hub, scoped_documents = copy(hub), copy(documents)
    scoped_hub.sink = imports
    scoped_documents.hub = scoped_hub
    return scoped_documents, imports


def _needs_only_read(request) -> bool:
    """A write that needs only ``read``: marking a receipt read, or the
    member's own search memory."""

    if request.url.path.startswith(SEARCH_MEMORY_PATH):
        return True
    receipt_id = request.path_params.get("receipt_id")
    return bool(
        receipt_id
        and request.method == "POST"
        and request.url.path == f"/api/v1/business/receipts/{receipt_id}/read"
    )


def _legacy_permission(request: Request) -> Permission:
    path = request.url.path
    if path.endswith("/source"):
        return "download"
    if request.method == "GET" or _needs_only_read(request):
        return "read"
    if path.endswith("/receipt-reading"):
        return RECEIPT_READING_PERMISSION
    if path.endswith("/confirm"):
        return "approve"
    return "prepare"


def scoped_legacy(request, documents, hub, user_id, scope):
    pool = getattr(request.app.state, "financial_accounts_pool", None)
    if pool is None:
        if not isinstance(hub.sink.money.repository, InMemoryFinancialAccountRepository):
            raise unavailable_problem(request)
        account_rows = hub.sink.money.accounts.list_accounts(
            user_id=scope.person_id, scope=scope.owner
        )
        space = business_spaces().get(scope.owner.space_id)
        if _legacy_permission(request) not in scope.permissions:
            raise action_problem(
                request,
                Refused(outcome="permission_denied", code="business_permission_denied"),
            )
        record = RecordContext(
            space_id=scope.owner.space_id,
            space_name=space.name if space else "",
            accounts=tuple(
                AccountChoice(
                    id=row.account.id,
                    nickname=row.account.nickname,
                    type=row.account.type,
                    currency=row.account.currency,
                )
                for row in account_rows
            ),
            capabilities=legacy_capabilities(scope.business_role),
        )
        return BusinessContext(
            scope, BusinessService(documents, hub.sink), record
        )
    actions = BusinessActions(pool, hub.sink)
    try:
        receipt_id = request.path_params.get("receipt_id")
        grant_id = UUID(scope.grant_id) if scope and scope.grant_id else None
        if receipt_id:
            # Pinned to the Business the caller works in. A child can use its
            # draft ID to mark only its own row seen, never to read other APIs.
            target = UUID(receipt_id)
            options = {"space_id": scope.owner.space_id if scope else None, "grant_id": grant_id}
            try:
                context = actions.context_for_receipt(UUID(user_id), target, **options)
            except ActionError as error:
                from argus.domain.business.config import (
                    business_receipt_documents_enabled,
                )

                if (
                    error.code != "business_record_not_found"
                    or scope is None
                    or not _needs_only_read(request)
                    or not business_receipt_documents_enabled()
                ):
                    raise
                context = actions.context_for_draft(UUID(user_id), target, **options)
        else:
            context = actions.resolve_actor(
                TrustedActor(actor_id=user_id, actor_kind="member", space_id=scope.owner.space_id),
                grant_id=grant_id,
            )
        record = actions.record_context(context)
        capability = _legacy_permission(request)
        if capability not in context.permissions:
            raise ActionError("permission_denied", "business_permission_denied")
    except ValueError:
        raise action_problem(
            request, Refused(outcome="not_found", code="business_record_not_found")
        ) from None
    except ActionError as error:
        raise action_problem(request, error.result) from None
    return _granted(
        documents,
        hub,
        actions,
        context,
        capability,
        record,
        scope,
        legacy_action(request),
        request_key(request),
    )


def _granted(  # noqa: ANN202
    documents, hub, actions, context, capability, record, scope=None, action=None, key=None  # noqa: ANN001
):
    scoped_documents, imports = bind_to_grant(
        documents, hub, actions, context, capability, action, key
    )
    return BusinessContext(
        BusinessScope(
            context.owner_id,
            context.scope,
            actor_id=str(context.actor.actor_id),
            grant_id=str(context.grant_id),
            role=legacy_role(context.business_role),
            business_role=context.business_role,
            **({"country": scope.country, "currency": scope.currency} if scope else {}),
        ),
        BusinessService(scoped_documents, imports),
        record,
    )


def grant_reader(
    request: Request, actions: BusinessActions, context: ActionContext
) -> BusinessContext:
    """The saved receipts of the Business a route already resolved, read as
    that same grant. It adds no check of its own: the route's own rule decides
    who may call it."""

    from argus.api.documents import documents_service
    from argus.api.ingestion import ingestion_hub

    documents, hub = documents_service(), ingestion_hub()
    if documents is None or hub is None or documents.hub is not hub:
        raise unavailable_problem(request)
    return _granted(
        documents, hub, actions, context, "read", actions.record_context(context)
    )


def upload_recorder(context: BusinessContext, request):  # noqa: ANN001, ANN201
    """A saved upload is a write on the legacy surface: one ledger row naming
    the grant it ran under, written in the transaction that saves the receipt,
    so no receipt is saved without its row. The in-memory app keeps no ledger."""

    store = context.service.imports.store
    if not isinstance(store, GrantImportStore):
        return None
    key = request_key(request)

    def record(connection, receipt_id: str) -> None:  # noqa: ANN001
        live = authorize(connection, store.context.actor, store.context.grant_id)
        if live.context.owner_id != store.context.owner_id:
            raise ActionError("not_found", "business_record_not_found")
        live.require("prepare")
        record_legacy_action(connection, live, "receipt_upload", [receipt_id], key)

    return record


def require_legacy_receipt_write(context: BusinessContext, receipt_id: str) -> None:
    store = context.service.imports.store
    if isinstance(store, GrantImportStore):
        with reading(store.authority, store.context) as tx:
            tx.authorization.require("prepare")
            # A supporting file is no receipt, whatever record holds it.
            if supporting_uploads(tx.rows, tx.context.actor.space_id, [receipt_id]):
                raise ConnectionNotFound()
            rows = tx.rows(
                "select draft from public.financial_document_extractions where connection_id=%s and user_id=%s",
                (receipt_id, tx.context.owner_id),
            )
            if rows and deletion(
                rows[0]["draft"]["status"], rows[0]["draft"].get("resolution", {})
            ):
                raise ActionError("invalid_input", "business_document_deleted")
            draft_id, ambiguous = draft_for_receipt(tx, UUID(receipt_id), None)
            if draft_id is not None and not ambiguous:
                from argus.domain.business.actions import parts
                from argus.domain.business.actions.part_upload import current_target

                # The second file of an open record carries the read of both
                # files: a person may ask for that read again.
                if current_target(tx, receipt_id) is not None and parts.may_read_again(
                    tx, "open"
                ):
                    return
            if draft_id is not None or ambiguous:
                raise ActionError("invalid_input", "business_action_required")


def linked_drafts(
    tx,  # noqa: ANN001
    connection_ids: list[str],
    intake: UploadIntake | None = None,
    events: dict[str, ImportEvent] | None = None,
    *, names: bool = True,
) -> dict[str, list[dict]]:
    """The bridge drafts each receipt is linked to, one query for all of them.
    A row's ``attention`` is its duplicate warning while nobody settled it.
    ``intake``: the Business's arrivals when the caller already read them.
    ``events``: its listed events by id when the caller already read them. A
    linked draft they hold is taken from them, never read again."""

    if not connection_ids:
        return {}
    from argus.domain.business.config import business_receipt_documents_enabled
    from argus.domain.business.receipt_documents import DOCUMENT_PARENT_COUNT_SQL
    from argus.domain.ingestion.documents.models import several_receipts

    enabled = business_receipt_documents_enabled()
    document_columns = (
        " f.parent_draft_id,f.document_index," + DOCUMENT_PARENT_COUNT_SQL if enabled else ""
    )
    document_joins = (
        " left join public.business_receipt_documents f"
        " on f.child_draft_id=e.id and f.space_id=e.owner_space_id"
        " left join public.financial_document_extractions d"
        " on d.connection_id=s.connection_id and d.user_id=e.user_id"
        if enabled else ""
    )
    rows = tx.rows(
        "select distinct s.connection_id,l.receipt_part," + document_columns +
        " exists(select 1 from public.business_draft_sources p where p.draft_id=e.id and p.receipt_part) as joined,"
        " e.id," + ("" if events is not None else f" {_EVENT_COLUMNS_SQL},") +
        " o.connection_id as duplicate_receipt_id"
        + ("," + MARKER_COLUMNS if names else "")
        + " from public.business_sources s"
        " join public.business_draft_sources l on l.source_id=s.id and l.space_id=s.space_id"
        " join public.financial_import_events e on e.id=l.draft_id and e.owner_space_id=l.space_id"
        + document_joins + " left join lateral ("
        "   select s2.connection_id from public.business_draft_sources l2"
        "   join public.business_sources s2 on s2.id=l2.source_id and s2.space_id=l2.space_id"
        "   where l2.space_id=e.owner_space_id and l2.draft_id=(e.possible_duplicates)[1]"
        f"   and s2.connection_id is not null and {own_source_sql('s2')}"
        "   order by l2.receipt_part,s2.received_at,s2.id limit 1"
        " ) o on true"
        + (MARKER_JOIN if names else "")
        + " where s.space_id=%s and s.connection_id = any(%s) and e.user_id=%s"
        " and e.resolution ? 'business' order by e.id",
        (
            tx.context.actor.space_id,
            [UUID(connection_id) for connection_id in connection_ids],
            tx.context.owner_id,
        ),
    )
    if events is not None:
        _take_events(tx, rows, events)
    from argus.domain.business.actions.duplicate_resolution import (
        pending_receipt_duplicates_for,
    )

    pending_ids = {
        str(row["id"]) for row in rows
        if row["possible_duplicates"] or row["resolution"].get("different_purchases")
    }
    pending = pending_receipt_duplicates_for(
        tx, events_among(tx, RECEIPT_EVENT_STATES, pending_ids, events)
    ) if pending_ids else {}
    found: dict[str, list[dict]] = {}
    markers = marker_people(tx, rows) if names else {}
    arrivals = draft_arrivals(tx, list({row["id"] for row in rows}), intake)
    for row in rows:
        row["arrival"] = arrivals.get(row["id"])
        row["document_parent"] = several_receipts(row.get("document_count"))
        row["pending_duplicates"] = pending.get(str(row["id"]), ())
        if row["document_parent"] or not duplicate_warning(
            row["attention"], row["possible_duplicates"], lambda row=row: row["pending_duplicates"]
        ):
            row["attention"] = None
        facts = BusinessResolution.model_validate(row["resolution"]["business"]).facts
        row["marks"] = record_marks(facts, row, markers)
        found.setdefault(str(row["connection_id"]), []).append(row)
    return found


def _take_events(tx, rows: list[dict], events: dict[str, ImportEvent]) -> None:
    """Give each linked row its event's columns from ``events``. A linked
    event they lack is read here."""

    missing = sorted({str(row["id"]) for row in rows} - events.keys())
    # A selected receipt read may not have its bridge event yet. Give the
    # standing and duplicate readers that very event, not another copy.
    if missing:
        events.update((event.id, event) for event in tx.imports.events_of(
            RECEIPT_EVENT_STATES, missing, [],
        ))
        missing = sorted(set(missing) - events.keys())
    # History excluded from the listed event read may still overlay a link.
    read = {
        str(row["id"]): row
        for row in tx.rows(
            f"select e.id, {_EVENT_COLUMNS_SQL} from public.financial_import_events e"
            " where e.owner_space_id=%s and e.id=any(%s)",
            (tx.context.actor.space_id, [UUID(key) for key in missing]),
        )
    } if missing else {}
    for row in rows:
        event = events.get(str(row["id"]))
        row.update(
            read[str(row["id"])]
            if event is None
            else {name: getattr(event, name) for name in _EVENT_COLUMNS}
        )


def overlaid(
    tx,  # noqa: ANN001
    views: list[dict],
    intake: UploadIntake | None = None,
    events: dict[str, ImportEvent] | None = None,
    *, names: bool = True,
) -> tuple[list[dict], dict[str, list[dict]]]:
    """Each receipt view under the bridge drafts it is linked to, and those
    drafts by receipt. ``events`` as ``linked_drafts`` takes them."""

    drafts = linked_drafts(tx, [view["id"] for view in views], intake, events, names=names)
    output = []
    for view in views:
        linked = drafts.get(view["id"], [])
        parent = next((row for row in linked if row["document_parent"]), None)
        children = [row for row in linked if row.get("parent_draft_id")]
        if (
            parent is not None and children and len(linked) == len(children) + 1
            and all(row["parent_draft_id"] == parent["id"] for row in children)
        ):
            # Only the linked family can turn one upload into multiple rows.
            # The original's identity is kept for single-receipt reads and Search.
            drafts[view["id"]] = [parent]
            output.append({
                **draft_overlay(_without_legacy_owner(view), [parent]),
                "_converted_parent": True,
                "status": None,
                "attention": None,
                "error_code": None,
                "read_pending": False,
            })
            for row in sorted(children, key=lambda child: child["document_index"]):
                key = str(row["id"])
                drafts[key] = [row]
                output.append(draft_overlay({
                    **_without_legacy_owner(view), "id": key, "source_receipt_id": view["id"],
                }, [row]))
        else:
            output.append(draft_overlay(view, linked))
    return output, drafts


def _without_legacy_owner(view: dict) -> dict:
    return {**view, "draft_id": None} if "draft_id" in view else view


def _draft_date_currency(day: date | None, currency: str | None) -> dict[str, str | None]:
    return {
        "occurred_on": day.isoformat() if day is not None else None,
        "currency": currency,
    }


def draft_overlay(summary: dict, drafts: list[dict]) -> dict:
    """A receipt linked to a bridge draft takes its status, facts and message
    from that draft, never from legacy import events. Keys absent from the
    wire shape handed in (a summary has no draft id) stay absent."""

    legacy = summary.get("draft_id")
    ids = {str(row["id"]) for row in drafts}
    if legacy:
        ids.add(str(legacy))
    if len(ids) > 1:
        out = {
            **summary,
            "status": "needs_attention",
            "attention": "check_details",
            "error_code": "receipt_candidate_ambiguous",
            "delete_available": False,
            "preparable": False,
            "enterable": False,
        }
        if "draft_id" in summary:
            out["draft_id"] = None
        return out
    if not drafts:
        return summary
    row = drafts[0]
    summary = {
        **summary,
        "deleted": deletion(row["state"], row["resolution"]),
        "part_count": 2 if row.get("joined") else 1,
    }
    if row.get("receipt_part"):
        summary["_secondary_part"] = True
    parent = row.get("document_parent", False)
    if parent:
        summary["personal_editable"] = False
    type_editable = not parent and row["state"] in ("open", "accepted")
    resolution = BusinessResolution.model_validate(row["resolution"]["business"])
    counterparty = resolution.facts.counterparty.value
    if "merchant" in summary:
        summary["merchant"] = counterparty
    arrival = row.get("arrival")
    if arrival and "received_at" in summary:
        summary["received_at"] = arrival.received_at
    if "title" in summary:
        summary.update(record_title(counterparty, arrival.filename if arrival else summary.get("filename")))
    if legacy == str(row["id"]) and not parent:
        if "document_type_editable" in summary:
            summary["document_type_editable"] = type_editable
        return (
            {**summary, "due_on": resolution.due_on} if "due_on" in summary else summary
        )
    facts = resolution.facts

    def value(fact):  # noqa: ANN001, ANN202
        return fact.value if isinstance(fact, Known) else None

    funding = value(facts.funding)
    out = {
        **summary,
        **draft_row(
            SimpleNamespace(state=row["state"], resolution=row["resolution"]),
            duplicate=row["attention"] is not None,
            document_parent=parent,
        ),
        "preparable": False,
        "enterable": False,
        "expense_id": str(row["activity_id"]) if row["activity_id"] else None,
        "amount": value(facts.amount),
        **_draft_date_currency(facts.occurred_on.value, facts.currency.value),
        "category_id": value(facts.category_id),
        "account_id": str(funding.account_id)
        if isinstance(funding, BusinessAccountFunding)
        else None,
        **row["marks"],
        "document_type": resolution.document_type,
        "document_type_detected": resolution.document_type_detected,
        "document_type_editable": type_editable,
        "delete_available": summary.get("delete_available", True)
        and row["state"] == "open",
    }
    for key, item in (
        ("draft_id", str(row["id"])),
        ("version", row["version"]),
        ("due_on", resolution.due_on),
    ):
        if key in summary:
            out[key] = item
    if out["attention"] == "duplicate":
        original = row.get("duplicate_receipt_id")
        out["duplicate_of"] = str(original) if original else None
    return out


def _named_deletions(context: BusinessContext, views: list[dict]) -> list[dict]:
    """Who deleted each document, named live, never by a label a marker stored."""

    markers = [
        DeletedDocument.model_validate(view["deleted"]) if view.get("deleted") else None
        for view in views
    ]
    if not any(markers):
        return views
    found = {}
    store = context.service.imports.store
    if isinstance(store, GrantImportStore):
        with reading(store.authority, store.context) as tx:
            found = people(
                tx.connection,
                tx.authorization,
                [marker.actor.actor_id for marker in markers if marker],
            )
    return [
        {**view, "deleted": named_deletion(marker, found)} if marker else view
        for view, marker in zip(views, markers, strict=False)
    ]


def bridged(
    context: BusinessContext,
    summaries: list[dict],
    intake: UploadIntake | None = None,
    rows: ReceiptRows | None = None,
    *, counts_only: bool = False,
) -> list[dict]:
    """Every receipt view the API returns passes here: with the hosted bridge,
    a linked draft owns the receipt's state. ``rows``: the stored rows of
    every receipt of the Business when the caller already read them."""

    from argus.api.business_receipt_activity import project

    if not summaries:
        return summaries
    views = project(context, summaries, intake=intake, rows=rows, counts_only=counts_only)
    if counts_only:
        return views
    views = _named_deletions(context, views)
    can_delete = "approve" in (
        context.record_context.capabilities if context.record_context else ()
    )
    views = [
        {
            **view,
            "delete_available": can_delete
            and view.get("delete_available", True)
            and view["status"] not in ("confirmed", "dismissed")
            and not view.get("_converted_parent")
            and not view.get("read_pending")
            and (view.get("bandeja_group") or {}).get("group") is not None,
            "restore_available": can_delete
            and not view.get("_converted_parent")
            and view.get("deleted") is not None
            and view["deleted"].can_restore(),
        }
        for view in views
    ]
    if not isinstance(context.service.imports.store, GrantImportStore):
        return views
    # Anyone who may prepare marks or unmarks Personal; a read-only grant reads it.
    editable = "prepare" in (
        context.record_context.capabilities if context.record_context else ()
    )
    # The overlay names "personal" only for a receipt one draft owns: nothing else to mark.
    # An accepted draft also requires approval permission for correction.
    return [
        {
            **view,
            **(
                {"personal_editable": editable and view.get("personal_editable", True)}
                if "personal" in view else {}
            ),
            **(
                {"document_type_editable": editable and (view["status"] != "confirmed" or can_delete)}
                if view.get("document_type_editable")
                else {}
            ),
        }
        for view in views
    ]


def _receipt_views(
    context: BusinessContext,
    receipts: list[Receipt],
    *,
    detail: bool = False,
    list_only: bool = False,
    rows: ReceiptRows | None = None,
    intake: UploadIntake | None = None,
    counts_only: bool = False,
) -> list[dict]:
    if not receipts:
        return []
    with one_read(context.service.imports.store):
        items = bridged(
            context,
            *_origin_views(context, receipts, detail=detail, senders=not counts_only, intake=intake),
            rows=rows, counts_only=counts_only,
        )
    return _kept(items, list_only=list_only)


def _kept(items: list[dict], *, list_only: bool) -> list[dict]:
    """The views a reader answers with: none whose purge is due, and in a list
    neither a second part nor an original its documents replaced."""

    return [
        item for item in items
        if (not list_only or not item.get("_converted_parent"))
        and (not item.pop("_secondary_part", False) or not list_only)
        and not (item.get("deleted") and item["deleted"].expired())
    ]


def _head_received_at(
    head: ReceiptHead, intake: UploadIntake, arrivals: Mapping[UUID, DraftArrival]
) -> datetime:
    arrival = arrivals.get(UUID(head.draft.id))
    if arrival is not None:
        return arrival.received_at
    assert head.saved_at is not None
    return intake.arrival(head.upload_id, head.saved_at)


def _closed_views(
    heads: Iterable[ReceiptHead], intake: UploadIntake,
    arrivals: Mapping[UUID, DraftArrival] | None = None,
) -> list[dict]:
    """Each closed receipt that was read by its head alone, as ``counts``
    reads a receipt. Its status, deleted mark, activity and group come from
    the owners that give them to the row of a receipt read whole."""

    from argus.domain.business.bandeja_group import group_of
    from argus.domain.business.receipt_activity import project_activity

    views = []
    for head in heads:
        email = intake.emails.get(head.upload_id)
        view = {
            "id": head.upload_id,
            "email_original": bool(email and email[1]),
            "status": draft_status(head.draft.state),
            "deleted": deletion(head.draft.state, {"deleted": head.draft.deleted}),
            "_secondary_part": head.receipt_part,
        }
        if arrivals is not None:
            view["received_at"] = _head_received_at(head, intake, arrivals)
        view["activity"] = project_activity(view, completion=None, seen=None).wire()
        view["bandeja_group"] = group_of(view, None)
        views.append(view)
    return _kept(views, list_only=True)


def _one_receipt_view(context: BusinessContext, receipt: Receipt, *, detail: bool = False) -> dict:
    items = _receipt_views(context, [receipt], detail=detail)
    if not items:
        raise ActionError("not_found", "business_document_purged")
    items[0].pop("_converted_parent", None)
    return items[0]


def _origin_views(
    context: BusinessContext,
    receipts: list[Receipt],
    *,
    detail: bool,
    senders: bool = True,
    intake: UploadIntake | None = None,
) -> tuple[list[dict], UploadIntake]:
    """Each receipt as its upload arrived, before a draft overlays it, and the
    Business's arrivals it was read with: ``intake`` when the caller already
    read them. Without ``senders`` no origin names who sent it."""

    from argus.api.email_intake import email_receipt_flags

    uploads = [OriginUpload.model_validate(receipt.draft) for receipt in receipts]
    store = context.service.imports.store
    if isinstance(store, GrantImportStore):
        with reading(store.authority, store.context) as tx:
            intake = intake or UploadIntake.stored(tx)
            origins = record_origins(tx if senders else None, uploads, intake)
    else:
        intake = UploadIntake(
            _captured(context.scope.person_id),
            email_receipt_flags(str(context.scope.owner.space_id)),
        )
        origins = record_origins(None, uploads, intake)
    views = []
    for receipt in receipts:
        if receipt.id in intake.emails:
            delivery_ids, original, _ = intake.emails[receipt.id]
            receipt = replace(receipt, email_delivery_ids=delivery_ids, email_original=original)
        origin = origins[receipt.id]
        views.append(receipt.detail(origin) if detail else receipt.summary(origin))
    return views, intake


def search_receipt_facts(
    context: BusinessContext, document_ids: set[str], linked_receipt_ids: set[str],
    *, document_uploads: set[str] | None = None,
) -> tuple[dict[str, dict], dict[str, str]]:
    """Read the shown receipts once for their Bandeja views and stored types."""
    uploads = document_uploads or document_ids
    ids = uploads | linked_receipt_ids
    if not ids:
        return {}, {}
    with one_read(context.service.imports.store):
        receipts, rows = context.service.stored_receipts(context.scope, sorted(ids))
        views = _receipt_views(
            context, [receipt for receipt in receipts if receipt.id in uploads], rows=rows
        )
    return {view["id"]: view for view in views if view["id"] in document_ids}, {
        receipt.id: receipt.draft.media_type
        for receipt in receipts
        if receipt.draft.source_available
    }


def receipt_summaries(context: BusinessContext, view: str) -> list[dict]:
    """The receipt list, overlaid; the inbox leaves out what is saved or dismissed."""

    return _summaries(context, *context.service.stored_receipts(context.scope), view)


def _summaries(
    context: BusinessContext,
    receipts: list[Receipt],
    rows: ReceiptRows | None,
    view: str,
    intake: UploadIntake | None = None,
    *, counts_only: bool = False,
) -> list[dict]:
    from argus.domain.business.receipts import CLOSED

    items = _receipt_views(context, receipts, list_only=True, rows=rows, intake=intake, counts_only=counts_only)
    if view == "inbox":
        items = [item for item in items if item["status"] not in CLOSED]
    return sorted(items, key=lambda row: row["received_at"], reverse=True)


def summaries_and(
    context: BusinessContext, also: Callable[[], Also], *, whole: bool = True,
    closed_arrivals: bool = False, counts_only: bool = False,
) -> tuple[list[dict], list[dict], Also]:
    """Every receipt's summary, the closed receipts that have none, and what
    ``also`` reads of the same Business in the one read transaction the
    summaries are read in. ``also`` borrows no connection of its own. Unless
    ``whole``, a receipt its one linked draft closed has no summary: it is
    read by its head alone and is one of the closed receipts
    (``_closed_views``)."""

    service = context.service
    with one_read(service.imports.store) as tx:
        receipts, rows = (
            service.stored_receipts(context.scope) if whole else
            service.open_receipts(context.scope, arrivals=closed_arrivals)
        )
        closed = rows.heads.closed if rows is not None and rows.heads is not None else ()
        intake = UploadIntake.stored(tx) if closed else None
        arrivals = (
            draft_arrivals(tx, [UUID(key) for key in {head.draft.id for head in closed}], intake)
            if closed and closed_arrivals else None
        )
        return (
            _summaries(context, receipts, rows, "all", intake, counts_only=counts_only),
            _closed_views(closed, intake, arrivals) if intake is not None else [],
            also(),
        )


def _listed_summaries(
    context: BusinessContext, receipts: list[Receipt], rows: ReceiptRows | None
) -> list[dict]:
    """Each receipt's summary under the draft that owns it: the status, day
    and currency the Bandeja lists it by, without the activity, Listos
    standing, sender and deleter that only the list shows."""

    views, intake = _origin_views(context, receipts, detail=False, senders=False)
    store = context.service.imports.store
    if not views or not isinstance(store, GrantImportStore):
        return views
    with reading(store.authority, store.context) as tx:
        return [
            row for row in overlaid(tx, views, intake, rows.events if rows else None, names=False)[0]
            if not row.get("_secondary_part") and not row.get("_converted_parent")
        ]


def summaries_and_read_dates(
    context: BusinessContext, then: Callable[[list[dict], dict[str, str]], Also]
) -> Also:
    """What ``then`` makes of every receipt's ``_listed_summaries`` and each
    receipt's own read date by id, for the month close of a receipt whose
    proposal has none (an ambiguous purchase), from one read of the receipts.
    ``then`` reads in the transaction the summaries are read in and borrows no
    connection."""

    from argus.domain.business.receipts import read_date

    with one_read(context.service.imports.store) as tx:
        # The month close counts only what the Bandeja still lists. A single
        # bridge draft with no legacy review has all of that receipt's day
        # in its head. Ambiguous and legacy receipts keep the full overlay.
        receipts, rows = context.service.open_receipts(context.scope, dates=True)
        dates = {
            receipt.id: day for receipt in receipts if (day := read_date(receipt.review))
        }
        views = _listed_summaries(context, receipts, rows)
        heads = rows.heads.dates if rows is not None and rows.heads is not None else ()
        if heads:
            intake = UploadIntake.stored(tx)
            arrivals = draft_arrivals(
                tx, [UUID(key) for key in {head.receipt.draft.id for head in heads}], intake
            )
            for head in heads:
                receipt = head.receipt
                if receipt.receipt_part:
                    continue
                email = intake.emails.get(receipt.upload_id)
                views.append({
                    "id": receipt.upload_id,
                    "status": draft_status(receipt.draft.state),
                    "email_original": bool(email and email[1]),
                    "received_at": _head_received_at(receipt, intake, arrivals),
                    **_draft_date_currency(head.day, head.currency),
                })
                if head.read_day:
                    dates[receipt.upload_id] = head.read_day
        return then(views, dates)


def overview_with_drafts(context: BusinessContext, start, end) -> dict:  # noqa: ANN001
    """The home overview with its receipt counts from the Bandeja's own
    projection over the overlaid views: an approved draft is a saved expense
    and the email itself is not a receipt, the same as in the Bandeja."""

    from argus.api.business_receipt_activity import receipts_and
    from argus.domain.business import ledger

    data = context.service.overview(context.scope, start, end)
    period_rows = data.pop("expenses")
    views, counts, rows = receipts_and(
        context, lambda: _with_records(context, period_rows, totals_only=True),
        whole=False, closed_arrivals=True, counts_only=True,
    )
    data["last_received_at"] = max((view["received_at"] for view in views), default=None)
    data["ready_to_review_count"] = counts["ready_to_review_count"]
    data["bandeja_listo_count"] = counts["bandeja_listo_count"]
    data["bandeja_attention_count"] = counts["bandeja_attention_count"]
    data["por_igualar_count"] = counts["por_igualar_count"]
    # Gastos reales are the receipts the Personal mark admits, by the rule
    # month close and Registros share; con valor fiscal are the real ones that
    # carry an NCF or an e-CF; the rest do not go into the 606. All three from
    # the same rows, so the line never disagrees.
    real = [
        row
        for row in rows
        if personal_mark_admits(bool(row.get("personal")), row.get("include_606"))
    ]
    fiscal = [row for row in real if row.get("fiscal_value")]
    data["totals"] = ledger.totals(real)
    data["fiscal_totals"] = ledger.totals(fiscal)
    data["without_fiscal_totals"] = ledger.totals(
        [row for row in real if not row.get("fiscal_value")]
    )
    return data


def receipt_summary(context: BusinessContext, receipt) -> dict:  # noqa: ANN001
    """One receipt's summary, overlaid: what upload and prepare answer with."""

    return _one_receipt_view(context, receipt)


def linked_records(
    tx, activity_ids: list[str], *, purpose: Literal["full", "title", "totals"] = "full"  # noqa: ANN001
) -> dict[str, dict[str, str | bool | None]]:
    """Read the draft that recorded each activity. The full expense row needs
    its receipt, title and named marks; search needs only the title, and the
    overview only the marks that place its money in the totals."""

    if not activity_ids:
        return {}
    from argus.domain.business.config import business_receipt_documents_enabled

    full = purpose == "full"
    title = purpose != "totals"
    facts_sql = "e.resolution" if full else (
        "case when e.resolution->'business' not in ('null'::jsonb,'{}'::jsonb) then "
        + (
            "jsonb_build_object('counterparty',e.resolution#>'{business,facts,counterparty,value}')"
            if purpose == "title" else
            "jsonb_build_object("
            "'share',e.resolution#>'{business,facts,business_share,value,kind}',"
            "'origin',e.resolution#>'{business,facts,business_share,origin}',"
            "'kind',e.resolution#>'{business,facts,kind,value}',"
            "'ncf',e.resolution#>'{business,facts,fiscal,ncf,value}',"
            "'ecf',e.resolution#>'{business,facts,fiscal,ecf,value}',"
            "'answer',e.resolution#>'{business,facts,fiscal,include_606,value}')"
        )
        + " end as facts"
    )
    enabled = full and business_receipt_documents_enabled()
    document_columns = " f.child_draft_id is not null as receipt_document," if enabled else ""
    document_join = (
        " left join public.business_receipt_documents f"
        " on f.child_draft_id=e.id and f.space_id=e.owner_space_id" if enabled else ""
    )
    source_join = (
        " left join public.business_draft_sources l on l.draft_id=e.id"
        " and l.space_id=e.owner_space_id"
        " left join public.business_sources s on s.id=l.source_id"
        f" and s.space_id=l.space_id and s.connection_id is not null and {OWN_SOURCE_SQL}"
    ) if full else ""
    rows = tx.rows(
        "select e.activity_id, e.id as draft_id,"
        + (" s.connection_id," if full else " null as connection_id,")
        + facts_sql
        + ("," + document_columns + MARKER_COLUMNS if full else "")
        + " from public.financial_import_events e"
        + source_join + document_join + (MARKER_JOIN if full else "")
        + " where e.owner_space_id=%s and e.user_id=%s and e.activity_id = any(%s)"
        " and e.resolution ? 'business'"
        # The latest revised draft speaks for its activity, whatever order the rows come in.
        " order by e.updated_at desc, e.id desc"
        + (", s.received_at, s.id" if full else ""),
        (
            tx.context.actor.space_id,
            tx.context.owner_id,
            [UUID(activity_id) for activity_id in activity_ids],
        ),
    )
    drafts: dict[str, set[str]] = {}
    receipts: dict[str, set[str]] = {}
    marks: dict[str, dict] = {}
    arrivals = draft_arrivals(tx, list({row["draft_id"] for row in rows})) if title else {}
    markers = marker_people(tx, rows) if full else {}
    for row in rows:
        activity = str(row["activity_id"])
        drafts.setdefault(activity, set()).add(str(row["draft_id"]))
        if row["connection_id"] and not row.get("receipt_document"):
            receipts.setdefault(activity, set()).add(str(row["connection_id"]))
        if activity not in marks:
            if full:
                typed = (row.get("resolution") or {}).get("business")
                if not typed:
                    continue
                facts = BusinessResolution.model_validate(typed).facts
                marks[activity] = record_marks(facts, row, markers)
                counterparty = facts.counterparty.value
            else:
                stored = row["facts"]
                if stored is None:
                    continue
                if purpose == "title":
                    marks[activity] = {}
                    counterparty = stored["counterparty"]
                else:
                    personal = personal_share(stored["share"], stored["origin"])
                    fiscal = fiscal_number_field(ncf=stored["ncf"], ecf=stored["ecf"])
                    marks[activity] = {
                        "personal": personal, "fiscal_value": fiscal,
                        "include_606": include_606_for(personal, fiscal, stored["kind"], stored["answer"]),
                    }
            if title:
                arrival = arrivals.get(row["draft_id"])
                named = record_title(counterparty, arrival.filename if arrival else None)
                marks[activity]["merchant"] = named["title"]
                if purpose == "title":
                    marks[activity]["title_is_file_name"] = named["title_is_file_name"]
    return {
        activity: {
            "draft_id": ids.pop() if len(ids) == 1 else None,
            "receipt_id": (
                receipts[activity].pop() if len(receipts.get(activity, ())) == 1 else None
            ),
            **marks.get(activity, {}),
        }
        for activity, ids in drafts.items()
    }


def _with_records(
    context: BusinessContext, expenses: list[dict], *, totals_only: bool = False
) -> list[dict]:
    """Saved expenses with the draft that recorded them and the receipt it came
    from. The legacy lookup reaches a receipt through import observations,
    which a bridge draft never has, so an expense approved from a draft had
    nothing to open."""

    store = context.service.imports.store
    if not isinstance(store, GrantImportStore) or not expenses:
        return expenses
    with reading(store.authority, store.context) as tx:
        found = linked_records(
            tx, [item["id"] for item in expenses], purpose="totals" if totals_only else "full"
        )
    return [
        {
            **item,
            **{
                key: value
                for key, value in found.get(item["id"], {}).items()
                if key == "merchant" or (item.get(key) is None and value is not None)
            },
        }
        for item in expenses
    ]


def expenses_with_receipts(
    context: BusinessContext,
    start,  # noqa: ANN001
    end,  # noqa: ANN001
    kind: str = "expense",
) -> list[dict]:
    """The saved expenses (or ventas, as ``income``) of a period, each with the
    receipt that opens its record."""

    return _with_records(
        context, context.service.expenses(context.scope, start, end, kind=kind)
    )


def answers_606(
    context: BusinessContext, activity_ids: list[str]
) -> dict[str, dict | None]:
    """The 606 answers each approved record's Registros row shows, by activity
    id, from the same ``purchase_606`` (null for a record the 606 never lists).
    An id with no Registros row, or a Business without the Postgres record
    store, has none."""

    from argus.domain.business.reporting_store import read_606

    store = context.service.imports.store
    if not isinstance(store, GrantImportStore) or not activity_ids:
        return {}
    return {
        identifier: answer.model_dump(mode="json") if answer else None
        for identifier, answer in read_606(
            store.authority, store.context, activity_ids
        ).items()
    }


def expense_detail(context: BusinessContext, expense_id: str) -> dict:
    """One saved expense with the records behind it: a receipt to open, the
    draft that recorded it, or neither for an expense entered by hand, and the
    606 answers its Registros row shows."""

    from argus.domain.business.contracts.dossier import DetailReadiness
    from argus.domain.business.reporting_store import read_record_detail

    [item] = _with_records(context, [context.service.expense(context.scope, expense_id)])
    store = context.service.imports.store
    row = None
    if isinstance(store, GrantImportStore):
        with reading(store.authority, store.context) as tx:
            row = read_record_detail(tx, expense_id)
    return {
        **item,
        "dgii_606": row.dgii_606.model_dump(mode="json") if row and row.dgii_606 else None,
        **DetailReadiness.from_codes(row.missing if row else ()).model_dump(mode="json"),
    }


def updates_with_drafts(context: BusinessContext) -> list[dict]:
    """The updates feed built from the overlaid receipt views, so a linked draft's
    state (ready, needs attention, saved) is the one the feed reports."""


    receipts, rows = context.service.stored_receipts(context.scope)
    views = {
        item["id"]: item for item in _receipt_views(context, receipts, rows=rows)
    }
    return context.service.updates(context.scope, receipts, views)


def receipt_detail(context: BusinessContext, receipt) -> dict:
    detail = _one_receipt_view(context, receipt, detail=True)
    # The request read its record context when it bound the caller's grant.
    if context.record_context is not None:
        detail["record_context"] = context.record_context.model_dump(mode="json")
    return detail


def seen_receipt_id(context: BusinessContext, record_id: str) -> str:
    """The original source for a child seen action, always inside its own grant."""

    from argus.domain.business.config import business_receipt_documents_enabled
    from argus.domain.business.receipt_documents import child_read

    if not business_receipt_documents_enabled():
        return record_id
    store = context.service.imports.store
    try:
        key = UUID(record_id)
    except ValueError:
        return record_id
    if isinstance(store, GrantImportStore):
        with reading(store.authority, store.context) as tx:
            child = child_read(tx, key)
            if child is not None:
                source = tx.rows(
                    "select connection_id from public.business_sources"
                    " where id=%s and space_id=%s",
                    (child.source_id, tx.context.actor.space_id),
                )
                if source:
                    return str(source[0]["connection_id"])
    return record_id


def seen_activity(
    context: BusinessContext, receipt: Receipt, receipt_id: str, cursor: str
) -> dict:
    """Mark the receipt seen for the content its detail showed, read from its
    own row: its activity, as the detail projects it."""

    from argus.api.business_receipt_activity import project

    views, intake = _origin_views(context, [receipt], detail=True)
    result = project(context, views, acknowledge_id=receipt_id, cursor=cursor, intake=intake)
    view = next((row for row in result if row["id"] == receipt_id), None)
    if view is None:
        raise ConnectionNotFound()
    return view["activity"]


def with_review_note(
    dossier: BusinessDossier, *, space_id: str, service: BusinessActions
) -> BusinessDossier:
    """The first saved delivery note, including while email receiving is off."""
    from argus.domain.ingestion.email_intake.store import PostgresEmailStore

    deliveries = {
        delivery for source in dossier.sources if source.kind == "attachment"
        for delivery in source.email_delivery_ids
    }
    if deliveries:
        store = PostgresEmailStore(service.authority.pool)
        for delivery_id in sorted(deliveries):
            delivery = store.get(delivery_id, space_id)
            if delivery and delivery.review_note:
                return dossier.model_copy(update={"review_note": delivery.review_note})
    return dossier


def unread_backlog(context: BusinessContext) -> list[str]:
    from argus.api.email_intake import email_receipt_flags

    flags = email_receipt_flags(str(context.scope.owner.space_id))
    documents = context.service.documents
    receipts = context.service.receipts(context.scope)
    ids = []
    for receipt in receipts:
        if (
            (receipt.id in flags and flags[receipt.id][1])
            or receipt.draft.status != "saved"
            or receipt.draft.error_code is not None
            or not receipt.draft.source_available
        ):
            continue
        if (
            documents.store.get(user_id=context.scope.person_id, connection_id=receipt.id)
            is not None
        ):
            continue
        ids.append(receipt.id)
    return ids
