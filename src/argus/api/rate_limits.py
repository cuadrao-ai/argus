from __future__ import annotations

from collections import OrderedDict, deque
from contextlib import suppress
from hashlib import blake2b
from math import ceil
from threading import Lock
from time import monotonic
from typing import NamedTuple
from weakref import WeakValueDictionary


class InFlightGate:
    """Requests in flight per key, capped. The caller releases what it took."""

    def __init__(self) -> None:
        self._active: dict[str, int] = {}
        self._lock = Lock()

    def take(self, key: str, *, limit: int) -> bool:
        with self._lock:
            active = self._active.get(key, 0)
            if active >= limit:
                return False
            self._active[key] = active + 1
            return True

    def release(self, key: str) -> None:
        with self._lock:
            active = self._active.pop(key, 0)
            if active > 1:
                self._active[key] = active - 1

    def reset(self) -> None:
        with self._lock:
            self._active.clear()


class LockPerKey:
    """One lock per key, kept only while someone holds it or waits for it."""

    def __init__(self) -> None:
        self._locks: WeakValueDictionary[str, Lock] = WeakValueDictionary()
        self._lock = Lock()

    def of(self, key: str) -> Lock:
        with self._lock:
            return self._locks.setdefault(key, Lock())


class Attempt(NamedTuple):
    """One counted attempt, for a caller that may give it back."""

    at: float
    window_seconds: int


class SlidingWindowLimiter:
    """Attempts per key within a window, in this process and in bounded space.

    A full list drops the key whose last attempt is oldest. It never refuses a
    new caller.
    """

    def __init__(self, *, max_keys: int = 16_384) -> None:
        self._attempts: OrderedDict[bytes, deque[float]] = OrderedDict()
        self._lock = Lock()
        self._max_keys = max_keys

    def record_or_retry_after(
        self,
        *,
        keys: tuple[str, ...],
        limit: int,
        window_seconds: int,
    ) -> int | None:
        counted = self.record(keys=keys, limit=limit, window_seconds=window_seconds)
        return None if isinstance(counted, Attempt) else counted

    def record(
        self, *, keys: tuple[str, ...], limit: int, window_seconds: int
    ) -> Attempt | int:
        """The attempt it counted, or the seconds to wait when a key is full."""
        marks = [_mark(key, window_seconds) for key in keys]
        with self._lock:
            now = monotonic()
            retry_after = 0
            for mark in marks:
                attempts = self._attempts.get(mark)
                if attempts is None:
                    continue
                while attempts and now - attempts[0] >= window_seconds:
                    attempts.popleft()
                if len(attempts) >= limit:
                    retry_after = max(
                        retry_after,
                        ceil(window_seconds - (now - attempts[0])),
                    )
            if retry_after > 0:
                return retry_after
            for mark in marks:
                self._attempts.setdefault(mark, deque()).append(now)
                self._attempts.move_to_end(mark)
            while len(self._attempts) > self._max_keys:
                self._attempts.popitem(last=False)
            return Attempt(now, window_seconds)

    def give_back(self, attempt: Attempt, key: str) -> None:
        """Uncount this one attempt for ``key``, if its window still holds it."""
        with self._lock:
            attempts = self._attempts.get(_mark(key, attempt.window_seconds), deque())
            with suppress(ValueError):
                attempts.remove(attempt.at)

    def reset(self) -> None:
        with self._lock:
            self._attempts.clear()


class RefusalMemory:
    """Remember refused keys in bounded space, without retaining their text."""

    def __init__(self, *, window_seconds: int, max_keys: int = 16_384) -> None:
        self._until: OrderedDict[bytes, float] = OrderedDict()
        self._lock = Lock()
        self._window_seconds = window_seconds
        self._max_keys = max_keys

    def contains(self, key: str) -> bool:
        with self._lock:
            if not self._until:
                return False
            mark = _mark(key, self._window_seconds)
            until = self._until.get(mark)
            if until is None:
                return False
            if until <= monotonic():
                del self._until[mark]
                return False
            return True

    def remember(self, key: str) -> None:
        mark = _mark(key, self._window_seconds)
        with self._lock:
            self._until[mark] = monotonic() + self._window_seconds
            self._until.move_to_end(mark)
            while len(self._until) > self._max_keys:
                self._until.popitem(last=False)

    def reset(self) -> None:
        with self._lock:
            self._until.clear()


def _mark(key: str, window_seconds: int) -> bytes:
    """A fixed-size stand-in for the key. Each window counts on its own."""

    text = f"{window_seconds}:{key}".encode("utf-8", "surrogatepass")
    return blake2b(text, digest_size=16).digest()
