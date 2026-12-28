"""Who gets in, from the account facts alone, and how every refusal answers."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import fields, replace
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from argus.api import dependencies
from argus.api import state as api_state
from argus.api.access_tokens import UserId
from argus.api.account_access import AdmissionPolicy, AllowlistEntry
from argus.api.account_deletion_auth import deletion_requester
from argus.api.app_setup import add_core_middleware_and_handlers
from argus.api.request_identity import (
    _FACTS_SQL,
    AccountFacts,
    Admitted,
    DeletionRequester,
    Door,
    Refused,
    judge,
    read_account_facts,
)
from argus.api.schemas import User
from argus.domain.account_facts import ACCOUNT_CLOSED_BY, account_open_sql
from argus.domain.brand import BRAND_NAME
from argus.domain.db_timing import ConnectionLost
from argus.domain.supabase_gateway import profile_repair
from faker import Faker
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from tests.access_token_support import KeySetServer, SigningKey, verifier_for

INVALID_TOKEN = "Invalid or expired access token."
REGISTERED_ONLY = "A registered account is required."
CLOSED = AdmissionPolicy(public_signup=False, business_invites=False)
INVITES_ON = AdmissionPolicy(public_signup=False, business_invites=True)
LISTED = AllowlistEntry("user", disabled=False)
#: Facts that need a session or a sign-up policy, so only the web can judge them.
WEB_ONLY = {"session_live", "business_admits"}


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
        allowlist=LISTED,
    )


def _profile_row(facts: AccountFacts, faker: Faker, **change: Any) -> dict[str, Any]:
    now = faker.date_time().isoformat()
    row = {
        "id": str(facts.user_id),
        "email": facts.email,
        "display_name": faker.name(),
        "is_admin": False,
        "created_at": now,
        "updated_at": now,
    }
    return {**row, **change}


def test_the_web_and_the_shared_rule_hold_the_same_facts() -> None:
    judged = {fact.name for fact in fields(AccountFacts) if fact.type == "bool"}

    # ``disabled`` reaches ``judge`` on the allowlist entry.
    assert judged - WEB_ONLY | {"disabled"} == set(ACCOUNT_CLOSED_BY)
    for statement in (*_FACTS_SQL.values(), account_open_sql("%s")):
        assert {name for name, fact in ACCOUNT_CLOSED_BY.items() if fact in statement} == set(
            ACCOUNT_CLOSED_BY
        )


def test_a_live_account_is_admitted_at_every_door(facts: AccountFacts, faker: Faker) -> None:
    row = _profile_row(facts, faker)
    listed = replace(facts, profile=row)
    admitted = Admitted(
        facts.user_id,
        str(facts.email),
        facts.user_metadata,
        standing=True,
        admin=False,
        profile=row,
    )

    assert judge(listed, Door.APP, CLOSED) == admitted
    assert judge(listed, Door.ACCOUNT_DELETION, CLOSED) == admitted


@pytest.mark.parametrize(
    ("allowlist", "business_admits", "policy", "standing"),
    [
        (AllowlistEntry("admin", disabled=False), False, CLOSED, True),
        (None, True, INVITES_ON, False),
        (AllowlistEntry("requested", disabled=False), True, INVITES_ON, False),
        (LISTED, True, INVITES_ON, True),
    ],
)
def test_the_admitted_person_carries_their_standing(
    facts: AccountFacts,
    allowlist: AllowlistEntry | None,
    business_admits: bool,
    policy: AdmissionPolicy,
    standing: bool,
) -> None:
    admitted = judge(
        replace(facts, allowlist=allowlist, business_admits=business_admits),
        Door.APP,
        policy,
    )

    assert isinstance(admitted, Admitted)
    assert admitted.standing is standing
    assert admitted.admin is (allowlist is not None and allowlist.role == "admin")


@pytest.mark.parametrize(
    ("allowlist", "business_admits", "policy"),
    [
        (None, False, CLOSED),
        (None, True, CLOSED),
        (AllowlistEntry("requested", disabled=False), False, CLOSED),
        (AllowlistEntry("user", disabled=True), True, INVITES_ON),
        (None, False, INVITES_ON),
    ],
)
@pytest.mark.parametrize("door", list(Door))
def test_an_account_the_gate_does_not_admit_is_refused_at_every_door(
    facts: AccountFacts,
    allowlist: AllowlistEntry | None,
    business_admits: bool,
    policy: AdmissionPolicy,
    door: Door,
) -> None:
    refused = replace(facts, allowlist=allowlist, business_admits=business_admits)

    assert judge(refused, door, policy) == Refused("not_admitted")


def test_a_locked_person_reaches_the_deletion_door_before_the_gate(
    facts: AccountFacts,
) -> None:
    locked = replace(facts, deletion_in_flight=True, banned=True, allowlist=None)

    assert judge(locked, Door.ACCOUNT_DELETION, CLOSED) == DeletionRequester(facts.user_id)
    assert judge(locked, Door.APP, CLOSED) == Refused("deletion_in_flight")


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
    assert judge(replace(facts, **change), door, CLOSED) == Refused(reason)


def test_no_account_is_refused() -> None:
    assert judge(None, Door.APP, CLOSED) == Refused("no_account")
    assert judge(None, Door.ACCOUNT_DELETION, CLOSED) == Refused("no_account")


def test_a_deletion_in_flight_is_let_in_only_at_the_deletion_door(
    facts: AccountFacts,
) -> None:
    # The run bans the account, and the ban does not close the deletion door.
    locked = replace(facts, deletion_in_flight=True, banned=True)

    assert judge(locked, Door.APP, CLOSED) == Refused("deletion_in_flight")
    assert judge(locked, Door.ACCOUNT_DELETION, CLOSED) == DeletionRequester(facts.user_id)


@pytest.mark.parametrize(
    ("saved_email", "saved_admin", "admin", "repair"),
    [
        (None, False, False, {"email": "ana@example.test", "is_admin": False}),
        (None, True, False, {"email": "ana@example.test", "is_admin": False}),
        (None, False, True, {"email": "ana@example.test", "is_admin": True}),
        ("ana@example.test", False, True, {"is_admin": True}),
        ("ana@example.test", True, True, None),
        ("ana@example.test", True, False, None),
        ("ana@example.test", False, False, None),
    ],
)
def test_a_profile_is_repaired_only_when_it_lacks_its_email_or_admin_role(
    faker: Faker,
    saved_email: str | None,
    saved_admin: bool,
    admin: bool,
    repair: dict[str, Any] | None,
) -> None:
    now = faker.date_time()
    saved = User(
        id=str(uuid4()),
        email=saved_email,
        is_admin=saved_admin,
        created_at=now,
        updated_at=now,
    )

    assert profile_repair(saved, "ana@example.test", admin) == repair


class _Profiles:
    def __init__(self, faker: Faker) -> None:
        self.created: list[dict[str, Any]] = []
        self.updated: list[tuple[str, dict[str, Any]]] = []
        self._now = faker.date_time()

    def __call__(self, auth_user: dict[str, Any]) -> User:
        self.created.append(auth_user)
        return User(
            id=auth_user["id"],
            email=auth_user["email"],
            created_at=self._now,
            updated_at=self._now,
        )

    def update_user(self, user_id: str, updates: dict[str, Any]) -> User:
        self.updated.append((user_id, updates))
        return User(id=user_id, email=None, created_at=self._now, updated_at=self._now).model_copy(
            update=updates
        )


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch, faker: Faker) -> SimpleNamespace:
    """The real sign-in path: a local key set, account facts the test sets."""
    key = SigningKey.es256()
    server = KeySetServer([key.public_jwk()])
    profiles = _Profiles(faker)
    gateway = SimpleNamespace(
        token_verifier=verifier_for(server),
        identity_pool=None,
        get_or_create_profile_for_auth_user=profiles,
        update_user=profiles.update_user,
    )
    accounts: dict[UserId, AccountFacts] = {}
    monkeypatch.setattr(
        "argus.api.request_identity.read_account_facts",
        lambda _pool, token, **_: accounts.get(token.user_id),
    )
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "false")
    monkeypatch.delenv("CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED", raising=False)
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.delenv("CUADRAO_MOCK_AUTH", raising=False)
    monkeypatch.setattr(api_state, "supabase_gateway", gateway)

    app = FastAPI()
    add_core_middleware_and_handlers(app)

    @app.get("/cuenta")
    def cuenta(user: User = Depends(dependencies.current_user)) -> dict[str, str]:  # noqa: B008
        return {"id": user.id}

    @app.get("/me-row")
    def me_row(user: User = Depends(dependencies.current_user)) -> dict[str, Any]:  # noqa: B008
        return {"id": user.id, "display_name": user.display_name}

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


def test_a_first_sign_in_creates_the_profile(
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


def test_a_saved_profile_is_read_from_the_account_row(
    wired: SimpleNamespace, facts: AccountFacts, faker: Faker
) -> None:
    row = _profile_row(facts, faker)

    response = wired.client.get("/me-row", headers=wired.sign_in(replace(facts, profile=row)))

    assert response.status_code == 200
    assert response.json() == {"id": row["id"], "display_name": row["display_name"]}
    assert wired.profiles.created == []
    assert wired.profiles.updated == []


@pytest.mark.parametrize("role", ["admin", "developer"])
def test_an_admin_row_raises_a_saved_profile_to_admin(
    wired: SimpleNamespace, facts: AccountFacts, faker: Faker, role: str
) -> None:
    signed = replace(
        facts,
        allowlist=AllowlistEntry(role, disabled=False),
        profile=_profile_row(facts, faker, is_admin=False),
    )

    response = wired.client.get("/me-row", headers=wired.sign_in(signed))

    assert response.status_code == 200
    assert wired.profiles.updated == [(str(facts.user_id), {"is_admin": True})]
    assert wired.profiles.created == []


@pytest.mark.parametrize(
    "allowlist", [None, AllowlistEntry("requested", False), AllowlistEntry("user", True)]
)
def test_a_person_the_gate_refuses_keeps_todays_answer(
    wired: SimpleNamespace, facts: AccountFacts, allowlist: AllowlistEntry | None
) -> None:
    response = wired.client.get("/cuenta", headers=wired.sign_in(replace(facts, allowlist=allowlist)))

    assert _refusal(response) == (
        403,
        "private_alpha_access_required",
        f"{BRAND_NAME} is in private alpha right now. Use the email that was invited,"
        f" or ask the {BRAND_NAME} team for access.",
    )
    assert wired.profiles.created == []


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
    def connection(self, timeout: float | None = None) -> Any:
        raise TimeoutError("pool acquisition timed out")


class _ClosedPool:
    def __init__(self) -> None:
        self.checkouts = 0

    @contextmanager
    def connection(self, timeout: float | None = None) -> Any:
        self.checkouts += 1
        yield SimpleNamespace(broken=True, cursor=self._cursor)

    def _cursor(self) -> Any:
        def execute(*_: Any) -> None:
            raise ConnectionLost("server closed the connection unexpectedly")

        return SimpleNamespace(execute=execute)


@pytest.mark.parametrize("pool", [_TimeoutPool, _ClosedPool])
def test_unreadable_account_facts_ask_for_a_retry(
    wired: SimpleNamespace,
    facts: AccountFacts,
    monkeypatch: pytest.MonkeyPatch,
    pool: type,
) -> None:
    monkeypatch.setattr("argus.api.request_identity.read_account_facts", read_account_facts)
    wired.gateway.identity_pool = held = pool()

    response = wired.client.get("/cuenta", headers=wired.sign_in(facts))

    assert response.status_code == 503
    assert response.json()["code"] == "auth_session_verification_unavailable"
    if isinstance(held, _ClosedPool):
        assert held.checkouts == 2
