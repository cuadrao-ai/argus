"""One authorized, Business-scoped page of changes, newest first. The page is
keyed by (created_at, item id), so it does not move when a newer row lands,
and its cursor is bound to the filter set it was read with."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg import Connection
from psycopg.rows import dict_row

from argus.domain.business import search
from argus.domain.business.access import live_access_grants, seen_access_person_ids
from argus.domain.business.activity.catalog import (
    LEGACY,
    EventRow,
    filter_facets,
    project,
    visibility,
    with_labels,
)
from argus.domain.business.authority import (
    ActionContext,
    ActionError,
    Authorization,
    BusinessAuthority,
    authorize,
)
from argus.domain.business.contracts.activity import (
    ActivityFacetActor,
    ActivityFilters,
    ActivityItem,
    ActivityObject,
    ActivityPage,
    ObjectKind,
    PageSize,
)
from argus.domain.business.people import people, person_label
from argus.domain.business.reporting_query import CALENDAR
from argus.domain.profile_images.appearance import PersonAppearance


class InvalidCursor(ValueError):
    pass


@dataclass(frozen=True)
class Cursor:
    occurred_at: datetime
    id: str
    filters: str


#: The stable event ID is a separate fact from the actor key. Its seed is
#: source-specific; keep the raw idempotency key in the ledger.
_EVENT_ID = "left(encode(sha256(convert_to(event.id_seed, 'UTF8')), 'hex'), 32)"
#: The database function also supplies the expression index's actor key.
_ACTOR_KEY = "public.business_activity_actor_key(e.space_id, e.actor_kind, e.actor_id)"
_LIVE_GRANT = (
    "select 1 from public.business_client_grants g"
    " where g.space_id = e.space_id and g.grantee_id = e.actor_id"
    " and g.revoked_at is null"
    " and (g.expires_at is null or g.expires_at > now())"
)
_ANY_GRANT = (
    "select 1 from public.business_client_grants g"
    " where g.space_id = e.space_id and g.grantee_id = e.actor_id"
)
_EVENT_SOURCES = (
    """
    select space_id::text || ':' || idempotency_key || ':'
           || extract(epoch from created_at)::text as id_seed, space_id, created_at, actor_id,
           actor->>'actor_kind' as actor_kind, command->>'action' as action, command, outcome
    from public.business_action_receipts
    where space_id = %(space_id)s and outcome->>'outcome' = 'applied'
    """,
    """
    select space_id::text || ':transfer:' || id::text as id_seed, space_id,
           resolved_at as created_at, target_id as actor_id, 'member'::text as actor_kind,
           'ownership_transferred'::text as action, '{}'::jsonb as command, null::jsonb as outcome
    from public.business_ownership_transfers
    where space_id = %(space_id)s and status = 'accepted'
    """,
    """
    select space_id::text || ':reading:' || id::text as id_seed, space_id,
           consented_at as created_at, owner_id as actor_id, 'member'::text as actor_kind,
           'receipt_reading_enabled'::text as action, '{}'::jsonb as command, null::jsonb as outcome
    from public.business_receipt_reading_consents
    where space_id = %(space_id)s
    """,
    # Only a person's turn-off shares its time with the consent it ended, so a
    # transfer, a role change or a later no-op turn-off never matches.
    """
    select k.space_id::text || ':reading-off:' || k.id::text as id_seed, k.space_id,
           k.revoked_at as created_at, c.owner_id as actor_id, 'member'::text as actor_kind,
           'receipt_reading_disabled'::text as action, '{}'::jsonb as command, null::jsonb as outcome
    from public.business_receipt_reading_consents k
    join public.business_receipt_consent_commands c
      on c.space_id = k.space_id and c.created_at = k.revoked_at
    where k.space_id = %(space_id)s
    """,
    """
    select space_id::text || ':purge:' || id::text as id_seed, space_id,
           purged_at as created_at, null::uuid as actor_id, 'extractor'::text as actor_kind,
           'expire_document'::text as action, '{}'::jsonb as command, null::jsonb as outcome
    from argus_private.business_document_purges
    where space_id = %(space_id)s and reason = 'expiry'
    """,
)
_VISIBLE = """
    (%(only)s::text[] is null or e.action = any(%(only)s::text[]))
    and coalesce(e.action, '') <> all(%(hidden)s::text[])
    and (%(since)s::timestamptz is null or e.created_at >= %(since)s::timestamptz)
    and (%(until)s::timestamptz is null or e.created_at < %(until)s::timestamptz)
