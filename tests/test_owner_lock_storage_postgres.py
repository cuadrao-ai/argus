"""The watch of ``tests/owner_lock_storage.py`` reports a function that holds
an owner lock or a stored-object lock across a storage call, and nothing
else. Only a disposable local database may run these."""

from __future__ import annotations

import threading
from uuid import uuid4

import psycopg_pool
import pytest
from argus.domain.ingestion.documents.objects import InMemorySourceObjects
from argus.domain.profile_images.objects import InMemoryProfileImageObjects

from tests import owner_lock_storage
from tests import test_financial_accounts_postgres as shared
from tests.owner_lock_storage import OWNER, SOURCES

pytestmark = pytest.mark.skipif(not shared.DSN, reason="no disposable database")

#: A file the watch takes for the application's.
NEW = "src/argus/domain/business/new.py"
LOCK = "select pg_advisory_xact_lock(hashtextextended(%s,0))"
APPLICATION = f'''
LOCK = "{LOCK}"


def save(pool, read, key):
    with pool.connection() as db, db.transaction():
        db.execute(LOCK, (key,))
        read()


def save_through_a_helper(pool, read, key):
    with pool.connection() as db, db.transaction():
        _take(db, key)
        _read(read)


def _take(db, key):
    db.execute(LOCK, (key,))


def _read(read):
    read()


def save_then_read(pool, read, key):
    with pool.connection() as db:
        with db.transaction():
            db.execute(LOCK, (key,))
        read()


def read_only(pool, read, key):
    with pool.connection() as db, db.transaction():
        db.execute("select %s", (key,))
        read()


def hold(pool, key, held, done):
    with pool.connection() as db, db.transaction():
        db.execute(LOCK, (key,))
        held.set()
        done.wait(10)
'''


@pytest.fixture
def application() -> dict:
    scope: dict = {}
    exec(compile(APPLICATION, str(owner_lock_storage.ROOT / NEW), "exec"), scope)
    return scope


@pytest.fixture
def pool():
    pool = psycopg_pool.ConnectionPool(shared.DSN, min_size=0, max_size=2, open=True)
    try:
        yield pool
    finally:
        pool.close()


@pytest.fixture
def reported(storage_watch):
    """What the watch reports during the test. The test answers for it, so
    none of it fails the test afterwards."""

    seen = len(storage_watch.unnamed)
    yield lambda: storage_watch.unnamed[seen:]
    del storage_watch.unnamed[seen:]


KEYS = [(OWNER, "the owner lock"), (SOURCES, "the stored-object lock")]


@pytest.mark.parametrize(("key", "lock"), KEYS, ids=["owner", "sources"])
@pytest.mark.parametrize(
    ("save", "caller", "store", "call"),
    [
        ("save", "save", InMemorySourceObjects, "get"),
        ("save", "save", InMemorySourceObjects, "exists"),
        ("save", "save", InMemoryProfileImageObjects, "files"),
        ("save_through_a_helper", "_read", InMemorySourceObjects, "get"),
    ],
)
def test_a_function_that_holds_a_lock_across_a_storage_call_is_reported(
    application,
    pool,
    reported,
    key: str,
    lock: str,
    save: str,
    caller: str,
    store: type,
    call: str,
) -> None:
    read = getattr(store(), call)
    application[save](pool, lambda: read("a/path/"), key + str(uuid4()))
    assert reported() == [
        f"{NEW}::{save} holds {lock} while {NEW}::{caller} calls storage"
    ]


@pytest.mark.parametrize(("key", "lock"), KEYS, ids=["owner", "sources"])
def test_a_function_the_table_names_is_not_reported(
    application, pool, reported, monkeypatch: pytest.MonkeyPatch, key: str, lock: str
) -> None:
    monkeypatch.setitem(
        owner_lock_storage.HOLDERS, f"{NEW}::save", (frozenset({key}), "a test")
    )
    application["save"](pool, lambda: InMemorySourceObjects().get("a/path"), key + str(uuid4()))
    assert reported() == []


@pytest.mark.parametrize("save", ["save_then_read", "read_only"])
def test_a_storage_call_under_no_lock_is_not_reported(
    application, pool, reported, save: str
) -> None:
    application[save](pool, lambda: InMemorySourceObjects().get("a/path"), OWNER + str(uuid4()))
    assert reported() == []


def test_a_lock_that_a_test_holds_is_not_the_applications(application, pool, reported) -> None:
    with pool.connection() as db, db.transaction():
        db.execute(LOCK, (OWNER + str(uuid4()),))
        application["_read"](lambda: InMemorySourceObjects().get("a/path"))
    assert reported() == []


def test_a_lock_that_another_thread_holds_is_not_this_threads(
    application, pool, reported
) -> None:
    held, done = threading.Event(), threading.Event()
    holder = threading.Thread(
        target=application["hold"], args=(pool, OWNER + str(uuid4()), held, done)
    )
    holder.start()
    try:
        assert held.wait(10)
        application["_read"](lambda: InMemorySourceObjects().get("a/path"))
    finally:
        done.set()
        holder.join(10)
    assert reported() == []
