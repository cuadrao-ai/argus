"""The Business search index: how it is read, checked and rebuilt.

Postgres keeps ``public.business_search_index`` equal to the view
``argus_private.business_search_projection`` with triggers on the tables the
view reads, so no Python writer refreshes it. ``business_search.parse`` stays
the one owner of what a query means: ``find`` only turns each part of a parsed
query into a branch one index answers.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, get_args
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row

from argus.domain.business.search import SearchQuery
from argus.domain.home_country import currency_codes
from argus.domain.recording.currency import currency_exponent
from argus.domain.search_text import (
    SEARCH_INDEXABLE_TOKEN_MIN_LENGTH,
    normalize_search_text,
)

IndexKind = Literal[
    "expenses", "ventas", "documents", "accounts", "email_deliveries", "email_senders"
]
KINDS: tuple[IndexKind, ...] = get_args(IndexKind)

_INDEX = "public.business_search_index"
_PROJECTION = "argus_private.business_search_projection"


@dataclass(frozen=True)
class Hit:
    record_id: str
    draft_id: str | None
    receipt_id: str | None
    expense_id: str | None
    #: The words matched the record's note and not its own text.
    note_only: bool


@dataclass(frozen=True)
class Group:
    total: int
    rows: tuple[Hit, ...]


def _contains(value: str) -> str:
    """``value`` as a LIKE pattern that finds it anywhere, read literally."""

    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _words(text: str) -> list[str]:
    """What a text column must contain. Punctuation in a query is literal, so
    the query is one piece; otherwise each word is. Nothing when no piece
    reaches the three letters a trigram index needs."""

    if not text:
        return []
    literal = any(not c.isalnum() and not c.isspace() for c in text)
    pieces = [text] if literal else normalize_search_text(text).split()
    if not any(len(piece) >= SEARCH_INDEXABLE_TOKEN_MIN_LENGTH for piece in pieces):
        return []
    return pieces


def _minor_amounts(query: SearchQuery) -> list[tuple[int, list[str]]]:
    """The query's amount in minor units, with the currencies that count
    minor units that way. A record's currency owns its exponent."""

    if query.amount is None:
        return []
    codes = [query.currency] if query.currency else sorted(currency_codes())
    by_exponent: dict[int, list[str]] = {}
    for code in codes:
        by_exponent.setdefault(currency_exponent(code), []).append(code)
    found = []
    for exponent, currencies in sorted(by_exponent.items()):
        minor = query.amount * (Decimal(10) ** exponent)
        if minor == minor.to_integral_value():
            found.append((int(minor), currencies))
    return found


def find(
    connection: Connection, space_id: UUID | str, query: SearchQuery, *, limit: int = 5
) -> dict[IndexKind, Group]:
    """Each kind's matches in one Business: how many, and the first ``limit``.

    Every branch is one index's question. A document whose record is also a
    match is left out, because the record opens it.
    """

    branches: list[str] = []
    params: list[object] = []
    words = _words(query.text)
    for column, note in (("folded", False), ("note_folded", True)):
        if words:
            branches.append(
                f"select kind, record_id, {note} as note from {_INDEX}"
                " where space_id = %s"
                + "".join(f" and {column} like %s" for _ in words)
            )
            params += [space_id, *map(_contains, words)]
    if query.digits:
        branches.append(
            f"select kind, record_id, false from {_INDEX}"
            " where space_id = %s and fiscal_digits <> '{}' and fiscal_digits @> %s"
        )
        params += [space_id, [query.digits]]
    if query.amount is not None:
        branches.append(
            f"select kind, record_id, false from {_INDEX}"
            " where space_id = %s and amount = %s"
            " and (%s::text is null or currency = %s)"
        )
        params += [space_id, query.amount, query.currency, query.currency]
    for minor, currencies in _minor_amounts(query):
        branches.append(
            f"select kind, record_id, false from {_INDEX}"
            " where space_id = %s and amount_minor = %s and currency = any(%s)"
        )
        params += [space_id, minor, currencies]
    groups: dict[IndexKind, Group] = {kind: Group(0, ()) for kind in KINDS}
    if not branches:
        return groups
    statement = f"""
        with matched as ({" union all ".join(branches)}),
        hits as (
            select kind, record_id, bool_and(note) as note_only
            from matched group by kind, record_id
        ),
        kept as (
            select i.kind, i.record_id, i.draft_id, i.receipt_id, i.expense_id,
                h.note_only, i.occurred_on, i.received_at
            from hits h
            join {_INDEX} i on i.kind = h.kind and i.record_id = h.record_id
            where not (
                i.kind = 'documents' and i.expense_id is not null and exists (
                    select 1 from hits r
                    where r.record_id = i.expense_id and r.kind in ('expenses', 'ventas')
                )
            )
        ),
        ranked as (
            select *, count(*) over (partition by kind) as total,
                row_number() over (
                    partition by kind
                    order by occurred_on desc nulls last, received_at desc nulls last,
                        record_id
                ) as place
            from kept
        )
        select kind, record_id, draft_id, receipt_id, expense_id, note_only, total
        from ranked where place <= %s order by kind, place
    """
    with connection.cursor(row_factory=dict_row) as cursor:
        rows = cursor.execute(statement, [*params, limit]).fetchall()
    for row in rows:
        group = groups[row["kind"]]
        hit = Hit(
            str(row["record_id"]),
            *(
                str(row[name]) if row[name] else None
                for name in ("draft_id", "receipt_id", "expense_id")
            ),
            row["note_only"],
        )
        groups[row["kind"]] = Group(row["total"], (*group.rows, hit))
    return groups


def _scope(space_ids: Sequence[UUID | str] | None) -> tuple[str, list[object]]:
    if space_ids is None:
        return "true", []
    return "space_id = any(%s::uuid[])", [[str(space_id) for space_id in space_ids]]


def drift(connection: Connection, space_ids: Sequence[UUID | str] | None = None) -> int:
    """How many rows differ between the index and its projection, for these
    Businesses or for all of them. Zero means the index is current."""

    where, params = _scope(space_ids)
    return connection.execute(
        f"""select count(*) from (
            (select * from {_INDEX} where {where}
             except select * from {_PROJECTION} where {where})
            union all
            (select * from {_PROJECTION} where {where}
             except select * from {_INDEX} where {where})
        ) differing""",
        params * 4,
    ).fetchone()[0]


def rebuild(connection: Connection, space_ids: Sequence[UUID | str] | None = None) -> int:
    """Write these Businesses' rows again from the projection, or every
    Business's. Returns the rows written. It holds the index's writers back
    until the caller commits, so run it in a transaction of its own."""

    where, params = _scope(space_ids)
    connection.execute(f"lock table {_INDEX} in share row exclusive mode")
    connection.execute(f"delete from {_INDEX} where {where}", params)
    return connection.execute(
        f"insert into {_INDEX} select * from {_PROJECTION} where {where}", params
    ).rowcount
