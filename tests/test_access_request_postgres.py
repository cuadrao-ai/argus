"""Real-PG access request and exactly-once approval mail reservations."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest
from argus.api import state
from argus.domain.supabase_gateway import SupabaseGateway
from faker import Faker

from tests.test_access_approval_api import PATH, client
from tests.test_access_approval_api import world as approval_world

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()
pytestmark = pytest.mark.skipif(not DSN, reason="Disposable Postgres required")
psycopg = pytest.importorskip("psycopg")
fake = Faker()
world = approval_world


def _random_email() -> str:
    return fake.unique.email(domain="example.test").lower()


def _rpc(name, *args):
    placeholders = ",".join(["%s"] * len(args))
    with psycopg.connect(DSN, autocommit=True) as connection:
        connection.execute("set role service_role")
        return connection.execute(f"select public.{name}({placeholders})", args).fetchone()[0]


def _request(email, language="en", enabled=True):
    return _rpc("request_private_alpha_access", email, language, enabled)


def _role(email):
    with psycopg.connect(DSN) as connection:
        return connection.execute(
            "select role, language, disabled_at from public.private_alpha_allowlist where email=%s",
            (email,),
        ).fetchone()


def _snapshot(request_id):
    return _rpc("read_access_approval", request_id)


def _reserve(request_id):
    return _rpc("reserve_access_approval", request_id)


def _record(request_id, claim, outcome):
    return _rpc("complete_access_approval", request_id, claim, outcome)


@pytest.fixture
def address():
    emails = []

    def create():
        email = _random_email()
        emails.append(email)
        return email

    yield create
    with psycopg.connect(DSN) as connection:
        connection.execute(
            "delete from public.private_alpha_allowlist where email=any(%s)", (emails,)
        )


def test_switch_off_keeps_the_old_public_request_without_a_mail_row(address):
    email = address()
    assert _request(email, enabled=False) is None
    assert _role(email) == ("requested", "en", None)
    with psycopg.connect(DSN) as connection:
        assert connection.execute(
            "select count(*) from argus_private.access_request_mail where recipient_email=%s",
            (email,),
        ).fetchone() == (0,)


@pytest.mark.parametrize("role,disabled", [
    ("requested", False), ("user", False), ("admin", False),
    ("developer", False), ("requested", True), ("user", True),
])
def test_existing_rows_never_change_and_only_waiting_can_notify(role, disabled, address):
    email = address()
    with psycopg.connect(DSN) as connection:
        connection.execute(
            """insert into public.private_alpha_allowlist(email, role, language, disabled_at)
            values (%s,%s,'en',case when %s then now() else null end)""",
            (email, role, disabled),
        )
    before = _role(email)
    request_id = _request(email, "es-419")
    assert (request_id is not None) == (role == "requested" and not disabled)
    assert _role(email) == before


def test_concurrent_requests_create_one_mail_identity(address):
    email = address()
    barrier = Barrier(4)

    def request(_):
        barrier.wait(timeout=10)
        return _request(email, language="es-419")

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(request, range(4)))
    assert ids[0] is not None and len(set(ids)) == 1
    assert _role(email) == ("requested", "es-419", None)


def test_notice_limit_is_atomic_across_addresses_and_never_loses_request(address):
    first, second = address(), address()
    with psycopg.connect(DSN) as connection:
        current = connection.execute(
            """select reservations from argus_private.access_request_notice_days
            where day=(now() at time zone 'UTC')::date"""
        ).fetchone()
    limit = (current[0] if current else 0) + 1
    ids = [_request(first), _request(second)]
    barrier = Barrier(2)

    def reserve(request_id):
        barrier.wait(timeout=10)
        return _rpc("reserve_access_request_notice", request_id, limit)

    with ThreadPoolExecutor(max_workers=2) as pool:
        sent = list(pool.map(reserve, ids))
    assert sent.count(None) == 1
    assert next(result["email"] for result in sent if result) in (first, second)
    assert _role(first)[0] == _role(second)[0] == "requested"
    for request_id in ids:
        assert _rpc("reserve_access_request_notice", request_id, limit) is None
    with psycopg.connect(DSN) as connection:
        connection.execute(
            "delete from public.private_alpha_allowlist where email = %s",
            (next(result["email"] for result in sent if result),),
        )
    assert _rpc("reserve_access_request_notice", _request(address()), limit) is None


def test_get_is_read_only_and_approval_commits_before_the_send(address):
    email = address()
    request_id = _request(email, "es-419")
    assert _snapshot(request_id) == {"email": email, "state": "waiting"}
    assert _role(email) == ("requested", "es-419", None)
    send = _reserve(request_id)
    assert send["language"] == "es-419"
    assert _role(email) == ("user", "es-419", None)
    assert send["claim_id"] and send["send_key"]
    assert _record(request_id, send["claim_id"], "accepted") is True
    assert _snapshot(request_id) == {"email": email, "state": "already_approved"}
    assert _reserve(request_id) == _snapshot(request_id)


def test_two_admins_reserve_one_send(address):
    email = address()
    request_id = _request(email)
    barrier = Barrier(2)

    def approve(_):
        barrier.wait(timeout=10)
        return _reserve(request_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(approve, range(2)))
    assert sum("claim_id" in result for result in results) == 1
    assert _role(email)[0] == "user"


@pytest.mark.parametrize("role,disabled", [("requested", True), ("user", True),
    ("admin", False), ("developer", False), ("user", False)])
def test_admin_action_never_changes_externally_modified_row(address, role, disabled):
    email = address()
    request_id = _request(email)
    with psycopg.connect(DSN) as connection:
        connection.execute(
            """update public.private_alpha_allowlist set role=%s,
            disabled_at=case when %s then now() else null end where email=%s""",
            (role, disabled, email),
        )
    before = _role(email)
    result = _reserve(request_id)
    assert result is None if disabled else "claim_id" not in result
    assert _role(email) == before


@pytest.mark.parametrize("role", ["anon", "authenticated"])
def test_browser_cannot_read_or_write_request_mail(role, address):
    request_id = _request(address())
    with psycopg.connect(DSN, autocommit=True) as connection:
        connection.execute(f"set role {role}")
        for sql, params in (
            ("select * from argus_private.access_request_mail", ()),
            ("select public.read_access_approval(%s)", (request_id,)),
            ("select public.reserve_access_approval(%s)", (request_id,)),
            ("select public.reserve_access_request_notice(%s,50)", (request_id,)),
            ("select public.complete_access_request_notice(%s,%s,'accepted')", (request_id, uuid4())),
            ("select public.request_private_alpha_access(%s,'en',true)", (address(),)),
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                connection.execute(sql, params)


def test_account_erasure_cascades_all_new_mail_data(address):
    email = address()
    request_id = _request(email)
    send = _reserve(request_id)
    assert _record(request_id, send["claim_id"], "accepted") is True
    user_id = uuid4()
    try:
        with psycopg.connect(DSN) as connection:
            connection.execute(
                "insert into auth.users(id, email, is_anonymous) values (%s,%s,false)",
                (user_id, email),
            )
            connection.execute("set local argus.locked_history_writer = 'deletion'")
            connection.execute("select argus_private.deletion_finish(%s, null)", (user_id,))
            assert connection.execute(
                "select count(*) from argus_private.access_request_mail where recipient_email = %s",
                (email,),
            ).fetchone() == (0,)
    finally:
        with psycopg.connect(DSN) as connection:
            connection.execute("delete from auth.users where id=%s", (user_id,))
    assert _snapshot(request_id) is None
    assert _reserve(request_id) is None


def test_an_operator_reset_cannot_send_a_second_accepted_mail(address):
    email = address()
    request_id = _request(email)
    first = _reserve(request_id)
    assert _record(request_id, first["claim_id"], "accepted") is True
    with psycopg.connect(DSN) as connection:
        connection.execute(
            "update public.private_alpha_allowlist set role='requested' where email=%s",
            (email,),
        )
    assert _reserve(request_id) == {"email": email, "state": "already_approved"}
    assert _role(email)[0] == "user"


def test_operator_can_still_approve_existing_requests_without_a_mail_row(address):
    email = address()
    assert _request(email, enabled=False) is None
    with psycopg.connect(DSN) as connection:
        connection.execute("set local role service_role")
        connection.execute(
            "update public.private_alpha_allowlist set role='user' where email=%s",
            (email,),
        )
    assert _role(email) == ("user", "en", None)


@pytest.mark.parametrize("role", ["anon", "authenticated"])
def test_browser_cannot_insert_an_access_row_directly(address, role):
    with psycopg.connect(DSN) as connection:
        connection.execute(f"set local role {role}")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(
                "insert into public.private_alpha_allowlist(email,role,language) values (%s,'user','en')",
                (address(),),
            )


@pytest.mark.parametrize("notice_fails", [False, True])
def test_full_admin_approval_path_with_real_postgres_and_mail_retry(world, monkeypatch, notice_fails):
    from smtplib import SMTPRecipientsRefused

    import psycopg
    from argus.domain import resend_email

    dsn = os.environ["ARGUS_DISPOSABLE_DATABASE_URL"]
    calls = []

    class LocalRPC:
        def rpc(self, name, params):
            def execute():
                calls.append(name)
                with psycopg.connect(dsn, autocommit=True) as connection:
                    connection.execute("set role service_role")
                    placeholders = ",".join(["%s"] * len(params))
                    result = connection.execute(
                        f"select public.{name}({placeholders})", tuple(params.values())
                    ).fetchone()[0]
                    return SimpleNamespace(data=str(result) if type(result).__name__ == "UUID" else result)
            return SimpleNamespace(execute=execute)

    gateway = SupabaseGateway(client=LocalRPC())
    monkeypatch.setattr(gateway, "private_alpha_entry", world.gateway.private_alpha_entry)
    monkeypatch.setattr(gateway, "get_or_create_profile_for_auth_user",
                       world.gateway.get_or_create_profile_for_auth_user)
    monkeypatch.setattr(state, "supabase_gateway", gateway)
    monkeypatch.setenv("CUADRAO_APP_ORIGIN", "https://app.example.test")
    messages = []

    def send(**message):
        messages.append(message)
        if notice_fails and len(messages) == 1:
            raise SMTPRecipientsRefused({})
        if message["recipient"] == world.address:
            with psycopg.connect(dsn) as connection:
                assert connection.execute(
                    "select role from public.private_alpha_allowlist where email=%s",
                    (world.address,),
                ).fetchone() == ("user",)
            if len(messages) == (3 if notice_fails else 2):
                raise SMTPRecipientsRefused({})
        return "accepted"

    monkeypatch.setattr(resend_email, "send_resend_email", send)
    try:
        assert client.post(PATH, json={"email": world.address, "language": "es-419"}).json() == {
            "accepted": True,
        }
        assert len(messages) == 1
        if notice_fails:
            assert client.post(PATH, json={"email": world.address, "language": "es-419"}).json() == {"accepted": True}
            assert len(messages) == 2
            assert messages[0]["idempotency_key"] != messages[1]["idempotency_key"]
        assert messages[0]["recipient"] == resend_email.SUPPORT_EMAIL_ADDRESS
        assert messages[0]["subject"] == f"Nueva solicitud de acceso: {world.address}"
        with psycopg.connect(dsn) as connection:
            request_id = connection.execute(
                "select request_id from argus_private.access_request_mail where recipient_email=%s",
                (world.address,),
            ).fetchone()[0]
        path = f"{PATH}/{request_id}"
        assert client.get(path, headers=world.admin).json()["state"] == "waiting"
        assert len(messages) == (2 if notice_fails else 1)
        assert client.post(f"{path}/approve", headers=world.admin).json()["state"] == "mail_failed"
        assert client.get(path, headers=world.admin).json()["state"] == "mail_failed"
        assert client.post(f"{path}/approve", headers=world.admin).json()["state"] == "approved"
        assert messages[-1]["recipient"] == world.address
        assert messages[-1]["subject"] == "Ya tienes acceso a Cuadrao"
        assert client.post(f"{path}/approve", headers=world.admin).json()["state"] == "already_approved"
        assert len(messages) == (4 if notice_fails else 3)
        notice_calls = ["request_private_alpha_access", "reserve_access_request_notice", "complete_access_request_notice"]
        assert calls == notice_calls * (2 if notice_fails else 1) + [
            "read_access_approval",
            "reserve_access_approval", "complete_access_approval", "read_access_approval",
            "reserve_access_approval", "complete_access_approval", "reserve_access_approval",
        ]
    finally:
        with psycopg.connect(dsn) as connection:
            connection.execute("delete from public.private_alpha_allowlist where email=%s", (world.address,))


def _notice_reserve(request_id, limit=10000):
    return _rpc("reserve_access_request_notice", request_id, limit)


def _notice_complete(request_id, claim, outcome):
    return _rpc("complete_access_request_notice", request_id, claim, outcome)


def test_waiting_request_recovers_a_failed_notice_and_stops_after_acceptance(address):
    email = address()
    request_id = _request(email)
    first = _notice_reserve(request_id)
    assert _request(email) == request_id
    assert _notice_reserve(request_id) is None
    assert _notice_complete(request_id, first["claim_id"], "failed")
    assert _request(email) == request_id
    retry = _notice_reserve(request_id)
    assert retry["email"] == email
    assert retry["send_key"] != first["send_key"]
    assert _notice_complete(request_id, retry["claim_id"], "accepted")
    assert _request(email) is None
    assert _notice_reserve(request_id) is None


def test_waiting_request_saved_switch_off_can_notify_after_switch_on(address):
    email = address()
    assert _request(email, enabled=False) is None
    request_id = _request(email)
    assert request_id is not None
    assert _notice_reserve(request_id)["email"] == email


def test_waiting_request_recovers_after_daily_limit(address):
    email = address()
    request_id = _request(email)
    assert _notice_reserve(_request(address())) is not None
    with psycopg.connect(DSN) as connection:
        today, count = connection.execute(
            "select day, reservations from argus_private.access_request_notice_days "
            "where day=(now() at time zone 'UTC')::date"
        ).fetchone()
        old_day = connection.execute(
            "select min(day)-1 from argus_private.access_request_notice_days"
        ).fetchone()[0]
    assert _notice_reserve(request_id, count) is None
    # Shift the existing count to an earlier UTC day to model a rollover.
    with psycopg.connect(DSN) as connection:
        connection.execute(
            "update argus_private.access_request_notice_days set day=%s where day=%s",
            (old_day, today),
        )
    try:
        assert _request(email) == request_id
        assert _notice_reserve(request_id, 1)["email"] == email
        with psycopg.connect(DSN) as connection:
            assert connection.execute(
                "select reservations from argus_private.access_request_notice_days where day=%s",
                (old_day,),
            ).fetchone() == (count,)
    finally:
        with psycopg.connect(DSN) as connection:
            connection.execute(
                "update argus_private.access_request_notice_days set reservations=reservations+%s where day=%s",
                (count, today),
            )
            connection.execute(
                "delete from argus_private.access_request_notice_days where day=%s", (old_day,),
            )


def test_two_waiting_repeats_can_reserve_only_one_notice(address):
    email = address()
    request_id = _request(email)
    barrier = Barrier(2)

    def repeat(_):
        barrier.wait(timeout=10)
        assert _request(email) == request_id
        return _notice_reserve(request_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(repeat, range(2)))
    assert sum(result is not None for result in results) == 1