"""
_PAGE_BOUND = f"""
    and (%(actors)s::text[] is null or ({_ACTOR_KEY}) = any(%(actors)s::text[]))
    and (%(before_at)s::timestamptz is null or (
        e.created_at <= %(before_at)s::timestamptz
        and (e.created_at, e.id) < (%(before_at)s::timestamptz, %(before_id)s::text)
    ))
    order by e.created_at desc, e.id desc
    limit %(limit)s
"""


def _events(*, page: bool) -> str:
    # No source can supply more than one page of the merged result. Bound
    # each source so Postgres can use its ordered timestamp index before
    # merging. Facets still see every visible source row.
    return " union all ".join(
        f"(select e.* from (select {_EVENT_ID} as id, event.space_id, event.created_at, "
        f"event.actor_id, event.actor_kind, event.action, event.command, event.outcome "
        f"from ({source}) event) e where "
        + _VISIBLE
        + (_PAGE_BOUND if page else "")
        + ")"
        for source in _EVENT_SOURCES
    )


# Membership decorates the returned rows, never filters them. Keep its grant
# lookups after LIMIT (page) or DISTINCT ON (facets), not in the visible scan.
_MEMBERSHIP = f"""
    case when e.actor_kind = 'extractor' then null
         when exists ({_LIVE_GRANT}) then 'current'
         when exists ({_ANY_GRANT}) then 'former'
    end as membership
"""
_PAGE = f"""
    with page as (
        {_events(page=True)}
        order by created_at desc, id desc
        limit %(limit)s
    )
    select id, created_at, actor_id, {_ACTOR_KEY} as actor_key, actor_kind, {_MEMBERSHIP},
           action, command, outcome
    from page e
    order by created_at desc, id desc
"""
# All extractor events represent one actor, even if a receipt stores a person
# id. Deduplicate UUIDs before hashing them, keeping the same newest-row rule.
_FACET_ACTOR = "case when actor_kind = 'extractor' then null else actor_id end"
_FACETS = f"""
    with facets as (
        select distinct on ({_FACET_ACTOR})
               space_id, actor_id, actor_kind
        from ({_events(page=False)}) visible
        order by {_FACET_ACTOR}, created_at desc, id desc
    )
    select actor_id, {_ACTOR_KEY} as actor_key, actor_kind, {_MEMBERSHIP}
    from facets e
"""
_DRAFT_LABELS = """
    select id, resolution->'business'->'facts'->'counterparty' as counterparty
    from public.financial_import_events
    where owner_space_id = %(space_id)s and id = any(%(ids)s::uuid[])
"""
_GRANT_LABELS = """
    select g.id, g.grantee_id
    from public.business_client_grants g
    where g.space_id = %(space_id)s and g.id = any(%(ids)s::uuid[])
"""


#: A read with a query scans this many rows a statement, this many statements.
_SCAN_ROWS = 500
_SCAN_READS = 4


def fingerprint(filters: ActivityFilters) -> str:
    # Without a query the set reads as it did before the feed took one, so a
    # cursor issued then still continues.
    dumped = filters.model_dump(mode="json", exclude=None if filters.q else {"q"})
    canonical = json.dumps(dumped, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def encode_cursor(item: ActivityItem, filters: ActivityFilters) -> str:
    """The place after ``item`` in the filter set's page order."""

    raw = f"{item.occurred_at.isoformat()}|{item.id}|{fingerprint(filters)}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str, filters: ActivityFilters) -> Cursor:
    """The cursor this read issued for exactly this filter set; any other,
    including one issued for other filters, is refused."""

    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        occurred_at, _, rest = raw.partition("|")
        item_id, _, issued_for = rest.partition("|")
        parsed = datetime.fromisoformat(occurred_at)
        at = parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (binascii.Error, UnicodeDecodeError, ValueError, OverflowError):
        raise InvalidCursor() from None
    if at is None or not _hex(item_id, 32) or issued_for != fingerprint(filters):
        raise InvalidCursor()
    return Cursor(at, item_id, issued_for)


def _hex(value: str, length: int) -> bool:
    return len(value) == length and all(char in "0123456789abcdef" for char in value)


