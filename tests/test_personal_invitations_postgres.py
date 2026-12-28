"""Personal invitations use real reservations, first-request credit and Auth erasure."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import psycopg
import pytest
from argus.api import state
from argus.api.account_access import AllowlistEntry
from argus.api.main import app
from argus.api.routers.auth import reset_auth_attempt_limiter_for_tests
from argus.api.schemas import User
from argus.domain import resend_email
from argus.domain.business.invite_sends import PersonalInviteSendLimits
from argus.domain.supabase_gateway import SupabaseGateway
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool

from tests.test_financial_accounts_postgres import DSN, _create_users, _delete_users

pytestmark = pytest.mark.skipif(not DSN, reason="Disposable Postgres required")
PATH = "/api/v1/personal-invitations"
REQUEST = "/api/v1/auth/access-requests"


def _email():
    return f"{uuid4().hex}@example.test"


def _limits(monkeypatch, **limits):
    monkeypatch.setattr(
        "argus.domain.personal_invitations.PersonalInviteSendLimits",
        lambda: PersonalInviteSendLimits(**limits),
    )


@pytest.fixture
def world(monkeypatch, signed_in):
    from argus.api.routers import personal_invitations

    monkeypatch.setenv("CUADRAO_PERSONAL_INVITATIONS_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "false")
    monkeypatch.setenv("CUADRAO_APP_ORIGIN", "https://app.example.test")
    monkeypatch.delenv("CUADRAO_MOCK_AUTH", raising=False)
    monkeypatch.delenv("NEXT_PUBLIC_MOCK_AUTH", raising=False)
    reset_auth_attempt_limiter_for_tests()
    requests = []
    messages = []

    class LocalRPC:
        def rpc(self, name, params):
            def execute():
                with psycopg.connect(DSN, autocommit=True) as db:
                    db.execute("set role service_role")
                    placeholders = ",".join(["%s"] * len(params))
                    result = db.execute(
                        f"select public.{name}({placeholders})", tuple(params.values())
                    ).fetchone()[0]
                    return SimpleNamespace(data=str(result) if isinstance(result, UUID) else result)
            return SimpleNamespace(execute=execute)

    gateway = SupabaseGateway(client=LocalRPC())
    monkeypatch.setattr(gateway, "private_alpha_entry", MagicMock(return_value=AllowlistEntry("user", False)))
    monkeypatch.setattr(gateway, "get_or_create_profile_for_auth_user", lambda identity: User(
        id=identity["id"], email=identity["email"], display_name="María Contable",
        preferred_name="Unused", created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc),
    ))
    monkeypatch.setattr(state, "supabase_gateway", gateway)
    monkeypatch.setattr(state, "DATABASE_URL", DSN)
    monkeypatch.setattr(resend_email, "send_resend_email", lambda **message: messages.append(message) or "accepted")
    with psycopg.connect(DSN) as db, ConnectionPool(DSN, min_size=1, max_size=4) as pool:
        people = _create_users(db, ("first", False), ("second", False), ("existing", False))
        for key, user_id in people.items():
            address = db.execute("select email from auth.users where id=%s", (user_id,)).fetchone()[0]
            signed_in.add(key, user_id=user_id, email=address)
            db.execute("update auth.users set email_confirmed_at=now(),created_at=now()-interval '1 day' where id=%s",(user_id,))
            db.execute("update public.profiles set display_name='María Contable' where id=%s", (user_id,))
        db.commit()
        monkeypatch.setattr(personal_invitations, "business_pool", lambda _: pool)
        yield SimpleNamespace(people=people, messages=messages, requests=requests, pool=pool)
        db.execute("delete from public.private_alpha_allowlist where email=any(%s)", (requests,))
        db.commit()
        _delete_users(db, people)
        db.execute("delete from argus_private.business_invite_sends where invite_id is null")


def _get(actor="first", cursor=None):
    params = {"cursor": cursor} if cursor else {}
    return TestClient(app).get(PATH, params=params, headers={"Authorization": f"Bearer {actor}"})


def _send(email, key=None, actor="first"):
    return TestClient(app).post(PATH, headers={"Authorization": f"Bearer {actor}"}, json={
        "email": email, "language": "es-419", "idempotency_key": key or str(uuid4()),
    })


def _ask(world, email, code=None):
    world.requests.append(email)
    payload = {"email": email, "language": "es-419"}
    if code is not None:
        payload["invitation_code"] = code
    answer = TestClient(app).post(REQUEST, json=payload)
    assert (answer.status_code, answer.json()) == (202, {"accepted": True})


def _code(link):
    return link.rsplit("/", 1)[1]


def _register(world, email, confirmed=False):
    user_id = str(uuid4())
    world.people[f"new-{user_id}"] = user_id
    with psycopg.connect(DSN) as db:
        db.execute(
            "insert into auth.users(id,email,is_anonymous,created_at,email_confirmed_at)"
            " values(%s,%s,false,clock_timestamp(),case when %s then clock_timestamp() end)",
            (user_id, email, confirmed),
        )
    return user_id


def test_email_code_credits_its_sender_when_the_person_asks_with_another_address(world):
    assert _send(_email()).status_code == 200
    code = world.messages[0]["plain_text"].split("/i/")[1].split()[0]
    other = _email()
    _ask(world, other, code)
    _register(world, other, confirmed=True)
    page = _get().json()
    assert (page["sent"], page["joined"]) == (1, 1)
    assert [row["status"] for row in page["history"]] == ["pending"]


def test_open_creates_one_link_and_copy_counts_nothing(world):
    one, two = _get(), _get()
    assert one.status_code == two.status_code == 200
    assert one.json() == two.json()
    assert one.json()["sent"] == one.json()["joined"] == 0
    assert one.json()["history"] == []
    assert str(UUID(_code(one.json()["link"]))) not in world.people.values()
    assert _get("second").json()["link"] != one.json()["link"]
    assert not world.messages


def test_same_key_replays_and_new_key_duplicate_is_refused(world):
    email, key = _email(), str(uuid4())
    first = _send(email, key)
    assert first.status_code == 200, first.text
    assert first.json()["sent"] == 1
    assert _send(email.upper(), key).json() == first.json()
    duplicate = _send(email)
    assert duplicate.json()["code"] == "personal_invite_email_duplicate"
    assert len(world.messages) == 1
    assert world.messages[0]["subject"] == "María Contable te invitó a Cuadrao"
    assert first.json()["history"][0]["status"] == "pending"


def test_two_same_key_races_send_once_and_release_connection(world, monkeypatch):
    email, key = _email(), str(uuid4())
    entered, release = Event(), Event()
    def transport(**message):
        world.messages.append(message)
        with psycopg.connect(DSN) as db:
            assert db.execute(
                "select count(*) from argus_private.personal_invitations where recipient_email=%s",
                (email,),
            ).fetchone() == (1,)
        assert world.pool.get_stats()["pool_available"] >= 1
        entered.set()
        assert release.wait(10)
        return "accepted"
    monkeypatch.setattr(resend_email, "send_resend_email", transport)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_send, email, key)
        assert entered.wait(10)
        second = pool.submit(_send, email, key)
        assert second.result(timeout=10).status_code != 200
        release.set()
        assert first.result(timeout=10).status_code == 200
    assert len(world.messages) == 1


@pytest.mark.parametrize("uncertain", [False, True])
def test_failure_is_not_sent_and_uncertain_retry_never_mails_again(world, monkeypatch, uncertain):
    email = _email()
    key = str(uuid4())
    def transport(**message):
        world.messages.append(message)
        if len(world.messages) == 1:
            if uncertain:
                raise OSError("unknown")
            raise resend_email.MailNotAccepted("refused")
        return "accepted"
    monkeypatch.setattr(resend_email, "send_resend_email", transport)
    assert _send(email, key).json()["code"] == "personal_invite_send_failed"
    assert _get().json()["sent"] == 0
    assert _send(email, key).status_code != 200
    assert len(world.messages) == 1
    answer = _send(email)
    assert answer.status_code == (503 if uncertain else 200)
    assert len(world.messages) == (1 if uncertain else 2)
    assert _get().json()["sent"] == (0 if uncertain else 1)


def test_first_new_request_owns_credit_and_confirmed_signup_counts_once(world):
    code1 = _code(_get().json()["link"])
    code2 = _code(_get("second").json()["link"])
    email = _email()
    _ask(world, email, code1)
    _ask(world, email, code2)
    assert any("Invitación de María Contable." in mail["plain_text"] for mail in world.messages)
    person = _register(world, email)
    assert _get().json()["joined"] == 0
    with psycopg.connect(DSN) as db:
        db.execute("update auth.users set email_confirmed_at=clock_timestamp() where id=%s", (person,))
    assert _get().json()["joined"] == 1
    assert _get("second").json()["joined"] == 0


def test_concurrent_first_requests_one_credit_and_unknown_silent(world):
    codes = [_code(_get(actor).json()["link"]) for actor in ("first", "second")]
    email = _email()
    rendezvous = Barrier(2)
    def ask(code):
        rendezvous.wait(timeout=10)
        _ask(world, email, code)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(ask, codes))
    _register(world, email, confirmed=True)
    assert sum(_get(actor).json()["joined"] for actor in ("first", "second")) == 1
    unknown = _email()
    _ask(world, unknown, str(uuid4()))
    _ask(world, unknown, codes[0])
    _register(world, unknown, confirmed=True)
    assert sum(_get(actor).json()["joined"] for actor in ("first", "second")) == 1


def test_existing_account_remains_pending_even_after_request(world):
    with psycopg.connect(DSN) as db:
        email = db.execute("select email from auth.users where id=%s", (world.people["existing"],)).fetchone()[0]
    assert _send(email).status_code == 200
    email_code = _get().json()["history"][0]["id"]
    _ask(world, email, email_code)
    assert _get().json()["joined"] == 0
    assert _get().json()["history"][0]["status"] == "pending"


def test_delete_original_address_after_email_change_and_keep_other_admission(world):
    email, later_address = _email(), _email()
    assert _send(email).status_code == 200
    code = _get().json()["history"][0]["id"]
    _ask(world, email, code)
    person = _register(world, email, confirmed=True)
    assert _get().json()["history"][0]["status"] == "joined"
    with psycopg.connect(DSN) as db:
        db.execute("update auth.users set email=%s where id=%s", (later_address, person))
        db.execute("set local argus.locked_history_writer='deletion'")
        db.execute("select argus_private.deletion_finish(%s,null)", (person,))
    assert _get().json()["history"] == []
    # A late send to the original address after the data step is still erased at Auth deletion.
    assert _send(email, actor="second").status_code == 200
    with psycopg.connect(DSN) as db:
        db.execute("delete from auth.users where id=%s", (person,))
        assert db.execute("select count(*) from argus_private.personal_invitations where recipient_email=%s", (email,)).fetchone() == (0,)
        assert db.execute("select count(*) from argus_private.access_request_mail where recipient_email=%s", (email,)).fetchone() == (0,)
    assert _get("second").json()["history"] == []
    # Erasing the sender never revokes a different person's approved grant.
    another = _email()
    _ask(world, another, _code(_get().json()["link"]))
    with psycopg.connect(DSN) as db:
        db.execute("update public.private_alpha_allowlist set role='user' where email=%s", (another,))
        db.execute("delete from auth.users where id=%s", (world.people["first"],))
        assert db.execute("select role from public.private_alpha_allowlist where email=%s", (another,)).fetchone() == ("user",)


def test_history_keyset_pages_and_erasure_of_expired_ledger_identifiers(world):
    owner = world.people["first"]
    with psycopg.connect(DSN) as db:
        # Seed real historical accepted rows; never spend the actual mail budget.
        db.execute(
            "with seeded as (insert into argus_private.business_invite_sends"
            " (personal_sender_id,personal_recipient_email,resend,sent_at)"
            " select %s,'page-'||n||'@example.test',false,clock_timestamp()-interval '2 days'"
            " from generate_series(1,25) n returning id,personal_sender_id,personal_recipient_email)"
            " insert into argus_private.personal_invitations(sender_id,recipient_email,delivery_state,reservation_id)"
            " select personal_sender_id,personal_recipient_email,'accepted',id from seeded",
            (owner,),
        )
    first = _get().json()
    assert first["sent"] == 25 and len(first["history"]) == 20 and first["next_cursor"]
    next_page = _get(cursor=first["next_cursor"]).json()
    assert len(next_page["history"]) == 5 and next_page["next_cursor"] is None
    assert not {r["id"] for r in first["history"]} & {r["id"] for r in next_page["history"]}


def test_two_senders_cannot_spend_same_last_address_slot(world, monkeypatch):
    _limits(monkeypatch, sends_per_address=1)
    email = _email()
    gate = Barrier(2)
    def send(actor):
        gate.wait(timeout=10)
        return _send(email, actor=actor)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, ("first", "second")))
    assert sorted(item.status_code for item in results) == [200, 429]
    assert len(world.messages) == 1


def test_sender_limit_uses_approved_problem_and_no_mail(world, monkeypatch):
    _limits(monkeypatch, sends_per_sender=1)
    assert _send(_email()).status_code == 200
    refusal = _send(_email())
    assert refusal.status_code == 429
    assert refusal.json()["code"] == "personal_invite_sender_limit"
    assert len(world.messages) == 1


@pytest.mark.parametrize("role", ["anon", "authenticated", "service_role"])
def test_private_invitation_table_has_no_browser_or_service_role_grants(world, role):
    with psycopg.connect(DSN) as db:
        db.execute(f"set local role {role}")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with db.transaction():
                db.execute("select * from argus_private.personal_invitations")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with db.transaction():
                db.execute("insert into argus_private.personal_invitations(sender_id) values(%s)", (world.people["first"],))


def test_expired_reservations_anonymized_without_reopening_command_key(world):
    old, key = _email(), str(uuid4())
    assert _send(old, key).status_code == 200
    with psycopg.connect(DSN) as db:
        db.execute("update argus_private.business_invite_sends set sent_at=now()-interval '2 days' where personal_command_key=%s", (key,))
    assert _send(_email()).status_code == 200
    with psycopg.connect(DSN) as db:
        assert db.execute(
            "select personal_sender_id,personal_recipient_email from argus_private.business_invite_sends where personal_command_key=%s",
            (key,),
        ).fetchone() == (None, None)
    assert _send(old, key).status_code == 200
    assert len(world.messages) == 2
    assert _get().json()["sent"] == 2
