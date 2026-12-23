"""The feedback counter: one person's sends count one at a time, and nobody
waits for another person's."""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
from time import sleep
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from argus.api.routers.feedback import FEEDBACK_ALLOWANCE
from argus.domain.supabase_gateway import QuotaExceededError, SupabaseGateway

WAIT_SECONDS = 5


class _CounterTable:
    """`usage_counters` as the API reaches it: every ``execute`` is one call, and
    an update applies only while its filters still match."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.held: dict[str, Event] = {}
        self.reached = Event()
        self._lock = Lock()

    def table(self, name: str) -> _Call:
        assert name == "usage_counters"
        return _Call(self)

    def run(self, call: _Call) -> SimpleNamespace:
        held = self.held.get(call.filters.get("user_id", ""))
        if held is not None:
            self.reached.set()
            assert held.wait(WAIT_SECONDS), "The test did not release this person's call."
        sleep(0.002)
        with self._lock:
            if call.inserted is not None:
                self.rows.append({"id": str(uuid4()), **call.inserted})
                return SimpleNamespace(data=[self.rows[-1]])
            found = [
                row
                for row in self.rows
                if all(row[key] == value for key, value in call.filters.items())
            ]
            for row in found:
                row.update(call.changes or {})
            return SimpleNamespace(data=[dict(row) for row in found])


class _Call:
    def __init__(self, store: _CounterTable) -> None:
        self.store = store
        self.filters: dict[str, Any] = {}
        self.changes: dict[str, Any] | None = None
        self.inserted: dict[str, Any] | None = None

    def select(self, _columns: str) -> _Call:
        return self

    def limit(self, _count: int) -> _Call:
        return self

    def eq(self, key: str, value: Any) -> _Call:
        self.filters[key] = value
        return self

    def update(self, changes: dict[str, Any]) -> _Call:
        self.changes = changes
        return self

    def insert(self, row: dict[str, Any]) -> _Call:
        self.inserted = row
        return self

    def execute(self) -> SimpleNamespace:
        return self.store.run(self)


@pytest.fixture
def counters() -> _CounterTable:
    return _CounterTable()


@pytest.fixture
def gateway(counters: _CounterTable) -> SupabaseGateway:
    return SupabaseGateway(client=counters)


def _send(gateway: SupabaseGateway, person: str) -> str:
    try:
        gateway.check_and_increment_usage_limits(
            user_id=person,
            resource=FEEDBACK_ALLOWANCE.resource,
            limits=list(FEEDBACK_ALLOWANCE.limits),
        )
    except QuotaExceededError:
        return "refused"
    return "counted"


def test_one_persons_slow_call_does_not_hold_another_person(
    counters: _CounterTable, gateway: SupabaseGateway
) -> None:
    slow, other = str(uuid4()), str(uuid4())
    release = counters.held[slow] = Event()
    with ThreadPoolExecutor(2) as people:
        try:
            waiting = people.submit(_send, gateway, slow)
            assert counters.reached.wait(WAIT_SECONDS)
            assert people.submit(_send, gateway, other).result(WAIT_SECONDS / 2) == "counted"
            assert not waiting.done()
        finally:
            release.set()
        assert waiting.result(WAIT_SECONDS) == "counted"


def test_one_persons_sends_at_the_same_time_stop_at_the_limit(
    counters: _CounterTable, gateway: SupabaseGateway
) -> None:
    person = str(uuid4())
    with ThreadPoolExecutor(12) as sends:
        answers = Counter(sends.map(lambda _: _send(gateway, person), range(12)))

    assert answers == {"counted": 5, "refused": 7}
    assert {row["period"]: row["used_count"] for row in counters.rows} == {
        "day": 5,
        "hour": 5,
    }
