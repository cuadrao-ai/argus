"""Who gets in, from the account facts alone, and how every refusal answers."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from argus.api import dependencies
from argus.api import state as api_state
from argus.api.access_tokens import UserId
from argus.api.account_deletion_auth import deletion_requester
from argus.api.app_setup import add_core_middleware_and_handlers
from argus.api.request_identity import (
    AccountFacts,
    Admitted,
    DeletionRequester,
    Door,
    Refused,
    judge,
    read_account_facts,
)
from argus.api.schemas import User
from faker import Faker
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from tests.access_token_support import KeySetServer, SigningKey, verifier_for

INVALID_TOKEN = "Invalid or expired access token."
REGISTERED_ONLY = "A registered account is required."


@pytest.fixture
def facts(faker: Faker) -> AccountFacts:
    return AccountFacts(
        user_id=UserId(uuid4()),
        email=faker.email(domain="example.test"),
        anonymous=False,
        soft_deleted=False,
        banned=False,
        session_live=True,
        placeholder=False,
        deletion_in_flight=False,
        user_metadata={"language": "es-419"},
    )


def test_a_live_account_is_admitted_at_every_door(facts: AccountFacts) -> None:
    admitted = Admitted(facts.user_id, str(facts.email), facts.user_metadata)

    assert judge(facts, Door.APP) == admitted
    assert judge(facts, Door.ACCOUNT_DELETION) == admitted


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"session_live": False}, "session_ended"),
        ({"placeholder": True}, "placeholder"),
        ({"placeholder": True, "deletion_in_flight": True}, "placeholder"),
        ({"soft_deleted": True}, "soft_deleted"),
        ({"banned": True}, "banned"),
        ({"anonymous": True}, "anonymous"),
        ({"email": None}, "no_email"),
        ({"email": ""}, "no_email"),
    ],
)
@pytest.mark.parametrize("door", list(Door))
def test_a_closed_or_unregistered_account_is_refused_at_every_door(
    facts: AccountFacts, change: dict[str, Any], reason: str, door: Door
) -> None:
    assert judge(replace(facts, **change), door) == Refused(reason)


def test_no_account_is_refused(facts: AccountFacts) -> None:
    assert judge(None, Door.APP) == Refused("no_account")
    assert judge(None, Door.ACCOUNT_DELETION) == Refused("no_account")


def test_a_deletion_in_flight_is_let_in_only_at_the_deletion_door(
    facts: AccountFacts,
) -> None:
    # The run bans the account, and the ban does not close the deletion door.
    locked = replace(facts, deletion_in_flight=True, banned=True)

    assert judge(locked, Door.APP) == Refused("deletion_in_flight")
    assert judge(locked, Door.ACCOUNT_DELETION) == DeletionRequester(facts.user_id)


class _Profiles:
    def __init__(self, faker: Faker) -> None:
        self.created: list[dict[str, Any]] = []
        self._now = faker.date_time()

    def __call__(self, auth_user: dict[str, Any]) -> User:
        self.created.append(auth_user)
        return User(
            id=auth_user["id"],
            email=auth_user["email"],
            created_at=self._now,
            updated_at=self._now,
        )


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch, faker: Faker) -> SimpleNamespace:
    """The real sign-in path: a local key set, account facts the test sets."""
    key = SigningKey.es256()
    server = KeySetServer([key.public_jwk()])
    profiles = _Profiles(faker)
    gateway = SimpleNamespace(
        token_verifier=verifier_for(server),
        history_reader=SimpleNamespace(pool=None),
        get_or_create_profile_for_auth_user=profiles,
    )
    accounts: dict[UserId, AccountFacts] = {}
    monkeypatch.setattr(
        "argus.api.request_identity.read_account_facts",
        lambda _pool, token: accounts.get(token.user_id),
    )
    monkeypatch.setattr(dependencies, "permanent_account_access_allowed", lambda *_: True)
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.delenv("CUADRAO_MOCK_AUTH", raising=False)
    monkeypatch.setattr(api_state, "supabase_gateway", gateway)

    app = FastAPI()
    add_core_middleware_and_handlers(app)

    @app.get("/cuenta")
    def cuenta(user: User = Depends(dependencies.current_user)) -> dict[str, str]:  # noqa: B008
        return {"id": user.id}

    @app.post("/borrar")
    def borrar(request: Request) -> dict[str, object]:
        user = deletion_requester(request)
        return {
            "id": user.id,
            "locked": getattr(request.state, "account_deletion_started", False),
        }

    def sign_in(account: AccountFacts) -> dict[str, str]:
        accounts[account.user_id] = account
        token = key.sign(sub=str(account.user_id), session_id=str(uuid4()))
        return {"Authorization": f"Bearer {token}"}

    return SimpleNamespace(
        client=TestClient(app), sign_in=sign_in, server=server, gateway=gateway, profiles=profiles
    )


def _refusal(response: Any) -> tuple[int, str, str]:
    body = response.json()
    return response.status_code, body["code"], body["detail"]


def test_an_admitted_account_reaches_the_route_with_its_profile(
    wired: SimpleNamespace, facts: AccountFacts
) -> None:
    response = wired.client.get("/cuenta", headers=wired.sign_in(facts))

    assert response.status_code == 200
    assert response.json() == {"id": str(facts.user_id)}
    assert wired.profiles.created == [
        {
            "id": str(facts.user_id),
            "email": facts.email,
            "is_anonymous": False,
            "user_metadata": {"language": "es-419"},
        }
    ]


@pytest.mark.parametrize(
    ("change", "detail"),
    [
        ({"session_live": False}, INVALID_TOKEN),
        ({"banned": True}, INVALID_TOKEN),
        ({"deletion_in_flight": True}, INVALID_TOKEN),
        ({"anonymous": True}, REGISTERED_ONLY),
        ({"email": None}, REGISTERED_ONLY),
    ],
)
def test_each_refusal_keeps_its_answer(
    wired: SimpleNamespace, facts: AccountFacts, change: dict[str, Any], detail: str
) -> None:
    response = wired.client.get("/cuenta", headers=wired.sign_in(replace(facts, **change)))

    assert _refusal(response) == (401, "unauthorized", detail)
    assert wired.profiles.created == []


def test_a_token_that_does_not_verify_is_refused(
    wired: SimpleNamespace, facts: AccountFacts
) -> None:
    wired.sign_in(facts)
    forged = SigningKey.es256().sign(sub=str(facts.user_id), session_id=str(uuid4()))

    response = wired.client.get("/cuenta", headers={"Authorization": f"Bearer {forged}"})

    assert _refusal(response) == (401, "unauthorized", INVALID_TOKEN)


def test_no_key_set_and_nothing_cached_signs_the_person_out(
    wired: SimpleNamespace, facts: AccountFacts
) -> None:
    headers = wired.sign_in(facts)
    wired.server.down = True

    response = wired.client.get("/cuenta", headers=headers)

    assert _refusal(response) == (401, "unauthorized", INVALID_TOKEN)


def test_a_locked_person_resumes_at_the_deletion_door(
    wired: SimpleNamespace, facts: AccountFacts
) -> None:
    headers = wired.sign_in(replace(facts, deletion_in_flight=True, banned=True))

    response = wired.client.post("/borrar", headers=headers)

    assert response.status_code == 200
    assert response.json() == {"id": str(facts.user_id), "locked": True}
    assert wired.profiles.created == []


def test_a_forged_token_never_opens_the_deletion_door(
    wired: SimpleNamespace, facts: AccountFacts
) -> None:
    wired.sign_in(replace(facts, deletion_in_flight=True, banned=True))
    forged = SigningKey.es256().sign(sub=str(facts.user_id), session_id=str(uuid4()))

    response = wired.client.post("/borrar", headers={"Authorization": f"Bearer {forged}"})

    assert _refusal(response) == (401, "unauthorized", INVALID_TOKEN)


def test_an_unlocked_person_at_the_deletion_door_signs_in_as_usual(
    wired: SimpleNamespace, facts: AccountFacts
) -> None:
    response = wired.client.post("/borrar", headers=wired.sign_in(facts))

    assert response.json() == {"id": str(facts.user_id), "locked": False}
    assert len(wired.profiles.created) == 1


def test_the_deletion_door_refuses_a_missing_token(wired: SimpleNamespace) -> None:
    response = wired.client.post("/borrar")

    assert _refusal(response) == (
        401,
        "unauthorized",
        "Missing or invalid Authorization header or session cookie.",
    )


class _TimeoutPool:
    def connection(self, *, timeout: float) -> Any:
        raise TimeoutError("pool acquisition timed out")


class _ClosedPool:
    def __init__(self) -> None:
        self.checkouts = 0

    @contextmanager
    def connection(self, *, timeout: float) -> Any:
        self.checkouts += 1
        yield SimpleNamespace(broken=True, cursor=self._cursor)

    @contextmanager
    def _cursor(self) -> Any:
        def execute(*_: Any) -> None:
            raise psycopg.OperationalError("server closed the connection unexpectedly")

        yield SimpleNamespace(execute=execute)


@pytest.mark.parametrize("pool", [_TimeoutPool, _ClosedPool])
def test_unreadable_account_facts_ask_for_a_retry(
    wired: SimpleNamespace,
    facts: AccountFacts,
    monkeypatch: pytest.MonkeyPatch,
    pool: type,
) -> None:
    monkeypatch.setattr("argus.api.request_identity.read_account_facts", read_account_facts)
    wired.gateway.history_reader.pool = held = pool()

    response = wired.client.get("/cuenta", headers=wired.sign_in(facts))

    assert response.status_code == 503
    assert response.json()["code"] == "auth_session_verification_unavailable"
    if isinstance(held, _ClosedPool):
        assert held.checkouts == 2
