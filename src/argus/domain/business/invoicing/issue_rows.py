"""Reads of the attempts to send an invoice, for its views and the send store."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from psycopg import Cursor

from argus.domain.business.contracts.invoice_issuance import InvoiceIssuance

from .issuance_policy import ACCEPTED, CLOSED, NUMBER_EXPIRES

IssueRow = dict[str, Any]

#: The accepted states, as the list of an SQL ``in``.
ACCEPTED_SQL = ",".join(f"'{state}'" for state in sorted(ACCEPTED))

ISSUE = """
select i.*,
 exists(select 1 from public.business_invoice_archive a where a.issue_id=i.id) as artifacts_ready,
 case when i.state in ('rejected','accepted_conditional') then
  (select e.evidence->'authority' from public.business_invoice_issue_observations e
    where e.issue_id=i.id and e.evidence->'authority'->>'code'=i.diagnostic
    order by e.observed_at desc limit 1) end as authority_reason,
 (select jsonb_strip_nulls(jsonb_build_object('customer_email',r.data->'customer_input'->'email',
    'notes',r.data->'notes','terms',r.data->'terms','instructions',r.data->'instructions'))
   from public.business_invoice_revisions r where r.id=i.revision_id) as texts
from public.business_invoice_issues i
"""
#: The last attempt ``f`` of invoice ``i``, one index lookup for each invoice.
LAST_ATTEMPT = """left join lateral (select x.state,x.number,x.diagnostic,x.representation
   from public.business_invoice_issues x
   where x.space_id=i.space_id and x.invoice_id=i.id order by x.created_at desc limit 1) f on true"""


def latest_issue(db: Cursor, space_id: UUID, invoice_id: UUID) -> IssueRow | None:
    return db.execute(
        ISSUE
        + " where i.space_id=%s and i.invoice_id=%s order by i.created_at desc limit 1",
        (space_id, invoice_id),
    ).fetchone()


def live(row: IssueRow | None) -> bool:
    return row is not None and row["state"] not in CLOSED


def _served_copy(row: IssueRow) -> dict[str, Any]:
    """The copy as a person reads it. The last day of its number is on an
    accepted invoice of a kind that states one, and on no other."""

    copy = row["representation"]
    if row["state"] in ACCEPTED and copy["document_type"] in NUMBER_EXPIRES:
        return copy
    return {**copy, "sequence_expires_on": None}


def issuance_view(row: IssueRow) -> InvoiceIssuance:
    return InvoiceIssuance(
        state=row["state"],
        number=row["number"],
        diagnostic=row["diagnostic"],
        representation=_served_copy(row),
        texts=row["texts"],
        artifacts_ready=row["artifacts_ready"],
        authority_reason=row["authority_reason"],
    )
