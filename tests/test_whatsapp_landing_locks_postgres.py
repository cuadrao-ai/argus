"""A landing copies its file's bytes before it locks. While storage copies,
the worker holds no owner lock, no source lock and no connection. A file that
is deleted around that copy stays deleted and leaves no bytes behind. Only a
disposable local database may run these."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager
from typing import Any
from uuid import UUID, uuid4

import pytest
from argus.domain.business.actions.document_deletion import change_document
from argus.domain.business.actions.document_purge import erase
from argus.domain.business.contracts.actions import Applied, Refused
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.deletion import DocumentCommand
from argus.domain.ingestion.whatsapp import landing
from argus.domain.ingestion.whatsapp.held import PostgresHeldFiles
from psycopg import Connection

from tests import test_account_deletion_postgres as deletion
from tests import test_financial_accounts_postgres as shared
from tests import test_whatsapp_landing_postgres as landings
from tests.business_reading_support import turn_reading

adopt, held = landings.adopt, landings.held
actions, users = landings.actions, landings.users
desk, sender, pool = landings.desk, landings.sender, landings.pool
lane = deletion.lane
reads_finish_inside_the_request = landings.reads_finish_inside_the_request
pytestmark = landings.pytestmark

#: A request that waited for the copy would wait until the test lets it go.
ANSWERS_WITHIN = 5.0
BEFORE, WRITING, WRITTEN = (
    "before the landing",
    "before the bytes are written",
    "once the bytes are written",
)


class Copy:
    """Storage's copy. The first one stops until the test lets it go, before
    its bytes are written or once they are. Every later one runs at once."""

    def __init__(self, objects: Any, *, written: bool) -> None:
        self.reached, self.go = threading.Event(), threading.Event()
        self._copy, self._written = objects.copy, written

    def __call__(self, source: str, destination: str) -> str:
        if self.reached.is_set():
            return self._copy(source, destination)
        done = self._copy(source, destination) if self._written else None
        self.reached.set()
        assert self.go.wait(60), "the test never let the copy go"
        return done or self._copy(source, destination)


@contextmanager
def landing_stopped_at_its_copy(
    sender, monkeypatch: pytest.MonkeyPatch, connection_id: str, *, written: bool = False  # noqa: ANN001
) -> Iterator[list[bool]]:
    """The worker's landing of one file runs beside the test and stops at its
    first copy until the block ends. Yields what it answers, once it has."""

    objects = sender.service.store.objects
    copy = Copy(objects, written=written)
    monkeypatch.setattr(objects, "copy", copy)
    answered: list[bool] = []
    worker = threading.Thread(
        target=lambda: answered.append(
            landing.land(sender.service, sender.owner, connection_id)
        )
    )
    worker.start()
    try:
        assert copy.reached.wait(30), "the landing never reached its copy"
        yield answered
    finally:
        copy.go.set()
        worker.join(90)
    assert not worker.is_alive(), "the landing never ended"


def _free(key: str) -> bool:
    """Whether nobody holds this advisory lock now."""

    with Connection.connect(shared.DSN) as db, db.transaction():
        return db.execute(
            "select pg_try_advisory_xact_lock(hashtextextended(%s,0))", (key,)
        ).fetchone()[0]


def _owned(sender) -> list[str]:  # noqa: ANN001
    """Every stored object under the Business owner."""

    return sorted(
        path
        for path in sender.service.store.objects.objects
        if f"/{sender.custodian}/" in path
    )


def _stored(sender, connection_id: str) -> tuple | None:  # noqa: ANN001
    """The Business file's row: its state, and whether it says its bytes are there."""

    with sender.pool.connection() as db:
        return db.execute(
            "select draft->>'status',(draft->>'source_available')::boolean"
            " from public.financial_document_extractions where connection_id=%s",
            (connection_id,),
        ).fetchone()


def _as_owner(sender, actions, connection_id: str, action: str):  # noqa: ANN001, ANN202
    """The Business owner's delete, restore or purge of one document."""

    service = actions[0]
    owner = service.resolve_actor(
        TrustedActor(
            actor_id=sender.custodian, actor_kind="member", space_id=sender.space
        )
    )
    return change_document(
        service,
        owner,
        DocumentCommand(action=action, document_id=UUID(connection_id)),
        str(uuid4()),
    )


def _purge(sender, actions, connection_id: str) -> None:  # noqa: ANN001
    """The owner's purge of a deleted document, and the erase that follows it."""

    done = _as_owner(sender, actions, connection_id, "purge_document")
    assert isinstance(done, Applied), done
    assert erase(sender.pool, sender.service.store.objects, UUID(sender.space)) == 0


def _reading(sender, enabled: bool) -> None:  # noqa: ANN001
    turn_reading(
        sender.service.business_receipt_consent, sender.space, sender.custodian, enabled
    )


