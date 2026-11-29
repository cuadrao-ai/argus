"""One access line per request, with the route template and no caller data."""

from __future__ import annotations

import importlib
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from argus.api.app_setup import add_core_middleware_and_handlers
from faker import Faker
from fastapi import FastAPI
from fastapi.testclient import TestClient
from loguru import logger
from pydantic import BaseModel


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
    ticks = iter((start, end))
    monkeypatch.setattr(request_access, "perf_counter", lambda: next(ticks))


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
        "request method=POST route=/items/{item_id} status=201 duration_ms=125"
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
        "request method=POST route=unmatched status=404 duration_ms=250"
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
    assert access == ["request method=POST route=/boom status=500 duration_ms=500"]
    _assert_absent(messages, secrets)
