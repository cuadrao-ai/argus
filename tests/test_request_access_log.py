from __future__ import annotations

import importlib
import logging
import re
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import uvicorn
from argus.api import main
from argus.api import state as api_state
from argus.api.access_tokens import SessionId, TokenRefused, UserId, VerifiedToken
from argus.api.account_access import AllowlistEntry
from argus.api.app_setup import add_core_middleware_and_handlers, cors_allow_origins
from argus.api.dependencies import current_user
from argus.api.request_identity import AccountFacts
from argus.api.schemas import OnboardingState, User
from argus.api.server_timing import APP, AUTH, AUTH_STEPS, server_timing_header
from argus.domain.db_timing import DB_STEPS
from argus.domain.store import utcnow
from faker import Faker
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from loguru import logger
from pydantic import BaseModel

API_CONTRACT = Path(__file__).resolve().parents[1] / "docs" / "API_CONTRACT.md"
SIGN_IN_STEPS = {
    "auth-renew": 0.0,
    "auth-verify": 0.5,
    "auth-db": 0.25,
}
WORK_SECONDS = 0.75
NO_DB = " db_wait_ms=0 db_connect_ms=0 db_query_ms=0 db_queries=0"


class ItemIn(BaseModel):
    name: str


def _secrets() -> dict[str, str]:
    Faker.seed(1116)
    fake = Faker()
    return {
        "token": f"tok_{fake.lexify('?' * 16)}",
        "cookie": f"cook_{fake.lexify('?' * 16)}",
        "query": f"qry_{fake.lexify('?' * 16)}",
        "email": f"{fake.lexify('?' * 8)}@correo.test",
        "phone": f"+1809{fake.numerify('#######')}",
        "rnc": f"rnc{fake.numerify('###########')}",
        "body": f"body_{fake.lexify('?' * 16)}",
        "path": f"path_{fake.lexify('?' * 12)}",
    }


def _patch_clock(monkeypatch: pytest.MonkeyPatch, start: float, end: float) -> None:
    request_access = importlib.import_module("argus.api.request_access")
    ticks = iter((start,))
    monkeypatch.setattr(request_access, "perf_counter", lambda: next(ticks, end))


class _Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def spend(self, seconds: float) -> None:
        self.now += seconds


class _SignInService:
    """Each sign-in step costs the clock its share of SIGN_IN_STEPS."""

    def __init__(self, clock: _Clock, user: User, *, refuses_token: bool) -> None:
        self.clock = clock
        self.user = user
        self.refuses_token = refuses_token
        self.token_verifier = self
        self.identity_pool = None

    def verify(self, token: str) -> VerifiedToken | TokenRefused:
        self.clock.spend(SIGN_IN_STEPS["auth-verify"])
        if self.refuses_token:
            return TokenRefused("expired")
        return VerifiedToken(UserId(UUID(self.user.id)), SessionId(uuid4()))

    def account_facts(self, pool: Any, token: VerifiedToken, **_: Any) -> AccountFacts:
        self.clock.spend(SIGN_IN_STEPS["auth-db"])
        return AccountFacts(
            user_id=token.user_id,
            email=self.user.email,
            anonymous=False,
            soft_deleted=False,
            banned=False,
            session_live=True,
            placeholder=False,
            deletion_in_flight=False,
            allowlist=AllowlistEntry("user", disabled=False),
            profile=self.user.model_dump(mode="json"),
        )


