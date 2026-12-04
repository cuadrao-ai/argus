"""The Business owner lock on real Postgres. Reads share it with each other;
a write still has it alone, so no write interleaves with another write or
with a read. A read the worker runs holds it only while it writes, so the
Bandeja and a record open answer while the provider or storage is slow."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from contextvars import copy_context
from time import perf_counter, sleep
from typing import Any
from uuid import uuid4

import pytest
from argus.domain.business.authority import request_authority
from argus.domain.business.contracts.actions import ReviewDraft
from argus.domain.business.contracts.facts import BusinessFactPatch
from argus.domain.business.transactions import reading, transaction
from psycopg import Connection
from psycopg_pool import ConnectionPool

from tests import test_business_actions_postgres as actions_support
from tests import test_financial_accounts_postgres as shared
from tests.business.receipt_stub import ReceiptStub
from tests.business.test_business_api import RECEIPT
from tests.document_reads_support import leave_reads_waiting, read_receipt
from tests.test_business_reading_setting_postgres import (
    _reading,
    _receipt,
    _upload,
    web,
)
from tests.test_business_reading_setting_postgres import pytestmark as needs_auth
from tests.test_business_scope_switch_routes_postgres import API
from workflows.document_job import postgres_documents_service

users = shared.users
actions = actions_support.actions
pytestmark = actions_support.pytestmark
__all__ = ["actions", "users", "web"]

SLOW_SECONDS = 5.0
#: A request that waited for the slow step would take at least SLOW_SECONDS.
ANSWERS_WITHIN = 2.0
#: Long enough for a lock request that will not be granted to be waiting.
SETTLE_SECONDS = 0.5


def _waiting_for_owner_lock(owner_id: str) -> int:
    """How many transactions wait for this Business's owner lock now."""

    with Connection.connect(shared.DSN) as db:
        return db.execute(
            "select count(*) from pg_locks l,"
            " (select hashtextextended(%s, 0) as k) h"
            " where l.locktype='advisory' and not l.granted and l.objsubid=1"
            " and l.classid=((h.k >> 32) & 4294967295)::oid"
            " and l.objid=(h.k & 4294967295)::oid",
            (f"financial_import:{owner_id}",),
        ).fetchone()[0]


def _until(check: Callable[[], bool], what: str) -> None:
    deadline = perf_counter() + 10
    while not check():
        assert perf_counter() < deadline, what
        sleep(0.02)


def _started(work: Callable[[], None]) -> threading.Thread:
    """``work`` on its own thread, in a copy of this context: inside a
    request it trusts the request's proof, as the request's own reads do."""

    errors: list[BaseException] = []

    def run() -> None:
        try:
            work()
        except BaseException as error:  # noqa: BLE001
            errors.append(error)

    thread = threading.Thread(target=copy_context().run, args=(run,), daemon=True)
    thread.errors = errors  # type: ignore[attr-defined]
    thread.start()
    return thread


def _joined(*threads: threading.Thread) -> None:
    for thread in threads:
        thread.join(30)
        assert not thread.is_alive(), "a transaction never ended"
        assert not thread.errors, thread.errors  # type: ignore[attr-defined]


def _held_read(service, context, inside: threading.Event, release: threading.Event):  # noqa: ANN001, ANN202
    def hold() -> None:
        with reading(service.authority, context):
            inside.set()
            assert release.wait(30)

    return hold


def test_two_reads_of_one_business_run_at_once(actions) -> None:  # noqa: ANN001
    service, context, _ = actions
    release = threading.Event()
    first, second = threading.Event(), threading.Event()
    with request_authority():
        service.record_context(context)
        readers = [
            _started(_held_read(service, context, first, release)),
            _started(_held_read(service, context, second, release)),
        ]
        try:
            assert first.wait(10) or second.wait(10), "no read started"
            assert first.wait(5) and second.wait(5), "a read waited for another read"
        finally:
            release.set()
            _joined(*readers)


