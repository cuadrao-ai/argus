"""On real Postgres: the read of a held WhatsApp file ends the same wherever
the database stops answering, whether the provider read the file or refused
it. Before each pool borrow of the ending in turn another holder has every
connection of the pool, and each borrow in turn commits while its answer is
lost. The file then waits with its reason and its lease given up, as a read
that nothing stopped leaves it. It never stays a file that is being read.
An ending also borrows no more connections than its ceiling, and a read whose
commit does not land says its route once."""

from __future__ import annotations

import psycopg
import pytest
from argus.domain.ingestion.documents import failures
from argus.domain.ingestion.documents.service import DocumentsService
from argus.domain.ingestion.whatsapp.held import held_files
from faker import Faker

from tests.document_reads_support import read_receipt
from tests.ingestion import whatsapp_cases as cases
from tests.ingestion.test_document_read_endings import differences
from tests.ingestion.whatsapp_support import ALICE_PHONE
from tests.stopped_database_support import Stops, heard, no_wait, said, stopped
from tests.test_whatsapp_reactions_postgres import _second_business, _send
from tests.test_whatsapp_read_outcome_postgres import (
    _file,
    _reader,
    _rig,
    _route,
    actions,
    pytestmark,
    reads_finish_inside_the_request,
    users,
)

__all__ = ["_route", "actions", "pytestmark", "reads_finish_inside_the_request", "users"]

fake = Faker()
#: By ending: how the provider answers the file, the reason it then waits
#: with, and the most connections the ending borrows.
ENDINGS = {
    "held file read": (None, "no_buyer_rnc", 4),
    "refused held file": ("raises", "read_failed", 2),
}


def _left(world: cases.World, connection_id: str) -> dict[str, object]:
    """What a read left of one held file, as its sender and the next read find it."""
    documents = world.documents
    draft = documents.store.draft(user_id=world.alice, connection_id=connection_id)
    row = documents.hub.connections.get_any_scope(
        user_id=world.alice, connection_id=connection_id
    )
    held = {
        file.connection_id: (file.state, file.reason)
        for file in held_files(documents.store).list_for_user(world.alice)
    }
    return {
        "file": (draft.status, draft.error_code, draft.consent),
        "connection": (row.status, row.last_error_code, row.lease_holder),
        "held file": held.get(connection_id),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(ENDINGS))
async def test_a_held_file_ends_the_same_wherever_the_database_stops(
    actions, users, monkeypatch: pytest.MonkeyPatch, name: str  # noqa: ANN001
) -> None:
    kind, reason, most = ENDINGS[name]
    world, extractor = _rig(actions, users)
    # No buyer RNC and two Businesses: a file that is read still waits.
    extractor.buyer_rnc = None
    _second_business(world, monkeypatch)
    unread: dict[bytes, str] = {}
    _reader(extractor, monkeypatch, unread)
    monkeypatch.setattr(failures, "pause", no_wait)
    await world.link(world.alice, ALICE_PHONE)

    async def read(first: int | None = None, lost: bool = False) -> tuple[dict, Stops]:
        """One new file, and what its read left."""
        content, message_id = _file(), f"wamid.{fake.uuid4()}"
        if kind is not None:
            unread[content] = kind
        await _send(world, message_id, content=content)
        connection_id, calls = world.record(message_id).connection_id, extractor.calls
        with heard() as lines, stopped(first, lost=lost) as run:
            answer = await read_receipt(world.documents, world.alice, connection_id)
        left = {
            "answer": answer,
            **_left(world, connection_id),
            "provider calls": extractor.calls - calls,
            "said": said(lines, connection_id),
        }
        return left, run

    clean, whole = await read()
    assert whole.borrows and clean["provider calls"] == 1, (whole, clean)
    assert clean["held file"] == ("held", reason), clean
    assert whole.borrows <= most, f"{name}: {whole.borrows} borrows, over the ceiling {most}"
    wrong = {}
    for first in range(1, whole.borrows + 1):
        for lost in (False, True):
            left, run = await read(first, lost)
            stop = f"borrow {first}, {'its answer lost' if lost else 'the pool empty'}"
            assert run.stopped + run.raised == 1, f"{name}: nothing stopped at {stop}"
            if found := differences(left, clean):
                wrong[stop] = found
    assert not wrong, f"{name}, of {whole.borrows} borrows, as (left, expected): {wrong}"


@pytest.mark.asyncio
async def test_a_held_read_whose_commit_does_not_land_says_its_route_once(
    actions, users, monkeypatch: pytest.MonkeyPatch  # noqa: ANN001
) -> None:
    """The read routes the file, then the database stops before the commit.
    The next try routes it again, and the take says the one route that is in."""
    world, extractor = _rig(actions, users)
    extractor.buyer_rnc = None
    _second_business(world, monkeypatch)
    monkeypatch.setattr(failures, "pause", no_wait)
    await world.link(world.alice, ALICE_PHONE)
    message_id = f"wamid.{fake.uuid4()}"
    await _send(world, message_id, content=_file())
    connection_id = world.record(message_id).connection_id
    route, routed = DocumentsService._route_held, []

    def route_then_stop(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        routed.append(route(self, *args, **kwargs))
        if len(routed) == 1:
            raise psycopg.OperationalError("the database cannot answer")
        return routed[-1]

    monkeypatch.setattr(DocumentsService, "_route_held", route_then_stop)
    with heard() as lines:
        answer = await read_receipt(world.documents, world.alice, connection_id)

    assert (answer, routed) == ("prepared", [None, None]), (answer, routed)
    assert said(lines, connection_id)["whatsapp_file_routed"] == 1, lines
    assert _left(world, connection_id)["held file"] == ("held", "no_buyer_rnc")