def _signed_in_client(
    monkeypatch: pytest.MonkeyPatch,
    secrets: dict[str, str],
    *,
    refuses_token: bool = False,
) -> TestClient:
    clock = _Clock(40.0)
    now = utcnow()
    user = User(
        id=Faker().uuid4(),
        email=secrets["email"],
        username=None,
        display_name=None,
        language="es-419",
        locale="es-419",
        is_admin=False,
        onboarding=OnboardingState(),
        created_at=now,
        updated_at=now,
    )
    service = _SignInService(clock, user, refuses_token=refuses_token)
    for name in ("NEXT_PUBLIC_MOCK_AUTH", "CUADRAO_MOCK_AUTH"):
        monkeypatch.delenv(name, raising=False)
    for module in ("request_access", "server_timing"):
        monkeypatch.setattr(f"argus.api.{module}.perf_counter", clock)
    monkeypatch.setattr(api_state, "supabase_gateway", service)
    monkeypatch.setattr(
        "argus.api.request_identity.read_account_facts", service.account_facts
    )

    app = FastAPI()
    add_core_middleware_and_handlers(app)

    @app.get("/cuenta")
    def cuenta(_: User = Depends(current_user)) -> dict[str, bool]:  # noqa: B008
        clock.spend(WORK_SECONDS)
        return {"ok": True}

    return TestClient(app)


def _server_timing(response: Any) -> dict[str, float]:
    header = response.headers["server-timing"]
    assert re.fullmatch(r"[a-z-]+;dur=\d+\.\d(, [a-z-]+;dur=\d+\.\d)*", header)
    return {
        name: float(duration)
        for name, duration in (entry.split(";dur=") for entry in header.split(", "))
    }


def _client(
    secrets: dict[str, str],
    *,
    raise_server_exceptions: bool = True,
) -> TestClient:
    client = TestClient(_app(), raise_server_exceptions=raise_server_exceptions)
    client.cookies.set("session", secrets["cookie"])
    return client


def _app() -> FastAPI:
    app = FastAPI()
    add_core_middleware_and_handlers(app)

    @app.post("/items/{item_id}", status_code=201)
    def take(item_id: str, item: ItemIn) -> dict[str, str]:
        return {"id": item_id, "name": item.name}

    @app.post("/boom")
    def boom() -> None:
        raise RuntimeError("boom")

    return app


class _Recorded:
    def __init__(self, line: str, detail: str) -> None:
        self.line = line
        self.detail = detail


@contextmanager
def _messages() -> Iterator[list[_Recorded]]:
    found: list[_Recorded] = []

    def take(message: Any) -> None:
        record = message.record
        line = str(record["message"])
        detail = f"{line}\n{record['extra']}\n{record['exception']}"
        found.append(_Recorded(line, detail))

    sink = logger.add(take, format="{message}")
    try:
        yield found
    finally:
        logger.remove(sink)


def _lines(messages: list[_Recorded]) -> list[str]:
    return [item.line for item in messages]


def _assert_absent(messages: list[_Recorded], secrets: dict[str, str]) -> None:
    rendered = "\n".join(item.detail for item in messages)
    for value in secrets.values():
        assert value not in rendered


def test_a_completed_request_logs_one_line_with_the_route_template(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secrets = _secrets()
    _patch_clock(monkeypatch, 10.0, 10.125)
    client = _client(secrets)

    with _messages() as messages:
        response = client.post(
            f"/items/{secrets['path']}",
            params={"token": secrets["query"], "rnc": secrets["rnc"]},
            headers={"Authorization": f"Bearer {secrets['token']}"},
            json={
                "name": "caja",
                "email": secrets["email"],
                "phone": secrets["phone"],
                "note": secrets["body"],
            },
        )

    assert response.status_code == 201
    assert response.json() == {"id": secrets["path"], "name": "caja"}
    assert _lines(messages) == [
        "request method=POST route=/items/{item_id} status=201 duration_ms=125 auth_ms=0" + NO_DB
    ]
    _assert_absent(messages, secrets)


def test_an_unknown_path_logs_the_template_slot_and_keeps_the_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secrets = _secrets()
    _patch_clock(monkeypatch, 20.0, 20.25)
    client = _client(secrets)
    path = (
        f"/missing/{secrets['path']}/{secrets['email']}/"
        f"{secrets['phone']}/{secrets['rnc']}/{secrets['token']}"
    )

    with _messages() as messages:
        response = client.post(
            path,
            params={"token": secrets["query"], "phone": secrets["phone"]},
            headers={"Authorization": f"Bearer {secrets['token']}"},
            json={
                "email": secrets["email"],
                "rnc": secrets["rnc"],
                "note": secrets["body"],
            },
        )

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}
    assert _lines(messages) == [
        "request method=POST route=unmatched status=404 duration_ms=250 auth_ms=0" + NO_DB
    ]
    _assert_absent(messages, secrets)


