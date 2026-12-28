"""Real PostgreSQL: a purge and a custody move refresh search once for the whole
Business. The locks they hold do not grow with its records, and the index ends
equal to its owners, also when someone else writes at the same time."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from uuid import uuid4

import psycopg
import pytest
from argus.domain.business import search_index
from argus.domain.business.custody_graph import PostgresBusinessCustodyGraph
from argus.domain.business.purge import PostgresBusinessPurge

from tests import test_business_account_deletion_postgres as deletion
from tests import test_business_custody_graph_postgres as graph
from tests import test_business_purge_postgres as purge

users = graph.users
actions = graph.actions
prepared = graph.prepared
custody = graph.custody
cleanup_purge_receipt = purge.cleanup_purge_receipt

pytestmark = [graph.pytestmark, pytest.mark.owner_acts]

RECORDS = 40


class OneConnection:
    """A job's pool: one open connection that keeps the locks each statement left."""

    def __init__(self, db: psycopg.Connection) -> None:
        self.db, self.held = db, 0

    @contextmanager
    def connection(self):  # noqa: ANN201
        yield self

    def transaction(self):  # noqa: ANN201
        return self.db.transaction()

    def execute(self, query, params=None):  # noqa: ANN001, ANN201
        done = self.db.execute(query, params)
        [held] = self.db.execute(
            "select count(*) from pg_locks"
            " where pid=pg_backend_pid() and locktype='advisory'"
        ).fetchone()
        self.held = max(self.held, held)
        return done


@pytest.fixture
def world(custody):  # noqa: ANN001, ANN201
    """The Business with many accounts, each with an expense, and many uploads."""

    ids = {"old": custody["old"], "space": custody["space"], "cid": custody["cid"]}
    with custody["pool"].connection() as db:
        db.execute("set constraints financial_activity_current_revision_fk deferred")
        db.execute(
            "create temp table added on commit drop as select n,gen_random_uuid() account,"
            " gen_random_uuid() record,gen_random_uuid() activity,gen_random_uuid() upload"
            f" from generate_series(1,{RECORDS}) n"
        )
        for statement in (
            "insert into public.financial_accounts(id,user_id,owner_space_id,type,currency,nickname)"
            " select account,%(old)s,%(space)s,'cash','DOP','Caja '||n from added",
            "insert into public.financial_records(id,user_id,account_id,record_kind)"
            " select record,%(old)s,account,'expense' from added",
            "insert into public.financial_record_revisions"
            "(record_id,user_id,revision,amount_minor,as_of,as_of_zone,details)"
            " select record,%(old)s,1,100*n,now(),'America/Santo_Domingo',"
            "  jsonb_build_object('note','Compra '||n) from added",
            "insert into public.financial_activity_groups(id,user_id,kind,current_revision)"
            " select activity,%(old)s,'expense',1 from added",
            "insert into public.financial_activity_revisions(activity_id,user_id,revision)"
            " select activity,%(old)s,1 from added",
            "insert into public.financial_activity_memberships"
            "(activity_id,user_id,activity_revision,record_id,record_revision,record_owner_id,role)"
            " select activity,%(old)s,1,record,1,%(old)s,'single' from added",
            "insert into public.financial_source_connections"
            "(id,user_id,source,external_ref,status,owner_space_id)"
            " select upload,%(old)s,'statement','factura-'||upload,'active',%(space)s from added",
            "insert into public.financial_document_extractions(connection_id,user_id,source_bytes,draft)"
            " select a.upload,%(old)s,'x',jsonb_build_object('filename','factura '||a.n||'.png',"
            "  'sha256',encode(sha256('x'),'hex')) from added a",
        ):
            assert db.execute(statement, ids).rowcount == RECORDS
        assert search_index.drift(db) == 0
    return custody


def _move(w, pool) -> None:  # noqa: ANN001
    assert PostgresBusinessCustodyGraph(pool).detach(**w["args"]).moved


def _purge(w, pool) -> None:  # noqa: ANN001
    PostgresBusinessPurge(pool, w["objects"], graph.FakeAuth()).purge(space_id=w["space"])


def _ready(w, job, monkeypatch) -> None:  # noqa: ANN001
    if job is _move:
        w["args"] = graph._closed_args(w)
        return
    deletion.close(w)
    purge.expiry(w)
    purge.remover(w, monkeypatch)


def _searchable(db, space: str) -> dict[str, int]:  # noqa: ANN001
    return dict(
        db.execute(
            "select kind,count(*) from public.business_search_index where space_id=%s group by 1",
            (space,),
        ).fetchall()
    )


