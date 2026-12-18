"""Assigning a held WhatsApp file moves no bytes through the API and stays
inside its budget of database round trips and storage calls (#2952)."""

from collections import Counter
from datetime import timedelta
from uuid import uuid4

import pytest
from argus.domain.business.contracts.deletion import PURGE_AFTER
from argus.domain.ingestion.documents.objects import owner_prefix, source_path
from argus.domain.ingestion.documents.service import DocumentServiceError
from faker import Faker

from scripts.qa import whatsapp_assign_timings as timings
from tests import test_whatsapp_adopt_postgres as adopt
from tests import test_whatsapp_held_files_postgres as held
from tests.ingestion.whatsapp_link_support import prepare_phone_business
from tests.test_business_spaces_migration_postgres import owned_space

users, desk, actions, sender = adopt.users, adopt.desk, adopt.actions, adopt.sender
pool, distant = timings.pool, timings.distant
reads_finish_inside_the_request = adopt.reads_finish_inside_the_request
pytestmark = adopt.pytestmark

#: The most one assignment may cost. A lower count is welcome: lower its line.
#: Base, before #2952, for the same five files: 240, 240, 140, 255 and 250
#: round trips, with 3 to 6 downloads and 1 or 2 uploads each.
CEILINGS = {
    "read file, another owner's Business": {"db_round_trips": 108, "storage_copy": 1},
    "read file, sender's own Business": {"db_round_trips": 108, "storage_exists": 1},
    "unread file": {"db_round_trips": 51, "storage_copy": 1},
    "read photo with its rebuilt image": {"db_round_trips": 113, "storage_copy": 2},
    "read file sent twice (two held rows)": {"db_round_trips": 112, "storage_copy": 1},
}


