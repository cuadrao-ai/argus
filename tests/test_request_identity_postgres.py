"""On real PostgreSQL: one locally checked token and one account-facts
statement decide who is calling, with the same answers the sign-in service
and the old session check gave."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
from argus.api import dependencies
from argus.api import state as api_state
from argus.api.access_tokens import UserId
from argus.api.main import app
from argus.api.request_identity import (
    Admitted,
    DeletionRequester,
    Door,
    Refused,
    read_one_row,
    resolve_identity,
)
from argus.api.schemas import User
from faker import Faker
from fastapi.testclient import TestClient
from loguru import logger

from tests.access_token_support import ISSUER, KeySetServer, SigningKey, verifier_for

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not DSN, reason="ARGUS_DISPOSABLE_DATABASE_URL is not configured"
)


@pytest.fixture
def pool() -> Iterator[Any]:
    from argus.domain import postgres_history_reader

    postgres_history_reader.history_reader_for_database_url.cache_clear()
    reader = postgres_history_reader.history_reader_for_database_url(DSN)
    try:
        yield reader.pool
    finally:
        reader.pool.close()
        postgres_history_reader.history_reader_for_database_url.cache_clear()


@pytest.fixture
def key() -> SigningKey:
    return SigningKey.es256()


class _CountingPool:
    """The shared pool, counting every statement run through it."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool
        self.checkouts = 0
        self.statements = 0

    @contextmanager
    def connection(self, *, timeout: float) -> Iterator[Any]:
        self.checkouts += 1
        with self._pool.connection(timeout=timeout) as connection:
            yield _CountingConnection(connection, self)


class _CountingConnection:
    def __init__(self, connection: Any, pool: _CountingPool) -> None:
        self._connection = connection
        self._pool = pool

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)

    @contextmanager
    def cursor(self) -> Iterator[Any]:
        with self._connection.cursor() as cursor:
            yield _CountingCursor(cursor, self._pool)


class _CountingCursor:
    def __init__(self, cursor: Any, pool: _CountingPool) -> None:
        self._cursor = cursor
        self._pool = pool

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cursor, name)

    def execute(self, query: str, params: Any = None) -> Any:
        self._pool.statements += 1
        return self._cursor.execute(query, params)


class _World:
    """Rows written straight into auth and argus_private, removed afterwards."""

    def __init__(self, faker: Faker) -> None:
        self.faker = faker
        self.users: list[UUID] = []
        self.placeholders: list[UUID] = []

    def person(self, *, anonymous: bool = False, email: str | None = "") -> UUID:
        user_id = uuid4()
        address = self.faker.email(domain="example.test") if email == "" else email
        with psycopg.connect(DSN, autocommit=True) as admin:
            admin.execute(
                "insert into auth.users (id, email, is_anonymous, raw_user_meta_data)"
                " values (%s, %s, %s, %s::jsonb)",
                (user_id, address, anonymous, '{"language": "es-419"}'),
            )
        self.users.append(user_id)
        return user_id

    def placeholder(self) -> UUID:
        user_id = uuid4()
        with psycopg.connect(DSN, autocommit=True) as admin:
            admin.execute(
                "insert into argus_private.account_placeholders (id) values (%s)", (user_id,)
            )
            admin.execute(
                "insert into auth.users (id, email) values (%s, %s)",
                (user_id, f"exmiembro+{user_id}@cuadrao.invalid"),
            )
        self.placeholders.append(user_id)
        self.users.append(user_id)
        return user_id

    def session(self, user_id: UUID, *, not_after: timedelta | None = None) -> UUID:
        session_id = uuid4()
        with psycopg.connect(DSN, autocommit=True) as admin:
            admin.execute(
                "insert into auth.sessions (id, user_id, not_after)"
                " values (%s, %s, now() + %s)",
                (session_id, user_id, not_after),
            )
        return session_id

    def run(self, sql: str, *params: Any) -> None:
        with psycopg.connect(DSN, autocommit=True) as admin:
            admin.execute(sql, params)

    def start_deletion(self, user_id: UUID) -> None:
        self.run(
            "insert into argus_private.account_deletion_runs"
            " (subject_hash, user_id, analytics_distinct_id, status)"
            " values (%s, %s, %s, 'started')",
            hashlib.sha256(str(user_id).encode()).hexdigest(),
            user_id,
            self.faker.uuid4(),
        )

    def clean(self) -> None:
        with psycopg.connect(DSN, autocommit=True) as admin:
            admin.execute(
                "delete from argus_private.account_deletion_runs where user_id = any(%s)",
                (self.users,),
            )
            admin.execute("delete from auth.users where id = any(%s)", (self.users,))
            admin.execute(
                "delete from argus_private.account_placeholders where id = any(%s)",
                (self.placeholders,),
            )