def day_bounds(filters: ActivityFilters) -> tuple[datetime | None, datetime | None]:
    """The half-open instant range of the filter's calendar days in the
    Business time zone."""

    zone = ZoneInfo(CALENDAR)
    since = until = None
    if filters.since is not None:
        since = datetime.combine(filters.since, time.min, zone)
    if filters.until is not None:
        until = datetime.combine(filters.until + timedelta(days=1), time.min, zone)
    return since, until


def read_activity(
    authority: BusinessAuthority,
    context: ActionContext,
    *,
    limit: PageSize,
    filters: ActivityFilters | None = None,
    before: Cursor | None = None,
    invoicing: bool = False,
    appearances: Callable[[Connection, list[str]], Mapping[str, PersonAppearance]]
    | None = None,
) -> ActivityPage:
    filters = filters or ActivityFilters()
    with authority.pool.connection() as connection, connection.transaction():
        live = authorize(connection, context.actor, context.grant_id)
        live.require("read")
        if live.context.owner_id != context.owner_id:
            raise ActionError("not_found", "business_record_not_found")
        manager = "manage" in live.permissions
        visible = visibility(manager=manager, filters=filters)
        since, until = day_bounds(filters)
        scope = {
            "space_id": context.actor.space_id,
            "only": None if visible.only is None else list(visible.only),
            "hidden": list(visible.hidden),
            "since": since,
            "until": until,
        }
        with connection.cursor(row_factory=dict_row) as cursor:
            read = _Read(cursor, live, scope, filters)
            facets = None
            if before is None:
                cursor.execute(_FACETS, scope)
                facets = cursor.fetchall()
                _fill_names(cursor, live, facets)
            if filters.q:
                items, last = read.matching(search.parse(filters.q), before, limit)
            else:
                items, more = read.page(before, limit)
                last = items[-1] if more else None
            if appearances is not None:
                items = read.with_appearances(items, appearances)
    areas, groups = filter_facets(manager=manager, invoicing=invoicing)
    return ActivityPage(
        items=items,
        areas=areas,
        action_groups=groups,
        next_cursor=None if last is None else encode_cursor(last, filters),
        actors=None if facets is None else _facet(facets),
    )


def holds(query: search.SearchQuery, item: ActivityItem) -> bool:
    """The query's words are in what the row says of who and of which object,
    read as the Business search reads a record."""

    said = (
        item.actor and (item.actor.display_name or item.actor.email),
        item.object and item.object.label,
    )
    return search.matches(query, " ".join(part for part in said if part))


@dataclass(frozen=True)
class _Read:
    cursor: Any
    viewer: Authorization
    scope: dict[str, Any]
    filters: ActivityFilters

    person_ids: dict[str, str] = field(default_factory=dict)

    def with_appearances(
        self,
        items: tuple[ActivityItem, ...],
        read_appearances: Callable[[Connection, list[str]], Mapping[str, PersonAppearance]],
    ) -> tuple[ActivityItem, ...]:
        def person_id(item: ActivityItem) -> str | None:
            actor = item.actor
            return (
                self.person_ids.get(actor.id)
                if actor and actor.shown_as != "former"
                else None
            )

        ids = sorted({subject for item in items if (subject := person_id(item))})
        if not ids:
            return items
        grants = live_access_grants(
            self.cursor.connection,
            str(self.viewer.context.actor.space_id),
            str(self.viewer.context.actor.actor_id),
            ids,
        )
        visible = seen_access_person_ids(grants)
        if not visible:
            return items
        appearances = read_appearances(self.cursor.connection, visible)
        return tuple(
            item.model_copy(
                update={"actor": item.actor.model_copy(update=appearance)}
            )
            if (appearance := appearances.get(person_id(item)))
            else item
            for item in items
        )

    def page(
        self, before: Cursor | ActivityItem | None, limit: int
    ) -> tuple[tuple[ActivityItem, ...], bool]:
        """The next ``limit`` rows as the reader sees them, and whether more follow."""

        self.cursor.execute(
            _PAGE,
            {
                **self.scope,
                "actors": list(self.filters.actors) or None,
                "before_at": before.occurred_at if before else None,
                "before_id": before.id if before else None,
                "limit": limit + 1,
            },
        )
        rows = self.cursor.fetchall()
        page = rows[:limit]
        _fill_names(self.cursor, self.viewer, page)
        self.person_ids.update(
            (row["actor_key"], str(row["actor_id"]))
            for row in page
            if row["actor_key"] and row["actor_id"] and row["actor_kind"] != "extractor"
        )
        space_id = self.viewer.context.actor.space_id
        items = _receipt_targets(
            self.cursor,
            space_id,
            _purged(self.cursor, space_id, tuple(project(row) for row in page)),
        )
        labels = _labels(self.cursor, self.viewer, items)
        return tuple(with_labels(item, labels) for item in items), len(rows) > limit

    def matching(
        self, query: search.SearchQuery, before: Cursor | None, limit: int
    ) -> tuple[tuple[ActivityItem, ...], ActivityItem | None]:
        """The next ``limit`` rows that hold the query, and the row to continue
        after when more may follow. One read scans a bounded stretch of the
        history, so a page may come short, or empty, with a row to continue
        after: the reader follows it to the end."""

        found: list[ActivityItem] = []
        scanned: ActivityItem | None = None
        for _ in range(_SCAN_READS):
            items, more = self.page(scanned or before, _SCAN_ROWS)
            for item in items:
                if holds(query, item):
                    if len(found) == limit:
                        return tuple(found), found[-1]
                    found.append(item)
            if not more:
                return tuple(found), None
            scanned = items[-1]
        return tuple(found), scanned


