"""Measuring the record builder (``DocumentsService._finish_read``) on the
real app: its round trips through a counting hop, the builder as a landing
runs it, and everything a Business holds afterwards in a form two commits
can be compared by."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from time import perf_counter
from typing import Any

import psycopg
import pytest
from argus.domain.ingestion.documents.service import DocumentsService
from psycopg.rows import dict_row

from tests import test_financial_accounts_postgres as shared
from tests.business_accept_support import accepting
from tests.business_list_mix import MONTH, MONTH_KEY
from tests.round_trip_support import CountingDatabase
from tests.test_business_scope_switch_routes_postgres import API


@pytest.fixture
def counting(monkeypatch: pytest.MonkeyPatch) -> Iterator[CountingDatabase]:
    """The app and its seeds reach Postgres through a hop that counts."""

    hop = CountingDatabase(shared.DSN)
    monkeypatch.setattr(shared, "DSN", hop.dsn)
    monkeypatch.setenv("ARGUS_DISPOSABLE_DATABASE_URL", hop.dsn)
    try:
        yield hop
    finally:
        hop.close()


@contextmanager
def as_a_landing_builds(on: bool = True) -> Iterator[None]:
    """Each record is built as a landing builds it: in one transaction the
    caller began, on its connection, borrowed with no savepoint."""

    if not on:
        yield
        return
    from argus.domain.business.actions import BusinessActions
    from argus.domain.ingestion.connections_postgres import PostgresConnectionRepository
    from argus.domain.ingestion.documents.store_postgres import PostgresDocumentStore
    from argus.domain.postgres_connection import BorrowedConnection

    finish = DocumentsService._finish_read

    def landed(self: DocumentsService, *args: Any) -> Any:
        with self.store._pool.connection() as db:
            before, db.autocommit = db.autocommit, True
            try:
                db.execute("begin")
                scoped, pool = self.on_connection(db), BorrowedConnection(db)
                scoped.hub.connections = PostgresConnectionRepository(pool)
                scoped.store = PostgresDocumentStore(pool, self.store.objects)
                scoped.business_actions = BusinessActions(pool, self.business_actions.imports)
                scoped.business_receipt_consent.pool = pool
                built = finish(scoped, *args)
                db.execute("commit")
                return built
            finally:
                db.rollback()
                db.autocommit = before

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(DocumentsService, "_finish_read", landed)
        yield


@contextmanager
def timed_builder() -> Iterator[list[float]]:
    """Milliseconds each build of a record took meanwhile."""

    finish, took = DocumentsService._finish_read, []

    def timed(self: DocumentsService, *args: Any) -> Any:
        started = perf_counter()
        try:
            return finish(self, *args)
        finally:
            took.append((perf_counter() - started) * 1000)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(DocumentsService, "_finish_read", timed)
        yield took


_ID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_HASH = r"(?<![0-9a-f])(?:[0-9a-f]{64}|[0-9a-f]{40})(?![0-9a-f])"
_INSTANT = r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}(?::?\d{2})?)?"
_ADDRESS = r"[a-z]+-[a-z]+-[0-9a-f]{8}@example\.test"
_EPOCH = r"(?<![0-9.])\d{10}\.\d{3,}"
#: The minute an export file is named after.
_MINUTE = r"\d{4}-\d{2}-\d{2} \d{4}(?=\.(?:csv|xlsx))"
_VARIES = re.compile(
    f"(?P<id>{_ID})|(?P<hash>{_HASH})|(?P<instant>{_INSTANT})|(?P<address>{_ADDRESS})"
    f"|(?P<epoch>{_EPOCH})|(?P<minute>{_MINUTE})",
    re.I,
)
#: Columns that say who or which Business a row belongs to.
_OF_BUSINESS, _OF_PERSON = ("space_id", "owner_space_id"), ("user_id", "owner_id")
_READS = (
    ("GET", "/business/receipts", {"view": "all"}),
    ("GET", "/business/receipts", {"view": "inbox"}),
    ("GET", "/business/receipt-activity", {}),
    ("GET", "/business/overview", MONTH),
    ("GET", "/business/month-close", {"month": MONTH_KEY}),
    ("POST", "/business/reports/export/preview", {"report": {"schema_version": 2, "filters": {"record_families": ["purchase"]}}}),
    ("POST", "/business/reports/export/preview", {"report": {"schema_version": 2, "filters": {"record_families": ["sale"]}}}),
)


def _rows(rig) -> dict[str, list[tuple[str, str]]]:  # noqa: ANN001
    """Every row of Alice's Business and of Alice, by table, as stored."""

    found: dict[str, list[tuple[str, str]]] = {}
    with psycopg.connect(shared.DSN, row_factory=dict_row) as db:
        tables: dict[str, list[tuple[str, str]]] = {}
        for column in db.execute(
            "select c.table_name,c.column_name from information_schema.columns c"
            " join information_schema.tables t using (table_schema,table_name)"
            " where c.table_schema='public' and t.table_type='BASE TABLE'"
            " and c.column_name=any(%s) order by 1,2",
            ([*_OF_BUSINESS, *_OF_PERSON],),
        ).fetchall():
            owner = rig.alice.space_id if column["column_name"] in _OF_BUSINESS else rig.alice.id
            tables.setdefault(column["table_name"], []).append((column["column_name"], owner))
        for table, owners in tables.items():
            where = " or ".join(f"t.{column}::text=%s" for column, _ in owners)
            rows = db.execute(
                f"select to_jsonb(t)::text as stored,t.ctid::text as place from public.{table} t where {where}",  # noqa: S608
                [owner for _, owner in owners],
            ).fetchall()
            if rows:
                found[table] = [(row["stored"], row["place"]) for row in rows]
    return found


