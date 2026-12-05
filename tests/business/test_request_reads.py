"""A request that only reads asks for each fact once; anything else, and a
request while it writes, asks every time."""

from __future__ import annotations

from itertools import count

from argus.domain.request_reads import keeps, kept, once, request_reads, writing


def test_a_fact_is_read_once_until_the_request_ends() -> None:
    asked = count(1)
    with request_reads():
        assert [once("fact", lambda: next(asked)) for _ in range(3)] == [1, 1, 1]
        assert once("other", lambda: next(asked)) == 2
    assert once("fact", lambda: next(asked)) == 3
    assert once("fact", lambda: next(asked)) == 4


def test_a_write_reads_every_time_and_keeps_nothing_read_before_it() -> None:
    asked = count(1)
    assert not keeps()
    with request_reads():
        assert keeps()
        assert once("fact", lambda: next(asked)) == 1
        with writing():
            assert not keeps()
            assert [once("fact", lambda: next(asked)) for _ in range(2)] == [2, 3]
        assert [once("fact", lambda: next(asked)) for _ in range(2)] == [4, 4]


def test_a_fact_read_in_parts_fills_one_mapping() -> None:
    with request_reads():
        kept("people")["a"] = 1
        assert kept("people") == {"a": 1}
    kept("people")["a"] = 1
    assert kept("people") == {}


def test_a_thread_that_outlives_the_request_keeps_nothing() -> None:
    from contextvars import copy_context

    asked = count(1)
    with request_reads():
        late = copy_context()
        assert once("fact", lambda: next(asked)) == 1
    assert late.run(once, "fact", lambda: next(asked)) == 2
    assert late.run(once, "fact", lambda: next(asked)) == 3
