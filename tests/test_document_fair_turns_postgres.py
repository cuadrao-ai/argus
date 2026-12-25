"""Fair turns on both stores, using their real capture, queue and pull paths."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from argus.domain.ingestion.connections import InMemoryConnectionRepository
from argus.domain.ingestion.connections_postgres import PostgresConnectionRepository
from argus.domain.ingestion.documents.models import DocumentDraft, PreparationJob
from argus.domain.ingestion.documents.objects import InMemorySourceObjects
from argus.domain.ingestion.documents.store import InMemoryDocumentStore
from argus.domain.ingestion.documents.store_postgres import PostgresDocumentStore
from argus.domain.owner_scope import PERSONAL
from psycopg_pool import ConnectionPool

from tests import test_financial_accounts_postgres as shared

NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)


class Queue:
    def __init__(self, repo, store, people: list[str], pool=None):
        self.repo, self.store, self.people, self.pool = repo, store, people, pool
        self.drafts: dict[str, tuple[str, DocumentDraft]] = {}
        self.now = NOW

    def add(self, person: str, *, asked_at=None, not_before=None, **options) -> str:
        from hashlib import sha256

        token = str(uuid4())
        content = f"%PDF-{token}".encode()
        row = self.repo.create(
            user_id=person,
            source="statement",
            external_ref=token,
            label=None,
            now=self.now,
            scope=PERSONAL,
        )
        draft = DocumentDraft(
            connection_id=row.id,
            filename="receipt.pdf",
            media_type="application/pdf",
            sha256=sha256(content).hexdigest(),
            size_bytes=len(content),
            consent=True,
            status="queued",
            created_at=self.now,
            updated_at=self.now,
        )
        assert self.store.capture(user_id=person, draft=draft, content=content, **options)
        assert self.store.advance(
            user_id=person,
            connection_id=row.id,
            now=self.now,
            expected_attempt_id=None,
            job=PreparationJob(
                attempt=1,
                attempt_id=token,
                draft_version=draft.version,
                asked_at=asked_at or self.now,
                not_before=not_before,
            ),
        )
        self.drafts[row.id] = person, draft
        self.now += timedelta(seconds=1)
        return row.id

    def pull(self, cap: int) -> str | None:
        taken = self.store.pull(now=self.now, cap=cap)
        return taken[0] if taken else None

    def finish(self, connection: str) -> None:
        person, draft = self.drafts[connection]
        assert self.store.update(
            user_id=person,
            draft=draft.model_copy(
                update={"status": "review_ready", "version": draft.version + 1}
            ),
            expected_version=draft.version,
        )


@pytest.fixture(params=["memory", "postgres"])
def queue(request) -> Iterator[Queue]:
    objects = InMemorySourceObjects()
    if request.param == "memory":
        repo = InMemoryConnectionRepository()
        yield Queue(repo, InMemoryDocumentStore(repo, objects), [str(uuid4()) for _ in range(7)])
        return
    if not shared.DSN:
        pytest.skip("ARGUS_DISPOSABLE_DATABASE_URL is not configured")
    from tests.test_document_worker_postgres import clear_waiting_queue

    with ConnectionPool(shared.DSN, min_size=1, max_size=2) as pool:
        clear_waiting_queue(pool)
        with pool.connection() as db:
            people = shared._create_users(db, *((f"fair{i}", False) for i in range(7)))
        try:
            yield Queue(
                PostgresConnectionRepository(pool), PostgresDocumentStore(pool, objects),
                list(people.values()), pool,
            )
        finally:
            with pool.connection() as db:
                shared._delete_users(db, people)


def test_one_slot_rotates_and_keeps_each_person_in_order(queue: Queue) -> None:
    a, b = queue.people[:2]
    a1, a2, a3 = [queue.add(a) for _ in range(3)]
    b1, b2 = [queue.add(b) for _ in range(2)]
    for expected in (a1, b1, a2, b2, a3):
        assert queue.pull(1) == expected
        assert queue.pull(1) is None
        queue.finish(expected)


def test_seven_people_get_turns_before_one_gets_two(queue: Queue) -> None:
    a = queue.people[0]
    a1, a2 = [queue.add(a) for _ in range(2)]
    first = [a1, *(queue.add(p) for p in queue.people[1:])]
    assert [queue.pull(6) for _ in range(6)] == first[:6]
    assert queue.pull(6) is None
    queue.finish(first[0])
    # Both A and the seventh person have no active read, but A just had a turn.
    assert queue.pull(6) == first[6]
    queue.finish(first[1])
    assert queue.pull(6) == a2


def test_a_single_person_fills_every_slot_in_creation_order(queue: Queue) -> None:
    person = queue.people[0]
    first = [queue.add(person, asked_at=NOW + timedelta(minutes=5))]
    first += [queue.add(person) for _ in range(6)]
    assert [queue.pull(6) for _ in range(6)] == first[:6]
    assert queue.pull(6) is None
    queue.finish(first[0])
    assert queue.pull(6) == first[-1]


def test_a_retry_keeps_its_turn_and_a_delayed_head_is_not_ready(queue: Queue) -> None:
    a, b = queue.people[:2]
    delayed = queue.add(a, not_before=NOW + timedelta(minutes=5))
    a1 = queue.add(a)
    b1 = queue.add(b)
    assert queue.pull(1) == a1
    current = queue.store.job(user_id=a, connection_id=a1)
    assert queue.store.advance(
        user_id=a,
        connection_id=a1,
        now=queue.now,
        expected_attempt_id=current.attempt_id,
        job=current.model_copy(update={"attempt": 2, "attempt_id": str(uuid4()), "dispatched_at": None}),
    )
    assert queue.pull(1) == b1
    queue.finish(b1)
    assert queue.pull(1) == a1
    queue.finish(a1)
    assert queue.pull(1) is None
    queue.now = NOW + timedelta(minutes=5)
    assert queue.pull(1) == delayed


def test_capture_replay_does_not_change_the_person(queue: Queue) -> None:
    a, b, custodian = queue.people[:3]
    a1 = queue.add(custodian, read_person_id=a)
    a2 = queue.add(custodian, read_person_id=a)
    b1 = queue.add(custodian, read_person_id=b)
    person, draft = queue.drafts[a2]
    assert queue.store.capture(
        user_id=person,
        draft=draft,
        content=queue.store.source(user_id=person, connection_id=a2),
        read_person_id=b,
    )
    assert queue.pull(2) == a1
    assert queue.pull(2) == b1
    assert queue.pull(2) is None
    queue.finish(a1)
    queue.finish(b1)
    assert queue.pull(2) == a2


def test_a_locked_head_cannot_hide_other_ready_files(queue: Queue) -> None:
    if queue.pool is None:
        pytest.skip("Postgres row locks")
    from concurrent.futures import ThreadPoolExecutor

    a = queue.people[0]
    head, second = [queue.add(a) for _ in range(2)]
    with ThreadPoolExecutor(1) as worker:
        with queue.pool.connection() as lock:
            lock.execute(
                "select 1 from public.financial_document_extractions where connection_id=%s for update",
                (head,),
            )
            assert worker.submit(queue.pull, 1).result(5) == second
    queue.finish(second)
    assert queue.pull(1) == head


def test_an_erased_person_does_not_block_other_turns_and_leaves_no_identity(
    queue: Queue,
) -> None:
    if queue.pool is None:
        pytest.skip("Postgres foreign keys")
    from concurrent.futures import ThreadPoolExecutor

    sender, custodian, other = queue.people[:3]
    first = queue.add(custodian, read_person_id=sender)
    assert queue.pull(1) == first
    queue.finish(first)
    retained = queue.add(custodian, read_person_id=sender)
    waiting = queue.add(other)
    with ThreadPoolExecutor(1) as worker:
        with queue.pool.connection() as deleting:
            deleting.execute("delete from auth.users where id=%s", (sender,))
            # Auth deletion holds the sender and retained rows until commit.
            assert worker.submit(queue.pull, 1).result(5) == waiting
    with queue.pool.connection() as db:
        assert db.execute(
            "select read_person_id from public.financial_document_extractions where connection_id=%s",
            (retained,),
        ).fetchone() == (None,)
        assert db.execute(
            "select count(*) from argus_private.document_read_turns where person_id=%s",
            (sender,),
        ).fetchone() == (0,)
    queue.finish(waiting)
    assert queue.pull(1) == retained


def test_a_heads_request_and_retry_due_time_decide_a_tie(queue: Queue) -> None:
    a, b = queue.people[:2]
    a1 = queue.add(a, not_before=NOW + timedelta(seconds=3))
    b1 = queue.add(b)
    a2 = queue.add(a)
    queue.now = NOW + timedelta(seconds=4)
    assert queue.pull(1) == b1
    queue.finish(b1)
    # A's older receipt comes before its second even though that second
    # request was ready earlier.
    assert queue.pull(1) == a1
    queue.finish(a1)
    assert queue.pull(1) == a2


def test_a_person_shares_one_turn_across_custodians_including_live_leases(
    queue: Queue,
) -> None:
    a, b, first_owner, second_owner = queue.people[:4]
    active = queue.add(first_owner, read_person_id=a)
    same_person = queue.add(second_owner, read_person_id=a)
    other_person = queue.add(first_owner, read_person_id=b)
    assert queue.repo.lease(connection_id=active, holder="active-reader", now=queue.now)
    assert queue.pull(2) == other_person
    assert queue.pull(2) is None
    queue.finish(other_person)
    assert queue.pull(2) == same_person


def test_real_account_delete_erases_turn_without_losing_retained_receipts(queue: Queue) -> None:
    import os

    if queue.pool is None or not all(
        os.getenv(key) for key in (
            "ARGUS_LOCAL_SUPABASE_URL",
            "ARGUS_LOCAL_SUPABASE_ANON_KEY",
            "ARGUS_LOCAL_SUPABASE_SERVICE_ROLE_KEY",
        )
    ):
        pytest.skip("Disposable PostgreSQL and local Auth required")

    from argus.domain.account_deletion.auth_admin import SupabaseAuthAdmin
    from argus.domain.account_deletion.connections import DeletionConnections
    from argus.domain.account_deletion.service import AccountDeletionService
    from argus.observability.analytics_deletion import RecordingAnalyticsDeletion

    from tests.local_supabase_support import local_supabase_gateway

    gateway = local_supabase_gateway()
    token = uuid4().hex
    created = gateway.client.auth.admin.create_user(
        {"email": f"fair-{token}@example.test", "password": token, "email_confirm": True}
    )
    assert created.user is not None
    sender = str(created.user.id)
    admin = SupabaseAuthAdmin(gateway.client)
    custodian, other = queue.people[:2]
    try:
        gateway.get_or_create_profile_for_auth_user(created.user.model_dump(mode="json"))
        first = queue.add(custodian, read_person_id=sender)
        assert queue.pull(1) == first
        queue.finish(first)
        retained = queue.add(custodian, read_person_id=sender)
        waiting = queue.add(other)
        original = queue.store.source(user_id=custodian, connection_id=retained)
        service = AccountDeletionService(
            connections=DeletionConnections(queue.pool),
            auth_admin=admin,
            revoker=None,
            analytics=RecordingAnalyticsDeletion(),
            allow_fake_analytics=True,
            source_objects=queue.store.objects,
        )
        assert service.delete_account(user_id=sender).status == "done"
        assert not admin.user_exists(sender)
        with queue.pool.connection() as db:
            assert db.execute(
                "select read_person_id from public.financial_document_extractions where connection_id=%s",
                (retained,),
            ).fetchone() == (None,)
            assert db.execute(
                "select count(*) from argus_private.document_read_turns where person_id=%s",
                (sender,),
            ).fetchone() == (0,)
        assert queue.store.source(user_id=custodian, connection_id=retained) == original
        assert queue.pull(1) == retained
        queue.finish(retained)
        assert queue.pull(1) == waiting
    finally:
        admin.delete_user(sender)