def _order(row: tuple[str, str]) -> tuple[str, list[datetime], tuple[int, ...]]:
    """Rows of one table in an order that does not follow their ids: by what
    they hold, then by when, then by where they are stored."""

    stored, place = row
    instants = [_instant(found.group()) for found in _VARIES.finditer(stored) if found.lastgroup == "instant"]
    return _VARIES.sub("?", stored), instants, tuple(int(part) for part in place.strip("()").split(","))


def _ask(rig, method: str, path: str, params: dict, **kwargs: Any) -> Any:  # noqa: ANN001
    sent = {"json": params} if method != "GET" else {"params": params}
    answer = rig.client.request(method, f"{API}{path}", headers=rig.alice.headers, **sent, **kwargs)
    return {"status": answer.status_code, "body": answer.json() if answer.content else None}


def _reads(rig) -> dict[str, Any]:  # noqa: ANN001
    """What the product answers about the records: each receipt, its dossier
    with its history, the lists, and the export with its verdicts."""

    answers: dict[str, Any] = {
        f"{method} {path} {json.dumps(params, sort_keys=True)}": _ask(rig, method, path, params)
        for method, path, params in _READS
    }
    for place, receipt in enumerate(_receipts(rig)):
        answers[f"receipt {place}"] = receipt
        if receipt["body"]["draft_id"]:
            answers[f"dossier {place}"] = _dossier(rig, receipt)
    return answers


def _receipts(rig) -> list[Any]:  # noqa: ANN001
    listed = _ask(rig, "GET", "/business/receipts", {"view": "all"})["body"]["items"]
    return [_ask(rig, "GET", f"/business/receipts/{row['id']}", {}) for row in listed]


def _dossier(rig, receipt: Any) -> Any:  # noqa: ANN001
    return _ask(rig, "GET", f"/business/drafts/{receipt['body']['draft_id']}/dossier", {})


def _accept_each(rig) -> list[Any]:  # noqa: ANN001
    """The owner accepts every record that offers it; each answer."""

    answers = []
    for receipt in _receipts(rig):
        if not receipt["body"]["draft_id"]:
            continue
        dossier = _dossier(rig, receipt)["body"]
        if not dossier.get("approval_action"):
            continue
        answer = rig.client.post(
            f"{API}/business/drafts/{dossier['draft_id']}/approve",
            json=accepting(dossier, dossier["approval_action"]),
            headers={**rig.alice.headers, "Idempotency-Key": f"accept-{len(answers)}"},
        )
        answers.append({"status": answer.status_code, "body": answer.json()})
    return answers


def held(rig) -> str:  # noqa: ANN001
    """All the Business holds after its uploads, and again after the owner
    accepts what can be accepted, as one text. Ids and hashes are replaced by
    the order they first appear in and instants by their distance from today
    in days, so only what differs between two runs of the same uploads on one
    day is a real difference."""

    parts = {"read": _reads(rig), "rows": _rows(rig)}
    parts["accepted"] = _accept_each(rig)
    parts["read_after_accepting"] = _reads(rig)
    parts["rows_after_accepting"] = _rows(rig)
    for name in ("rows", "rows_after_accepting"):
        parts[name] = {
            table: [
                json.loads(stored)
                for stored, _ in sorted(rows, key=_order)
            ]
            for table, rows in parts[name].items()
        }
    text = json.dumps(parts, indent=1, sort_keys=True, default=str)
    today = datetime.now(timezone.utc).date()
    seen: dict[tuple[str, str], int] = {}

    def named(found: re.Match) -> str:
        kind, value = found.lastgroup, found.group().lower()
        if kind == "instant":
            # Two instants of one run are the same or apart by the clock's chance.
            return f"<instant {(_instant(value).astimezone(timezone.utc).date() - today).days:+d}d>"
        if kind in {"epoch", "minute"}:
            return f"<{kind}>"
        return f"<{kind} {seen.setdefault((kind, value), len(seen))}>"

    return _VARIES.sub(named, text)


def _instant(text: str) -> datetime:
    value = text.upper().replace(" ", "T").replace("Z", "+00:00")
    if re.search(r"[+-]\d{2}$", value):
        value += ":00"
    whole, _, rest = value.partition(".")
    if rest:
        digits = re.match(r"\d+", rest).group()
        value = f"{whole}.{digits[:6].ljust(6, '0')}{rest[len(digits):]}"
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.astimezone()


def differences(one: dict[str, str] | None, other: dict[str, str] | None) -> list[str]:
    """Where two reports hold something different, by path and line. A path
    one of them lacks is a difference: nothing compares as the same by
    being absent."""

    if not one or not other:
        return ["a report holds nothing to compare"]
    found = []
    for path in sorted(set(one) | set(other)):
        left, right = one.get(path), other.get(path)
        if left is None or right is None:
            found.append(f"{path}: held by one report only")
            continue
        ours, theirs = left.splitlines(), right.splitlines()
        if len(ours) != len(theirs):
            found.append(f"{path}: {len(ours)} lines against {len(theirs)}")
        found += [
            f"{path} line {number}: {a.strip()} != {b.strip()}"
            for number, (a, b) in enumerate(zip(ours, theirs, strict=False), 1)
            if a != b
        ]
    return found