def test_a_failed_request_logs_one_access_line_and_keeps_the_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secrets = _secrets()
    _patch_clock(monkeypatch, 30.0, 30.5)
    client = _client(secrets, raise_server_exceptions=False)

    with _messages() as messages:
        response = client.post(
            "/boom",
            headers={
                "Authorization": f"Bearer {secrets['token']}",
                "X-Request-Id": "req-1116",
            },
            params={"email": secrets["email"], "phone": secrets["phone"]},
            json={
                "rnc": secrets["rnc"],
                "note": secrets["body"],
                "token": secrets["query"],
            },
        )

    assert response.status_code == 500
    assert response.json() == {
        "type": "https://api.argus.app/problems/internal-error",
        "title": "Internal Error",
        "status": 500,
        "detail": "An unexpected error occurred. Please try again.",
        "code": "internal_error",
        "request_id": "req-1116",
    }
    access = [line for line in _lines(messages) if line.startswith("request method=")]
    assert access == [
        "request method=POST route=/boom status=500 duration_ms=500 auth_ms=0" + NO_DB
    ]
    _assert_absent(messages, secrets)


def test_the_health_check_stays_out_of_the_request_log_and_keeps_its_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    _patch_clock(monkeypatch, 50.0, 50.0)
    client = TestClient(main.app)

    with _messages() as messages:
        health = client.get("/health")
        other = client.get("/not-the-health-check")

    assert health.status_code == 200
    assert health.json() == {
        "status": "healthy",
        "version": "1.0.0-alpha",
        "git_sha": None,
    }
    assert "server-timing" not in health.headers
    assert other.status_code == 404
    assert [line for line in _lines(messages) if line.startswith("request ")] == [
        "request method=GET route=unmatched status=404 duration_ms=0 auth_ms=0" + NO_DB
    ]


@pytest.mark.parametrize(
    ("path", "logged"),
    [
        ("/health", False),
        ("/health?from=host", False),
        ("/healthy", True),
        ("/api/v1/health", True),
    ],
)
def test_the_server_access_log_drops_only_the_health_check(
    path: str, logged: bool
) -> None:
    assert "/health" in {route.path for route in main.app.routes}
    access = logging.getLogger("uvicorn.access")
    record = access.makeRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", path, "1.1", 200),
        None,
    )

    assert all(f.filter(record) for f in access.filters) is logged