def test_a_write_waits_for_reads_and_a_read_after_it_waits_for_the_write(actions) -> None:  # noqa: ANN001
    """Postgres queues a shared request behind a waiting exclusive one, so a
    stream of reads cannot keep a write waiting."""

    service, context, _ = actions
    owner = context.owner_id
    order: list[str] = []
    inside, release = threading.Event(), threading.Event()

    def write() -> None:
        with transaction(service.authority, context, "prepare"):
            order.append("write")
            sleep(0.2)
            order.append("write ends")

    def read() -> None:
        with reading(service.authority, context):
            order.append("read")

    with request_authority():
        service.record_context(context)
        first = _started(_held_read(service, context, inside, release))
        try:
            assert inside.wait(10)
            writer = _started(write)
            _until(lambda: _waiting_for_owner_lock(owner) == 1, "the write never waited")
            later = _started(read)
            _until(lambda: _waiting_for_owner_lock(owner) == 2, "the later read never waited")
            sleep(SETTLE_SECONDS)
            assert order == []
        finally:
            release.set()
        _joined(first, writer, later)
    assert order == ["write", "write ends", "read"]


def test_a_write_waits_for_a_write_in_flight(actions) -> None:  # noqa: ANN001
    service, context, _ = actions
    order: list[str] = []
    inside, release = threading.Event(), threading.Event()

    def first() -> None:
        with transaction(service.authority, context, "prepare"):
            inside.set()
            order.append("first")
            assert release.wait(30)
            order.append("first ends")

    def second() -> None:
        with transaction(service.authority, context, "prepare"):
            order.append("second")

    holder = _started(first)
    try:
        assert inside.wait(10)
        waiter = _started(second)
        _until(lambda: _waiting_for_owner_lock(context.owner_id) == 1, "no wait")
        sleep(SETTLE_SECONDS)
        assert order == ["first"]
    finally:
        release.set()
    _joined(holder, waiter)
    assert order == ["first", "first ends", "second"]


def _draft_state(tx_rows: Callable[..., list[dict[str, Any]]], draft) -> tuple[int, int]:  # noqa: ANN001
    """The draft's version and its newest revision, read one after the other."""

    [event] = tx_rows(
        "select version from public.financial_import_events where id=%s", (draft,)
    )
    sleep(0.3)
    [revision] = tx_rows(
        "select max(version) as version from public.business_draft_revisions"
        " where draft_id=%s",
        (draft,),
    )
    return event["version"], revision["version"]


def _committed_state(draft) -> tuple[int, int]:  # noqa: ANN001
    with Connection.connect(shared.DSN) as db:
        return db.execute(
            "select (select version from public.financial_import_events where id=%s),"
            " (select max(version) from public.business_draft_revisions where draft_id=%s)",
            (draft, draft),
        ).fetchone()


def test_a_read_sees_a_write_whole_or_not_at_all(actions) -> None:  # noqa: ANN001
    """A review lands while a read is between its two statements: the read
    sees the draft as it was, never its new version with its old history."""

    service, context, _ = actions
    draft, version = actions_support.create(service, context)
    before = _committed_state(draft)
    seen: list[tuple[int, int]] = []
    between = threading.Event()
    outcome: list[str] = []

    def read() -> None:
        with reading(service.authority, context) as tx:

            def rows(statement: str, params: tuple) -> list[dict[str, Any]]:
                found = tx.rows(statement, params)
                between.set()
                return found

            seen.append(_draft_state(rows, draft))

    def write() -> None:
        request = ReviewDraft(
            version=version,
            facts=BusinessFactPatch(counterparty={"state": "known", "value": "Ferretería"}),
        )
        outcome.append(service.review(context, draft, request, "review-while-read").outcome)

    with request_authority():
        service.record_context(context)
        reader = _started(read)
        assert between.wait(10)
        writer = _started(write)
        _joined(reader, writer)
    assert outcome == ["applied"]
    assert seen == [before]
    assert _committed_state(draft) != before


