"""The bell and a held file's read, over a disposable database: a file still
being read does not wait in the bell, and it waits there from the commit that
stores how its read ended."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

import pytest
from argus.domain.ingestion.documents.service import DocumentServiceError
from psycopg_pool import ConnectionPool

from tests import test_business_notifications_held_files_postgres as bell_rows
from tests import test_whatsapp_adopt_postgres as adopt

actions, users = adopt.actions, adopt.users
desk, sender = adopt.desk, adopt.sender
reads_finish_inside_the_request = adopt.reads_finish_inside_the_request
bell, held_notice = bell_rows.bell, bell_rows.held_notice
pytestmark = adopt.pytestmark
NOTHING = {"items": [], "unread_count": 0}


class Watched(ConnectionPool):
    """Tells ``seen`` each time a borrowed connection goes back: after each commit."""

    seen: Callable[[], None] = staticmethod(lambda: None)

    @contextmanager
    def connection(self, timeout: float | None = None) -> Iterator:
        with super().connection(timeout) as db:
            yield db
        self.seen()


@pytest.fixture
def pool():
    with Watched(bell_rows.shared.DSN, min_size=0, max_size=8) as opened:
        yield opened


@pytest.fixture
def documents(sender):
    return sender.service


@contextmanager
def after_each_commit(pool: Watched, look: Callable[[], None]) -> Iterator[None]:
    """Calls ``look`` after every commit on the pool, except those of its own reads."""

    looking = False

    def seen() -> None:
        nonlocal looking
        if not looking:
            looking = True
            try:
                look()
            finally:
                looking = False

    pool.seen = seen
    try:
        yield
    finally:
        del pool.seen


def test_a_file_still_being_read_does_not_wait_in_the_bell(sender, bell):
    mine = bell.as_person(sender.owner)
    first = adopt.held.upload(sender, reason=None)
    assert mine.get("/notifications").json() == NOTHING

    assert adopt.held.read(sender, first) == "prepared"
    waits = {"items": [held_notice(first.id, 1, True)], "unread_count": 1}
    assert mine.get("/notifications").json() == waits

    sender.now += timedelta(days=1)
    adopt.held.upload(sender, reason=None)
    assert mine.get("/notifications").json() == waits



def test_a_file_whose_read_ends_joins_the_run_at_its_own_place(sender):
    from argus.domain.business.notifications.held import HeldRun, open_run

    def run() -> HeldRun | None:
        return open_run(sender.files, sender.owner)

    left = adopt.held.upload(sender, reason=None)
    assert adopt.held.read(sender, left) == "prepared"
    sender.now += timedelta(days=1)
    with sender.pool.connection() as db:
        db.execute(
            "update public.whatsapp_held_files set state='assigned',"
            "assigned_space_id=%s,assigned_connection_id=%s,settled_at=%s where id=%s",
            (sender.space, str(uuid4()), sender.now - timedelta(hours=1), left.id),
        )
    reading = adopt.held.upload(sender, reason=None)
    sender.now += timedelta(minutes=1)
    waiting = adopt.held.upload(sender, reason=None)
    assert adopt.held.read(sender, waiting) == "prepared"
    started = sender.now
    assert run() == HeldRun(waiting.id, started, started, 1)

    sender.now += timedelta(days=1)
    assert adopt.held.read(sender, reading) == "prepared"
    assert run() == HeldRun(reading.id, sender.now, started, 2)


@pytest.mark.parametrize(
    ("ending", "reason"),
    [
        ("unreadable_document", "read_failed"),
        ("document_reading_not_allowed", "no_eligible_business"),
    ],
)
def test_a_file_waits_in_the_bell_from_the_commit_that_stores_how_its_read_ended(
    sender, bell, pool, monkeypatch, ending, reason
):
    from argus.api import business_notifications as api

    row = adopt.held.upload(sender, reason=None)
    if reason == "read_failed":

        async def reject(**kwargs):
            await kwargs["before_request"]()
            raise DocumentServiceError(ending)

        monkeypatch.setattr(sender.extractor, "extract", reject)
    else:
        with sender.pool.connection() as db:
            db.execute(
                "update public.business_client_grants set revoked_at=now() where id=%s",
                (sender.grant,),
            )
    seen: list[tuple[str | None, bool]] = []

    def look() -> None:
        [stored] = sender.files.list_for_user(sender.owner)
        seen.append((stored.reason, api.held_run(sender.owner) is not None))

    with after_each_commit(pool, look):
        assert adopt.held.read(sender, row) == ending
    assert (reason, False) not in seen
    assert seen[-1] == (reason, True)
    assert bell.as_person(sender.owner).get("/notifications").json() == {
        "items": [held_notice(row.id, 1, True)],
        "unread_count": 1,
    }
