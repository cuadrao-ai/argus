from __future__ import annotations

from collections.abc import Mapping

from psycopg.rows import dict_row
from pydantic import TypeAdapter

from argus.domain.business.amount_inheritance import saved_declaration
from argus.domain.business.approved_facts import approved_revision_sql, evidence
from argus.domain.business.contracts.dgii import DgiiDeclaration
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    BusinessResolution,
    fiscal_inclusion,
    is_personal,
)
from argus.domain.business.dgii_validation import FiscalRecord
from argus.domain.business.document_type import money_document_type
from argus.domain.business.ledger import occurred_on
from argus.domain.business.purchase_review import (
    declaration_from_facts,
    paying_account_type,
    states_declaration,
)
from argus.domain.recording.owner_funds import no_account

_DECLARATION = TypeAdapter(DgiiDeclaration)


def account_types(connection, context) -> dict[str, str]:
    """The type of every account of the Business by id, archived ones too: an
    account a record's facts name keeps its type after it is archived."""

    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            "select id,type from public.financial_accounts where owner_space_id=%s and user_id=%s",
            (context.actor.space_id, context.owner_id),
        )
        return {str(row["id"]): row["type"] for row in cursor.fetchall()}


def fiscal_snapshot(
    cursor,
    context,
    activities,
    *,
    only_these=False,
    drafts: Mapping[str, BusinessResolution] | None = None,
):
    """The approved fiscal record of each activity. ``only_these`` reads the
    approvals of the given activities alone, for a reader of a few records.
    ``drafts`` are resolutions the caller read in this snapshot, by draft id:
    the database sends none of them again."""

    drafts = drafts or {}
    cursor.execute(
        "select name,business_rnc from public.spaces where id=%s",
        (context.actor.space_id,),
    )
    profile = cursor.fetchone()
    # Use the facts the owner last posted to this activity. Reapproval can
    # supersede an earlier correction. Marks still come from the live draft.
    # The approved facts come only where they differ from the draft's.
    cursor.execute(
        "select e.id,e.activity_id,v.version,d.after_dgii,"
        "case when e.id=any(%s::uuid[]) then null else e.resolution->'business' end as business,"
        "nullif(v.after_facts,e.resolution->'business'->'facts') as after_facts"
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
            list(drafts),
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
        resolution = None
        if row:
            resolution = drafts.get(str(row["id"])) or BusinessResolution.model_validate(
                row["business"]
            )
        current = resolution.facts if resolution else BusinessFacts()
        facts = current
        if row and row["after_facts"] is not None:
            facts = BusinessFacts.model_validate(row["after_facts"])
        declaration = _DECLARATION.validate_python(row["after_dgii"]) if row and row["after_dgii"] else None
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
