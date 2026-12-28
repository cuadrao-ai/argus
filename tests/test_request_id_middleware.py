"""What every request is promised about its id, its log line and its failures."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Annotated, Any
from uuid import UUID

import pytest
from argus.api.account_access import registered_account_context, store_account_context
from argus.api.app_setup import add_core_middleware_and_handlers, cors_allow_origins
from argus.domain.request_reads import once
from argus.observability.product_events import actor_hash_for_user
from faker import Faker
from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    Form,
    HTTPException,
    Request,
    WebSocket,
)
from fastapi.responses import JSONResponse, Response
from fastapi.testclient import TestClient
from loguru import logger
from pydantic import BaseModel

from tests.test_request_access_log import _served

ORIGIN = cors_allow_origins()[0]
USER_ID = "8a1f3c52-6d4e-4f0b-9c7a-2e5d1b8f4a60"
SESSION = {
    "session": {"access_token": "new-a", "refresh_token": "new-r", "expires_in": 60}
}
JSON_BODY = [("content-type", "application/json")]
FORM_BODY = [("content-type", "multipart/form-data; boundary=b")]
FORM_START = b'--b\r\nContent-Disposition: form-data; name="n"\r\n\r\n1'

Headers = Sequence[tuple[str, str]]


class Body(BaseModel):
    n: int


class NoAnswer(Response):
    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        return


@dataclass
class Answer:
    status: int
    headers: list[tuple[str, str]]
    body: bytes

    def all(self, name: str) -> list[str]:
        return [value for key, value in self.headers if key == name]


@dataclass
class Watched:
    """What the outside sees: log records, captured errors and the order of events."""

    records: list[dict[str, Any]] = field(default_factory=list)
    captured: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    events: list[str] = field(default_factory=list)

    @property
    def access(self) -> list[str]:
        lines = [record["message"] for record in self.records]
        return [
            line.split(" duration_ms")[0] for line in lines if line.startswith("request ")
        ]

    @property
    def errors(self) -> list[tuple[str, dict[str, Any], str]]:
        return [
            (record["message"], record["extra"], record["exception"].type.__name__)
            for record in self.records
            if record["level"].name == "ERROR"
        ]


@pytest.fixture
def watched(monkeypatch: pytest.MonkeyPatch) -> Iterator[Watched]:
    seen = Watched()
    monkeypatch.setattr(
        "argus.api.dependencies.capture_exception",
        lambda error, **named: seen.captured.append((type(error).__name__, named)),
    )
    sink = logger.add(lambda message: seen.records.append(message.record))
    yield seen
    logger.remove(sink)


@pytest.fixture
def app(watched: Watched) -> FastAPI:
    app = FastAPI()
    add_core_middleware_and_handlers(app)

    @app.get("/ok")
    async def ok(request: Request) -> dict[str, str]:
        return {"request_id": request.state.request_id}

    @app.get("/refused")
    async def refused() -> None:
        raise HTTPException(409, "clash", headers={"Retry-After": "7"})

    @app.post("/body")
    async def body(sent: Body) -> Body:
        return sent

    @app.post("/form")
    async def form(n: Annotated[int, Form()]) -> int:
        return n

    @app.post("/raw")
    async def raw(request: Request) -> int:
        return sum([len(chunk) async for chunk in request.stream()])

    @app.post("/unread", max_body_size=10)
    async def unread() -> int:
        return 1

    def fail(request: Request) -> None:
        store_account_context(request, registered_account_context(USER_ID))
        raise ValueError("kaput")

    async def fail_in_the_loop(request: Request) -> None:
        fail(request)

    async def answer_nothing() -> Response:
        return NoAnswer()

    app.get("/fails/{item}")(fail)
    app.get("/fails-in-the-loop/{item}")(fail_in_the_loop)
    app.get("/answers-nothing")(answer_nothing)

    @app.get("/headers")
    async def headers() -> Response:
        response = JSONResponse(1, headers={"X-Request-Id": "from-the-route"})
        response.set_cookie("one", "1")
        response.set_cookie("two", "2")
        response.headers.append("Link", "</a>")
        response.headers.append("Link", "</b>")
        return response

    @app.get("/renewed/{status}")
    async def renewed(status: int, request: Request) -> Response:
        request.state.renewed_browser_session = SESSION
        response = JSONResponse(1, status_code=status)
        response.set_cookie("one", "1")
        return response

    async def held() -> AsyncIterator[None]:
        watched.events.append("resource opened")
        yield
        watched.events.append("resource closed")

    @app.get("/work")
    async def work(tasks: BackgroundTasks, _: None = Depends(held)) -> int:  # noqa: B008
        async def later() -> None:
            await asyncio.sleep(0.01)
            watched.events.append("task ran")

        tasks.add_task(later)
        return 1

    @app.get("/late-failure")
    async def late_failure(tasks: BackgroundTasks) -> int:
        async def later() -> None:
            raise RuntimeError("late")

        tasks.add_task(later)
        return 1

    @app.websocket("/socket")
    async def talk(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.send_text(await websocket.receive_text())

    return app


async def ask(
    app: FastAPI,
    method: str,
    path: str,
    headers: Headers = (),
    body: Sequence[bytes] = (b"",),
    *,
    leaves: bool = False,
    state: dict[str, Any] | None = None,
    on_end: Callable[[], None] = lambda: None,
) -> Answer:
    """One request the way the server hands it over. ``leaves`` hangs up after
    ``body`` in place of ending it."""

    parts = [
        {"type": "http.request", "body": part, "more_body": leaves or left > 0}
        for left, part in zip(reversed(range(len(body))), body, strict=True)
    ]
    messages: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return parts.pop(0) if parts else {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)
        if message["type"] == "http.response.body" and not message.get("more_body"):
            on_end()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "scheme": "http",
        "server": ("api.test", 80),
        "client": ("127.0.0.1", 1),
        "headers": [(k.encode("latin-1"), v.encode("latin-1")) for k, v in headers],
        "state": state or {},
    }
    failure: Exception | None = None
    try:
        await app(scope, receive, send)
    except Exception as error:
        failure = error
    start, *rest = messages
    answer = Answer(
        start["status"],
        [(k.decode("latin-1"), v.decode("latin-1")) for k, v in start["headers"]],
        b"".join(message.get("body", b"") for message in rest),
    )
    assert rest[-1].get("more_body", False) is False
    if failure is not None:
        raise failure
    return answer


def answered(app: FastAPI, *asked: Any, **more: Any) -> Answer:
    return asyncio.run(ask(app, *asked, **more))


@pytest.mark.parametrize(
    "sent", [Faker().uuid4(), "req_7f3a-9c", "x" * 64], ids=["uuid", "plain", "longest"]
)
def test_a_plain_request_id_from_the_caller_is_used_as_sent(app: FastAPI, sent: str) -> None:
    answer = answered(app, "GET", "/ok", [("x-request-id", sent)])

    assert answer.all("x-request-id") == [sent]
    assert json.loads(answer.body) == {"request_id": sent}


@pytest.mark.parametrize(
    "sent",
    ["r1 status=200", "id=1", "x" * 65, "a\xe9b", "r1\n"],
    ids=["spaced", "field", "too-long", "accented", "line-end"],
)
def test_any_other_id_from_the_caller_is_replaced_by_a_new_one(
    app: FastAPI, sent: str
) -> None:
    answer = answered(app, "GET", "/ok", [("x-request-id", sent)])

    [named] = answer.all("x-request-id")
    assert UUID(named)
    assert json.loads(answer.body) == {"request_id": named}


@pytest.mark.parametrize("headers", [[], [("x-request-id", "")]], ids=["none", "empty"])
def test_a_request_with_no_id_gets_a_new_one(app: FastAPI, headers: Headers) -> None:
    answers = [answered(app, "GET", "/ok", headers) for _ in range(2)]

    ids = [json.loads(answer.body)["request_id"] for answer in answers]
    assert [answer.all("x-request-id") for answer in answers] == [[ids[0]], [ids[1]]]
    assert ids[0] != ids[1]
    assert all(UUID(request_id) for request_id in ids)


def test_an_id_already_on_the_request_comes_before_the_callers(app: FastAPI) -> None:
    answer = answered(
        app, "GET", "/ok", [("x-request-id", "sent")], state={"request_id": "held"}
    )

    assert answer.all("x-request-id") == ["held"]


@pytest.mark.parametrize(
    ("asked", "status", "route"),
    [
        (("GET", "/ok"), 200, "/ok"),
        (("GET", "/refused"), 409, "/refused"),
        (("GET", "/nowhere"), 404, "unmatched"),
        (("DELETE", "/ok"), 405, "/ok"),
        (("POST", "/body", JSON_BODY, [b"{}"]), 422, "/body"),
        (("POST", "/body", JSON_BODY, [b'{"n":', b"1}"]), 200, "/body"),
        (("POST", "/raw", (), [b"ab", b"cd"]), 200, "/raw"),
    ],
    ids=["answer", "refusal", "not-found", "wrong-method", "invalid", "json", "raw"],
)
def test_an_expected_answer_logs_one_line_and_captures_nothing(
    app: FastAPI, watched: Watched, asked: tuple[Any, ...], status: int, route: str
) -> None:
    method, path, *rest = asked
    headers = [("x-request-id", "r1"), *(rest[0] if rest else ())]
    answer = answered(app, method, path, headers, *rest[1:])

    assert answer.status == status
    assert answer.all("x-request-id") == ["r1"]
    assert watched.access == [f"request method={method} route={route} status={status}"]
    assert len(watched.records) == 1
    assert watched.captured == []


def test_the_frameworks_own_refusal_is_worded_by_the_app(
    app: FastAPI, watched: Watched
) -> None:
    named = [("x-request-id", "r1"), ("content-length", "11")]
    answer = answered(app, "POST", "/unread", named)

    assert (answer.status, answer.all("x-request-id")) == (413, ["r1"])
    problem = json.loads(answer.body)
    assert (problem["code"], problem["detail"]) == ("http_error", "Content Too Large")
    assert watched.access == ["request method=POST route=/unread status=413"]


def test_refusals_keep_their_bodies_and_headers(app: FastAPI) -> None:
    named = [("x-request-id", "r1")]
    refused = answered(app, "GET", "/refused", named)
    invalid = answered(app, "POST", "/body", [*named, *JSON_BODY], [b"{}"])

    assert refused.all("retry-after") == ["7"]
    assert json.loads(refused.body) == {
        "type": "https://api.argus.app/problems/http-error",
        "title": "Request Failed",
        "status": 409,
        "detail": "clash",
        "code": "http_error",
        "request_id": "r1",
    }
    problem = json.loads(invalid.body)
    assert (problem["code"], problem["request_id"]) == ("validation_error", "r1")


@pytest.mark.parametrize(
    ("path", "route", "error", "user_id"),
    [
        ("/fails/7", "/fails/{item}", "ValueError", USER_ID),
        ("/fails-in-the-loop/7", "/fails-in-the-loop/{item}", "ValueError", USER_ID),
        ("/answers-nothing", "/answers-nothing", "RuntimeError", None),
    ],
    ids=["thread", "loop", "no-answer"],
)
def test_an_unhandled_failure_is_logged_and_captured_once(
    app: FastAPI, watched: Watched, path: str, route: str, error: str, user_id: str | None
) -> None:
    answer = answered(app, "GET", path, [("x-request-id", "r1"), ("origin", ORIGIN)])

    assert answer.status == 500
    assert answer.all("x-request-id") == ["r1"]
    assert answer.all("access-control-allow-origin") == [ORIGIN]
    assert json.loads(answer.body) == {
        "type": "https://api.argus.app/problems/internal-error",
        "title": "Internal Error",
        "status": 500,
        "detail": "An unexpected error occurred. Please try again.",
        "code": "internal_error",
        "request_id": "r1",
    }
    named = {"route": route, "actor_hash": actor_hash_for_user(user_id)}
    assert watched.captured == [(error, named)]
    fields = {"request_id": "r1", "method": "GET", "status_code": 500}
    assert watched.errors == [("Unexpected API failure", fields, error)]
    assert watched.access == [f"request method=GET route={route} status=500"]


def test_a_failure_after_the_answer_reaches_the_server_and_is_not_captured(
    app: FastAPI, watched: Watched
) -> None:
    with pytest.raises(RuntimeError, match="late"):
        answered(app, "GET", "/late-failure")

    assert watched.captured == watched.errors == []
    assert watched.access == ["request method=GET route=/late-failure status=200"]


@pytest.mark.parametrize(
    ("origin", "status"),
    [(ORIGIN, 200), ("http://other.test", 400)],
    ids=["allowed", "refused"],
)
def test_a_preflight_is_answered_before_the_request_is_named(
    app: FastAPI, watched: Watched, origin: str, status: int
) -> None:
    headers = [
        ("origin", origin),
        ("access-control-request-method", "POST"),
        ("access-control-request-headers", "x-business-grant"),
        ("x-request-id", "r1"),
    ]
    answer = answered(app, "OPTIONS", "/body", headers)

    assert answer.status == status
    assert answer.all("access-control-allow-origin") == [ORIGIN] * (origin == ORIGIN)
    assert answer.all("x-request-id") == []
    assert watched.access == [f"request method=OPTIONS route=unmatched status={status}"]


def test_repeated_headers_survive_and_the_routes_own_id_does_not(app: FastAPI) -> None:
    answer = answered(app, "GET", "/headers", [("x-request-id", "r1")])

    assert [cookie.split(";")[0] for cookie in answer.all("set-cookie")] == [
        "one=1",
        "two=2",
    ]
    assert answer.all("link") == ["</a>", "</b>"]
    assert answer.all("x-request-id") == ["r1"]


@pytest.mark.parametrize(
    ("status", "cookies"),
    [(200, ["one=1", "sb-auth-token=new-a", "sb-refresh-token=new-r"]), (400, ["one=1"])],
    ids=["good", "refused"],
)
def test_a_renewed_session_adds_its_cookies_to_a_good_answer_only(
    app: FastAPI, status: int, cookies: list[str]
) -> None:
    answer = answered(app, "GET", f"/renewed/{status}")

    assert [cookie.split(";")[0] for cookie in answer.all("set-cookie")] == cookies


@pytest.mark.parametrize(
    ("path", "headers", "sent"),
    [("/body", JSON_BODY, b'{"n":'), ("/form", FORM_BODY, FORM_START)],
    ids=["json", "form"],
)
def test_a_caller_who_leaves_mid_body_is_not_a_captured_failure(
    app: FastAPI, watched: Watched, path: str, headers: Headers, sent: bytes
) -> None:
    answer = answered(app, "POST", path, headers, [sent], leaves=True)

    assert answer.status == 400
    assert watched.captured == watched.errors == []
    assert watched.access == [f"request method=POST route={path} status=400"]


def test_a_caller_who_leaves_a_raw_upload_is_recorded_once(
    app: FastAPI, watched: Watched
) -> None:
    answer = answered(app, "POST", "/raw", [("x-request-id", "r1")], [b"ab"], leaves=True)

    assert answer.status == 500
    assert [name for name, _ in watched.captured] == ["ClientDisconnect"]
    assert [(extra["request_id"], name) for _, extra, name in watched.errors] == [
        ("r1", "ClientDisconnect")
    ]
    assert watched.access == ["request method=POST route=/raw status=500"]


def test_after_response_work_runs_after_the_answer_and_before_the_log_line(
    app: FastAPI, watched: Watched
) -> None:
    sink = logger.add(lambda _: watched.events.append("logged"), level="INFO")
    try:
        answered(app, "GET", "/work", on_end=lambda: watched.events.append("answered"))
    finally:
        logger.remove(sink)

    assert watched.events == [
        "resource opened",
        "answered",
        "task ran",
        "resource closed",
        "logged",
    ]


def test_the_two_times_are_taken_at_the_headers_and_at_the_end(
    app: FastAPI, watched: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [10.0]
    monkeypatch.setattr("argus.api.request_access.perf_counter", lambda: now[0])

    @app.get("/slow")
    async def slow(tasks: BackgroundTasks) -> int:
        async def later() -> None:
            now[0] += 0.25

        tasks.add_task(later)
        now[0] += 0.5
        return 1

    answer = answered(app, "GET", "/slow")

    assert answer.all("server-timing") == ["auth;dur=0.0, app;dur=500.0"]
    assert " duration_ms=750 " in watched.records[-1]["message"]


def test_requests_at_once_each_keep_their_own_id_and_context(
    app: FastAPI, watched: Watched
) -> None:
    server: ContextVar[str] = ContextVar("server", default="lost")
    mine: ContextVar[str] = ContextVar("mine", default="none")
    count = 20

    async def together() -> list[Answer]:
        everyone = asyncio.Barrier(count)

        @app.get("/together")
        async def meet(request: Request) -> list[str]:
            before = mine.get()
            mine.set(request.state.request_id)
            await everyone.wait()
            return [server.get(), before, mine.get(), request.state.request_id]

        server.set("seen")
        calls: list[Awaitable[Answer]] = [
            ask(app, "GET", "/together", [("x-request-id", f"r{n}")])
            for n in range(count)
        ]
        return await asyncio.gather(*calls)

    answers = asyncio.run(together())

    names = [f"r{n}" for n in range(count)]
    assert [json.loads(a.body) for a in answers] == [
        ["seen", "none", n, n] for n in names
    ]
    assert [a.all("x-request-id") for a in answers] == [[n] for n in names]
    assert watched.access == ["request method=GET route=/together status=200"] * count


def test_a_write_sent_right_behind_a_read_does_not_see_what_the_read_kept(
    app: FastAPI,
) -> None:
    """The server starts a pipelined request from inside the answer before it."""
    seen: list[str] = []

    @app.get("/fact")
    async def read(tasks: BackgroundTasks) -> str:
        async def later() -> None:
            await asyncio.sleep(0.2)

        tasks.add_task(later)
        return once("fact", lambda: "old")

    @app.post("/fact")
    async def write() -> None:
        seen.append(once("fact", lambda: "new"))

    with _served(app) as base:
        host, port = base.removeprefix("http://").split(":")
        with socket.create_connection((host, int(port)), timeout=5) as connection:
            connection.sendall(
                b"GET /fact HTTP/1.1\r\nhost: t\r\n\r\n"
                b"POST /fact HTTP/1.1\r\nhost: t\r\ncontent-length: 0\r\n"
                b"connection: close\r\n\r\n"
            )
            while connection.recv(65536):
                pass

    assert seen == ["new"]


def test_startup_and_sockets_pass_through_unnamed(watched: Watched, app: FastAPI) -> None:
    app.router.on_startup.append(lambda: watched.events.append("started"))
    app.router.on_shutdown.append(lambda: watched.events.append("stopped"))
    with TestClient(app) as client, client.websocket_connect("/socket") as websocket:
        websocket.send_text("hola")
        assert websocket.receive_text() == "hola"
        assert websocket.extra_headers == []

    assert watched.events == ["started", "stopped"]
    assert watched.records == []
