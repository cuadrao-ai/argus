"""Personal invitations reserve from the existing private mail ledger."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import psycopg
import pytest
from argus.domain.business import invite_sends

from tests.test_financial_accounts_postgres import DSN, _create_users, _delete_users

pytestmark = pytest.mark.skipif(not DSN, reason="Disposable Postgres required")


@pytest.fixture
def actors():
    with psycopg.connect(DSN) as db:
        users = _create_users(db, ("first", False), ("second", False), ("recipient", False))
        yield users
        _delete_users(db, users)
        db.execute("delete from argus_private.business_invite_sends where invite_id is null")


def _reserve(sender, address, **limits):
    with psycopg.connect(DSN) as db:
        return invite_sends.reserve_personal_send(
            db, sender, address, invite_sends.PersonalInviteSendLimits(**limits)
        )


def _mail():
    return f"{uuid4().hex}@example.test"


@pytest.mark.parametrize(("limit", "code"), [
    ("sends_per_sender", invite_sends.PersonalSendRefusal.SENDER),
    ("sends_per_address", invite_sends.PersonalSendRefusal.ADDRESS),
    ("sends_per_day", invite_sends.PersonalSendRefusal.DAILY),
])
def test_each_limit_counts_its_own_reservations(actors, limit, code):
    email = _mail()
    first = _reserve(actors["first"], email, **{limit: 1})
    assert isinstance(first, UUID)
    sender = actors["first"] if limit == "sends_per_sender" else actors["second"]
    recipient = email.upper() if limit == "sends_per_address" else _mail()
    assert _reserve(sender, recipient, **{limit: 1}) == code
    with psycopg.connect(DSN) as db:
        assert db.execute(
            "select count(*) from argus_private.business_invite_sends where invite_id is null"
        ).fetchone() == (1,)
        db.execute(
            "update argus_private.business_invite_sends set sent_at=now()-interval '1 day 1 second'"
            " where invite_id is null"
        )
    assert isinstance(_reserve(sender, recipient, **{limit: 1}), UUID)


def test_two_senders_racing_for_last_address_slot(actors):
    email = _mail()
    rendezvous = Barrier(2)

    def send(user):
        rendezvous.wait(timeout=10)
        return _reserve(user, email, sends_per_address=1)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, [actors["first"], actors["second"]]))
    assert sum(isinstance(result, UUID) for result in results) == 1
    assert results.count(invite_sends.PersonalSendRefusal.ADDRESS) == 1


def test_two_senders_racing_for_last_global_slot(actors):
    rendezvous = Barrier(2)
    def send(user):
        rendezvous.wait(timeout=10)
        return _reserve(user, _mail(), sends_per_day=1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, [actors["first"], actors["second"]]))
    assert sum(isinstance(result, UUID) for result in results) == 1
    assert results.count(invite_sends.PersonalSendRefusal.DAILY) == 1


def test_recipient_and_sender_erasure_keep_anonymous_total(actors):
    with psycopg.connect(DSN) as db:
        address = db.execute("select email from auth.users where id=%s", (actors["recipient"],)).fetchone()[0]
    reservation = _reserve(actors["first"], address)
    assert isinstance(reservation, UUID)
    with psycopg.connect(DSN) as db:
        db.execute("set local argus.locked_history_writer='deletion'")
        db.execute("select argus_private.deletion_finish(%s,null)", (actors["recipient"],))
        assert db.execute(
            "select personal_recipient_email from argus_private.business_invite_sends where id=%s",
            (reservation,),
        ).fetchone() == (None,)
        db.execute("delete from auth.users where id=%s", (actors["first"],))
        assert db.execute(
            "select personal_sender_id,personal_recipient_email from argus_private.business_invite_sends where id=%s",
            (reservation,),
        ).fetchone() == (None, None)
    assert _reserve(actors["second"], _mail(), sends_per_day=1) == invite_sends.PersonalSendRefusal.DAILY


def test_recipient_auth_delete_also_erases_a_late_reservation(actors):
    with psycopg.connect(DSN) as db:
        address = db.execute("select email from auth.users where id=%s", (actors["recipient"],)).fetchone()[0]
    reservation = _reserve(actors["first"], address.upper())
    with psycopg.connect(DSN) as db:
        db.execute("delete from auth.users where id=%s", (actors["recipient"],))
        assert db.execute(
            "select personal_recipient_email from argus_private.business_invite_sends where id=%s",
            (reservation,),
        ).fetchone() == (None,)


@pytest.mark.parametrize("role", ["anon", "authenticated"])
def test_browser_role_has_no_personal_ledger_access(actors, role):
    with psycopg.connect(DSN) as db:
        db.execute(f"set local role {role}")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with db.transaction():
                db.execute("select personal_recipient_email from argus_private.business_invite_sends")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with db.transaction():
                db.execute(
                    "insert into argus_private.business_invite_sends(personal_sender_id,personal_recipient_email,resend)"
                    " values(%s,%s,false)", (actors["first"], _mail()),
                )


def test_two_addresses_racing_for_one_senders_last_slot(actors):
    rendezvous = Barrier(2)

    def send(_):
        rendezvous.wait(timeout=10)
        return _reserve(actors["first"], _mail(), sends_per_sender=1)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, range(2)))
    assert sum(isinstance(result, UUID) for result in results) == 1
    assert results.count(invite_sends.PersonalSendRefusal.SENDER) == 1


def test_personal_and_business_sends_do_not_spend_each_others_budget(actors):
    from argus.domain.business.access import PostgresAccessStore
    from argus.domain.business.roles import BusinessRole
    from argus.domain.business.spaces import PostgresSpaceStore
    from psycopg_pool import ConnectionPool

    owner = actors["first"]
    email = _mail()
    with ConnectionPool(DSN, min_size=1, max_size=2) as pool:
        access = PostgresAccessStore(pool)
        space, _ = PostgresSpaceStore(pool).create(owner, "Fixture Business")
        for _ in range(5):
            _, listed = access.give(space.id, owner, email, BusinessRole.VIEWER)
            invite = next(item for item in listed.invites if item.email == email)
            assert access.deliver_invitation(
                space.id, owner, invite.id, lambda db, count: lambda: "accepted"
            ) == "accepted"
            assert access.revoke_invite(space.id, owner, invite.id)
        for _ in range(5):
            assert isinstance(_reserve(owner, email), UUID)
        # Each channel exhausts its own address budget, not the other's.
        assert _reserve(owner, email) == invite_sends.PersonalSendRefusal.ADDRESS
        _, listed = access.give(space.id, owner, email, BusinessRole.VIEWER)
        invite = next(item for item in listed.invites if item.email == email)
        assert access.deliver_invitation(
            space.id, owner, invite.id, lambda db, count: lambda: "accepted"
        ) == "failed"
        assert access.list(space.id, owner).invites[0].resend_refusal == "business_invite_send_cap_reached"
        # The same address can still receive its first Business send after five personal sends.
        other_address = _mail()
        for _ in range(5):
            assert isinstance(_reserve(owner, other_address), UUID)
        _, listed = access.give(space.id, owner, other_address, BusinessRole.VIEWER)
        fresh = next(item for item in listed.invites if item.id != invite.id)
        assert access.deliver_invitation(
            space.id, owner, fresh.id, lambda db, count: lambda: "accepted"
        ) == "accepted"


def test_personal_reservation_can_be_rolled_back_with_its_invitation(actors):
    with psycopg.connect(DSN) as db:
        with db.transaction(force_rollback=True):
            first = invite_sends.reserve_personal_send(
                db, actors["first"], _mail(), invite_sends.PersonalInviteSendLimits(sends_per_day=1)
            )
            assert isinstance(first, UUID)
    assert isinstance(_reserve(actors["first"], _mail(), sends_per_day=1), UUID)
