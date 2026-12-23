"""On real PostgreSQL: one locally checked token and one account-facts
statement decide who is calling, with the same answers the sign-in service
and the old session check gave."""

from __future__ import annotations

import hashlib
import os
import threading
from collections import Counter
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
from argus.api import state as api_state
from argus.api.access_tokens import UserId
from argus.api.account_access import AdmissionPolicy
from argus.api.main import app
from argus.api.request_identity import (
    Admitted,
    DeletionRequester,
    Door,
    Refused,
    read_one_row,
    resolve_identity,
)
from argus.domain.account_facts import ACCOUNT_CLOSED_BY, account_open_sql
from argus.domain.business.access import PostgresAccessStore
from argus.domain.business.spaces import PostgresSpaceStore
from faker import Faker
from fastapi.testclient import TestClient
from loguru import logger
from psycopg._pipeline_base import BasePipeline
from psycopg.pq import PipelineStatus

from tests.access_token_support import ISSUER, KeySetServer, SigningKey, verifier_for
from tests.account_closure_support import CLOSURES, closed_account
from tests.test_account_access import (
    ADMITTED_WITHOUT_BUSINESS,
    CLOSED,
    ENTRIES,
    INVITES,
    OPEN,
    OPEN_INVITES,
)
from tests.test_financial_accounts_postgres import _delete_users

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not DSN, reason="ARGUS_DISPOSABLE_DATABASE_URL is not configured"
)


@pytest.fixture
def pool() -> Iterator[Any]:
    from argus.domain import identity_pool

    identity_pool.identity_pool_for_database_url.cache_clear()
    opened = identity_pool.identity_pool_for_database_url(DSN)
    try:
        yield opened
    finally:
        opened.close()
        identity_pool.identity_pool_for_database_url.cache_clear()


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
    def connection(self, timeout: float | None = None) -> Iterator[Any]:
        self.checkouts += 1
        with self._pool.connection(timeout) as connection:
            yield _CountingConnection(connection, self)


class _CountingConnection:
    def __init__(self, connection: Any, pool: _CountingPool) -> None:
        self._connection = connection
        self._pool = pool

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)

    def cursor(self) -> Any:
        return _CountingCursor(self._connection.cursor(), self._pool)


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
    """Rows written straight into auth, public and argus_private, removed afterwards."""

    def __init__(self, faker: Faker) -> None:
        self.faker = faker
        self.users: list[UUID] = []
        self.placeholders: list[UUID] = []
        self.listed: list[str] = []

    def person(
        self,
        *,
        anonymous: bool = False,
        email: str | None = "",
        allowlist: str | None = "user",
        disabled: bool = False,
        profile: bool = True,
        admin: bool = False,
    ) -> UUID:
        user_id = uuid4()
        address = self.faker.email(domain="example.test") if email == "" else email
        with psycopg.connect(DSN, autocommit=True) as admin_db:
            admin_db.execute(
                "insert into auth.users"
                " (id, email, is_anonymous, raw_user_meta_data, email_confirmed_at)"
                " values (%s, %s, %s, %s::jsonb, now())",
                (user_id, address, anonymous, '{"language": "es-419"}'),
            )
            if profile:
                admin_db.execute(
                    "insert into public.profiles (id, email, display_name, is_admin)"
                    " values (%s, %s, %s, %s)",
                    (user_id, address, self.faker.name(), admin),
                )
        self.users.append(user_id)
        if allowlist is not None and address:
            self.list(address.strip().lower(), allowlist, disabled=disabled)
        return user_id

    def list(self, email: str, role: str, *, disabled: bool = False) -> None:
        self.listed.append(email)
        self.run(
            "insert into public.private_alpha_allowlist (email, role, disabled_at)"
            " values (%s, %s, case when %s then now() end)",
            email,
            role,
            disabled,
        )

    def email(self, user_id: UUID) -> str:
        with psycopg.connect(DSN, autocommit=True) as admin:
            return admin.execute(
                "select lower(email) from auth.users where id = %s", (user_id,)
            ).fetchone()[0]

    def profile(self, user_id: UUID) -> dict[str, Any] | None:
        with psycopg.connect(DSN, autocommit=True) as admin:
            rows = admin.execute(
                "select email, is_admin from public.profiles where id = %s", (user_id,)
            ).fetchall()
        assert len(rows) <= 1
        return {"email": rows[0][0], "is_admin": rows[0][1]} if rows else None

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
            admin.execute(
                "delete from public.private_alpha_allowlist where email = any(%s)",
                (self.listed,),
            )
        with psycopg.connect(DSN) as admin:
            _delete_users(admin, {str(user): str(user) for user in self.users})
        with psycopg.connect(DSN, autocommit=True) as admin:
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
        token_verifier=verifier, identity_pool=counting
    )

    def run(
        user_id: UUID,
        session_id: UUID,
        door: Door = Door.APP,
        policy: AdmissionPolicy = CLOSED,
    ) -> Any:
        token = key.sign(sub=str(user_id), session_id=str(session_id))
        counting.statements = 0
        identity = resolve_identity(
            SimpleNamespace(state=SimpleNamespace()), gateway, token, door, policy
        )
        run.statements = counting.statements
        return identity

    run.pool = counting
    yield run


