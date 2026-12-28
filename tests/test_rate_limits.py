"""The in-process limiters keep a fixed amount per key and at most a fixed number of keys."""

from __future__ import annotations

import gc
import weakref

import pytest
from argus.api.rate_limits import InFlightGate, LockPerKey, SlidingWindowLimiter


class _Text(str):
    """A string whose release a test can observe."""


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [1000.0]
    monkeypatch.setattr("argus.api.rate_limits.monotonic", lambda: now[0])
    return now


def _attempt(
    limiter: SlidingWindowLimiter, *keys: str, limit: int = 1, window: int = 600
) -> int | None:
    return limiter.record_or_retry_after(keys=keys, limit=limit, window_seconds=window)


def test_the_limit_the_wait_and_the_reopening(clock) -> None:
    limiter = SlidingWindowLimiter()
    assert _attempt(limiter, "ana", limit=2) is None
    clock[0] += 100.5
    assert _attempt(limiter, "ana", limit=2) is None
    assert _attempt(limiter, "ana", limit=2) == 500
    clock[0] += 499.5
    assert _attempt(limiter, "ana", limit=2) is None


def test_a_refused_attempt_counts_against_none_of_its_keys(clock) -> None:
    limiter = SlidingWindowLimiter()
    assert _attempt(limiter, "ip:1", "email:a") is None
    assert _attempt(limiter, "ip:1", "email:b") == 600
    assert _attempt(limiter, "ip:2", "email:b") is None


def test_a_refused_attempt_takes_no_room(clock) -> None:
    limiter = SlidingWindowLimiter(max_keys=2)
    _attempt(limiter, "ip:1")
    for number in range(5):
        assert _attempt(limiter, "ip:1", f"email:{number}") == 600


def test_a_new_caller_is_never_refused_because_the_list_is_full(clock) -> None:
    limiter = SlidingWindowLimiter(max_keys=3)
    for number in range(50):
        assert _attempt(limiter, f"caller:{number}") is None


def test_a_full_list_drops_the_key_with_the_oldest_last_attempt(clock) -> None:
    limiter = SlidingWindowLimiter(max_keys=2)
    for key in ("first", "second", "first", "third"):
        assert _attempt(limiter, key, limit=2) is None
    assert _attempt(limiter, "first", limit=2) == 600
    assert _attempt(limiter, "second", limit=1) is None


def test_a_short_window_leaves_the_attempts_of_a_long_one(clock) -> None:
    limiter = SlidingWindowLimiter()
    assert _attempt(limiter, "ana", window=600) is None
    clock[0] += 100
    assert _attempt(limiter, "ana", window=1) is None
    for number in range(3000):
        _attempt(limiter, f"other:{number}", window=1)
    assert _attempt(limiter, "ana", window=600) == 500


def test_an_attempt_given_back_leaves_every_other_one_counted(clock) -> None:
    limiter = SlidingWindowLimiter()
    first = limiter.record(keys=("ip:1", "email:a"), limit=2, window_seconds=600)
    clock[0] += 100
    assert _attempt(limiter, "ip:2", "email:a", limit=2) is None

    limiter.give_back(first, "email:a")

    assert _attempt(limiter, "email:a", limit=2) is None
    assert _attempt(limiter, "email:a", limit=2) == 600, "both later ones still count"
    assert _attempt(limiter, "ip:1", limit=1) == 500, "its other key still counts"


def test_an_attempt_given_back_after_its_window_frees_nothing(clock) -> None:
    limiter = SlidingWindowLimiter()
    late = limiter.record(keys=("ana",), limit=1, window_seconds=600)
    clock[0] += 600
    assert _attempt(limiter, "ana") is None

    limiter.give_back(late, "ana")

    assert _attempt(limiter, "ana") == 600


def test_the_limiter_keeps_no_caller_text(clock) -> None:
    limiter = SlidingWindowLimiter()
    recorded, refused = _Text("recorded"), _Text("refused")
    kept = [weakref.ref(recorded), weakref.ref(refused)]
    assert _attempt(limiter, recorded) is None
    assert _attempt(limiter, "recorded", refused) == 600
    del recorded, refused
    gc.collect()
    assert [reference() for reference in kept] == [None, None]


def test_a_key_that_is_not_valid_text_is_still_counted(clock) -> None:
    limiter = SlidingWindowLimiter()
    assert _attempt(limiter, "\ud800") is None
    assert _attempt(limiter, "\ud800") == 600


def test_a_refused_take_leaves_no_key() -> None:
    gate = InFlightGate()
    key = _Text("ana")
    kept = weakref.ref(key)
    assert gate.take(key, limit=0) is False
    del key
    gc.collect()
    assert kept() is None


def test_the_gate_caps_what_is_in_flight() -> None:
    gate = InFlightGate()
    assert [gate.take("ana", limit=2) for _ in range(3)] == [True, True, False]
    gate.release("ana")
    assert gate.take("ana", limit=2) is True


def test_a_lock_is_shared_by_its_key_and_by_no_other() -> None:
    locks = LockPerKey()
    with locks.of("ana"):
        assert locks.of("ana").acquire(blocking=False) is False
        with locks.of("luis"):
            pass
    assert locks.of("ana").acquire(blocking=False) is True


def test_a_lock_nobody_uses_is_forgotten() -> None:
    locks = LockPerKey()
    held = locks.of("ana")
    kept = weakref.ref(held)
    assert locks.of("ana") is held
    del held
    gc.collect()
    assert kept() is None
