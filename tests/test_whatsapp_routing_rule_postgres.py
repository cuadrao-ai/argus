"""The one WhatsApp routing rule on real Postgres (#2952). A file lands in the
single eligible Business whose fiscal ID its read names, when the read ends or
when the worker's re-check finds that a Business became able to take it. No
file is placed before its read, and none by the number of Businesses."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from argus.domain.business.read_budget import PostgresReadBudget, ReadBudgetSettings
from argus.domain.business.spaces import PostgresSpaceStore
from argus.domain.ingestion.documents.jobs import PreparationJobs
from argus.domain.ingestion.whatsapp.held import held_files, held_read_pending
from argus.domain.owner_scope import PERSONAL
from faker import Faker
from loguru import logger

from tests.account_closure_support import close_account, open_account
from tests.business_reading_support import turn_reading
from tests.document_extractor_support import start_request
from tests.document_reads_support import read_receipt
from tests.ingestion import whatsapp_cases as cases
from tests.ingestion.whatsapp_support import ALICE_PHONE, RECEIPT_PNG
from tests.tax_id_support import business_rnc
from tests.test_whatsapp_reactions_postgres import _send
from tests.test_whatsapp_receipt_read_postgres import (
    _rig,
    _route,
    actions,
    pytestmark,
    users,
)

__all__ = ["_route", "actions", "pytestmark", "users"]

fake = Faker()
ROUTED_REASONS = {"no_match", "no_buyer_rnc", "two_matches"}


@pytest.fixture
def reads_finish_inside_the_request() -> None:
    """Each test takes the queued attempt after capture."""


@dataclass
class Sender:
    """A linked sender who owns one Business that takes files, ``first``."""

    world: cases.World
    extractor: object
    first: str
    parties: dict[bytes, dict[str, str]]

    @property
    def pool(self):  # noqa: ANN201
        return self.world.documents.business_actions.authority.pool

    @property
    def person(self) -> str:
        return self.world.alice

    def rnc(self, space: str) -> str:
        with self.pool.connection() as db:
            return db.execute(
                "select business_rnc from public.spaces where id=%s", (space,)
            ).fetchone()[0]

    def business(self, *, rnc: str | None, reading: bool) -> str:
        """One more Business the sender owns."""
        space, _ = PostgresSpaceStore(self.pool).create_additional(
            self.person, fake.company(), "DO", str(uuid4())
        )
        if rnc:
            self.save_rnc(space.id, rnc)
        if reading:
            self.turn_reading(space.id, True)
        return space.id

    def save_rnc(self, space: str, rnc: str) -> None:
        with self.pool.connection() as db:
            db.execute(
                "update public.spaces set business_rnc=%s,business_tax_id_type='rnc'"
                " where id=%s",
                (rnc, space),
            )

    def turn_reading(self, space: str, enabled: bool) -> None:
        turn_reading(
            self.world.documents.business_receipt_consent, space, self.person, enabled
        )

    async def send(self, **parties: str) -> str:
        """Send one new file whose read names ``parties``. Its message id."""
        content = RECEIPT_PNG + fake.binary(length=16)
        self.parties[content] = parties
        message_id = f"wamid.{fake.uuid4()}"
        await _send(self.world, message_id, content=content)
        return message_id

    def connection(self, message_id: str) -> str:
        return self.world.record(message_id).connection_id

    async def read(self, message_id: str) -> str | None:
        return await read_receipt(
            self.world.documents, self.person, self.connection(message_id)
        )

    def held(self, message_id: str):  # noqa: ANN201
        return next(
            row
            for row in held_files(self.world.documents.store).list_for_user(self.person)
            if row.provider_message_key == self.world.keys.message(message_id)
        )

    def place(self, message_id: str) -> str:
        """The Business that holds the file, or the reason it waits."""
        with self.pool.connection() as db:
            [space] = db.execute(
                "select owner_space_id::text from public.financial_source_connections"
                " where id=%s",
                (self.connection(message_id),),
            ).fetchone()
        if space is not None:
            assert self.held(message_id).assigned_space_id == space
            return space
        row = self.held(message_id)
        assert row.state == "held"
        return row.reason

    def recheck(self) -> dict[str, int]:
        from workflows.held_recheck import HeldRecheck

        return HeldRecheck(self.world.documents).run()

    def documents_in(self, space: str) -> int:
        with self.pool.connection() as db:
            return db.execute(
                "select count(*) from public.financial_source_connections"
                " where owner_space_id=%s and source='statement'",
                (space,),
            ).fetchone()[0]

    def reads(self, space: str) -> tuple[int, int]:
        """Reads counted to the Business, and to the sender's held count."""
        with self.pool.connection() as db:
            return (
                db.execute(
                    "select coalesce(sum(reads),0) from public.business_read_daily_usage"
                    " where business_id=%s",
                    (space,),
                ).fetchone()[0],
                db.execute(
                    "select coalesce(sum(reads),0) from public.whatsapp_held_read_usage"
                    " where user_id=%s",
                    (self.person,),
                ).fetchone()[0],
            )


