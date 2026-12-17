"""The Business search index: how it is read, checked and rebuilt.

Postgres keeps ``public.business_search_index`` equal to the view
``argus_private.business_search_projection`` with triggers on the tables the
view reads, so no Python writer refreshes it. ``business_search.parse`` stays
the one owner of what a query means: ``find`` only turns each part of a parsed
query into a branch one index answers. How text is folded for matching has one
owner too, the SQL function ``argus_private.business_search_fold``: the view
folds what it stores with it, and ``find`` passes a query's terms unfolded so
the statement folds them the same way.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from importlib.resources import files
from typing import Literal, get_args
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row

from argus.domain.business.config import business_receipt_documents_enabled
from argus.domain.business.search import SearchQuery, parse
from argus.domain.home_country import currency_codes
from argus.domain.recording.currency import currency_exponent
from argus.domain.search_text import SEARCH_INDEXABLE_TOKEN_MIN_LENGTH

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
    #: The record's note as written, when the words matched it.
    note: str | None = None
    amount: Decimal | None = None
    amount_minor: int | None = None
    currency: str | None = None
    occurred_on: date | None = None
    received_at: datetime | None = None


@dataclass(frozen=True)
class Group:
    total: int
    rows: tuple[Hit, ...]


def _terms(query: SearchQuery) -> tuple[str, ...]:
    """What a text column must contain. Nothing when no term reaches the
    three letters a trigram index needs."""

    if not any(len(term) >= SEARCH_INDEXABLE_TOKEN_MIN_LENGTH for term in query.terms):
        return ()
    return query.terms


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


IndexedList = Literal["bandeja", "registros"]
_list_kinds: dict[IndexedList, list[IndexKind]] = json.loads(
    files("cuadrao_shared").joinpath("business_search_lists.json").read_text("utf-8")
)
LIST_KINDS: dict[IndexedList, tuple[IndexKind, ...]] = {
    place: tuple(kinds) for place, kinds in _list_kinds.items()
}
BANDEJA_KINDS = LIST_KINDS["bandeja"]
REGISTROS_KINDS = LIST_KINDS["registros"]


def _matches(
    space_id: UUID | str,
    query: SearchQuery,
    kinds: Sequence[IndexKind],
    sender: str | None,
    *, hide_converted_parent: bool = False,
) -> tuple[str, list[object]]:
    """The one set of matching rows, before presentation or a row limit."""

    branches: list[str] = []
    params: list[object] = []
    terms = _terms(query)
    for column, note in (("folded", False), ("note_folded", True)):
        if terms:
            branches.append(
                f"select kind, record_id, {note} as note from {_INDEX}"
                " where space_id = %s"
                + f" and {column} like (select argus_private.business_search_pattern(%s))"
                * len(terms)
            )
            params += [space_id, *terms]
    if query.digits:
        branches.append(
            f"select kind, record_id, false from {_INDEX}"
            " where space_id = %s and fiscal_digits <> '{}' and fiscal_digits"
            " @> (select array[argus_private.business_search_digits(%s)])"
        )
        params += [space_id, query.raw]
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
    if not branches:
        return "", []
    hidden = (
        "and not (i.kind='documents' and exists("
        "select 1 from public.business_receipt_documents f"
        " where f.space_id=i.space_id and f.parent_draft_id=i.draft_id))"
        if hide_converted_parent else ""
    )
    statement = f"""
        with matched as ({" union all ".join(branches)}),
        visible as (
            select m.kind, m.record_id, m.note
            from matched m
            join {_INDEX} i on i.kind = m.kind and i.record_id = m.record_id
            where i.kind = any(%s)
            and (i.kind <> 'email_deliveries' or %s::text is null or i.sender = %s)
            {hidden}
        )
    """
    return statement, [*params, list(kinds), sender, sender]


def matching_ids(
    connection: Connection,
    space_id: UUID | str,
    q: str,
    *,
    kinds: Sequence[IndexKind],
    sender: str | None = None,
) -> dict[IndexKind, list[str]]:
    """Every matching id of the requested kinds, with no palette cap."""
    result: dict[IndexKind, list[str]] = {kind: [] for kind in kinds}
    cte, params = _matches(space_id, parse(q), kinds, sender)
    if cte:
        for kind, identifier in connection.execute(
            cte + "select distinct kind, record_id::text from visible",
            params,
        ):
            result[kind].append(identifier)
    return result


# Put the siblings in scan order in the slots they already occupy. This also
# works when issue dates differ, without moving unrelated hits across the cap.
_SCAN_ORDER = """,
        scan_order as (
            select *, case when document_index is null then place
                else (array_agg(place) over (
                    family order by place rows between unbounded preceding and unbounded following
                ))[(row_number() over (family order by document_index))::int]
            end as scan_place
            from ranked
            window family as (
                partition by kind, parent_draft_id,
                    case when parent_draft_id is null then record_id end, received_at
            )
        )"""


def find(
    connection: Connection,
    space_id: UUID | str,
    query: SearchQuery,
    *,
    limit: int = 5,
    kinds: Sequence[IndexKind] = KINDS,
    sender: str | None = None,
    hide_converted_parent: bool = False,
) -> dict[IndexKind, Group]:
    """Each kind's matches in one Business: how many, and the first ``limit``.
    Only ``kinds`` are found, and only the email deliveries ``sender`` sent
    when one is named.

    Every branch is one index's question. A document is left out only if its
    record also matches within the requested kinds, because the record opens it.
    Each term is folded once for the statement in a subquery, not once per row.
    """

    groups: dict[IndexKind, Group] = {kind: Group(0, ()) for kind in KINDS}
    cte, params = _matches(
        space_id, query, kinds, sender, hide_converted_parent=hide_converted_parent,
    )
    if not cte:
        return groups
    scan_order = business_receipt_documents_enabled()
    family_columns = ", f.parent_draft_id, f.document_index" if scan_order else ""
    family_join = (
        " left join public.business_receipt_documents f"
        " on f.space_id=i.space_id and f.child_draft_id=i.draft_id"
        if scan_order else ""
    )
    source, place = ("scan_order", "scan_place") if scan_order else ("ranked", "place")
    statement = (
        cte
        + f""",
        hits as (
            select kind, record_id, bool_and(note) as note_only,
                bool_or(note) as note_matched
            from visible group by kind, record_id
        ),
        kept as (
            select i.kind, i.record_id, i.draft_id, i.receipt_id, i.expense_id,
                h.note_only, case when h.note_matched then i.note end as note,
                i.amount, i.amount_minor, i.currency, i.occurred_on, i.received_at{family_columns}
            from hits h
            join {_INDEX} i on i.kind = h.kind and i.record_id = h.record_id{family_join}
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
        ){_SCAN_ORDER if scan_order else ""}
        select kind, record_id, draft_id, receipt_id, expense_id, note_only, note,
            amount, amount_minor, currency, occurred_on, received_at, total
        from {source} where {place} <= %s order by kind, {place}
    """
    )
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
            row["note"],
            row["amount"],
            row["amount_minor"],
            row["currency"],
            row["occurred_on"],
            row["received_at"],
        )
        groups[row["kind"]] = Group(row["total"], (*group.rows, hit))
    return groups


Span = tuple[int, int]


def highlights(
    connection: Connection, notes: Sequence[str], terms: Sequence[str]
) -> list[tuple[Span, ...]]:
    """Where each term is in each note: ``(start, end)`` character offsets
    into the note as written, in order and never overlapping. The SQL fold
    folds each character, so an accent, a ñ or a decomposed letter never moves
    an offset; only a run of spaces reads as one, as the fold reads it."""

    if not notes:
        return []
    characters = sorted({character for note in notes for character in note})
    rows = connection.execute(
        """select false, c, substr(f, 2, length(f) - 2) from (
            select c, argus_private.business_search_fold('a' || c || 'a') as f
            from unnest(%s::text[]) c
        ) each_character
        union all
        select true, t, argus_private.business_search_fold(t)
        from unnest(%s::text[]) t""",
        (characters, list(terms)),
    ).fetchall()
    fold = {raw: folded for is_term, raw, folded in rows if not is_term}
    folded_terms = [folded for is_term, _, folded in rows if is_term and folded]
    return [_spans(note, fold, folded_terms) for note in notes]


def _spans(note: str, fold: dict[str, str], terms: Sequence[str]) -> tuple[Span, ...]:
    text: list[str] = []
    origin: list[int] = []
    for place, character in enumerate(note):
        piece = fold[character]
        if piece.isspace() and (not text or text[-1] == " "):
            continue
        text.extend(piece)
        origin.extend([place] * len(piece))
    folded = "".join(text)
    spans: list[Span] = []
    for term in terms:
        at = folded.find(term)
        while at >= 0:
            end = origin[at + len(term) - 1] + 1
            # A mark the fold drops belongs to the letter before it.
            while end < len(note) and fold[note[end]] == "":
                end += 1
            spans.append((origin[at], end))
            at = folded.find(term, at + len(term))
    merged: list[Span] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return tuple(merged)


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
