"""Every way a take ends is saved whole and can be run again. Each ending in
the table runs once with nothing in its way. Then the database is stopped at
each step of that ending in turn, before the step and just after it, once and
several times, and the take must leave what the first run left: what the
person sees, one charge, and each line and report said once. The steps are
those the first run made, so a step added to an ending is stopped too.
Nothing here reaches a provider or a database: both are scripted."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from itertools import takewhile
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from argus.domain.business import analytics
from argus.domain.business.authority import ActionError
from argus.domain.business.read_budget import HELD_READ_REFUSAL, InMemoryReadBudget
from argus.domain.ingestion.documents import extractor as extraction
from argus.domain.ingestion.documents import failures
from argus.domain.ingestion.documents.config import ANSWER_RETRY_SECONDS, call_lease
from argus.domain.ingestion.sink import SubmitResult
from argus.domain.ingestion.whatsapp.held import held_files
from argus.domain.owner_scope import PERSONAL
from loguru import logger

from tests.business_reading_support import turn_reading
from tests.ingestion.test_document_read_retries import (
    FAILED,
    OK,
    UNREADABLE,
    Provider,
    Rig,
    a_rig,
    fake,
    status,
)
from tests.ingestion.test_whatsapp_held import intake  # noqa: F401

#: The lines a stopped database adds by itself: one for each try that waits,
#: and one for a lease the take could not give up.
TROUBLE = {"document_answer_waits", "document_lease_not_released"}
#: What the person sees of a file. The first three hold for every take of it.
SEEN = ("draft", "being read", "held files", "connection", "answer kept")


def nothing(rig: Rig) -> None:
    return None


def spend(rig: Rig) -> None:
    """The Business has no read left today."""
    for _ in range(rig.budget.settings.per_day):
        InMemoryReadBudget.charge(rig.budget, rig.scope.space_id, rig.clock())


def cap(rig: Rig) -> None:
    """The sender has no held read left today."""
    held_files(rig.store).budget(rig.budget).per_day = 0


def refuse(rig: Rig) -> None:
    """The Business takes no record from a read that says nothing."""
    rig.service.business_actions.prepare_attachment.side_effect = ActionError(
        "invalid_input", "unreadable_document"
    )


def withdraw(rig: Rig) -> None:
    """The owner turns reading off while the provider reads."""
    turn_reading(
        rig.service.business_receipt_consent, rig.scope.space_id, rig.owner, False
    )


@dataclass(frozen=True)
class Ending:
    #: What the provider answers, call after call.
    answers: Callable[[], tuple[object, ...]]
    #: What the worker's take answers when nothing is in its way.
    result: str
    place: str = "business"
    before: Callable[[Rig], None] = nothing
    at_answer: Callable[[Rig], None] = nothing
    #: Whether the take itself tries its ending again. It does after the
    #: provider answered, for every write it makes. The sweep finishes the rest.
    tried_again: bool = True
    #: Whether a later take reads the file again when the answer was never
    #: written down. One whose permission was withdrawn is refused unread.
    rereads: bool = True


ENDINGS = {
    "finished Business read": Ending(lambda: (OK,), "prepared"),
    "finished personal read": Ending(lambda: (OK,), "prepared", place="personal"),
    "held file read": Ending(lambda: (OK,), "prepared", place="held"),
    "refused held file": Ending(lambda: (status(400),), FAILED, place="held"),
    "refused Business file": Ending(
        lambda: (UNREADABLE,), "document_extraction_failed", before=refuse
    ),
    "failed for good": Ending(lambda: (status(400),), FAILED),
    "refused provider key": Ending(lambda: (status(401),), FAILED),
    "withdrawn permission": Ending(
        lambda: (OK,), "document_reading_not_allowed", at_answer=withdraw, rereads=False
    ),
    "spent budget": Ending(
        lambda: (OK,), "business_read_budget_day", before=spend, tried_again=False
    ),
    "held file over its daily cap": Ending(
        lambda: (OK,), HELD_READ_REFUSAL, place="held", before=cap, tried_again=False
    ),
    "provider busy, then an answer": Ending(
        lambda: (status(503), OK), FAILED, tried_again=False
    ),
}
TRIED_AGAIN = sorted(name for name, ending in ENDINGS.items() if ending.tried_again)


@dataclass(frozen=True)
class Stop:
    """Where the database stops: a call by its name and its turn among the
    calls of that name in one try, before it or just after it took effect,
    for that many tries or for good."""

    at: tuple[str, int]
    moment: str
    times: int | None

    def __str__(self) -> str:
        return f"{self.moment} {self.at[0]} #{self.at[1]}, {self.times or 'for good'}"


@dataclass
class Database:
    """Counts each call a take makes at the database and stops the one named."""

    stop: Stop | None = None
    on: bool = False
    #: Every call of the first try, in order.
    steps: list[tuple[str, int]] = field(default_factory=list)
    _tried: list[str] = field(default_factory=list)
    _tries: int = 0
    _inside: bool = False

    def __post_init__(self) -> None:
        self._left = self.stop.times if self.stop else 0

    def next_try(self) -> None:
        self._tries += 1
        self._tried.clear()

    def _step(self, name: str) -> str | None:
        if not self.on:
            return None
        turn = (name, self._tried.count(name))
        self._tried.append(name)
        if not self._tries:
            self.steps.append(turn)
        if self.stop is None or turn != self.stop.at or self._left == 0:
            return None
        if self._left is not None:
            self._left -= 1
        return self.stop.moment

    def _call(self, name: str, real: Callable[..., Any]) -> Callable[..., Any]:
        def call(*args: Any, **kwargs: Any) -> Any:
            if self._inside:
                # A call a store makes for itself is part of the call that made it.
                return real(*args, **kwargs)
            moment = self._step(name)
            if moment == "before":
                raise psycopg.OperationalError("the database cannot answer")
            self._inside = True
            try:
                answer = real(*args, **kwargs)
            finally:
                self._inside = False
            if moment == "after":
                raise psycopg.OperationalError("the answer was lost")
            return answer

        return call

    def _whole(self, real: Callable[[], Any]) -> Callable[[], Any]:
        @contextmanager
        def together() -> Iterator[Any]:
            if self._step("begin"):
                raise psycopg.OperationalError("the database cannot answer")
            moment = None
            with real() as bound:
                yield bound
                moment = self._step("commit")
                if moment == "before":
                    raise psycopg.OperationalError("the database cannot answer")
            if moment == "after":
                raise psycopg.OperationalError("the answer was lost")

        return together

    def watch(self, rig: Rig) -> None:
        service = rig.service
        for name, target in (
            ("store", rig.store),
            ("connections", service.hub.connections),
            ("held", held_files(rig.store)),
        ):
            for attribute in dir(target):
                real = getattr(target, attribute)
                if attribute.startswith("_") or attribute == "together" or not callable(real):
                    continue
                rig.monkeypatch.setattr(
                    target, attribute, self._call(f"{name}.{attribute}", real)
                )
        for attribute in (
            "check_attachment_preparation",
            "prepare_attachment",
            "complete_attachment_read",
        ):
            rig.monkeypatch.setattr(
                service.business_actions,
                attribute,
                self._call(f"business.{attribute}", getattr(service.business_actions, attribute)),
            )
        whole = getattr(rig.store, "together", None)
        if whole is not None:
            rig.monkeypatch.setattr(rig.store, "together", self._whole(whole))


async def queued(rig: Rig, place: str) -> str:
    """A file with consent, its read waiting for a worker."""
    if place != "business":
        rig.scope = PERSONAL
        rig.service.hub.sink.submit.return_value = SubmitResult(1, 0, 0)
    outcome = await rig.service.upload(
        user_id=rig.owner,
        content=b"%PDF-" + fake.uuid4().encode(),
        filename=fake.file_name(extension="pdf"),
        media_type="application/pdf",
        consent=True,
        scope=rig.scope,
    )
    if place == "held":
        held_files(rig.store).hold(
            user_id=rig.owner,
            sender_link_id=str(uuid4()),
            provider_message_key=uuid4().bytes * 2,
            connection_id=outcome.connection_id,
            reason=None,
            now=rig.clock(),
        )
    rig.jobs.start(user_id=rig.owner, connection_id=outcome.connection_id)
    return outcome.connection_id


def left(rig: Rig, provider: Provider, connection: str) -> dict[str, object]:
    """What the person sees of the file, and what its read cost."""
    row = rig.service.hub.connections.get_any_scope(
        user_id=rig.owner, connection_id=connection
    )
    draft, reading = rig.service.get_with_read_pending(
        user_id=rig.owner, connection_id=connection, scope=row.scope
    )
    files = held_files(rig.store)
    return {
        "draft": (draft.status, draft.error_code, draft.consent),
        "being read": reading,
        "connection": (row.status, row.last_error_code, row.cursor),
        "held files": sorted(
            (file.state, file.reason) for file in files.list_for_user(rig.owner)
        ),
        "answer kept": rig.store.get(user_id=rig.owner, connection_id=connection)
        is not None,
        "charges": (
            provider.calls,
            rig.budget.charged,
            rig.job(connection).provider_calls,
            sum(files.budget(rig.budget)._reads.values()),
        ),
    }


async def rest(rig: Rig, connection: str) -> None:
    """What the sweep and the queue do until the read waits for no worker."""
    for _ in range(4):
        if rig.draft(connection).status not in ("queued", "preparing"):
            return
        rig.clock.pass_(call_lease().total_seconds())
        rig.jobs.sweep()
        await rig.take()
    assert rig.draft(connection).status not in ("queued", "preparing"), "never at rest"


async def run(
    ending: Ending,
    stop: Stop | None = None,
    *,
    queue: bool = False,
    meanwhile: Callable[[Rig, str], None] | None = None,
) -> tuple[dict[str, object], Database]:
    """One take of a new file that ends as ``ending`` says, with the database
    stopped at ``stop``, then whatever the sweep does after it. The stops reach
    the take from the provider's answer to its end, and with ``queue`` also
    what the worker writes to the queue after the take. A database stopped for
    good is seen once every lease has run out. ``meanwhile`` is what another
    writer does while the take waits to try again."""
    with pytest.MonkeyPatch.context() as patch, contextmanager(a_rig)(patch) as rig:
        said: list[str] = []
        sink = logger.add(
            lambda message: said.append(line(message.record["message"])), level="INFO"
        )
        patch.setattr(
            analytics,
            "document_read",
            lambda **sent: said.append(f"report document_read {sent.get('code')}"),
        )
        patch.setattr(
            analytics,
            "document_needs_review",
            lambda **sent: said.append("report document_needs_review"),
        )
        try:
            connection = await queued(rig, ending.place)
            ending.before(rig)
            provider = rig.answers(*ending.answers())
            stamp = rig.service.business_actions.complete_attachment_read
            database = Database(stop)
            database.watch(rig)
            resume, first, takes = rig.service.resume, True, 0

            async def answered(**kwargs: object) -> object:
                try:
                    return await provider(**kwargs)
                finally:
                    if first:
                        ending.at_answer(rig)
                        database.on = True

            async def take(**kwargs: object) -> object:
                nonlocal takes
                takes += 1
                try:
                    return await resume(**kwargs)
                finally:
                    database.on = database.on and queue

            async def pause(seconds: float) -> None:
                # A database stopped for good is tried until the window ends.
                rig.clock.pass_(seconds if stop is None or stop.times else 60)
                database.next_try()
                if meanwhile is not None:
                    database.on = False
                    meanwhile(rig, connection)
                    database.on = True

            patch.setattr(extraction, "invoke_openrouter_json_schema", answered)
            patch.setattr(failures, "pause", pause)
            patch.setattr(rig.service, "resume", take)
            try:
                answer = await rig.take()
            except psycopg.OperationalError:
                answer = "stopped"
            database.on = first = False
            await rest(rig, connection)
            if stop is not None and stop.times is None:
                rig.clock.pass_(call_lease().total_seconds())
            return {
                "answer": answer,
                **left(rig, provider, connection),
                "stamped": stamp.called,
                "takes": takes,
                "said": Counter(line for line in said if line not in TROUBLE),
            }, database
        finally:
            logger.remove(sink)


def line(message: str) -> str:
    """A log line without the values it names."""
    return " ".join(takewhile(lambda word: "=" not in word, message.split()))


def differences(
    got: dict[str, object], clean: dict[str, object], keys: tuple[str, ...] | None = None
) -> dict[str, tuple[object, object]]:
    """What a run left that the clean run did not, as (left, expected)."""
    return {
        key: (got[key], clean[key])
        for key in keys or tuple(clean)
        if got[key] != clean[key]
    }


def report(name: str, wrong: dict[str, dict]) -> str:
    """The stops that went wrong, the first in full: a full list has no end."""
    first = next(iter(wrong.items()), None)
    return f"{name}: {len(wrong)} stops went wrong, {sorted(wrong)}. First: {first}"


@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(ENDINGS))
async def test_an_ending_runs_as_the_table_says(
    name: str,
    intake: None,  # noqa: F811
) -> None:
    clean, first = await run(ENDINGS[name])

    assert clean["answer"] == ENDINGS[name].result, clean
    assert first.steps, "the ending wrote nothing a stop could reach"
    assert not clean["being read"], clean


@pytest.mark.asyncio
@pytest.mark.parametrize("name", TRIED_AGAIN)
async def test_an_ending_the_database_stops_is_saved_whole_and_said_once(
    name: str,
    intake: None,  # noqa: F811
) -> None:
    ending = ENDINGS[name]
    clean, first = await run(ending)

    wrong = {}
    for step in first.steps:
        for moment in ("before", "after"):
            for times in (1, 3):
                stop = Stop(step, moment, times)
                got, _ = await run(ending, stop)
                if got != clean:
                    wrong[str(stop)] = differences(got, clean)
    assert not wrong, report(name, wrong)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(ENDINGS))
async def test_an_ending_the_take_gives_up_on_is_reached_by_the_sweep(
    name: str,
    intake: None,  # noqa: F811
) -> None:
    """The take gives up when its window ends, or at once when it does not try
    again. The sweep's next take leaves what the person would have seen. An
    answer that was saved is not paid for again. One that was never written
    down is read once more. No line is said more often than there were takes."""
    ending = ENDINGS[name]
    clean, first = await run(ending, queue=True)
    paid = clean["charges"][0]

    wrong = {}
    for place, step in enumerate(first.steps):
        saved = ("store.save", 0) in first.steps[:place]
        seen = SEEN if saved or ending.rereads else SEEN[:3]
        for moment in ("before", "after"):
            stop = Stop(step, moment, None)
            got, _ = await run(ending, stop, queue=True)
            calls = got["charges"][0]
            if (
                differences(got, clean, seen)
                or calls not in (paid, paid + (not saved))
                or max(got["said"].values(), default=0) > got["takes"]
            ):
                wrong[str(stop)] = differences(got, clean)
    assert not wrong, report(name, wrong)


def another_end(rig: Rig, connection: str) -> None:
    """Another writer records an end of its own on the connection, at the
    instant the take wrote at."""
    rig.service.hub.connections.record_failure(
        connection_id=connection,
        code="document_preparation_interrupted",
        status="error",
        now=rig.clock() - timedelta(seconds=ANSWER_RETRY_SECONDS),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name", ["failed for good", "finished Business read", "refused held file"]
)
async def test_an_end_another_writer_recorded_is_not_taken_for_the_takes_own(
    name: str,
    intake: None,  # noqa: F811
) -> None:
    """The commit of the outcome does not land, and before the next try
    another writer records its own end. The take claims no end: it says once
    that it did not settle the read. The sweep's next take then leaves what
    the person would have seen."""
    ending = ENDINGS[name]
    clean, _ = await run(ending)

    got, _ = await run(ending, Stop(("commit", 0), "before", 1), meanwhile=another_end)

    assert got["said"]["document_read_not_settled"] == 1, got
    assert max(got["said"].values()) <= got["takes"], got
    assert not differences(got, clean, SEEN[:3]), differences(got, clean)