@pytest.fixture
def sender(actions, users, monkeypatch) -> Sender:  # noqa: ANN001
    monkeypatch.setenv("CUADRAO_DOCUMENT_EXTRACTION_ENABLED", "true")
    from tests.ingestion.whatsapp_support import ENV

    monkeypatch.setenv("CUADRAO_WHATSAPP_INTAKE_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_INGESTION_SECRET_KEY", ENV["ARGUS_INGESTION_SECRET_KEY"])
    world, extractor = _rig(actions, users)
    extractor.buyer_rnc = None  # Each file names its own parties.
    world.documents.read_budget = PostgresReadBudget(
        world.documents.business_actions.authority.pool
    )
    parties: dict[bytes, dict[str, str]] = {}
    extract = extractor.extract

    async def read_parties(**kwargs):  # noqa: ANN003, ANN202
        batch = await extract(**kwargs)
        named = parties.get(kwargs["content"], {})
        return batch.model_copy(
            update={"receipt": batch.receipt.model_copy(update=named)}
        )

    monkeypatch.setattr(extractor, "extract", read_parties)
    asyncio.run(world.link(world.alice, ALICE_PHONE))
    world.transport.sent.clear()
    return Sender(world, extractor, str(actions[1].actor.space_id), parties)


@contextmanager
def statements() -> Iterator[list[str]]:
    """Every SQL statement the block sends."""
    seen: list[str] = []
    execute = psycopg.Cursor.execute

    def counted(cursor, query, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        seen.append(" ".join(str(query).split()))
        return execute(cursor, query, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(psycopg.Cursor, "execute", counted)
        yield seen


@contextmanager
def routing_lines() -> Iterator[list[str]]:
    lines: list[str] = []
    sink = logger.add(
        lambda message: lines.append(message.record["message"]),
        filter=lambda record: record["message"].startswith("whatsapp_file_routed "),
    )
    try:
        yield lines
    finally:
        logger.remove(sink)


@dataclass(frozen=True)
class Case:
    """``other`` is the sender's second Business when the file arrives.
    ``names`` is whose fiscal ID the read shows. ``then`` is what changes
    after the read. A place is ``first``, ``other`` or the reason it waits."""

    other: str
    names: str
    then: str
    after_read: str
    after_recheck: str


CASES = {
    "business_created_after_the_file": Case(
        "absent", "buyer_other", "create", "no_match", "other"
    ),
    "rnc_saved_later": Case("no_rnc", "buyer_other", "save_rnc", "no_match", "other"),
    "reading_turned_on_later": Case(
        "reading_off", "buyer_other", "reading_on", "no_match", "other"
    ),
    "reading_still_off": Case(
        "reading_off", "buyer_other", "nothing", "no_match", "no_match"
    ),
    "a_different_rnc": Case("ready", "buyer_stranger", "nothing", "no_match", "no_match"),
    "no_rnc": Case("absent", "nothing", "nothing", "no_buyer_rnc", "no_buyer_rnc"),
    "two_matching_businesses": Case(
        "ready", "issuer_first_buyer_other", "nothing", "two_matches", "two_matches"
    ),
    "issuer_side_match": Case("ready", "issuer_other", "nothing", "other", "other"),
    "one_business_and_a_file_for_another_rnc": Case(
        "absent", "buyer_stranger", "nothing", "no_match", "no_match"
    ),
    "one_business_and_its_own_file": Case(
        "absent", "buyer_first", "nothing", "first", "first"
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
async def test_a_file_lands_only_in_the_business_its_read_names(
    sender: Sender, case: Case
) -> None:
    other_rnc, stranger = business_rnc(), business_rnc()
    other = {
        "absent": lambda: None,
        "no_rnc": lambda: sender.business(rnc=None, reading=True),
        "reading_off": lambda: sender.business(rnc=other_rnc, reading=False),
        "ready": lambda: sender.business(rnc=other_rnc, reading=True),
    }[case.other]()
    first_rnc = sender.rnc(sender.first)
    parties = {
        "buyer_other": dict(buyer_rnc=other_rnc),
        "buyer_first": dict(buyer_rnc=first_rnc),
        "buyer_stranger": dict(buyer_rnc=stranger),
        "issuer_other": dict(rnc=other_rnc, buyer_rnc=stranger),
        "issuer_first_buyer_other": dict(rnc=first_rnc, buyer_rnc=other_rnc),
        "nothing": {},
    }[case.names]

    message = await sender.send(**parties)

    # Nothing is placed before the read, however many Businesses the sender has.
    waiting = sender.held(message)
    assert waiting.state == "pending" and waiting.reason is None
    assert sender.documents_in(sender.first) == 0
    assert await sender.read(message) == "prepared"

    def place(expected: str) -> str:
        return {"first": sender.first, "other": other}.get(expected, expected)

    assert sender.place(message) == place(case.after_read)
    if case.then == "create":
        other = sender.business(rnc=other_rnc, reading=True)
    elif case.then == "save_rnc":
        sender.save_rnc(other, other_rnc)
    elif case.then == "reading_on":
        sender.turn_reading(other, True)
    for _ in range(2):
        sender.recheck()
        assert sender.place(message) == place(case.after_recheck)
    assert sender.extractor.calls == 1
    landed = {sender.first: 0, **({other: 0} if other else {})}
    if sender.place(message) in landed:
        landed[sender.place(message)] = 1
        draft = sender.world.documents.store.draft(
            user_id=sender.person, connection_id=sender.connection(message)
        )
        assert draft.status == "review_ready"
    assert {space: sender.documents_in(space) for space in landed} == landed


@pytest.mark.asyncio
async def test_a_file_that_waited_unread_is_read_once_a_business_can_take_it(
    sender: Sender,
) -> None:
    sender.turn_reading(sender.first, False)
    with routing_lines() as arrival:
        message = await sender.send(buyer_rnc=sender.rnc(sender.first))
    assert len(arrival) == 1 and "route=no_eligible_business" in arrival[0] and "trigger=arrival" in arrival[0]
    assert sender.place(message) == "no_eligible_business"
    assert await sender.read(message) is None

    sender.recheck()
    assert sender.place(message) == "no_eligible_business"
    assert sender.extractor.calls == 0

    sender.turn_reading(sender.first, True)
    with routing_lines() as restarted:
        for _ in range(2):
            sender.recheck()
    assert len(restarted) == 1 and "route=read_restarted" in restarted[0] and "trigger=recheck" in restarted[0]
    # A read under way shows as being read, and its reason is true if it never ends.
    waiting = sender.held(message)
    draft = sender.world.documents.get(
        user_id=sender.person, connection_id=waiting.connection_id, scope=PERSONAL
    )
    assert waiting.state == "pending" and waiting.reason is None
    assert held_read_pending(draft, lease_until=None, now=sender.world.documents.hub.clock())
    assert await sender.read(message) == "prepared"
    assert sender.place(message) == sender.first
    assert sender.extractor.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("already_read", [True, False])
async def test_a_waiting_file_moves_by_itself_when_its_senders_account_opens(
    sender: Sender, monkeypatch, already_read: bool  # noqa: ANN001
) -> None:
    from workflows.held_recheck import HeldRecheck

    message = await sender.send(buyer_rnc=sender.rnc(sender.first))
    extract = sender.extractor.extract

    async def close_once_admitted(**kwargs):  # noqa: ANN003, ANN202
        await start_request(kwargs)
        close_account(sender.person, "banned")
        return await extract(**kwargs)

    if already_read:
        monkeypatch.setattr(sender.extractor, "extract", close_once_admitted)
        assert await sender.read(message) == "prepared"
    else:
        close_account(sender.person, "banned")
        assert await sender.read(message) == "document_reading_not_allowed"
    assert sender.place(message) == "no_eligible_business"
    assert sender.extractor.calls == int(already_read)

    worker, still = HeldRecheck(sender.world.documents), dict(placed=0, reasons=0, reads=0)
    assert worker.run() == dict(still, senders=1)
    assert worker.run() == dict(still, senders=0)
    open_account(sender.person, "banned")
    if already_read:
        assert worker.run() == dict(still, senders=1, placed=1)
    else:
        assert worker.run() == dict(still, senders=1, reads=1)
        assert await sender.read(message) == "prepared"
    assert sender.place(message) == sender.first
    assert sender.extractor.calls == 1


@pytest.mark.asyncio
async def test_two_workers_and_a_repeat_place_a_file_once(sender: Sender) -> None:
    from workflows.held_recheck import HeldRecheck

    other_rnc = business_rnc()
    other = sender.business(rnc=other_rnc, reading=False)
    message = await sender.send(buyer_rnc=other_rnc)
    assert await sender.read(message) == "prepared"
    assert sender.place(message) == "no_match"
    sender.turn_reading(other, True)

    workers = [HeldRecheck(sender.world.documents) for _ in range(2)]
    barrier = Barrier(len(workers))

    def run(worker: HeldRecheck) -> dict[str, int]:
        barrier.wait(timeout=10)
        return worker.run()

    with ThreadPoolExecutor(len(workers)) as pool:
        results = await asyncio.gather(
            *(asyncio.wrap_future(pool.submit(run, worker)) for worker in workers)
        )
    results.append(workers[0].run())

    assert sum(result["placed"] for result in results) == 1
    assert sender.place(message) == other
    assert sender.documents_in(other) == 1 and sender.extractor.calls == 1
    with sender.pool.connection() as db:
        assert db.execute(
            "select count(*) from public.business_action_receipts"
            " where space_id=%s and command->>'action'='receipt_upload'",
            (other,),
        ).fetchone() == (1,)


@pytest.mark.asyncio
async def test_an_idle_recheck_sends_one_statement(sender: Sender, monkeypatch) -> None:  # noqa: ANN001
    from workflows.held_recheck import HeldRecheck

    worker = HeldRecheck(sender.world.documents)
    with statements() as nothing_waits:
        for _ in range(60):
            assert worker.run() == dict(senders=0, placed=0, reasons=0, reads=0)
    assert len(nothing_waits) == 60

    stays = [await sender.send(buyer_rnc=business_rnc())]
    assert await sender.read(stays[0]) == "prepared"
    with statements() as one:
        assert worker.run()["senders"] == 1

    for _ in range(2):
        stays.append(await sender.send(buyer_rnc=business_rnc()))
        assert await sender.read(stays[-1]) == "prepared"
    with statements() as three:
        assert worker.run()["senders"] == 1
    assert len(one) == len(three) < 13
    with statements() as idle:
        for _ in range(60):
            assert worker.run() == dict(senders=0, placed=0, reasons=0, reads=0)
    assert len(idle) == 60
    assert [sender.place(message) for message in stays] == ["no_match"] * 3

    monkeypatch.setenv("CUADRAO_WHATSAPP_INTAKE_ENABLED", "false")
    sent = len(sender.world.transport.sent)
    with statements() as off:
        for _ in range(60):
            assert worker.run() == dict(senders=0, placed=0, reasons=0, reads=0)
    assert off == [] and len(sender.world.transport.sent) == sent


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    ["reading_on", "rnc_saved", "business_created", "role_raised", "business_reopened"],
)
async def test_each_change_that_can_make_a_business_eligible_wakes_the_recheck(
    sender: Sender, users, change: str  # noqa: ANN001
) -> None:
    from workflows.held_recheck import HeldRecheck

    other_rnc = business_rnc()
    other = None
    if change == "reading_on":
        other = sender.business(rnc=other_rnc, reading=False)
    elif change == "rnc_saved":
        other = sender.business(rnc=None, reading=True)
    elif change == "business_reopened":
        other = sender.business(rnc=other_rnc, reading=True)
        with sender.pool.connection() as db:
            db.execute("update public.spaces set closed_at=now() where id=%s", (other,))
    elif change == "role_raised":
        # Another person's Business, where the sender can only look.
        with sender.pool.connection() as db:
            [other] = db.execute(
                "select id::text from public.spaces where created_by=%s and kind='business'",
                (users["other"],),
            ).fetchone()
            db.execute(
                "update public.spaces set business_rnc=%s,business_tax_id_type='rnc' where id=%s",
                (other_rnc, other),
            )
            db.execute(
                "insert into public.business_client_grants"
                "(space_id,grantee_id,issuer_id,business_role) values(%s,%s,%s,'viewer')",
                (other, sender.person, users["other"]),
            )
    message = await sender.send(buyer_rnc=other_rnc)
    assert await sender.read(message) == "prepared"
    worker = HeldRecheck(sender.world.documents)
    worker.run()
    assert sender.place(message) == "no_match"
    assert worker.run()["senders"] == 0

    if change == "reading_on":
        sender.turn_reading(other, True)
    elif change == "rnc_saved":
        sender.save_rnc(other, other_rnc)
    elif change == "business_created":
        other = sender.business(rnc=other_rnc, reading=True)
    elif change == "business_reopened":
        with sender.pool.connection() as db:
            db.execute("update public.spaces set closed_at=null where id=%s", (other,))
    else:
        with sender.pool.connection() as db:
            db.execute(
                "update public.business_client_grants set business_role='editor'"
                " where space_id=%s and grantee_id=%s",
                (other, sender.person),
            )
    assert worker.run() == dict(senders=1, placed=1, reasons=0, reads=0)
    assert sender.place(message) == other


@pytest.mark.asyncio
async def test_an_interrupted_routing_reuses_the_saved_read(sender: Sender, monkeypatch) -> None:
    from argus.domain.ingestion.whatsapp import landing

    documents = sender.world.documents
    message = await sender.send(buyer_rnc=sender.rnc(sender.first))
    with monkeypatch.context() as patch:
        def interrupted(*args, **kwargs):
            raise ConnectionError("staging interrupted")

        patch.setattr(landing, "assign", interrupted)
        assert await sender.read(message) == "document_extraction_failed"
    assert sender.held(message).state == "pending"
    assert sender.reads(sender.first) == (0, 1)
    later = documents.hub.clock() + timedelta(minutes=4)
    monkeypatch.setattr(documents.hub, "clock", lambda: later)
    PreparationJobs(documents).sweep()
    assert await sender.read(message) == "prepared"
    assert sender.place(message) == sender.first
    assert sender.reads(sender.first) == (1, 0)
    assert sender.extractor.calls == 1


@pytest.mark.asyncio
async def test_a_refused_read_logs_its_held_reason(
    sender: Sender, monkeypatch,
) -> None:
    message = await sender.send(buyer_rnc=sender.rnc(sender.first))
    monkeypatch.setenv("CUADRAO_WHATSAPP_INTAKE_ENABLED", "false")
    with routing_lines() as refused:
        assert await sender.read(message) == "document_reading_not_allowed"
    assert len(refused) == 1 and "route=read_failed" in refused[0] and "trigger=read_refused" in refused[0]
    assert sender.place(message) == "read_failed"
    assert sender.extractor.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(("read", "true_reason"), [(True, "no_buyer_rnc"), (False, "read_failed")])
async def test_the_recheck_replaces_a_reason_left_from_before_the_read(
    sender: Sender, monkeypatch, read: bool, true_reason: str  # noqa: ANN001
) -> None:
    message = await sender.send()
    if read:
        assert await sender.read(message) == "prepared"
    else:
        # The read was called off, so no read ever decided a reason.
        with monkeypatch.context() as patch:
            patch.setenv("CUADRAO_WHATSAPP_INTAKE_ENABLED", "false")
            assert await sender.read(message) == "document_reading_not_allowed"
    with sender.pool.connection() as db:
        db.execute(
            "update public.whatsapp_held_files set reason='no_match' where id=%s",
            (sender.held(message).id,),
        )

    with routing_lines() as rechecked:
        assert sender.recheck()["reasons"] == 1
    assert len(rechecked) == 1 and f"route={true_reason}" in rechecked[0] and "trigger=recheck" in rechecked[0]
    assert sender.place(message) == true_reason
    assert sender.recheck() == dict(senders=1, placed=0, reasons=0, reads=0)


@pytest.mark.asyncio
@pytest.mark.parametrize("full", [False, True], ids=["handed_over", "business_at_its_limit"])
async def test_a_rechecked_read_moves_to_the_business_count_when_it_has_room(
    sender: Sender, full: bool
) -> None:
    other_rnc = business_rnc()
    other = sender.business(rnc=other_rnc, reading=False)
    message = await sender.send(buyer_rnc=other_rnc)
    assert await sender.read(message) == "prepared"
    assert sender.reads(other) == (0, 1)
    sender.turn_reading(other, True)
    if full:
        budget = sender.world.documents.read_budget
        budget.settings = ReadBudgetSettings(per_day=1)
        assert budget.charge(other, sender.world.documents.hub.clock()) is None

    assert sender.recheck()["placed"] == 1

    assert sender.place(message) == other
    assert sender.reads(other) == (1, 1 if full else 0)
    assert sender.extractor.calls == 1


@pytest.mark.asyncio
async def test_each_routing_decision_logs_one_line_without_a_fiscal_id(
    sender: Sender,
) -> None:
    other_rnc, stranger = business_rnc(), business_rnc()
    other = sender.business(rnc=other_rnc, reading=False)
    with routing_lines() as lines:
        message = await sender.send(rnc=stranger, buyer_rnc=other_rnc)
        assert sender.held(message).state == "pending"
        assert await sender.read(message) == "prepared"
        connection = sender.connection(message)
        sender.turn_reading(other, True)
        sender.recheck()
        sender.recheck()

    assert lines == [
        f"whatsapp_file_routed connection_id={connection} route=no_match eligible=1"
        " buyer_rnc=True issuer_rnc=True trigger=read_finished",
        f"whatsapp_file_routed connection_id={connection} route=business eligible=2"
        " buyer_rnc=True issuer_rnc=True trigger=recheck",
    ]
    assert not any(
        number in line for line in lines for number in (other_rnc, stranger, ALICE_PHONE)
    )


@pytest.mark.asyncio
async def test_recheck_routes_legacy_siblings_once(sender: Sender) -> None:
    other_rnc = business_rnc()
    other = sender.business(rnc=other_rnc, reading=False)
    message = await sender.send(buyer_rnc=other_rnc)
    assert await sender.read(message) == "prepared"
    original = sender.held(message)
    sibling = uuid4().bytes * 2
    with sender.pool.connection() as db:
        db.execute(
            "insert into public.whatsapp_inbound_messages"
            "(provider_message_key,sender_hash,status,destination_owner_id,sender_link_id,"
            "connection_id,received_at,updated_at)"
            " select %s,sender_hash,status,destination_owner_id,sender_link_id,connection_id,"
            "received_at,updated_at from public.whatsapp_inbound_messages where provider_message_key=%s",
            (sibling, original.provider_message_key),
        )
    held_files(sender.world.documents.store).hold(
        user_id=sender.person,
        sender_link_id=original.sender_link_id,
        provider_message_key=sibling,
        connection_id=original.connection_id,
        reason=original.reason,
        now=sender.world.documents.hub.clock(),
    )
    sender.turn_reading(other, True)
    assert sender.recheck()["placed"] == 1
    assert sender.place(message) == other
    assert sender.documents_in(other) == sender.extractor.calls == 1
    with sender.pool.connection() as db:
        assert db.execute(
            "select count(*) from public.whatsapp_held_files where connection_id=%s"
            " and assigned_space_id=%s and state='assigned'",
            (original.connection_id, other),
        ).fetchone() == (2,)


@pytest.mark.asyncio
async def test_one_broken_file_does_not_undo_another_placement(sender: Sender, monkeypatch) -> None:
    from argus.domain.ingestion.documents.service import DocumentServiceError

    buyer = business_rnc()
    other = sender.business(rnc=buyer, reading=False)
    messages = [await sender.send(buyer_rnc=buyer) for _ in range(2)]
    for message in messages:
        assert await sender.read(message) == "prepared"
    failed = sender.held(messages[1]).connection_id
    owner = type(sender.world.documents)
    route = owner._route_held

    def fail_one(service, db, row, *args, **kwargs):
        if row.connection_id == failed:
            raise DocumentServiceError("document_busy", retryable=True)
        return route(service, db, row, *args, **kwargs)

    monkeypatch.setattr(owner, "_route_held", fail_one)
    sender.turn_reading(other, True)
    assert sender.recheck()["placed"] == 1
    assert sender.place(messages[0]) == other
    assert sender.place(messages[1]) == "no_match"
