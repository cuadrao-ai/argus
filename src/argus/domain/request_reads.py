"""What one request has already read of a Business, so each part of its
answer uses the same fact and the database is asked for it once."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TypeVar

Fact = TypeVar("Fact")


class _RequestReads:
    """The facts one request has read, by key. A thread that copied the
    request's context still holds this object after the request ends, so
    ending it drops every fact and keeps none read later."""

    def __init__(self) -> None:
        self._facts: dict[Hashable, object] | None = {}
        self._writes = 0

    @property
    def kept(self) -> dict[Hashable, object] | None:
        return None if self._writes else self._facts

    def writing(self, change: int) -> None:
        self._writes += change
        if self._facts is not None:
            self._facts = {}

    def end(self) -> None:
        self._facts = None


#: Unset outside a request, so workers read each time.
_reads: ContextVar[_RequestReads | None] = ContextVar("business_request_reads", default=None)


@contextmanager
def request_reads(*, keep: bool = True) -> Iterator[None]:
    """One request that only reads: ``once`` keeps each fact until it ends.
    One that may write turns ``keep`` off, because the server can start it
    inside the context of the read before it on the same connection."""

    reads = _RequestReads()
    if not keep:
        reads.end()
    token = _reads.set(reads)
    try:
        yield
    finally:
        reads.end()
        _reads.reset(token)


def once(key: Hashable, load: Callable[[], Fact]) -> Fact:
    """The fact ``key`` names: read by ``load`` the first time this request
    asks, the same answer after that. Outside ``request_reads``, and while the
    request writes, every ask reads."""

    reads = _reads.get()
    kept = reads.kept if reads is not None else None
    if kept is None:
        return load()
    if key not in kept:
        kept[key] = load()
    return kept[key]  # type: ignore[return-value]


def keeps() -> bool:
    """Whether ``once`` keeps what it reads now: a request that only reads,
    outside any write."""

    reads = _reads.get()
    return reads is not None and reads.kept is not None


def kept(key: Hashable) -> dict:
    """A mapping this request fills under ``key``, for a fact read in parts.
    A new one each time where ``once`` would read each time."""

    return once(key, dict)


@contextmanager
def writing() -> Iterator[None]:
    """A write: nothing read before it or during it is kept past it."""

    reads = _reads.get()
    if reads is None:
        yield
        return
    reads.writing(1)
    try:
        yield
    finally:
        reads.writing(-1)