def test_a_live_session_is_admitted_with_its_profile_in_one_statement(
    world: _World, resolve: Resolve
) -> None:
    person = world.person()
    session = world.session(person)

    identity = resolve(person, session)

    assert isinstance(identity, Admitted)
    assert identity.user_id == UserId(person)
    assert identity.user_metadata == {"language": "es-419"}
    assert identity.profile is not None
    assert (identity.profile["id"], identity.profile["email"]) == (
        str(person),
        world.email(person),
    )
    assert resolve.statements == 1


def test_a_first_sign_in_has_no_profile_yet(world: _World, resolve: Resolve) -> None:
    person = world.person(profile=False)

    identity = resolve(person, world.session(person))

    assert isinstance(identity, Admitted)
    assert identity.profile is None


@pytest.mark.parametrize("policy", [CLOSED, OPEN])
@pytest.mark.parametrize("entry", list(ENTRIES))
def test_every_allowlist_state_meets_the_public_switch(
    world: _World, resolve: Resolve, faker: Faker, policy: AdmissionPolicy, entry: str
) -> None:
    email = faker.email(domain="example.test")
    padded_upper_case = f"  {email.upper()}"
    person = world.person(email=padded_upper_case, allowlist=None)
    row = ENTRIES[entry]
    if row is not None:
        world.list(email.lower(), row.role, disabled=row.disabled)

    identity = resolve(person, world.session(person), policy=policy)

    if entry in ADMITTED_WITHOUT_BUSINESS[policy]:
        assert isinstance(identity, Admitted)
        assert identity.admin is (entry in {"admin", "developer"})
    else:
        assert identity == Refused("not_admitted")
    assert resolve.statements == 1


@pytest.fixture
def business(world: _World) -> Iterator[SimpleNamespace]:
    from psycopg_pool import ConnectionPool

    with ConnectionPool(DSN, min_size=0, max_size=4) as pool:
        spaces, access = PostgresSpaceStore(pool), PostgresAccessStore(pool)
        owner = world.person(allowlist="user")
        space, _ = spaces.create(str(owner), "Colmado")

        def invite(person: UUID) -> str:
            _, listed = access.give(space.id, str(owner), world.email(person))
            return next(i.id for i in listed.invites if i.email == world.email(person))

        def accept(person: UUID) -> str:
            return access.accept_invite(str(person), space.id, invite(person))

        yield SimpleNamespace(
            space=space.id, owner=owner, access=access, invite=invite, accept=accept
        )


def test_a_business_invitation_admits_only_while_its_switch_is_on(
    world: _World, resolve: Resolve, business: SimpleNamespace
) -> None:
    invited = world.person(allowlist=None)
    business.invite(invited)
    session = world.session(invited)

    assert resolve(invited, session, policy=CLOSED) == Refused("not_admitted")
    admitted = resolve(invited, session, policy=INVITES)
    assert isinstance(admitted, Admitted)
    assert admitted.standing is False
    assert resolve.statements == 1

    disabled = world.person(allowlist="user", disabled=True)
    business.invite(disabled)
    assert resolve(disabled, world.session(disabled), policy=INVITES) == Refused(
        "not_admitted"
    )


def test_a_grant_admits_its_grantee_and_no_one_else(
    world: _World, resolve: Resolve, business: SimpleNamespace
) -> None:
    member, stranger = world.person(allowlist=None), world.person(allowlist=None)
    business.accept(member)

    assert isinstance(resolve(member, world.session(member), policy=INVITES), Admitted)
    assert resolve(stranger, world.session(stranger), policy=INVITES) == Refused(
        "not_admitted"
    )


@pytest.mark.parametrize(
    ("policy", "listed", "invited"),
    [
        (CLOSED, True, None),
        (INVITES, True, False),
        (OPEN_INVITES, True, True),
        (OPEN, True, True),
    ],
)
def test_standing_matches_the_gate_without_a_business(
    world: _World,
    resolve: Resolve,
    business: SimpleNamespace,
    policy: AdmissionPolicy,
    listed: bool,
    invited: bool | None,
) -> None:
    by_hand = world.person(allowlist="user")
    by_invite = world.person(allowlist=None)
    business.invite(by_hand)
    business.invite(by_invite)

    assert resolve(by_hand, world.session(by_hand), policy=policy).standing is listed
    answer = resolve(by_invite, world.session(by_invite), policy=policy)
    if invited is None:
        assert answer == Refused("not_admitted")
    else:
        assert answer.standing is invited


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
    person = world.person(anonymous=True, email=None, profile=False)

    assert resolve(person, world.session(person)) == Refused("anonymous")


