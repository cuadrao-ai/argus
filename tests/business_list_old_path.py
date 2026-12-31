"""The receipt list, overview and month-close reads as they were before they
were batched: one read of each receipt's connection, draft and read, one
observations query per import event, one sender lookup per draft, the receipts
read twice for the month close, the canonical activity read twice for the
overview, every reader under a whole-Business read reading its own stored
rows, the receipts read before the transaction their summaries share, and
every closed receipt read whole.
``old_path`` swaps them in so a test compares both answers on the same data.
``whole_reads`` swaps in only the list read that loaded every reading whole,
and ``whole_receipts`` only the read of every closed receipt.
Delete this module once that proof is no longer wanted."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from typing import Any, Sequence
from uuid import UUID

import pytest
from argus.api import business_drafts, business_receipt_activity, business_search_groups
from argus.api.business import BusinessContext
from argus.api.business_drafts import _receipt_views, _with_records, receipt_summaries
from argus.api.routers import business as business_router
from argus.api.routers import business_drafts as draft_router
from argus.api.routers import business_setup
from argus.domain.business import ledger, reporting_store
from argus.domain.business.actions import listos, type_recheck
from argus.domain.business.actions.marks import (
    MARKER_COLUMNS,
    MARKER_JOIN,
    marker_people,
    record_marks,
)
from argus.domain.business.annotations import OWN_SOURCE_SQL
from argus.domain.business.authority import ActionContext, BusinessAuthority
from argus.domain.business.bandeja_group import listo_reason
from argus.domain.business.contracts.facts import BusinessResolution, personal_mark_admits
from argus.domain.business.dgii_snapshot import fiscal_snapshot
from argus.domain.business.receipts import Receipt, compose, read_date, record_title
from argus.domain.business.record_origin import draft_arrivals
from argus.domain.business.reporting_query import Purchase606
from argus.domain.business.reporting_store import (
    _RECORDED_DRAFT_STATES,
    _authorized,
    _business,
    _speaking_drafts,
)
from argus.domain.business.scope import BusinessScope
from argus.domain.business.service import EXPENSE_ACCOUNT_TYPES, BusinessService
from argus.domain.business.transactions import ActionTransaction, one_read
from argus.domain.ingestion.documents.models import DocumentDraft, ExtractionBatch
from argus.domain.ingestion.documents.service import DocumentServiceError
from argus.domain.ingestion.documents.store_postgres import (
    PostgresDocumentStore,
    reading_sql,
)
from argus.domain.ingestion.email_intake import sender_policy
from argus.domain.ingestion.email_intake.alignment import bare_address
from argus.domain.ingestion.email_intake.routing import verdict_readable
from argus.domain.ingestion.receipt_review import RECEIPT_EVENT_STATES
from argus.domain.ingestion.reconcile.service import ReconciliationService, _ViewContext
from argus.domain.recording.money_reads import current_activities
from argus.domain.recording.postgres_repository import PostgresFinancialAccountRepository
from psycopg import Connection
from psycopg.rows import dict_row


def _imports_list(self, *, user_id, states, scope):  # noqa: ANN001, ANN202
    activities = current_activities(
        self.money.accounts.list_accounts(user_id=user_id, scope=scope)
    )
    with self.store.transaction(user_id, scope=scope) as tx:
        context = _ViewContext(tx.links(), tx.activity_links(), activities)
        return [self._view(e, tx.observations(e.id), context) for e in tx.events(states)]


def _receipts(self, scope) -> list[Receipt]:  # noqa: ANN001
    person = scope.person_id
    events = self.imports.list(
        user_id=person, states=RECEIPT_EVENT_STATES, scope=scope.owner
    )
    found = []
    for connection in self.uploads(scope):
        try:
            draft, read_pending = self.documents.get_with_read_pending(
                user_id=person, connection_id=connection.id, scope=scope.owner
            )
            found.append(
                compose(
                    draft,
                    self.documents.store.get(user_id=person, connection_id=connection.id),
                    events,
                    read_pending=read_pending,
                )
            )
        except DocumentServiceError as error:
            if error.code != "document_source_unavailable":
                raise
    return sorted(found, key=lambda item: item.draft.created_at, reverse=True)


def _email_connection_standing(
    connection: Connection, space_id: str, connection_id: str
) -> str | None:
    with connection.cursor(row_factory=dict_row) as cursor:
        direct = cursor.execute(
            "select 1 from public.business_action_receipts where space_id=%s"
            " and command->>'action'='receipt_upload' and command->'subjects' ? %s"
            " and outcome->>'outcome'='applied' limit 1",
            (space_id, connection_id),
        ).fetchone()
        if direct:
            return None
        source = cursor.execute(
            "select id::text,origin from public.business_sources where space_id=%s"
            " and (connection_id=%s or id=%s)",
            (space_id, connection_id, connection_id),
        ).fetchone()
        deliveries = cursor.execute(
            "select distinct d.sender,d.auth_result,d.inbox_group,d.review_note"
            " from public.business_email_deliveries d"
            " left join public.business_email_parts p on p.delivery_id=d.id"
            " where d.space_id=%s and (p.document_id in (%s,%s)"
            " or d.original_document_id in (%s,%s))",
            (
                space_id,
                connection_id,
                source["id"] if source else connection_id,
                connection_id,
                source["id"] if source else connection_id,
            ),
        ).fetchall()
        if not deliveries:
            return "new" if source is not None and source["origin"] == "email" else None
        for delivery in deliveries:
            if not verdict_readable(
                delivery["auth_result"], delivery["inbox_group"], delivery["review_note"]
            ):
                return "new"
            sender = cursor.execute(
                "select status from public.business_email_senders where space_id=%s"
                " and kind='address' and value=%s",
                (space_id, bare_address(delivery["sender"])),
            ).fetchone()
            standing = sender["status"] if sender else "new"
            if sender_policy.sender_refusal(standing):
                return standing
    return "authorized"


def _email_draft_standing(
    connection: Connection, space_id: str, draft_id: str
) -> str | None:
    with connection.cursor(row_factory=dict_row) as cursor:
        sources = cursor.execute(
            "select distinct coalesce(s.connection_id,s.id)::text as connection_id from public.business_draft_sources l"
            " join public.business_sources s on s.id=l.source_id and s.space_id=l.space_id"
            " where l.draft_id=%s and l.space_id=%s",
            (draft_id, space_id),
        ).fetchall()
    standings = [
        _email_connection_standing(connection, space_id, source["connection_id"])
        for source in sources
    ]
    for standing in standings:
        if sender_policy.sender_refusal(standing):
            return standing
    return "authorized" if "authorized" in standings else None


def _with_senders(tx, standings, every_gap):  # noqa: ANN001, ANN202
    space_id = str(tx.context.actor.space_id)
    return {
        draft_id: replace(
            standing,
            sender=_email_draft_standing(tx.connection, space_id, draft_id),
        )
        if every_gap or listo_reason(standing) is None
        else standing
        for draft_id, standing in standings.items()
    }


def _receipt_read_dates(context) -> dict[str, str]:  # noqa: ANN001
    return {
        receipt.id: day
        for receipt in context.service.receipts(context.scope)
        if (day := read_date(receipt.review))
    }


def _bandeja_days(context):  # noqa: ANN001, ANN202
    return business_receipt_activity.unreviewed_days(
        context, receipt_summaries(context, "all"), _receipt_read_dates(context)
    )


def _overview(self, scope, start: date, end: date | None = None) -> dict[str, Any]:  # noqa: ANN001
    today = ledger.today()
    end = end if end is not None else today
    activities = self._activities(scope)
    recorded = ledger.recorded_at(activities)
    outside = [
        item
        for item in ledger.expenses(activities, {}, date.min, date.max)
        if not start <= item["occurred_on"] <= end
    ]
    return {
        "from": start,
        "to": end,
        "today": today,
        "totals": ledger.totals(ledger.expenses(activities, {}, start, end)),
        "outside_period_count": len(outside),
        "outside_period_latest_on": max(
            (item["occurred_on"] for item in outside), default=None
        ),
        "last_confirmed_at": max(recorded.values(), default=None),
    }


def _overview_with_drafts(context, start, end) -> dict:  # noqa: ANN001
    data = context.service.overview(context.scope, start, end)
    views, counts = business_receipt_activity.receipts_now(context)
    data["last_received_at"] = max((view["received_at"] for view in views), default=None)
    data["ready_to_review_count"] = counts["ready_to_review_count"]
    data["bandeja_listo_count"] = counts["bandeja_listo_count"]
    data["bandeja_attention_count"] = counts["bandeja_attention_count"]
    data["por_igualar_count"] = counts["por_igualar_count"]
    rows = _with_records(
        context,
        ledger.expenses(
            context.service._activities(context.scope), {}, start, data["to"]
        ),
    )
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


def _summaries_and(context, also, *, whole=True, closed_arrivals=False, counts_only=False):  # noqa: ANN001, ANN202
    receipts, rows = context.service.stored_receipts(context.scope)
    with one_read(context.service.imports.store):
        return business_drafts._summaries(context, receipts, rows, "all"), [], also()


def _whole_reads(self, *, user_id, connection_ids):  # noqa: ANN001, ANN202
    if not connection_ids:
        return {}
    with self._pool.connection() as connection:
        rows = connection.execute(
            f"select d.connection_id::text,d.draft,{reading_sql()} from public.financial_document_extractions d"
            " join public.financial_source_connections c on c.id=d.connection_id"
            " where d.user_id=%s and d.connection_id=any(%s::uuid[]) and c.user_id=%s"
            " and c.source='statement' and c.status <> 'disconnected'",
            (user_id, list(connection_ids), user_id),
        ).fetchall()
    return {
        connection_id: (
            DocumentDraft.model_validate(draft) if draft is not None else None,
            ExtractionBatch.model_validate(batch) if batch is not None else None,
        )
        for connection_id, draft, batch in rows
    }


@contextmanager
def whole_reads():
    """A read of the whole Business loads every upload's whole reading, in
    one statement as now."""

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(PostgresDocumentStore, "listed_reads", _whole_reads)
        yield


@contextmanager
def whole_receipts():
    """A read of the open receipts reads every receipt whole, the closed ones
    too."""

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(BusinessService, "open_receipts", lambda self, scope, **_: self.stored_receipts(scope))
        yield


@contextmanager
def each_reads_its_own():
    """A whole-Business read hands no stored rows down, so every reader under
    it reads its own."""

    loaded = BusinessService.stored_receipts

    def alone(self, scope, **_):  # noqa: ANN001, ANN202
        return loaded(self, scope)[0], None

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(BusinessService, "stored_receipts", alone)
        patch.setattr(BusinessService, "open_receipts", alone)
        yield


@contextmanager
def old_path():  # noqa: ANN201
    """Every read this module holds stands in for its batched one."""

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ReconciliationService, "list", _imports_list)
        patch.setattr(BusinessService, "receipts", _receipts)
        for read in ("stored_receipts", "open_receipts"):
            patch.setattr(
                BusinessService, read, lambda self, scope, **_: (_receipts(self, scope), None)
            )
        patch.setattr(BusinessService, "overview", _overview)
        patch.setattr(listos, "_with_senders", _with_senders)
        patch.setattr(business_receipt_activity, "bandeja_days", _bandeja_days)
        patch.setattr(business_drafts, "summaries_and", _summaries_and)
        patch.setattr(business_drafts, "overview_with_drafts", _overview_with_drafts)
        patch.setattr(business_router, "overview_with_drafts", _overview_with_drafts)
        yield


# The read-size paths at the start of the seven-call change. Kept here only
# to compare the answers to the same requests over the same stored rows.


def _before_linked_records(
    tx, activity_ids: list[str], *, include_title_source: bool = False  # noqa: ANN001
) -> dict[str, dict[str, str | bool | None]]:
    """Activity id to the bridge draft that recorded it and, when the draft is
    linked to exactly one receipt, that receipt. A draft linked to several
    receipts or to none names no receipt: the person opens the draft."""

    if not activity_ids:
        return {}
    from argus.domain.business.config import business_receipt_documents_enabled

    enabled = business_receipt_documents_enabled()
    document_columns = " f.child_draft_id is not null as receipt_document," if enabled else ""
    document_join = (
        " left join public.business_receipt_documents f"
        " on f.child_draft_id=e.id and f.space_id=e.owner_space_id" if enabled else ""
    )
    rows = tx.rows(
        "select e.activity_id, e.id as draft_id, s.connection_id, e.resolution,"
        + document_columns + MARKER_COLUMNS
        + " from public.financial_import_events e"
        " left join public.business_draft_sources l on l.draft_id=e.id"
        " and l.space_id=e.owner_space_id"
        " left join public.business_sources s on s.id=l.source_id"
        f" and s.space_id=l.space_id and s.connection_id is not null and {OWN_SOURCE_SQL}"
        + document_join + MARKER_JOIN
        + " where e.owner_space_id=%s and e.user_id=%s and e.activity_id = any(%s)"
        " and e.resolution ? 'business'"
        # The latest revised draft speaks for its activity, whatever order the rows come in.
        " order by e.updated_at desc, e.id desc, s.received_at, s.id",
        (
            tx.context.actor.space_id,
            tx.context.owner_id,
            [UUID(activity_id) for activity_id in activity_ids],
        ),
    )
    drafts: dict[str, set[str]] = {}
    receipts: dict[str, set[str]] = {}
    marks: dict[str, dict] = {}
    arrivals = draft_arrivals(tx, list({row["draft_id"] for row in rows}))
    markers = marker_people(tx, rows)
    for row in rows:
        activity = str(row["activity_id"])
        drafts.setdefault(activity, set()).add(str(row["draft_id"]))
        if row["connection_id"] and not row.get("receipt_document"):
            receipts.setdefault(activity, set()).add(str(row["connection_id"]))
        typed = (row.get("resolution") or {}).get("business")
        if typed and activity not in marks:
            facts = BusinessResolution.model_validate(typed).facts
            arrival = arrivals.get(row["draft_id"])
            title = record_title(facts.counterparty.value, arrival.filename if arrival else None)
            marks[activity] = {
                **record_marks(facts, row, markers),
                "merchant": title["title"],
            }
            if include_title_source:
                marks[activity]["title_is_file_name"] = title["title_is_file_name"]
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

def _before_search_receipt_facts(
    context: BusinessContext, document_ids: set[str], linked_receipt_ids: set[str],
    *, document_uploads: set[str] | None = None,
) -> tuple[dict[str, dict], dict[str, str]]:
    """Read the shown receipts once for their Bandeja views and stored types."""
    uploads = document_uploads or document_ids
    ids = uploads | linked_receipt_ids
    if not ids:
        return {}, {}
    receipts = context.service.receipts(context.scope, sorted(ids))
    views = _receipt_views(
        context, [receipt for receipt in receipts if receipt.id in uploads]
    )
    return {view["id"]: view for view in views if view["id"] in document_ids}, {
        receipt.id: receipt.draft.media_type
        for receipt in receipts
        if receipt.draft.source_available
    }

def _before_overview_with_drafts(context: BusinessContext, start, end) -> dict:  # noqa: ANN001
    """The home overview with its receipt counts from the Bandeja's own
    projection over the overlaid views: an approved draft is a saved expense
    and the email itself is not a receipt, the same as in the Bandeja."""

    from argus.api.business_receipt_activity import receipts_and
    from argus.domain.business import ledger

    data = context.service.overview(context.scope, start, end)
    period_rows = data.pop("expenses")
    views, counts, rows = receipts_and(
        context, lambda: _with_records(context, period_rows)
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

def _before_read_606(
    authority: BusinessAuthority,
    context: ActionContext,
    activity_ids: Sequence[str],
) -> dict[str, Purchase606 | None]:
    """The 606 answers Registros shows for these activities, by id, reading
    only their money rows, approvals and drafts in one snapshot. An activity
    outside this Business, or one whose approval is still settling, has none."""

    from argus.domain.business.reporting_projection import current_marks, purchase_606
    from argus.domain.ingestion.reconcile.store_postgres import _PostgresTx
    from argus.domain.recording.activity_lookup import load as load_activity

    with authority.pool.connection() as connection, connection.transaction():
        connection.execute("set transaction isolation level repeatable read")
        live = _authorized(connection, context)
        repository = PostgresFinancialAccountRepository(authority.pool)
        activities = [
            activity
            for identifier in dict.fromkeys(activity_ids)
            if (
                activity := load_activity(
                    repository,
                    connection,
                    live.context.owner_id,
                    identifier,
                    live.context.scope,
                )
            )
        ]
        if not activities:
            return {}
        with connection.cursor(row_factory=dict_row) as cursor:
            approved, _, _ = fiscal_snapshot(
                cursor, live.context, activities, only_these=True
            )
        drafts = _PostgresTx(connection, live.context.owner_id, live.context.scope)
        events = drafts.events_of(
            _RECORDED_DRAFT_STATES,
            [record.draft_id for record in approved if record.draft_id],
            [record.activity_id for record in approved],
        )
        speaking = _speaking_drafts(approved, _business(events))
        answers: dict[str, Purchase606 | None] = {}
        for record in approved:
            event = speaking.get(record.activity_id)
            if event and event.state == "accepting":
                continue
            draft = (
                BusinessResolution.model_validate(event.resolution["business"]).facts
                if event
                else None
            )
            answers[record.activity_id] = purchase_606(
                record, current_marks(record, draft)
            )
        return answers

def _before_accounts_for_expenses(self, scope: BusinessScope) -> list[dict[str, Any]]:
    return [
        {
            "id": stored.account.id,
            "nickname": stored.account.nickname,
            "type": stored.account.type,
            "currency": stored.account.currency,
        }
        for stored in self.accounts.list_accounts(
            user_id=scope.person_id, scope=scope.owner
        )
        if stored.account.type in EXPENSE_ACCOUNT_TYPES
        and not stored.account.archived
    ]

@contextmanager
def previous_size_path():
    """The seven calls read as they did before the final size change."""

    loaded = BusinessService.open_receipts

    def open_before(self, scope, **_):
        return loaded(self, scope)

    def linked_before(tx, activity_ids, *, purpose="full"):
        return _before_linked_records(tx, activity_ids, include_title_source=purpose == "title")

    previous_rnc = (
        f"select id::text as id,version,resolution->'{type_recheck.PRINTED_PARTIES}' as {type_recheck.PRINTED_PARTIES},"
        + "".join(f"resolution#>'{{business,{name}}}' as {name}," for name in type_recheck._READ)
        + "resolution#>'{business,facts,fiscal}' as fiscal"
        " from public.financial_import_events"
        " where user_id=%s and owner_space_id=%s and state='open'"
        f" and resolution ? 'business' and {type_recheck.listed_event()}"
        " order by created_at,id"
    )

    rows = ActionTransaction.rows

    def rows_before(tx, statement, params=()):
        found = rows(tx, statement, params)
        if statement != previous_rnc:
            return found
        # The former read sent the whole fiscal object. Keep that statement,
        # then hand its same values to the recheck's narrower row shape.
        projected = []
        for row in found:
            old = BusinessResolution.model_validate({
                **{name: row[name] for name in type_recheck._READ if row[name] is not None},
                "facts": {"fiscal": row["fiscal"]},
            })
            fiscal = row["fiscal"] or {}
            numbers = {key: (fiscal.get(key) or {}).get("value") for key in ("ncf", "ecf")}
            number_field = type_recheck.fiscal_number_field(**numbers)
            assert type_recheck.mutations.saved_number(old.facts) == numbers.get(number_field)
            projected.append({
                **row,
                "fiscal": {"rnc": fiscal["rnc"]} if fiscal.get("rnc") is not None else None,
                **numbers,
            })
        return projected

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(BusinessService, "open_receipts", open_before)
        patch.setattr(BusinessService, "accounts_for_expenses", _before_accounts_for_expenses)
        patch.setattr(business_setup, "_first_document", lambda context: bool(context.service.uploads(context.scope)))
        patch.setattr(business_drafts, "linked_records", linked_before)
        patch.setattr(business_search_groups, "linked_records", linked_before)
        patch.setattr(business_search_groups, "search_receipt_facts", _before_search_receipt_facts)
        patch.setattr(reporting_store, "read_606", _before_read_606)
        patch.setattr(type_recheck, "_OPEN_DRAFTS", previous_rnc)
        patch.setattr(ActionTransaction, "rows", rows_before)
        patch.setattr(business_router, "overview_with_drafts", _before_overview_with_drafts)
        patch.setattr(draft_router, "counts_now", lambda context: business_receipt_activity.receipts_now(context, whole=False)[1])
        yield