@pytest.mark.parametrize("job", [_move, _purge])
def test_the_locks_of_a_whole_business_job_do_not_grow_with_its_records(  # noqa: ANN001
    world, job, monkeypatch
) -> None:
    w = world
    with w["pool"].connection() as db:
        before = _searchable(db, w["space"])
    assert before == {
        "accounts": RECORDS + 3,
        "documents": RECORDS,
        "expenses": RECORDS + 3,
        "email_deliveries": 1,
    }
    _ready(w, job, monkeypatch)
    with psycopg.connect(graph.DSN) as db:
        pool = OneConnection(db)
        job(w, pool)
    assert pool.held < RECORDS
    with w["pool"].connection() as db:
        assert search_index.drift(db) == 0
        del before["email_deliveries"]
        # The move removes the email, so its file is a document again.
        moved = before | {"documents": RECORDS + 1}
        assert _searchable(db, w["space"]) == (moved if job is _move else {})


def _waits(watcher, pid: int) -> None:  # noqa: ANN001
    """Return once this connection waits for a lock."""

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if watcher.execute(
            "select 1 from pg_stat_activity where pid=%s and wait_event_type='Lock'", (pid,)
        ).fetchone():
            return
        time.sleep(0.02)
    raise AssertionError("no wait for a lock")


@contextmanager
def _meanwhile(run):  # noqa: ANN001, ANN202
    """Run this beside the body, and raise what it raised."""

    failed: list[BaseException] = []

    def guarded() -> None:
        try:
            run()
        except BaseException as error:  # noqa: BLE001
            failed.append(error)

    thread = threading.Thread(target=guarded)
    thread.start()
    try:
        yield
    finally:
        thread.join(timeout=30)
    assert not thread.is_alive()
    if failed:
        raise failed[0]


def _second_file(w) -> str:  # noqa: ANN001
    """Give the Business's receipt a second file, and return that file's draft."""

    with w["pool"].connection() as db:
        [parent] = db.execute(
            "select l.draft_id from public.business_draft_sources l"
            " join public.business_sources s on s.id=l.source_id where s.connection_id=%s",
            (w["cid"],),
        ).fetchone()
        [child] = db.execute(
            "select id from public.financial_import_events where owner_space_id=%s and id<>%s",
            (w["space"], parent),
        ).fetchone()
        # The email that holds the upload would keep the family out of search.
        db.execute(
            "delete from public.business_email_deliveries where space_id=%s", (w["space"],)
        )
        db.execute(
            "insert into public.business_receipt_documents values (%s,%s,1,%s)",
            (w["space"], parent, child),
        )
        assert _searchable(db, w["space"])["documents"] == RECORDS + 2
    return child


def test_a_move_keeps_both_files_of_a_receipt_searchable(world) -> None:  # noqa: ANN001
    w = world
    _second_file(w)
    w["args"] = graph._closed_args(w)
    _move(w, w["pool"])
    with w["pool"].connection() as db:
        assert search_index.drift(db) == 0
        assert _searchable(db, w["space"])["documents"] == RECORDS + 2


def test_a_move_reads_what_a_writer_before_it_left(world) -> None:  # noqa: ANN001
    """The writer changes a row that the move does not lock itself."""

    w = world
    child = _second_file(w)
    args = graph._closed_args(w)
    with (
        psycopg.connect(graph.DSN) as writer,
        psycopg.connect(graph.DSN) as mover,
        psycopg.connect(graph.DSN, autocommit=True) as watcher,
    ):
        writer.execute(
            "delete from public.business_receipt_documents where child_draft_id=%s", (child,)
        )
        graph_of = PostgresBusinessCustodyGraph(OneConnection(mover))

        def move() -> None:
            assert graph_of.detach(**args).moved

        with _meanwhile(move):
            _waits(watcher, mover.info.backend_pid)
            writer.commit()
        assert search_index.drift(watcher) == 0
        assert _searchable(watcher, w["space"])["documents"] == RECORDS + 1


def test_a_writer_after_a_move_keeps_its_change(world) -> None:  # noqa: ANN001
    w = world
    args = graph._closed_args(w)
    name = f"Caja {uuid4()}"
    with (
        psycopg.connect(graph.DSN) as mover,
        psycopg.connect(graph.DSN) as writer,
        psycopg.connect(graph.DSN, autocommit=True) as watcher,
    ):
        [account] = watcher.execute(
            "select id from public.financial_accounts where owner_space_id=%s limit 1",
            (w["space"],),
        ).fetchone()
        # An open transaction around the move holds back its commit.
        mover.execute("select 1")
        assert PostgresBusinessCustodyGraph(OneConnection(mover)).detach(**args).moved

        def rename() -> None:
            writer.execute(
                "update public.financial_accounts set nickname=%s where id=%s",
                (name, account),
            )
            writer.commit()

        with _meanwhile(rename):
            _waits(watcher, writer.info.backend_pid)
            mover.commit()
        assert search_index.drift(watcher) == 0
        [folded] = watcher.execute(
            "select folded from public.business_search_index where record_id=%s", (account,)
        ).fetchone()
        assert name.lower() in folded