def test_a_landing_at_its_copy_holds_no_lock_and_no_connection(sender, monkeypatch):
    """While storage copies a file's bytes, the worker holds no owner lock, no
    source lock and no connection. The sender's next assignment and an upload
    to the same Business answer at once, and the file still lands once."""

    row = landings.read_file(sender)
    next_file = adopt.capture(sender)
    result = landings.answer(sender, row)
    locks = [
        f"{lock}:{person}"
        for person in (sender.owner, sender.custodian)
        for lock in ("financial_import", "document_sources")
    ]
    with ThreadPoolExecutor(2) as others:
        with landing_stopped_at_its_copy(
            sender, monkeypatch, result.connection_id
        ) as landed:
            held_locks = [lock for lock in locks if not _free(lock)]
            assert not held_locks, f"the landing copies under {held_locks}"
            with ExitStack() as lent:
                for _ in range(sender.pool.max_size):
                    lent.enter_context(sender.pool.connection(timeout=ANSWERS_WITHIN))
            asked = [
                others.submit(landings.answer, sender, next_file),
                others.submit(
                    landings.upload_to_business, sender, b"%PDF-" + uuid4().bytes
                ),
            ]
            in_time, _ = wait(asked, timeout=ANSWERS_WITHIN)
            assert len(in_time) == 2, "a save of the same Business waited for the copy"
        assigned, uploaded = (work.result(timeout=60) for work in asked)

    assert landed == [True]
    assert (assigned.status, uploaded.status) == ("queued", "queued")
    draft, reading = landings.business_file(sender, result.connection_id)
    assert not reading and (draft.status, draft.source_available) == ("review_ready", True)
    assert landings.marker(sender, row) == ("assigned", True)
    assert landings.records(sender) == 1 and adopt.counts(sender) == (1, 0)
    assert sender.extractor.calls == 1


def test_a_file_that_is_landing_cannot_be_deleted_while_it_may_be_read(
    sender, actions, monkeypatch
):
    """A staged file shows as being read, so the delete is refused, as before."""

    row = landings.read_file(sender)
    result = landings.answer(sender, row)
    with landing_stopped_at_its_copy(sender, monkeypatch, result.connection_id) as landed:
        refused = _as_owner(sender, actions, result.connection_id, "delete_document")
    assert isinstance(refused, Refused) and refused.code == "business_document_reading"
    assert landed == [True]
    assert landings.business_file(sender, result.connection_id)[0].status == "review_ready"
    assert landings.records(sender) == 1


@pytest.mark.parametrize("purged", [False, True], ids=["deleted", "deleted for good"])
@pytest.mark.parametrize("when", [BEFORE, WRITING, WRITTEN])
def test_a_file_deleted_around_its_copy_stays_deleted_and_leaves_no_bytes(
    sender, actions, monkeypatch, when, purged
):
    """Reading is off, so the owner may delete the staged file. Whenever the
    delete or the purge falls, the landing writes nothing to the file, and
    after the purge no object of it is left under the Business owner."""

    row = landings.read_file(sender)
    result = landings.answer(sender, row)
    target = result.connection_id
    _reading(sender, False)

    def delete() -> None:
        done = _as_owner(sender, actions, target, "delete_document")
        assert isinstance(done, Applied), done
        if purged:
            _purge(sender, actions, target)

    if when == BEFORE:
        delete()
        assert landing.land(sender.service, sender.owner, target)
    else:
        with landing_stopped_at_its_copy(
            sender, monkeypatch, target, written=when == WRITTEN
        ) as landed:
            delete()
        assert landed == [True]

    assert landings.records(sender) == 0 and adopt.counts(sender) == (0, 1)
    assert landings.marker(sender, row) == ("assigned", True)
    if not purged:
        assert _stored(sender, target) == ("dismissed", False)
        _purge(sender, actions, target)
    assert _stored(sender, target) is None
    assert _owned(sender) == []
    assert landing.land(sender.service, sender.owner, target)
    assert _stored(sender, target) is None and _owned(sender) == []


@pytest.mark.parametrize("when", [BEFORE, WRITING, WRITTEN])
def test_a_sender_who_deletes_their_account_around_the_copy_leaves_nothing_of_theirs(
    sender, actions, lane, monkeypatch, when
):
    """The landing writes nothing for a sender who is gone. A copy that was
    already written is the Business file's own object, and goes with it."""

    row = landings.read_file(sender)
    result = landings.answer(sender, row)
    target = result.connection_id
    _reading(sender, False)
    objects = sender.service.store.objects
    accounts = deletion._service(lane, deletion.SqlAuthAdmin(), source_objects=objects)

    def delete() -> None:
        assert accounts.delete_account(user_id=sender.owner).status == "done"

    if when == BEFORE:
        delete()
        assert landing.land(sender.service, sender.owner, target)
    else:
        with landing_stopped_at_its_copy(
            sender, monkeypatch, target, written=when == WRITTEN
        ) as landed:
            delete()
        assert landed == [True]

    with sender.pool.connection() as db:
        for table in (
            "whatsapp_held_files",
            "financial_document_extractions",
            "financial_source_connections",
        ):
            assert db.execute(
                f"select count(*) from public.{table} where user_id=%s", (sender.owner,)
            ).fetchone() == (0,)
        named = db.execute(
            "select source_path,rebuilt_path from public.financial_document_extractions"
            " where connection_id=%s",
            (target,),
        ).fetchone()
    assert _stored(sender, target) == ("queued", False)
    assert landings.records(sender) == 0
    assert not [path for path in objects.objects if sender.owner in path]
    assert _owned(sender) == ([named[0]] if when == WRITTEN else [])

    assert isinstance(_as_owner(sender, actions, target, "delete_document"), Applied)
    _purge(sender, actions, target)
    assert _stored(sender, target) is None and _owned(sender) == []


