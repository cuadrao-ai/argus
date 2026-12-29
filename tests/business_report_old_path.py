"""The report's approvals and linked sources as they were read before a
report handed its drafts down, and the month close's questions to the DGII
register as it asked them: every approval sent its whole stored resolution
and its approved facts, the records and the drafts each read their linked
sources, and the month close asked the register once for each number.
``old_path`` swaps them in so a test compares both answers on the same data.
Delete this module once that proof is no longer wanted."""

from __future__ import annotations

import hashlib
from contextlib import contextmanager
from functools import cache

import pytest
from argus.domain.business import dgii_snapshot, month_close_store, reporting_store
from argus.domain.business.amount_inheritance import saved_declaration
from argus.domain.business.approved_facts import approved_revision_sql, evidence
from argus.domain.business.authority import Authorization, BusinessAuthority
from argus.domain.business.contracts.dgii import DgiiDeclaration
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    BusinessResolution,
    fiscal_inclusion,
    is_personal,
)
from argus.domain.business.dgii_export import fiscal_manifest, manifest_verdicts
from argus.domain.business.dgii_line import PAYMENT_FORM_ISSUES
from argus.domain.business.dgii_snapshot import account_types
from argus.domain.business.dgii_validation import FiscalRecord
from argus.domain.business.document_type import money_document_type
from argus.domain.business.ledger import occurred_on
from argus.domain.business.month_close import Settlement
from argus.domain.business.month_close_store import foreign_currency
from argus.domain.business.purchase_review import (
    declaration_from_facts,
    paying_account_type,
    states_declaration,
)
from argus.domain.business.reporting import ReportRow
from argus.domain.business.reporting_store import (
    _SOURCES,
    RecordedRecord,
    RecordedSnapshot,
    ReportSource,
    _detail_activities,
    _json,
    _recorded_activities,
)
from argus.domain.business.rnc_registry import postgres_rnc_fetch, registry_from_config
from argus.domain.recording.owner_funds import no_account
from psycopg import Connection
from psycopg.rows import dict_row
from pydantic import TypeAdapter


def _fiscal_snapshot(cursor, context, activities, *, only_these=False, drafts=None):  # noqa: ANN001, ANN202
    cursor.execute(
        "select name,business_rnc from public.spaces where id=%s",
        (context.actor.space_id,),
    )
    profile = cursor.fetchone()
    # Use the facts the owner last posted to this activity. Reapproval can
    # supersede an earlier correction. Marks still come from the live draft.
    cursor.execute(
        "select e.id,e.activity_id,e.resolution,v.version,v.after_facts,d.after_dgii"
        " from public.financial_import_events e"
        " join public.business_action_receipts a on a.space_id=e.owner_space_id"
        " and a.actor_id::text=e.resolution->'approval_receipt'->>'actor_id'"
        " and a.idempotency_key=e.resolution->'approval_receipt'->>'key'"
        " and a.command->>'action' in ('approve_expense','approve_income','approve_refund')"
        " join lateral ("
        + approved_revision_sql(
            "e.id",
            "e.owner_space_id",
            "greatest((a.command->'request'->>'version')::integer,"
            "(e.resolution->>'accepted_edit_version')::integer)",
        )
        + ") v on true"
        " join lateral (select after_dgii from public.business_draft_revisions"
        " where draft_id=e.id and space_id=e.owner_space_id"
        " order by version desc limit 1) d on true"
        " where e.user_id=%s and e.owner_space_id=%s and e.state='accepted'"
        " and e.activity_id is not null and e.accept_key is not null"
        + (" and e.activity_id = any(%s::uuid[])" if only_these else ""),
        (
            context.owner_id,
            context.actor.space_id,
            *([[item["activity_id"] for item in activities]] if only_these else []),
        ),
    )
    types: dict[str, str] | None = None
    approved = {}
    for row in cursor.fetchall():
        identifier = str(row["activity_id"])
        if identifier in approved:
            raise ValueError("duplicate_canonical_fiscal_approval")
        approved[identifier] = row
    records = []
    for activity in activities:
        identifier = activity["activity_id"]
        row = approved.get(identifier)
        resolution = (
            BusinessResolution.model_validate(row["resolution"]["business"])
            if row
            else None
        )
        current = resolution.facts if resolution else BusinessFacts()
        facts = (
            BusinessFacts.model_validate(row["after_facts"]) if row else BusinessFacts()
        )
        declaration = TypeAdapter(DgiiDeclaration).validate_python(row["after_dgii"]) if row and row["after_dgii"] else None
        built = None
        if resolution and declaration is None and states_declaration(resolution.document_type, facts):
            if types is None:
                types = account_types(cursor.connection, context)
            built = declaration_from_facts(facts, paying_account_type(facts, types))
        declaration = saved_declaration(
            facts,
            declaration,
            resolution.fiscal_overrides if resolution else None,
            resolution.bill_mark if resolution else None,
            built,
            approved_type=resolution.document_type if resolution else None,
        )
        records.append(
            FiscalRecord(
                activity_id=identifier,
                activity_revision=activity["revision"],
                draft_id=str(row["id"]) if row else "",
                approved_revision=row["version"] if row else 0,
                occurred_on=occurred_on(activity),
                amount=str(activity["amount"]),
                currency=activity["currency"],
                kind=activity["kind"],
                document_type=resolution.document_type
                if resolution
                else money_document_type(activity["kind"]),
                facts=facts,
                fiscal_overrides=resolution.fiscal_overrides if resolution else None,
                declaration=declaration,
                source_ids=evidence(facts),
                no_account=no_account(activity),
                personal=is_personal(current),
                include_606=fiscal_inclusion(current),
                dgii_qr=resolution.dgii_qr if resolution else None,
                due_on=resolution.due_on if resolution else None,
            )
        )
    return tuple(records), profile["business_rnc"], profile["name"]


