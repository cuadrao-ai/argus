"""The bell's notice for WhatsApp files waiting in Archivos sin negocio."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from argus.domain.business.access import INVITE_LIFETIME
from argus.domain.business.notifications.held import HeldRun, waiting_run
from argus.domain.business.notifications.inbox import (
    HeldFilesNotice,
    InvitationNotice,
    mark_read,
    notices,
)
from argus.domain.business.notifications.store import InMemoryNotificationStore
from argus.domain.ingestion.whatsapp.held import HeldFile
from faker import Faker

fake = Faker()
START = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)


def held(minutes: int, settled: int | None = None) -> HeldFile:
    at = START + timedelta(minutes=minutes)
    return HeldFile(
        id=fake.uuid4(),
        user_id=fake.uuid4(),
        sender_link_id=fake.uuid4(),
        provider_message_key=fake.binary(length=32),
        connection_id=fake.uuid4(),
        reason="no_buyer_rnc",
        held_at=at,
        state="held" if settled is None else "expired",
        settled_at=None if settled is None else START + timedelta(minutes=settled),
    )


def test_nothing_waiting_is_no_run():
    assert waiting_run([]) is None
    assert waiting_run([held(0, settled=5), held(10, settled=12)]) is None


def test_the_run_counts_waiting_files_and_is_named_by_its_first_file():
    first, second, third = held(0), held(3), held(7)
    assert waiting_run([third, first, second]) == HeldRun(first.id, first.held_at, 3)


def test_the_run_keeps_its_first_file_while_files_overlap_even_after_it_settles():
    first = held(0, settled=4)
    bridge = held(2, settled=9)
    still = held(6)
    assert waiting_run([still, bridge, first]) == HeldRun(first.id, first.held_at, 1)


def test_a_file_held_after_nothing_waited_starts_a_new_run():
    gone = held(0, settled=4)
    new = held(5)
    assert waiting_run([gone, new]) == HeldRun(new.id, new.held_at, 1)


def test_the_notice_is_unread_once_per_run_and_a_count_change_keeps_it_read():
    store = InMemoryNotificationStore()
    person = fake.uuid4()
    run = HeldRun(fake.uuid4(), START, 3)
    (notice,) = notices(store, person, [], run)
    assert notice == HeldFilesNotice(id=run.id, count=3, unread=True)

    assert mark_read(store, person, [], {run.id}, run) == 1
    assert mark_read(store, person, [], {run.id}, run) == 0
    for count in (5, 1):
        (notice,) = notices(store, person, [], HeldRun(run.id, START, count))
        assert notice == HeldFilesNotice(id=run.id, count=count, unread=False)

    later = HeldRun(fake.uuid4(), START + timedelta(hours=2), 1)
    assert notices(store, person, [], later)[0].unread is True
    assert notices(store, fake.uuid4(), [], run)[0].unread is True


def test_marking_another_id_leaves_the_run_unread():
    store = InMemoryNotificationStore()
    person = fake.uuid4()
    run = HeldRun(fake.uuid4(), START, 2)
    assert mark_read(store, person, [], {str(uuid4())}, run) == 0
    assert notices(store, person, [], run)[0].unread is True


def test_notices_are_newest_first_across_kinds():
    store = InMemoryNotificationStore()
    person = fake.uuid4()

    def invitation(sent: datetime) -> dict:
        return {
            "id": fake.uuid4(),
            "space_id": fake.uuid4(),
            "name": fake.company(),
            "requested_role": "editor",
            "expires_at": sent + INVITE_LIFETIME,
        }

    older = invitation(START - timedelta(days=1))
    newer = invitation(START + timedelta(hours=1))
    run = HeldRun(fake.uuid4(), START, 2)
    listed = notices(store, person, [older, newer], run)
    assert [type(item) for item in listed] == [
        InvitationNotice,
        HeldFilesNotice,
        InvitationNotice,
    ]
    assert [item.id for item in listed] == [newer["id"], run.id, older["id"]]