@pytest.fixture
def world(faker: Faker) -> Iterator[_World]:
    rows = _World(faker)
    try:
        yield rows
    finally:
        rows.clean()


Resolve = Callable[..., Any]


@pytest.fixture
def resolve(pool: Any, key: SigningKey) -> Iterator[Resolve]:
    verifier = verifier_for(KeySetServer([key.public_jwk()]))
    counting = _CountingPool(pool)
    gateway = SimpleNamespace(
        token_verifier=verifier, history_reader=SimpleNamespace(pool=counting)
    )

    def run(user_id: UUID, session_id: UUID, door: Door = Door.APP) -> Any:
        token = key.sign(sub=str(user_id), session_id=str(session_id))
        counting.statements = 0
        identity = resolve_identity(SimpleNamespace(state=SimpleNamespace()), gateway, token, door)
        run.statements = counting.statements
        return identity

    run.pool = counting
    yield run


def test_a_live_session_is_admitted_in_one_statement(world: _World, resolve: Resolve) -> None:
    person = world.person()
    session = world.session(person)

    identity = resolve(person, session)

    assert isinstance(identity, Admitted)
    assert identity.user_id == UserId(person)
    assert identity.user_metadata == {"language": "es-419"}
    assert resolve.statements == 1


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("signed_out", "session_ended"),
        ("past_not_after", "session_ended"),
        ("banned", "banned"),
        ("auth_user_deleted", "no_account"),
        ("soft_deleted", "soft_deleted"),
    ],
)
def test_an_ended_or_closed_account_is_refused(
    world: _World, resolve: Resolve, change: str, reason: str
) -> None:
    person = world.person()
    session = world.session(person)
    {
        "signed_out": lambda: world.run("delete from auth.sessions where id = %s", session),
        "past_not_after": lambda: world.run(
            "update auth.sessions set not_after = now() - interval '1 second' where id = %s",
            session,
        ),
        "banned": lambda: world.run(
            "update auth.users set banned_until = now() + interval '1 day' where id = %s",
            person,
        ),
        "auth_user_deleted": lambda: world.run("delete from auth.users where id = %s", person),
        "soft_deleted": lambda: world.run(
            "update auth.users set deleted_at = now() where id = %s", person
        ),
    }[change]()

    assert resolve(person, session) == Refused(reason)


def test_a_session_inside_its_not_after_and_an_expired_ban_are_admitted(
    world: _World, resolve: Resolve
) -> None:
    person = world.person()
    session = world.session(person, not_after=timedelta(hours=1))
    world.run(
        "update auth.users set banned_until = now() - interval '1 second' where id = %s",
        person,
    )

    assert isinstance(resolve(person, session), Admitted)


def test_an_anonymous_account_is_refused(world: _World, resolve: Resolve) -> None:
    person = world.person(anonymous=True, email=None)

    assert resolve(person, world.session(person)) == Refused("anonymous")


def test_an_account_without_email_is_refused(world: _World, resolve: Resolve) -> None:
    person = world.person(email=None)

    assert resolve(person, world.session(person)) == Refused("no_email")


def test_another_persons_session_is_refused(world: _World, resolve: Resolve) -> None:
    person, other = world.person(), world.person()
    others_session = world.session(other)

    assert resolve(person, others_session) == Refused("session_ended")