#: A draft of the legacy receipt surface read from one upload, and an upload
#: that holds a document, each with the receipt it answers to.
_RECEIPTS = """
    select e.id, min(o.connection_id::text) as receipt_id
    from public.financial_import_events e
    join public.financial_import_observations o
      on o.event_id = e.id and o.user_id = e.user_id
    where e.owner_space_id = %(space_id)s and e.id = any(%(ids)s)
      and not (e.resolution ? 'business')
    group by e.id having count(distinct o.connection_id) = 1
    union all
    select c.id, c.id::text
    from public.financial_source_connections c
    join public.financial_document_extractions d
      on d.connection_id = c.id and d.user_id = c.user_id
    where c.owner_space_id = %(space_id)s and c.id = any(%(ids)s)
"""


def _leads_to_a_receipt(item: ActivityItem) -> bool:
    if item.object is None or item.object.purged:
        return False
    return item.action in LEGACY or (
        item.action in ("delete_document", "restore_document")
        and item.object.kind == "draft"
    )


def _receipt_targets(
    cursor, space_id: UUID, items: tuple[ActivityItem, ...]
) -> tuple[ActivityItem, ...]:
    """A document change that names a draft, and a write on the legacy receipt
    surface, lead to the one receipt the subject answers to. A legacy subject
    that is no receipt of this Business names nothing."""

    ids = sorted({item.object.id for item in items if _leads_to_a_receipt(item)})
    if not ids:
        return items
    cursor.execute(_RECEIPTS, {"space_id": space_id, "ids": ids})
    receipts = {row["id"]: row["receipt_id"] for row in cursor.fetchall()}

    def led(item: ActivityItem) -> ActivityItem:
        if not _leads_to_a_receipt(item):
            return item
        receipt = receipts.get(item.object.id)
        if receipt is not None:
            named = ActivityObject(kind="receipt", id=receipt)
            return item.model_copy(update={"object": named})
        return item.model_copy(update={"object": None}) if item.action in LEGACY else item

    return tuple(led(item) for item in items)


def _purged(
    cursor, space_id: UUID, items: tuple[ActivityItem, ...]
) -> tuple[ActivityItem, ...]:
    """Every entry whose document a purge removed says so. The purge record
    keeps the draft and upload ids the document answered to, never a name."""

    ids = sorted(
        {
            item.object.id
            for item in items
            if item.object is not None and item.object.kind in ("draft", "receipt")
        }
    )
    if not ids:
        return items
    cursor.execute(
        "select distinct d.id from argus_private.business_document_purges p,"
        " unnest(p.document_ids) as d(id)"
        " where p.space_id=%s and p.document_ids && %s::uuid[]",
        (space_id, ids),
    )
    gone = {row["id"] for row in cursor.fetchall()}
    return tuple(
        item.model_copy(
            update={"object": item.object.model_copy(update={"purged": True})}
        )
        if item.object is not None
        and item.object.kind in ("draft", "receipt")
        and item.object.id in gone
        else item
        for item in items
    )