class Watched:
    """The bucket, with each call's name and the bytes it moved kept."""

    def __init__(self, objects) -> None:  # noqa: ANN001
        self._objects, self.bucket = objects, objects.bucket
        self.forget()

    def forget(self) -> None:
        self.calls, self.moved = Counter(), 0

    def __getattr__(self, name: str):  # noqa: ANN204
        target = getattr(self._objects, name)

        def call(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
            self.calls[name] += 1
            result = target(*args, **kwargs)
            self.moved += sum(len(v) for v in (*args, result) if isinstance(v, bytes))
            return result

        return call


@pytest.fixture
def bucket(sender):  # noqa: ANN001, ANN201
    watched = Watched(sender.objects)
    sender.service.store.objects = watched
    return watched


def held_file(sender, *, read: bool = True):  # noqa: ANN001, ANN201
    """A file the sender holds; the bucket's calls so far are forgotten."""

    row = held.upload(sender, content=b"%PDF-1.4\n" + Faker().binary(length=2048))
    adopt.inbound(sender, row)
    if read:
        assert held.read(sender, row) == "prepared"
    sender.service.store.objects.forget()
    return row


def stored(sender, owner: str, row) -> bytes | None:  # noqa: ANN001
    digest = sender.service.store.draft(
        user_id=sender.owner, connection_id=row.connection_id
    ).sha256
    return sender.objects.objects.get(source_path(user_id=owner, sha256=digest))


def business_files(sender, owner: str) -> int:  # noqa: ANN001
    with sender.pool.connection() as db:
        return db.execute(
            "select count(*) from public.financial_source_connections"
            " where user_id=%s and owner_space_id is not null",
            (owner,),
        ).fetchone()[0]


@pytest.mark.parametrize("read", [True, False], ids=["read", "unread"])
def test_assign_copies_inside_the_bucket_and_downloads_nothing(sender, bucket, read):
    row = held_file(sender, read=read)
    result = adopt.assign(sender, row)
    assert dict(bucket.calls) == {"copy": 1} and bucket.moved == 0
    assert stored(sender, sender.custodian, row) == stored(sender, sender.owner, row)
    assert result.status == ("review_ready" if read else "queued")
    # A read moves from the sender's held count to the Business's count.
    assert adopt.counts(sender) == ((1, 0) if read else (0, 0))
    assert sender.extractor.calls == int(read)


def test_assign_to_the_senders_own_business_copies_nothing(sender, bucket):
    with sender.pool.connection() as db:
        own = owned_space(db, sender.owner)
    prepare_phone_business(sender.pool, own, sender.owner)
    row = held_file(sender)
    before = dict(sender.objects.objects)
    result = sender.service.adopt(user_id=sender.owner, held_id=row.id, business_id=own)
    assert dict(bucket.calls) == {"exists": 1} and bucket.moved == 0
    assert sender.objects.objects == before
    assert result.status == "review_ready" and business_files(sender, sender.owner) == 1


def test_every_delivery_of_one_file_is_assigned_with_one_storage_call(sender, bucket):
    row = held_file(sender)
    again = sender.files.hold(
        user_id=sender.owner,
        sender_link_id=sender.sender_link_id,
        provider_message_key=uuid4().bytes * 2,
        connection_id=row.connection_id,
        reason="no_match",
        now=sender.now,
    )
    adopt.inbound(sender, again)
    result = adopt.assign(sender, row)
    assert dict(bucket.calls) == {"copy": 1}
    assert {
        (found.state, found.assigned_connection_id)
        for found in sender.files.list_for_user(sender.owner)
    } == {("assigned", result.connection_id)}
    with sender.pool.connection() as db:
        assert db.execute(
            "select count(*) from public.whatsapp_inbound_messages where connection_id=%s"
            " and provider_message_key=any(%s)",
            (result.connection_id, [row.provider_message_key, again.provider_message_key]),
        ).fetchone() == (2,)
    assert adopt.counts(sender) == (1, 0) and sender.extractor.calls == 1
    assert adopt.assign(sender, again).replayed


def test_a_failed_assign_leaves_no_copy_and_its_retry_lands_one_record(
    sender, bucket, monkeypatch
):
    row = held_file(sender)
    before = dict(sender.objects.objects)

    def interrupt(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("synthetic interrupted assignment")

    with monkeypatch.context() as patch:
        patch.setattr(
            "argus.domain.business.transactions.record_whatsapp_upload", interrupt
        )
        with pytest.raises(RuntimeError):
            adopt.assign(sender, row)
    assert dict(bucket.calls) == {"copy": 1, "remove": 1}
    assert sender.objects.objects == before
    assert [found.state for found in sender.files.list_for_user(sender.owner)] == ["held"]
    assert adopt.counts(sender) == (0, 1) and business_files(sender, sender.custodian) == 0
    result = adopt.assign(sender, row)
    replay = adopt.assign(sender, row)
    assert replay.replayed and replay.connection_id == result.connection_id
    assert adopt.counts(sender) == (1, 0) and business_files(sender, sender.custodian) == 1
    assert sender.extractor.calls == 1


def test_a_copy_left_by_a_crash_is_taken_up_by_the_retry(sender, bucket):
    row = held_file(sender)
    digest = sender.service.store.draft(
        user_id=sender.owner, connection_id=row.connection_id
    ).sha256
    # The process died after its copy: the database rolled back, the copy stayed.
    left = source_path(user_id=sender.custodian, sha256=digest)
    sender.objects.objects[left] = stored(sender, sender.owner, row)
    result = adopt.assign(sender, row)
    assert dict(bucket.calls) == {"copy": 1} and bucket.moved == 0
    assert result.status == "review_ready" and adopt.counts(sender) == (1, 0)
    assert business_files(sender, sender.custodian) == 1


@pytest.mark.parametrize(
    ("gone", "code"),
    [("source", "document_source_unavailable"), ("rebuilt", "held_file_unavailable")],
)
def test_a_held_file_with_an_object_gone_is_not_assigned(sender, bucket, gone, code):
    row = held_file(sender)
    key = dict(user_id=sender.owner, connection_id=row.connection_id)
    assert sender.service.store.save_rebuilt(
        **key, content=Faker().binary(length=64), media_type="image/jpeg"
    )
    with sender.pool.connection() as db:
        paths = db.execute(
            "select source_path,rebuilt_path from public.financial_document_extractions"
            " where connection_id=%s",
            (row.connection_id,),
        ).fetchone()
    del sender.objects.objects[paths[gone == "rebuilt"]]
    left = dict(sender.objects.objects)
    bucket.forget()
    with pytest.raises(DocumentServiceError) as refused:
        adopt.assign(sender, row)
    assert refused.value.code == code
    assert sender.objects.objects == left and not bucket.calls["get"]
    assert [found.state for found in sender.files.list_for_user(sender.owner)] == ["held"]
    assert adopt.counts(sender) == (0, 1) and business_files(sender, sender.custodian) == 0


def test_the_purge_after_assign_keeps_the_business_copy(sender, bucket):
    row, waiting = held_file(sender), held_file(sender, read=False)
    result = adopt.assign(sender, row)
    kept = stored(sender, sender.custodian, row)
    waiting_copy = stored(sender, sender.owner, waiting)
    sender.now += PURGE_AFTER + timedelta(seconds=1)
    # The purge takes the file still held and leaves the assigned one.
    assert not sender.files.expire(row.id, sender.now, sender.owner)
    assert sender.files.expire(waiting.id, sender.now, sender.owner)
    assert waiting_copy not in sender.objects.objects.values()
    assert stored(sender, sender.owner, row) == kept
    # Erasing the sender's folder cannot reach the Business owner's copy.
    sender.objects.delete(owner_prefix(sender.owner))
    assert (
        sender.service.store.source(
            user_id=sender.custodian, connection_id=result.connection_id
        )
        == kept
    )


def test_assign_stays_inside_its_budget(distant, sender, monkeypatch):
    found = timings.measure(distant, sender, monkeypatch)
    cost = {name: timings.spent(runs[0]) for name, (runs, _) in found.items()}
    assert cost == {
        name: {
            **ceiling,
            "storage_bytes": 0,
            "db_round_trips": min(cost[name]["db_round_trips"], ceiling["db_round_trips"]),
        }
        for name, ceiling in CEILINGS.items()
    }
