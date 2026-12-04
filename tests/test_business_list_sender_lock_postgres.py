"""Over HTTP, on the real app, Auth and Postgres: a Bandeja list shares the
Business owner lock and locks no sender rule, so it holds up neither another
list nor a sender change. An approval still keeps the sender rule it read
until it commits, so the sender cannot change under it."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as StillRunning
from itertools import count
from typing import Any

import pytest
from argus.api import business_receipt_activity
from argus.domain.business.actions import approval

from tests import test_business_listos_postgres as listos
from tests.business.test_business_api import RECEIPT

pytestmark = listos.pytestmark
people = listos.people
rig = listos.rig

#: Long enough for a request that will not be let through to be waiting.
SETTLE_SECONDS = 0.5
ANSWERS_WITHIN = 10


class _Held:
    """Stops one call of a function after it ran, until released."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, owner: Any, name: str, call: int = 1
    ) -> None:
        self.inside, self.release = threading.Event(), threading.Event()
        real: Callable[..., Any] = getattr(owner, name)
        calls = count(1)

        def held(*args: Any, **kwargs: Any) -> Any:
            found = real(*args, **kwargs)
            if next(calls) == call:
                self.inside.set()
                assert self.release.wait(30)
            return found

        monkeypatch.setattr(owner, name, held)


def _waits(work: Future) -> bool:
    try:
        work.result(SETTLE_SECONDS)
    except StillRunning:
        return True
    return False


def _block(runtime, rig) -> None:  # noqa: ANN001
    [rule] = runtime.store.list_senders(rig.alice.space_id)
    runtime.store.upsert_sender(rig.alice.space_id, "address", rule.value, "blocked")


def test_a_list_in_flight_holds_up_no_list_and_no_sender_change(
    rig,  # noqa: ANN001
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, receipt, _ = listos._delivered(rig, monkeypatch, RECEIPT)
    assert listos._group(rig, receipt) == ("listo", None)
    first = _Held(monkeypatch, business_receipt_activity, "linked_standings")

    with ThreadPoolExecutor(max_workers=3) as pool:
        held = pool.submit(listos._group, rig, receipt)
        try:
            assert first.inside.wait(ANSWERS_WITHIN), "the first list never read the sender"
            second = pool.submit(listos._group, rig, receipt)
            assert not _waits(second), "a list waited for another list"
            assert second.result() == ("listo", None)
            blocked = pool.submit(_block, runtime, rig)
            assert not _waits(blocked), "a sender change waited for a list"
            blocked.result()
        finally:
            first.release.set()
        assert held.result(ANSWERS_WITHIN) == ("listo", None)
    assert listos._group(rig, receipt) == ("attention", "unverified_sender")


def test_an_approval_in_flight_keeps_the_sender_it_read(
    rig,  # noqa: ANN001
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, receipt, _ = listos._delivered(rig, monkeypatch, RECEIPT)
    item = listos._named(rig, receipt)
    # An approval reads the sender twice: for its preview, then in the
    # transaction that claims the draft. The claim is the one held here.
    claim = _Held(monkeypatch, approval, "validate_facts", call=2)

    with ThreadPoolExecutor(max_workers=2) as pool:
        approving = pool.submit(listos._approve_alone, rig, item)
        try:
            assert claim.inside.wait(ANSWERS_WITHIN), "the approval never read the sender"
            blocked = pool.submit(_block, runtime, rig)
            assert _waits(blocked), "the sender changed under an approval"
        finally:
            claim.release.set()
        answer = approving.result(ANSWERS_WITHIN)
        blocked.result(ANSWERS_WITHIN)
    assert answer.status_code == 200, answer.text
    assert listos._state(item)[0] == "accepted"