def _fill_names(cursor, viewer: Authorization, rows: list[dict]) -> None:
    """Every row stores the actor's id, never a name the feed reads: the
    profile names the person now, as ``viewer`` reads them (``people``).
    Automated work names no one; the screen words it."""

    named = [row["actor_id"] for row in rows if row["actor_kind"] != "extractor"]
    found = people(cursor.connection, viewer, named)
    for row in rows:
        automated = row["actor_kind"] == "extractor"
        person = None if automated else found.get(str(row["actor_id"]))
        row.update(
            display_name=person and person.display_name,
            email=person and person.email,
            shown_as=person and person.shown_as,
            known=automated or person is not None,
        )


def _facet(rows: Iterable[EventRow]) -> tuple[ActivityFacetActor, ...]:
    known = [row for row in rows if row["known"]]
    return tuple(
        ActivityFacetActor(
            id=row["actor_key"],
            display_name=row["display_name"],
            email=row["email"],
            shown_as=row["shown_as"],
            kind=row["actor_kind"],
            membership=row["membership"],
        )
        for row in sorted(
            known,
            key=lambda row: (row["display_name"] or row["email"] or "", row["actor_key"]),
        )
    )


def _labels(
    cursor, viewer: Authorization, items: Iterable[ActivityItem]
) -> dict[tuple[ObjectKind, UUID], str]:
    """A human label per object the page names, from records the reader may
    read: a draft's counterparty, a grant's person as the reader reads them.
    An invite names only an email, which never leaves the ledger."""

    space_id = viewer.context.actor.space_id

    ids: dict[ObjectKind, set[UUID]] = {"draft": set(), "receipt": set(), "grant": set()}
    document_ids = set()
    for item in items:
        if item.object is not None and item.object.kind in ids:
            ids[item.object.kind].add(item.object.id)
            if (
                item.action in ("delete_document", "restore_document")
                and item.object.kind == "draft"
            ):
                document_ids.add(item.object.id)
    labels: dict[tuple[ObjectKind, UUID], str] = {}
    if ids["draft"]:
        cursor.execute(_DRAFT_LABELS, {"space_id": space_id, "ids": sorted(ids["draft"])})
        for row in cursor.fetchall():
            label = _known(row["counterparty"])
            if label:
                labels[("draft", row["id"])] = label
    unnamed = document_ids - {identity for kind, identity in labels if kind == "draft"}
    if unnamed:
        cursor.execute(
            "select e.id,coalesce("
            " (select coalesce(d.draft->>'filename',s.text_content) from public.business_draft_sources l"
            " join public.business_sources s on s.id=l.source_id and s.space_id=l.space_id"
            " left join public.financial_document_extractions d on d.connection_id=s.connection_id"
            " where l.space_id=e.owner_space_id and l.draft_id=e.id order by s.received_at,s.id limit 1),"
            " (select d.draft->>'filename' from public.financial_import_observations o"
            " join public.financial_document_extractions d on d.connection_id=o.connection_id and d.user_id=o.user_id"
            " where o.event_id=e.id and o.user_id=e.user_id order by o.first_seen_at,o.id limit 1)) as label"
            " from public.financial_import_events e where e.owner_space_id=%s and e.id=any(%s)",
            (space_id, sorted(unnamed)),
        )
        for row in cursor.fetchall():
            if row["label"]:
                labels[("draft", row["id"])] = row["label"]
    if ids["receipt"]:
        cursor.execute(
            "select d.connection_id,d.draft->>'filename' as label from public.financial_document_extractions d"
            " join public.financial_source_connections c on c.id=d.connection_id and c.user_id=d.user_id"
            " where c.owner_space_id=%s and d.connection_id=any(%s)",
            (space_id, sorted(ids["receipt"])),
        )
        for row in cursor.fetchall():
            if row["label"]:
                labels[("receipt", row["connection_id"])] = row["label"]
    if ids["grant"]:
        cursor.execute(_GRANT_LABELS, {"space_id": space_id, "ids": sorted(ids["grant"])})
        grantees = {row["id"]: row["grantee_id"] for row in cursor.fetchall()}
        found = people(cursor.connection, viewer, grantees.values())
        for grant, grantee in grantees.items():
            label = person_label(found.get(str(grantee)))
            if label:
                labels[("grant", grant)] = label
    return labels


def _known(fact: object) -> str | None:
    if not isinstance(fact, Mapping) or fact.get("state") != "known":
        return None
    value = fact.get("value")
    return value.strip() or None if isinstance(value, str) else None
