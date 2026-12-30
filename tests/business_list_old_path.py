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
from typing import Any

import pytest
from argus.api import business_drafts, business_receipt_activity
from argus.api.business_drafts import _with_records, receipt_summaries
from argus.api.routers import business as business_router
from argus.domain.business import ledger
from argus.domain.business.actions import listos
from argus.domain.business.bandeja_group import listo_reason
from argus.domain.business.contracts.facts import personal_mark_admits
from argus.domain.business.receipts import Receipt, compose, read_date
from argus.domain.business.service import BusinessService
from argus.domain.business.transactions import one_read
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


def _summaries_and(context, also, *, whole=True):  # noqa: ANN001, ANN202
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
        patch.setattr(BusinessService, "open_receipts", BusinessService.stored_receipts)
        yield


@contextmanager
def each_reads_its_own():
    """A whole-Business read hands no stored rows down, so every reader under
    it reads its own."""

    loaded = BusinessService.stored_receipts

    def alone(self, scope):  # noqa: ANN001, ANN202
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
                BusinessService, read, lambda self, scope: (_receipts(self, scope), None)
            )
        patch.setattr(BusinessService, "overview", _overview)
        patch.setattr(listos, "_with_senders", _with_senders)
        patch.setattr(business_receipt_activity, "bandeja_days", _bandeja_days)
        patch.setattr(business_drafts, "summaries_and", _summaries_and)
        patch.setattr(business_drafts, "overview_with_drafts", _overview_with_drafts)
        patch.setattr(business_router, "overview_with_drafts", _overview_with_drafts)
        yield