def test_an_account_without_email_is_refused(world: _World, resolve: Resolve) -> None:
    person = world.person(email=None, profile=False)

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


def _account_is_open(person: UUID) -> bool:
    with psycopg.connect(DSN) as db:
        return db.execute(f"select {account_open_sql('%s')}", (person,)).fetchone()[0]


def test_every_fact_that_closes_an_account_has_a_case() -> None:
    assert set(CLOSURES) == set(ACCOUNT_CLOSED_BY)


@pytest.mark.parametrize(
    ("fact", "reason"),
    [
        ("placeholder", "placeholder"),
        ("deletion_in_flight", "deletion_in_flight"),
        ("soft_deleted", "soft_deleted"),
        ("banned", "banned"),
        ("anonymous", "anonymous"),
        ("disabled", "not_admitted"),
    ],
)
def test_the_web_and_a_channel_without_a_session_close_the_same_accounts(
    world: _World, resolve: Resolve, fact: str, reason: str
) -> None:
    person = world.person()
    session = world.session(person)

    with closed_account(str(person), fact):
        assert resolve(person, session, policy=OPEN) == Refused(reason)
        assert not _account_is_open(person)

    assert isinstance(resolve(person, session, policy=OPEN), Admitted)
    assert _account_is_open(person)


@pytest.mark.parametrize("entry", list(ENTRIES))
def test_only_a_disabled_entry_closes_an_account(
    world: _World, faker: Faker, entry: str
) -> None:
    email = faker.email(domain="example.test")
    person = world.person(email=f"  {email.upper()}", allowlist=None)
    row = ENTRIES[entry]
    if row is not None:
        world.list(email.lower(), row.role, disabled=row.disabled)

    assert _account_is_open(person) is not bool(row and row.disabled)


def test_an_unknown_person_has_no_open_account() -> None:
    assert not _account_is_open(uuid4())


@pytest.fixture
def warnings() -> Iterator[list[str]]:
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="WARNING")
    try:
        yield lines
    finally:
        logger.remove(sink)


def _backend_pid(pool: Any) -> int:
    with pool.connection() as connection:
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


@pytest.fixture
def pool_without_startup_options(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """The identity pool behind a pooler that drops startup options, as the
    local transaction pooler does."""
    from argus.domain import db_timing, identity_pool

    connect = db_timing._TimedConnection.connect.__func__

    def without_options(cls: Any, conninfo: str = "", **kwargs: Any) -> Any:
        kwargs.pop("options", None)
        return connect(cls, conninfo, **kwargs)

    monkeypatch.setattr(
        db_timing._TimedConnection, "connect", classmethod(without_options)
    )
    identity_pool.identity_pool_for_database_url.cache_clear()
    opened = identity_pool.identity_pool_for_database_url(DSN)
    try:
        yield opened
    finally:
        opened.close()
        identity_pool.identity_pool_for_database_url.cache_clear()


def test_the_statement_cap_holds_when_the_pooler_drops_startup_options(
    pool_without_startup_options: Any,
) -> None:
    from argus.domain.connection_budget import IDENTITY_STATEMENT_TIMEOUT_MS

    pool = pool_without_startup_options
    cap = f"{IDENTITY_STATEMENT_TIMEOUT_MS // 1000}s"

    with pytest.raises(psycopg.errors.QueryCanceled):
        read_one_row(pool, "select pg_sleep(%s)", (IDENTITY_STATEMENT_TIMEOUT_MS / 400,))
    assert read_one_row(pool, "select current_setting('statement_timeout')", ()) == (cap,)
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        read_one_row(pool, "create table public.identity_write_probe (id int)", ())
    server_session = pool.getconn()
    try:
        assert server_session.execute("show statement_timeout").fetchone() == ("0",)
    finally:
        pool.putconn(server_session)


@pytest.fixture
def round_trips(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """A statement sent alone and a synced pipeline each wait for the server once."""
    seen: Counter[str] = Counter()
    execute = psycopg.Cursor.execute
    enqueue_sync = BasePipeline._enqueue_sync

    def counted(cursor: Any, query: Any, params: Any = None, **kwargs: Any) -> Any:
        if cursor.connection.pgconn.pipeline_status == PipelineStatus.OFF:
            seen["database"] += 1
        return execute(cursor, query, params, **kwargs)

    def synced(pipeline: Any) -> None:
        seen["database"] += 1
        enqueue_sync(pipeline)

    monkeypatch.setattr(psycopg.Cursor, "execute", counted)
    monkeypatch.setattr(BasePipeline, "_enqueue_sync", synced)
    return seen


@pytest.fixture
def gateway_refusing_http(
    pool: Any, key: SigningKey, monkeypatch: pytest.MonkeyPatch, faker: Faker
) -> Iterator[KeySetServer]:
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
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.delenv("CUADRAO_MOCK_AUTH", raising=False)
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "false")
    monkeypatch.setattr(api_state, "supabase_gateway", gateway)
    yield server


@pytest.mark.parametrize("admitted_by", ["allowlist", "business invitation"])
def test_a_steady_signed_in_request_is_one_database_round_trip(
    world: _World,
    key: SigningKey,
    business: SimpleNamespace,
    gateway_refusing_http: KeySetServer,
    round_trips: Counter[str],
    monkeypatch: pytest.MonkeyPatch,
    admitted_by: str,
) -> None:
    if admitted_by == "allowlist":
        person = world.person(allowlist="user")
    else:
        monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED", "true")
        person = world.person(allowlist=None)
        business.invite(person)
    token = key.sign(sub=str(person), session_id=str(world.session(person)))
    email = world.email(person)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}
    round_trips.clear()

    response = client.get("/api/v1/auth/session", headers=headers)

    assert round_trips == Counter(database=1)
    assert response.status_code == 200, response.text
    assert response.json()["user"]["id"] == str(person)
    assert response.json()["user"]["email"] == email
    assert gateway_refusing_http.fetches == 1
    steps = {step.split(";")[0] for step in response.headers["server-timing"].split(", ")}
    measured = {"auth", "auth-renew", "auth-verify", "auth-db", "db-wait", "db-query", "app"}
    assert steps - {"db-connect"} == measured