def _recorded(
    authority: BusinessAuthority,
    live: Authorization,
    connection: Connection,
    activity_id: str | None = None,
    drafts: object = None,
) -> RecordedSnapshot:
    context = live.context
    observed_at = connection.execute("select transaction_timestamp()").fetchone()[0]
    activities = (
        _recorded_activities(authority, context, connection)
        if activity_id is None
        else _detail_activities(authority, context, connection, activity_id)
    )
    with connection.cursor(row_factory=dict_row) as cursor:
        if activity_id is None:
            approved, filer_rnc, business_name = _fiscal_snapshot(
                cursor, context, activities
            )
        else:
            approved, filer_rnc, business_name = _fiscal_snapshot(
                cursor, context, activities, only_these=True
            )
        cursor.execute(
            "select activity_id::text, status, settled_on, payment_method"
            " from public.business_document_settlements where space_id=%s and owner_id=%s"
            " and (%s::uuid is null or activity_id=%s)",
            (context.actor.space_id, context.owner_id, activity_id, activity_id),
        )
        settlements = {
            row["activity_id"]: Settlement(
                row["status"], row["settled_on"], row["payment_method"]
            )
            for row in cursor.fetchall()
        }
        cursor.execute(
            _SOURCES,
            (
                context.actor.space_id,
                context.owner_id,
                [record.draft_id for record in approved if record.draft_id],
            ),
        )
        sources = {
            (row.pop("draft_id"), row["source_id"]): ReportSource(linked=True, **row)
            for row in cursor.fetchall()
        }
    facts = {record.activity_id: record for record in approved}
    records = []
    for activity in activities:
        identifier = activity["activity_id"]
        record = facts[identifier]
        settlement = settlements.get(identifier)
        linked = tuple(
            sources.get(
                (record.draft_id, source),
                ReportSource(source_id=source, linked=False),
            )
            for source in sorted(record.source_ids)
        )
        activity_json = _json(activity)
        dependencies = _json(
            {
                "activity": activity,
                "approved": record,
                "settlement": settlement,
                "sources": linked,
            }
        )
        row = ReportRow(
            activity_id=identifier,
            revision=activity["revision"],
            occurred_on=occurred_on(activity),
            kind=activity["kind"],
            currency=activity["currency"],
            amount_minor=activity["amount_minor"],
            effect="known" if activity["amount_minor"] is not None else "unknown",
            dependency_fingerprints=(hashlib.sha256(dependencies.encode()).hexdigest(),),
        )
        records.append(RecordedRecord(row, activity_json, record, settlement, linked))
    return RecordedSnapshot(
        context=context,
        records=tuple(
            sorted(
                records,
                key=lambda record: (
                    -record.row.occurred_on.toordinal(),
                    record.row.activity_id,
                ),
            )
        ),
        observed_at=observed_at,
        filer_rnc=filer_rnc,
        business_name=business_name,
    )


def _form_statuses(
    connection,
    records: tuple[FiscalRecord, ...],
    rnc: str | None,
    name: str | None,
    start,
    end,
    today,
    register: object = None,
) -> tuple[dict[str, str], dict, frozenset[str], dict[str, tuple[str, ...]]]:
    with connection.cursor(row_factory=dict_row) as cursor:
        # Every line of a supplier asks for the same RNC, twice.
        @cache
        def lookup(sql, params):
            cursor.execute(sql, params)
            return cursor.fetchone()

        manifest, _rows = fiscal_manifest(
            records,
            rnc=rnc,
            business_name=name,
            start=start,
            end=end,
            captured_on=today,
            registry=registry_from_config("dgii", postgres_rnc_fetch(lookup)),
        )
    statuses = {form: shape["status"] for form, shape in manifest["forms"].items()}
    no_payment_form = frozenset(
        issue["activity_id"]
        for issue in manifest["issues"]
        if (issue["code"], issue["field"]) in PAYMENT_FORM_ISSUES
    )
    missing = {
        activity_id: codes
        for activity_id, codes in manifest_verdicts(
            manifest, {record.activity_id: record for record in records}
        ).items()
        if codes
    }
    return statuses, foreign_currency(manifest["forms"]), no_payment_form, missing


@contextmanager
def old_path():  # noqa: ANN201
    """Every read this module holds stands in for the one that replaced it."""

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(dgii_snapshot, "fiscal_snapshot", _fiscal_snapshot)
        patch.setattr(reporting_store, "fiscal_snapshot", _fiscal_snapshot)
        patch.setattr(reporting_store, "_recorded", _recorded)
        patch.setattr(month_close_store, "_form_statuses", _form_statuses)
        yield
