"""One email length, from one shared file, on every request that carries an address."""

from __future__ import annotations

import re
from collections.abc import Iterator
from email.utils import parseaddr
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from argus.api.account_access import AllowlistEntry
from argus.api.main import app
from argus.api.routers import auth as auth_router
from argus.api.routers.email_intake import SenderBody
from argus.api.schemas import RequestedSignupDenialRequest
from argus.domain.business.access import InvalidEmail, normalize_email
from argus.domain.email_address import MAX_EMAIL_LENGTH
from fastapi.testclient import TestClient
from loguru import logger
from pydantic import BaseModel, ValidationError

client = TestClient(app)


ROOT = Path(__file__).resolve().parents[1]


def _address(length: int) -> str:
    domain = "@example.com"
    return "a" * (length - len(domain)) + domain


def _strings(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for option in (node, *node.get("anyOf", ())):
        if option.get("type") == "string":
            yield option
        elif option.get("type") == "array":
            yield from _strings(option["items"])


def _request_email_fields() -> dict[str, list[int | None]]:
    """Each email field a request can carry, with the length its schema allows."""

    document = app.openapi()
    schemas = document["components"]["schemas"]
    found: dict[str, list[int | None]] = {}
    seen: set[str] = set()

    def visit(node: Any, owner: str) -> None:
        if isinstance(node, list):
            for item in node:
                visit(item, owner)
        if not isinstance(node, dict):
            return
        name = str(node.get("$ref", "")).rpartition("/")[2]
        if name and name not in seen:
            seen.add(name)
            visit(schemas[name], name)
        for field, value in (node.get("properties") or {}).items():
            if field.lower() in {"email", "emails"} or field.lower().endswith("_email"):
                lengths = [option.get("maxLength") for option in _strings(value)]
                if lengths:
                    found[f"{owner}.{field}"] = lengths
        for value in node.values():
            visit(value, owner)

    for path, operations in document["paths"].items():
        for method, operation in operations.items():
            visit(operation.get("requestBody"), f"{method} {path}")
            for parameter in operation.get("parameters", ()):
                visit({"properties": {parameter["name"]: parameter["schema"]}}, path)
    return found


def test_every_request_email_field_uses_the_shared_length() -> None:
    fields = _request_email_fields()
    assert {"LoginRequest.email", "SignupRequest.email", "AccessRequestCreate.email"} <= set(
        fields
    )
    assert {
        field: lengths
        for field, lengths in fields.items()
        if set(lengths) != {MAX_EMAIL_LENGTH}
    } == {}


@pytest.mark.parametrize(
    ("model", "field", "rest"),
    [
        (RequestedSignupDenialRequest, "email", {}),
        (SenderBody, "value", {"kind": "address", "status": "authorized"}),
    ],
)
def test_models_outside_the_schema_sweep_use_the_shared_length(
    model: type[BaseModel], field: str, rest: dict[str, str]
) -> None:
    model.model_validate({field: _address(MAX_EMAIL_LENGTH), **rest})
    with pytest.raises(ValidationError):
        model.model_validate({field: _address(MAX_EMAIL_LENGTH + 1), **rest})


def test_an_invited_address_uses_the_shared_length() -> None:
    assert normalize_email(_address(MAX_EMAIL_LENGTH))
    with pytest.raises(InvalidEmail):
        normalize_email(_address(MAX_EMAIL_LENGTH + 1))


@pytest.mark.parametrize(
    "typed,stored",
    [
        (" Rosa.Perez+cuadrao@Example.COM ", "rosa.perez+cuadrao@example.com"),
        ("o'neil_99@sub.example.com.do", "o'neil_99@sub.example.com.do"),
        ("josé@example.com", "josé@example.com"),
        ("rosa@localhost", "rosa@localhost"),
    ],
)
def test_an_invited_address_is_one_plain_mailbox(typed: str, stored: str) -> None:
    assert normalize_email(typed) == stored
    assert parseaddr(stored) == ("", stored)


@pytest.mark.parametrize(
    "typed",
    [
        "rosa<rosa@example.com>",
        "<rosa@example.com>",
        "rosa@example.com(casa)",
        "(casa)rosa@example.com",
        '"rosa"@example.com',
        "rosa@example.com,ana@example.com",
        "rosa@example.com;ana@example.com",
        "rosa@ana@example.com",
        "grupo:rosa@example.com;",
        "rosa@example.com.",
        "rosa@[192.0.2.1]",
        "rosa\\@example.com",
        "rosa\u200b@example.com",
        "rosa\x07@example.com",
        "rosa @example.com",
        "rosa",
        "@example.com",
        "rosa@",
    ],
)
def test_another_way_to_write_a_mailbox_is_refused(typed: str) -> None:
    with pytest.raises(InvalidEmail):
        normalize_email(typed)


@pytest.fixture
def gateway(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    auth_router.reset_auth_attempt_limiter_for_tests()
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    monkeypatch.delenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", raising=False)
    gateway = MagicMock()
    gateway.private_alpha_entry.return_value = AllowlistEntry("user", disabled=False)
    gateway.login.side_effect = RuntimeError("wrong password")
    monkeypatch.setattr("argus.api.state.supabase_gateway", gateway)
    yield gateway
    auth_router.reset_auth_attempt_limiter_for_tests()


@pytest.mark.parametrize("action", ["login", "signup"])
def test_a_long_email_is_refused_before_anything_else_runs(
    gateway: MagicMock, action: str
) -> None:
    body = {
        "email": _address(MAX_EMAIL_LENGTH + 1),
        "password": "password123",
        "captcha_token": "captcha-proof",
    }
    messages: list[str] = []
    sink = logger.add(lambda message: messages.append(str(message)))
    try:
        answers = [client.post(f"/api/v1/auth/{action}", json=body) for _ in range(10)]
    finally:
        logger.remove(sink)
    assert {answer.status_code for answer in answers} == {422}
    assert answers[0].json()["code"] == "validation_error"
    assert gateway.mock_calls == []
    assert body["email"] not in answers[0].text
    assert body["email"] not in "".join(messages)


def test_an_email_at_the_shared_length_reaches_sign_in(gateway: MagicMock) -> None:
    email = _address(MAX_EMAIL_LENGTH)
    answer = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "password123", "captcha_token": "proof"},
    )
    assert answer.status_code == 401
    assert gateway.login.call_args.kwargs["email"] == email


def test_a_validation_refusal_names_the_field_and_never_repeats_the_request(
    gateway: MagicMock,
) -> None:
    answer = client.post(
        "/api/v1/auth/login",
        json={"email": "ana@example.com", "password": "correct horse"},
    )
    assert answer.status_code == 422
    (error,) = answer.json()["context"]["errors"]
    assert (error["type"], error["loc"]) == ("missing", ["body", "captcha_token"])
    assert "correct horse" not in answer.text


def test_no_file_types_the_email_length_again() -> None:
    typed = re.compile(rf"[<>=({{\[,:?|&+*]\s*{MAX_EMAIL_LENGTH}\b(?![.,]?\d)")
    files = [
        *(ROOT / "src").rglob("*.py"),
        *(ROOT / "shared" / "cuadrao_shared").glob("*.json"),
    ]
    holders = [
        path.relative_to(ROOT).as_posix()
        for path in files
        if typed.search(path.read_text("utf-8"))
    ]
    assert holders == ["shared/cuadrao_shared/email_address.json"]
