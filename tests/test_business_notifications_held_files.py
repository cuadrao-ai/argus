"""The bell's notice for WhatsApp files waiting in Archivos sin negocio."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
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
from argus.domain.owner_scope import PERSONAL
from faker import Faker

from tests.ingestion import test_whatsapp_held as held_files_rig

fake = Faker()
rig, intake = held_files_rig.rig, held_files_rig.intake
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


def gone(file: HeldFile, minutes: int) -> HeldFile:
    return replace(file, state="expired", settled_at=START + timedelta(minutes=minutes))


def waiting(count: int, start: int = 0) -> HeldRun:
    run = waiting_run([held(start + minutes) for minutes in range(count)])
    assert run is not None
    return run


def shape(run: HeldRun | None) -> tuple[str, datetime, int]:
    assert run is not None
    return run.newest, run.started_at, run.count


def test_nothing_waiting_is_no_run():
    assert waiting_run([]) is None
    assert waiting_run([held(0, settled=5), held(10, settled=12)]) is None


def test_the_run_counts_waiting_files_and_is_named_by_its_newest_file():
    first, second, third = held(0), held(3), held(7)
    assert shape(waiting_run([third, first, second])) == (third.id, first.held_at, 3)


def test_the_run_keeps_its_start_while_files_overlap_even_after_the_first_settles():
    first = held(0, settled=4)
    bridge = held(2, settled=9)
    still = held(6)
    assert shape(waiting_run([still, bridge, first])) == (still.id, first.held_at, 1)


def test_a_file_held_after_nothing_waited_starts_a_new_run():
    gone = held(0, settled=4)
    new = held(5)
    assert shape(waiting_run([gone, new])) == (new.id, new.held_at, 1)


def test_a_reading_counts_once_and_belongs_to_its_person():
    store = InMemoryNotificationStore()
    person = fake.uuid4()
    run = waiting(3)
    (notice,) = notices(store, person, [], run)
    assert notice == HeldFilesNotice(id=run.newest, count=3, unread=True)

    assert mark_read(store, person, [], {run.newest}, run) == 1
    assert mark_read(store, person, [], {run.newest}, run) == 0
    assert notices(store, person, [], run)[0].unread is False
    assert notices(store, fake.uuid4(), [], run)[0].unread is True


@pytest.mark.parametrize(
    ("change", "shown"),
    [
        pytest.param(lambda files: [*files, held(10)], (5, True), id="a_file_arrives"),
        pytest.param(
            lambda files: [gone(files[0], 10), *files[1:]],
            (3, False),
            id="an_older_file_leaves",
        ),
        pytest.param(
            lambda files: [*files[:-1], gone(files[-1], 10)],
            (3, False),
            id="the_newest_file_leaves",
        ),
        pytest.param(
            lambda files: [*(gone(file, 10) for file in files), held(11)],
            (1, True),
            id="a_file_arrives_after_nothing_waited",
        ),
    ],
)
def test_only_a_file_that_arrives_after_the_reading_makes_the_notice_unread_again(
    change: Callable[[list[HeldFile]], list[HeldFile]], shown: tuple[int, bool]
):
    store = InMemoryNotificationStore()
    person = fake.uuid4()
    files = [held(0), held(2), held(4), held(6)]
    (notice,) = notices(store, person, [], waiting_run(files))
    assert (notice.count, notice.unread) == (4, True)
    assert mark_read(store, person, [], {notice.id}, waiting_run(files)) == 1
    assert notices(store, person, [], waiting_run(files))[0].unread is False

    (notice,) = notices(store, person, [], waiting_run(change(files)))
    assert (notice.count, notice.unread) == shown


def test_a_reading_sent_before_a_file_arrived_does_not_cover_that_file():
    store = InMemoryNotificationStore()
    person = fake.uuid4()
    files = [held(0), held(2)]
    (shown,) = notices(store, person, [], waiting_run(files))
    later = waiting_run([*files, held(5)])
    assert mark_read(store, person, [], {shown.id}, later) == 0
    assert notices(store, person, [], later)[0].unread is True


@pytest.mark.parametrize("apart", [5, 0], ids=["a_later_minute", "the_same_instant"])
def test_a_late_reading_of_an_older_file_does_not_move_the_mark_back(apart: int):
    store = InMemoryNotificationStore()
    person = fake.uuid4()
    older, newer = sorted(
        [held(0), held(apart)], key=lambda file: (file.held_at, file.id)
    )
    before, after = waiting_run([older]), waiting_run([older, newer])
    assert before is not None and after is not None

    assert mark_read(store, person, [], {newer.id}, after) == 1
    mark_read(store, person, [], {older.id}, before)
    assert store.held_file_read(person) == (newer.held_at, newer.id)
    assert notices(store, person, [], after)[0].unread is False


def test_marking_another_id_leaves_the_run_unread():
    store = InMemoryNotificationStore()
    person = fake.uuid4()
    run = waiting(2)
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
    run = waiting(2)
    listed = notices(store, person, [older, newer], run)
    assert [type(item) for item in listed] == [
        InvitationNotice,
        HeldFilesNotice,
        InvitationNotice,
    ]
    assert [item.id for item in listed] == [newer["id"], run.newest, older["id"]]


@pytest.fixture
def bell_run(rig, monkeypatch):
    """The run the bell's routes list for the rig's one person."""

    from argus.api import business_notifications as api

    service, _, _ = rig
    monkeypatch.setattr(api, "documents_service", lambda: service)
    monkeypatch.setattr(api, "whatsapp_receiving_available", lambda: True)
    return lambda: api.held_run("owner")


@pytest.mark.asyncio
async def test_a_file_still_being_read_waits_in_the_bell_only_after_its_read_ends(
    rig, intake, bell_run
):
    service, _, clock = rig
    first = await held_files_rig.capture(rig)
    assert bell_run() is None

    await service.resume(
        user_id="owner", connection_id=first.connection_id, scope=PERSONAL
    )
    assert (bell_run().newest, bell_run().count) == (first.id, 1)

    clock.now += timedelta(minutes=3)
    await held_files_rig.capture(rig)
    assert (bell_run().newest, bell_run().count) == (first.id, 1)