@pytest.mark.parametrize("door", list(Door))
def test_a_placeholder_is_refused_at_every_door(
    world: _World, resolve: Resolve, door: Door
) -> None:
    placeholder = world.placeholder()
    session = world.session(placeholder)
    world.start_deletion(placeholder)

    assert resolve(placeholder, session, door) == Refused("placeholder")


def test_a_deletion_in_flight_locks_every_route_but_the_deletion_door(
    world: _World, resolve: Resolve
) -> None:
    person = world.person()
    session = world.session(person)
    world.start_deletion(person)
    # The run bans the account so no refresh or sign-in works.
    world.run(
        "update auth.users set banned_until = now() + interval '100 years' where id = %s",
        person,
    )

    assert resolve(person, session, Door.APP) == Refused("deletion_in_flight")
    assert resolve(person, session, Door.ACCOUNT_DELETION) == DeletionRequester(
        UserId(person)
    )


@pytest.fixture
def warnings() -> Iterator[list[str]]:
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="WARNING")
    try:
        yield lines
    finally:
        logger.remove(sink)


def _backend_pid(pool: Any) -> int:
    with pool.connection(timeout=2.0) as connection:
        return connection.execute("select pg_backend_pid()").fetchone()[0]


def test_the_check_survives_the_server_closing_the_pooled_connection(
    world: _World, resolve: Resolve, pool: Any, warnings: list[str]
) -> None:
    person = world.person()
    session = world.session(person)
    assert isinstance(resolve(person, session), Admitted)
    held_backend = _backend_pid(pool)
    assert warnings == []

    world.run("select pg_terminate_backend(%s, 5000)", held_backend)

    assert isinstance(resolve(person, session), Admitted)
    assert len(warnings) == 1
    assert str(person) not in warnings[0]
    assert _backend_pid(pool) != held_backend


@pytest.mark.parametrize(
    ("query", "error"),
    [
        ("select 1 / 0", psycopg.errors.DivisionByZero),
        # Past the pool's 2 second statement timeout. The connection stays live.
        ("select pg_sleep(5)", psycopg.errors.QueryCanceled),
    ],
)
def test_a_query_that_fails_on_a_live_connection_runs_once(
    pool: Any, warnings: list[str], query: str, error: type[Exception]
) -> None:
    counting = _CountingPool(pool)

    with pytest.raises(error):
        read_one_row(counting, query, ())

    assert counting.checkouts == 1
    assert warnings == []


def test_a_signed_in_request_never_calls_the_sign_in_service(
    pool: Any,
    world: _World,
    key: SigningKey,
    monkeypatch: pytest.MonkeyPatch,
    faker: Faker,
) -> None:
    """Every HTTP call fails except the key set, so a request that asked the
    sign-in service for its user would fail here."""
    from argus.domain.supabase_gateway import SupabaseGateway

    server = KeySetServer([key.public_jwk()])
    monkeypatch.setattr(
        httpx.HTTPTransport, "handle_request", lambda _transport, request: server(request)
    )
    base_url = ISSUER.removesuffix("/auth/v1")
    with patch.dict(
        os.environ,
        {
            "SUPABASE_URL": base_url,
            "SUPABASE_SERVICE_ROLE_KEY": faker.pystr(),
            "SUPABASE_ANON_KEY": faker.pystr(),
            "DATABASE_URL": DSN,
        },
    ):
        gateway = SupabaseGateway.from_env()
    person = world.person()
    session = world.session(person)
    token = key.sign(sub=str(person), session_id=str(session))
    now = faker.date_time()
    monkeypatch.setattr(
        gateway,
        "get_or_create_profile_for_auth_user",
        lambda auth_user: User(
            id=auth_user["id"], email=auth_user["email"], created_at=now, updated_at=now
        ),
    )
    monkeypatch.setattr(dependencies, "permanent_account_access_allowed", lambda *_: True)
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.delenv("CUADRAO_MOCK_AUTH", raising=False)
    monkeypatch.setattr(api_state, "supabase_gateway", gateway)

    response = TestClient(app).get(
        "/api/v1/auth/session", headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["user"]["id"] == str(person)
    assert server.fetches == 1