def test_a_file_deleted_at_its_copy_and_restored_keeps_its_bytes(
    sender, actions, monkeypatch
):
    """A deleted file's row still names the copy, so the copy stays until the
    purge. A restore makes the landing owed again, and it finds the bytes."""

    content = b"%PDF-" + uuid4().bytes
    row = landings.read_file(sender, content)
    result = landings.answer(sender, row)
    target = result.connection_id
    _reading(sender, False)
    with landing_stopped_at_its_copy(sender, monkeypatch, target) as landed:
        assert isinstance(_as_owner(sender, actions, target, "delete_document"), Applied)
    assert landed == [True] and _stored(sender, target) == ("dismissed", False)
    assert len(_owned(sender)) == 1

    assert isinstance(_as_owner(sender, actions, target, "restore_document"), Applied)
    assert landings.marker(sender, row) == ("assigned", False)
    assert landing.land(sender.service, sender.owner, target)

    draft, reading = landings.business_file(sender, target)
    assert not reading
    assert (draft.status, draft.consent, draft.error_code, draft.source_available) == (
        "saved",
        False,
        None,
        True,
    )
    assert sender.service.store.download_source(
        user_id=sender.custodian, connection_id=target
    ) == (draft.media_type, content)
    assert landings.records(sender) == 0 and adopt.counts(sender) == (0, 1)


def test_a_worker_that_dies_between_the_copy_and_the_save_resumes_once(
    sender, monkeypatch
):
    row = landings.read_file(sender)
    result = landings.answer(sender, row)
    with monkeypatch.context() as patch:
        patch.setattr(PostgresHeldFiles, "landing", landings.killed)
        with pytest.raises(landings.WorkerKilled):
            landing.land(sender.service, sender.owner, result.connection_id)
    draft, reading = landings.business_file(sender, result.connection_id)
    assert reading and not draft.source_available
    assert landings.marker(sender, row) == ("assigned", False)
    assert len(_owned(sender)) == 1, "the copy the dead worker made is kept"
    assert landings.records(sender) == 0 and adopt.counts(sender) == (0, 1)

    assert landing.land(sender.service, sender.owner, result.connection_id)
    assert landings.business_file(sender, result.connection_id)[0].status == "review_ready"
    assert landings.records(sender) == 1 and adopt.counts(sender) == (1, 0)
    assert sender.extractor.calls == 1 and len(_owned(sender)) == 1


@pytest.mark.parametrize("written", [False, True], ids=[WRITING, WRITTEN])
def test_a_worker_that_copies_after_another_landed_the_file_erases_nothing(
    sender, monkeypatch, written
):
    content = b"%PDF-" + uuid4().bytes
    row = landings.read_file(sender, content)
    result = landings.answer(sender, row)
    with landing_stopped_at_its_copy(
        sender, monkeypatch, result.connection_id, written=written
    ) as late:
        first = landing.land(sender.service, sender.owner, result.connection_id)
    assert first and late == [True]

    draft, _ = landings.business_file(sender, result.connection_id)
    assert (draft.status, draft.source_available) == ("review_ready", True)
    assert sender.service.store.download_source(
        user_id=sender.custodian, connection_id=result.connection_id
    ) == (draft.media_type, content)
    assert landings.records(sender) == 1 and adopt.counts(sender) == (1, 0)
    assert sender.extractor.calls == 1


def test_a_held_copy_that_goes_while_its_bytes_are_copied_waits_one_pass(
    sender, monkeypatch
):
    """Storage answered for the objects the rows named. When the rows name
    other objects at the save, the landing writes nothing and tries again."""

    row = landings.read_file(sender)
    result = landings.answer(sender, row)
    with landing_stopped_at_its_copy(
        sender, monkeypatch, result.connection_id, written=True
    ) as landed:
        sender.service.hub.connections.disconnect(
            user_id=sender.owner, connection_id=row.connection_id, now=sender.now
        )
    assert landed == [False]
    assert _stored(sender, result.connection_id) == ("queued", False)
    assert landings.marker(sender, row) == ("assigned", False)

    assert landing.land(sender.service, sender.owner, result.connection_id)
    draft, reading = landings.business_file(sender, result.connection_id)
    assert not reading
    assert (draft.status, draft.error_code, draft.source_available) == (
        "saved",
        landing.LANDING_FAILED,
        True,
    )
    assert landings.marker(sender, row) == ("assigned", True)
    assert landings.records(sender) == 0