class _Keep(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


@contextmanager
def _server_access_lines() -> Iterator[list[str]]:
    access = logging.getLogger("uvicorn.access")
    keep = _Keep()
    level = access.level
    access.addHandler(keep)
    access.setLevel(logging.INFO)
    try:
        yield keep.lines
    finally:
        access.removeHandler(keep)
        access.setLevel(level)


@contextmanager
def _served(app: FastAPI) -> Iterator[str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, lifespan="off"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
        thread.start()
        try:
            while not server.started and thread.is_alive():
                time.sleep(0.01)
            assert server.started, "the server did not start"
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def test_no_request_log_line_carries_the_query_string() -> None:
    secrets = _secrets()
    app = FastAPI()
    add_core_middleware_and_handlers(app)

    @app.get("/business/search")
    def search(q: str) -> dict[str, int]:
        return {"length": len(q)}

    with _messages() as messages, _server_access_lines() as access, _served(app) as base:
        response = httpx.get(f"{base}/business/search", params={"q": secrets["query"]})

    assert response.status_code == 200
    assert len(access) == 1, access
    assert access[0].endswith('"GET /business/search HTTP/1.1" 200'), access
    requests = [line for line in _lines(messages) if line.startswith("request ")]
    assert len(requests) == 1, requests
    assert requests[0].startswith(
        "request method=GET route=/business/search status=200 "
    ), requests
    assert secrets["query"] not in "\n".join(access)
    _assert_absent(messages, secrets)


def test_a_signed_in_request_splits_sign_in_from_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secrets = _secrets()
    client = _signed_in_client(monkeypatch, secrets)
    sign_in = sum(SIGN_IN_STEPS.values())

    with _messages() as messages:
        response = client.get(
            "/cuenta", headers={"Authorization": f"Bearer {secrets['token']}"}
        )

    assert response.status_code == 200
    assert _server_timing(response) == {
        "auth": sign_in * 1000,
        **{name: seconds * 1000 for name, seconds in SIGN_IN_STEPS.items()},
        "app": WORK_SECONDS * 1000,
    }
    assert _lines(messages) == [
        "request method=GET route=/cuenta status=200 duration_ms=1500 auth_ms=750" + NO_DB
    ]
    _assert_absent(messages, secrets)


def test_a_refused_sign_in_reports_its_time_but_not_which_check_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secrets = _secrets()
    client = _signed_in_client(monkeypatch, secrets, refuses_token=True)
    spent = SIGN_IN_STEPS["auth-verify"] * 1000

    with _messages() as messages:
        response = client.get(
            "/cuenta", headers={"Authorization": f"Bearer {secrets['token']}"}
        )

    assert response.status_code == 401
    assert _server_timing(response) == {"auth": spent, "app": 0.0}
    assert _lines(messages) == [
        "request method=GET route=/cuenta status=401 duration_ms=500 auth_ms=500" + NO_DB
    ]
    _assert_absent(messages, secrets)


def test_a_browser_on_an_allowed_origin_may_read_the_timing() -> None:
    response = _client(_secrets()).post(
        "/items/caja",
        headers={"Origin": cors_allow_origins()[0]},
        json={"name": "caja"},
    )

    exposed = {
        name.strip().lower()
        for name in response.headers["access-control-expose-headers"].split(",")
    }
    assert response.status_code == 201
    assert "server-timing" in exposed
    assert _server_timing(response).keys() == {"auth", "app"}


def test_the_contract_names_every_entry_the_timing_can_carry() -> None:
    assert tuple(SIGN_IN_STEPS) == AUTH_STEPS
    lines = API_CONTRACT.read_text(encoding="utf-8").splitlines()
    start = next(
        i for i, line in enumerate(lines) if line.startswith("- `Server-Timing`")
    )
    entry = " ".join(lines[start : start + 8])

    assert set(re.findall(r"`((?:auth|db|app)[a-z-]*)`", entry)) == {
        AUTH,
        *AUTH_STEPS,
        *DB_STEPS,
        APP,
    }


def test_database_steps_follow_the_sign_in_steps_whatever_order_they_ran_in() -> None:
    ran = {"db-query": 3.0, "auth-db": 2.0, "db-wait": 1.0, "auth": 2.0}

    assert server_timing_header(ran, 10.0) == (
        "auth;dur=2.0, auth-db;dur=2.0, db-wait;dur=1.0, db-query;dur=3.0, app;dur=8.0"
    )


def test_a_refused_sign_in_hides_the_database_steps_too() -> None:
    ran = {"auth": 2.0, "auth-db": 2.0, "db-wait": 1.0, "db-query": 1.0}

    assert server_timing_header(ran, 2.0, steps=False) == "auth;dur=2.0, app;dur=0.0"


@pytest.mark.parametrize("path", ["/api/v1/auth/signup", "/api/v1/auth/signup/confirm",
                                   "/api/v1/auth/login",
                                   "/api/v1/auth/logout", "/api/v1/auth/access-requests"])
def test_auth_entry_responses_omit_only_the_timing_header(monkeypatch, path):
    _patch_clock(monkeypatch, 1.0, 1.125)
    app = _app()

    @app.post(path)
    def entry() -> dict[str, bool]:
        return {"ok": True}

    with _messages() as messages:
        result = TestClient(app).post(path)
    assert result.status_code == 200
    assert "server-timing" not in result.headers
    assert _lines(messages) == [
        f"request method=POST route={path} status=200 duration_ms=125 auth_ms=0" + NO_DB
    ]