@pytest.fixture
def through_postgrest(
    pool: Any, key: SigningKey, monkeypatch: pytest.MonkeyPatch
) -> Iterator[SimpleNamespace]:
    if not os.getenv("ARGUS_LOCAL_SUPABASE_URL"):
        pytest.skip("disposable local Supabase gateway is not configured")
    from tests.local_supabase_support import local_supabase_gateway

    gateway = local_supabase_gateway()
    gateway.token_verifier = verifier_for(KeySetServer([key.public_jwk()]))
    calls: Counter[str] = Counter()
    handle = httpx.HTTPTransport.handle_request

    def counted(transport: Any, request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/rest/v1/"):
            calls[request.method] += 1
        return handle(transport, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", counted)
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.delenv("CUADRAO_MOCK_AUTH", raising=False)
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "false")
    monkeypatch.setattr(api_state, "supabase_gateway", gateway)
    yield SimpleNamespace(gateway=gateway, postgrest=calls)


def test_two_first_sign_ins_at_once_create_one_profile(
    world: _World,
    key: SigningKey,
    through_postgrest: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    person = world.person(allowlist="user", profile=False)
    token = key.sign(sub=str(person), session_id=str(world.session(person)))
    gateway = through_postgrest.gateway
    both_found_no_profile = threading.Barrier(2, timeout=10)
    create = gateway.get_or_create_profile_for_auth_user

    def create_together(auth_user: dict[str, Any]) -> Any:
        both_found_no_profile.wait()
        return create(auth_user)

    monkeypatch.setattr(gateway, "get_or_create_profile_for_auth_user", create_together)
    answers: list[Any] = []

    def sign_in() -> None:
        answers.append(
            TestClient(app).get(
                "/api/v1/auth/session", headers={"Authorization": f"Bearer {token}"}
            )
        )

    threads = [threading.Thread(target=sign_in) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert [answer.status_code for answer in answers] == [200, 200]
    assert {answer.json()["user"]["id"] for answer in answers} == {str(person)}
    assert world.profile(person) == {"email": world.email(person), "is_admin": False}


def test_an_admin_row_repairs_the_profile_once(
    world: _World,
    key: SigningKey,
    through_postgrest: SimpleNamespace,
    round_trips: Counter[str],
) -> None:
    person = world.person(allowlist="admin", admin=False)
    token = key.sign(sub=str(person), session_id=str(world.session(person)))
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}

    first = client.get("/api/v1/auth/session", headers=headers)

    assert first.status_code == 200, first.text
    assert first.json()["user"]["is_admin"] is True
    assert world.profile(person) == {"email": world.email(person), "is_admin": True}
    assert through_postgrest.postgrest["PATCH"] == 1

    through_postgrest.postgrest.clear()
    round_trips.clear()
    second = client.get("/api/v1/auth/session", headers=headers)

    assert second.status_code == 200, second.text
    assert second.json()["user"]["is_admin"] is True
    assert through_postgrest.postgrest == Counter()
    assert round_trips == Counter(database=1)
