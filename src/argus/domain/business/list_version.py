"""The one owner of a Business's list version.

Bandeja and Registros ask "did anything change?" far more often than anything
changes. The version answers that from one statement over the records' own
change marks, so no writer keeps a counter. Equal versions mean the lists a
person sees are the same; a different version means read them again.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from typing import Iterable

from psycopg_pool import ConnectionPool

from argus.domain.business.config import business_receipt_documents_enabled
from argus.domain.business.contracts.deletion import PURGE_AFTER, DeletedDocument
from argus.domain.business.ledger import next_day_start
from argus.domain.ingestion.whatsapp.store import BUSINESS_CAPTURE

# Every table the statement reads. A list that starts to depend on another
# table adds it here and to the statement, with a test that its write moves
# the version.
LIST_VERSION_TABLES = (
    "public.financial_source_connections",
    "public.financial_document_extractions",
    "public.financial_import_events",
    "public.business_action_receipts",
    "public.business_email_deliveries",
    "public.business_email_parts",
    "public.whatsapp_inbound_messages",
    "public.business_email_address_events",
    "public.business_receipt_document_read_states",
    "public.business_receipt_documents",
    "public.business_receipt_read_states",
    "public.business_receipt_reading_consents",
    "public.business_document_settlements",
    "argus_private.business_document_purges",
    "public.business_client_grants",
    "public.profiles",
    "auth.users",
    "public.financial_accounts",
    "public.spaces",
)

# Counts and version sums ride with each newest change time: a purge deletes
# rows, and a few writers change a row without touching its time.
#
# Rows name people live from their profile and account, and whether they are
# still members, so the grants are hashed with those values themselves: a
# profile or account write records no change time this statement could read.
#
# A read's lease also ends with the clock, but it stays in the mark, not in
# due_at: each read renews its lease, and as a due moment every renewal would
# be a new version. While any read runs, a joined record's read of both files
# included, reading_count is above 0 and the web checks every 5 s anyway.
#
# The 606 preview depends on the published RNC registry. Its publisher swaps
# between two tables and truncates the retired copy, which gives that copy a
# new storage file. Read that catalog identity, not any registry rows.
_STATEMENT = f"""
select md5(concat_ws('|',
  (select row(count(*), max(c.updated_at), sum(c.version),
              string_agg(c.id::text, ',' order by c.id)
                filter (where c.lease_until > %(now)s))::text
     from public.financial_source_connections c
    where c.owner_space_id = %(space)s),
  (select row(count(*), sum((d.draft->>'version')::bigint),
              max(d.draft->>'updated_at'), count(d.preparation_job), count(d.batch),
              count(*) filter (where (d.draft->>'source_available')::boolean))::text
     from public.financial_document_extractions d
     join public.financial_source_connections c
       on c.id = d.connection_id and c.user_id = d.user_id
    where c.owner_space_id = %(space)s),
  (select row(count(*), max(e.updated_at), sum(e.version))::text
     from public.financial_import_events e
    where e.owner_space_id = %(space)s),
  (select row(count(*), max(a.created_at), count(a.outcome))::text
     from public.business_action_receipts a
    where a.space_id = %(space)s),
  (select row(count(*), max(m.updated_at))::text
     from public.business_email_deliveries m
    where m.space_id = %(space)s),
  (select row(count(p.document_id), count(*) filter (where p.state = 'captured'))::text
     from public.business_email_parts p
     join public.business_email_deliveries m on m.id = p.delivery_id
    where m.space_id = %(space)s),
  (select count(*)::text
     from public.whatsapp_inbound_messages wa
     join public.financial_source_connections c on c.id = wa.connection_id
    where c.owner_space_id = %(space)s and {BUSINESS_CAPTURE}),
  (select row(count(*), max(s.created_at))::text
     from public.business_email_address_events s
    where s.space_id = %(space)s),
  (select row(count(*), max(r.seen_at))::text
     from public.business_receipt_read_states r
    where r.space_id = %(space)s and r.person_id = %(person)s),
  (select row(count(*), max(greatest(k.consented_at, k.revoked_at)))::text
     from public.business_receipt_reading_consents k
    where k.space_id = %(space)s),
  (select row(count(*), max(t.updated_at))::text
     from public.business_document_settlements t
    where t.space_id = %(space)s),
  (select row(count(*), max(p.purged_at))::text
     from argus_private.business_document_purges p
    where p.space_id = %(space)s),
  (select coalesce(md5(string_agg(row(g.id, g.business_role, g.capabilities, g.expires_at,
                                      g.revoked_at, p.id, p.display_name, u.email)::text,
                                  ',' order by g.id)), '')
     from public.business_client_grants g
     left join public.profiles p on p.id = g.grantee_id
     left join auth.users u on u.id = g.grantee_id
    where g.space_id = %(space)s),
  (select row(count(*), max(a.updated_at), sum(a.version))::text
     from public.financial_accounts a
    where a.owner_space_id = %(space)s),
  (select coalesce(b.business_rnc, '')
     from public.spaces b
    where b.id = %(space)s),
  pg_catalog.pg_relation_filenode(pg_catalog.to_regclass('public.dgii_rnc'))
)) as mark,
least(
  (select min(g.expires_at)
     from public.business_client_grants g
    where g.space_id = %(space)s and g.revoked_at is null and g.expires_at > %(now)s),
  (select min((e.resolution->'deleted'->>'at')::timestamptz) + %(restorable)s
     from public.financial_import_events e
    where e.owner_space_id = %(space)s and e.state = 'dismissed'
      and e.resolution ? 'deleted'
      and not ((e.resolution->'deleted'->>'at')::timestamptz <@ %(expired)s)),
  (select min((d.draft->'resolution'->'deleted'->>'at')::timestamptz) + %(restorable)s
     from public.financial_document_extractions d
     join public.financial_source_connections c
       on c.id = d.connection_id and c.user_id = d.user_id
    where c.owner_space_id = %(space)s and (d.draft->>'status') = 'dismissed'
      and (d.draft->'resolution') ? 'deleted'
      and not ((d.draft->'resolution'->'deleted'->>'at')::timestamptz <@ %(expired)s))
) as due_at
"""


# The disabled query does not even reference the new tables. The enabled query
# adds family changes and just this person's child acknowledgements.
_WITH_RECEIPT_DOCUMENTS = _STATEMENT.replace(
    "select md5(concat_ws('|',",
    """select md5(concat_ws('|',
  (select md5(string_agg(row(f.parent_draft_id, f.document_index, f.child_draft_id)::text,
                         ',' order by f.parent_draft_id, f.document_index))
     from public.business_receipt_documents f where f.space_id = %(space)s),
  (select row(count(*), max(r.seen_at))::text
     from public.business_receipt_document_read_states r
    where r.space_id = %(space)s and r.person_id = %(person)s),""",
    1,
)


@dataclass(frozen=True)
class ListState:
    mark: str
    due_at: datetime


def records_state(
    pool: ConnectionPool, *, space_id: str, person_id: str, now: datetime
) -> ListState:
    with pool.connection() as connection:
        mark, due = connection.execute(
            _WITH_RECEIPT_DOCUMENTS if business_receipt_documents_enabled() else _STATEMENT,
            {
                "space": space_id,
                "person": person_id,
                "now": now,
                "restorable": PURGE_AFTER,
                "expired": DeletedDocument.expired_times(now),
            },
        ).fetchone()
    today_ends = next_day_start(now)
    return ListState(str(mark), min(due, today_ends) if due else today_ends)


def list_version(
    mark: str,
    *,
    due_at: datetime | None,
    space_id: str,
    person_id: str,
    capabilities: Iterable[str],
) -> str:
    """The version a client holds and sends back. It names who is looking and
    what they may do, since both shape the list."""

    due = due_at.astimezone(timezone.utc).isoformat() if due_at else ""
    parts = (mark, due, space_id, person_id, ",".join(sorted(capabilities)))
    return sha256("|".join(parts).encode()).hexdigest()[:32]
