"""A request that only reads asks for each fact once; anything else, and a
request while it writes, asks every time."""

from __future__ import annotations

import asyncio
from itertools import count

from argus.api.app_setup import READ_ONLY_REQUESTS, BusinessRequestAuthorityMiddleware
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


def test_a_get_and_a_listed_request_read_each_fact_once_and_no_other_does() -> None:
    kept_in: dict[tuple[str, str], bool] = {}

    async def app(scope, receive, send) -> None:  # noqa: ANN001
        kept_in[scope["method"], scope["path"]] = keeps()

    asked = [("GET", "/any"), ("HEAD", "/any"), ("POST", "/any"), *READ_ONLY_REQUESTS]
    for method, path in asked:
        scope = {"type": "http", "method": method, "path": path}
        asyncio.run(BusinessRequestAuthorityMiddleware(app)(scope, None, None))
    assert kept_in == {request: request != ("POST", "/any") for request in asked}


def test_every_listed_request_is_a_route_of_the_app() -> None:
    from argus.api.main import app

    routes = {
        (method, route.path)
        for route in app.routes
        for method in getattr(route, "methods", None) or ()
    }
    assert READ_ONLY_REQUESTS <= routes