class Slow:
    """Marks when the slow step starts and holds it ``SLOW_SECONDS``."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.left = threading.Event()

    async def hold(self) -> None:
        self.entered.set()
        await asyncio.sleep(SLOW_SECONDS)
        self.left.set()

    def hold_here(self) -> None:
        self.entered.set()
        threading.Event().wait(SLOW_SECONDS)
        self.left.set()


class SlowProvider(ReceiptStub):
    def __init__(self, slow: Slow) -> None:
        super().__init__()
        self.slow = slow

    async def extract(self, *, before_request=None, **kwargs: Any):  # noqa: ANN001, ANN201
        if before_request is not None:
            await before_request()
        await self.slow.hold()
        return await super().extract(**kwargs)


class SlowStorage:
    """The source bucket, with its first object read held."""

    def __init__(self, objects: Any, slow: Slow) -> None:
        self._objects = objects
        self.slow = slow

    def get(self, path: str) -> bytes | None:
        if not self.slow.entered.is_set():
            self.slow.hold_here()
        return self._objects.get(path)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._objects, name)


def _owner_lock_free(owner_id: str) -> bool:
    with Connection.connect(shared.DSN) as db, db.transaction():
        return db.execute(
            "select pg_try_advisory_xact_lock(hashtextextended(%s, 0))",
            (f"financial_import:{owner_id}",),
        ).fetchone()[0]


def _timed(web, method: str, path: str, **kwargs: Any) -> float:  # noqa: ANN001
    started = perf_counter()
    answer = web.client.request(method, f"{API}{path}", **kwargs)
    assert answer.status_code == 200, answer.text
    return perf_counter() - started


def _review_request(web, receipt_id: str) -> dict[str, Any]:  # noqa: ANN001
    draft = _receipt(web, receipt_id)["draft_id"]
    found = web.client.get(
        f"{API}/business/drafts/{draft}/dossier", headers=web.alice.headers
    )
    assert found.status_code == 200, found.text
    return {
        "json": {
            "version": found.json()["version"],
            "facts": {"counterparty": {"state": "known", "value": "REVISADA"}},
        },
        "headers": {**web.alice.headers, "Idempotency-Key": str(uuid4())},
        "path": f"/business/drafts/{draft}/review",
    }


def _read_ledger(receipt_id: str) -> int:
    with Connection.connect(shared.DSN) as db:
        return db.execute(
            "select count(*) from public.business_action_receipts"
            " where command->'binding'->>'connection_id'=%s",
            (receipt_id,),
        ).fetchone()[0]


@needs_auth
@pytest.mark.parametrize("step", ["provider", "storage"])
def test_a_read_at_a_slow_step_leaves_the_business_open(
    web, monkeypatch: pytest.MonkeyPatch, step: str  # noqa: ANN001
) -> None:
    """While the worker waits on the provider or on storage, it holds no
    owner lock: the Bandeja, a record open and an owner's edit answer at
    once, and the read still lands exactly once."""

    assert _reading(web, True).status_code == 200
    opened = _upload(web, RECEIPT + b"\x31")
    assert opened.status_code == 200, opened.text
    opened_id = opened.json()["id"]
    edit = _review_request(web, opened_id)
    leave_reads_waiting(monkeypatch)
    queued = _upload(web, RECEIPT + b"\x32")
    assert queued.status_code == 200, queued.text
    queued_id = queued.json()["id"]

    slow = Slow()
    provider = SlowProvider(slow) if step == "provider" else ReceiptStub()
    objects = web.documents.store.objects
    if step == "storage":
        objects = SlowStorage(objects, slow)
    outcome: list[str | None] = []
    with ConnectionPool(shared.DSN, min_size=0, max_size=2) as own:
        graph = postgres_documents_service(own, objects, provider)
        worker = threading.Thread(
            target=lambda: outcome.append(
                asyncio.run(read_receipt(graph, web.alice.id, queued_id))
            )
        )
        worker.start()
        assert slow.entered.wait(30), "the read never reached its slow step"
        free = _owner_lock_free(web.alice.id)
        owner = {"headers": web.alice.headers}
        listed = _timed(web, "GET", "/business/receipts", params={"view": "inbox"}, **owner)
        record = _timed(web, "GET", f"/business/receipts/{opened_id}", **owner)
        edited = _timed(web, "PATCH", edit.pop("path"), **edit)
        still_slow = not slow.left.is_set()
        worker.join(60)

    assert still_slow, "the slow step ended before the requests were timed"
    assert free, f"the read holds the Business lock at its slow {step} step"
    assert listed < ANSWERS_WITHIN, f"the Bandeja waited {listed:.1f}s for the read"
    assert record < ANSWERS_WITHIN, f"the record open waited {record:.1f}s for the read"
    assert edited < ANSWERS_WITHIN, f"the owner's edit waited {edited:.1f}s for the read"
    assert outcome == ["prepared"]
    assert provider.calls == [queued_id]
    assert _receipt(web, queued_id)["draft_id"] is not None
    assert _read_ledger(queued_id) == 1
