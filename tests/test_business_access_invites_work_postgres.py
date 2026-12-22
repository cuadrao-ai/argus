"""Invites on real Postgres: one rule says whether an invite is alive, and the
send log limits Reenviar."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from argus.domain.business.access import PostgresAccessStore
from argus.domain.business.memberships import InviteSendRefused, MembershipError
from argus.domain.business.roles import BusinessRole
from argus.domain.business.spaces import PostgresSpaceStore
from psycopg_pool import ConnectionPool

from tests import test_financial_accounts_postgres as shared

pytestmark = pytest.mark.skipif(not shared.DSN, reason="Disposable database required")


@pytest.fixture
def pool():
    with ConnectionPool(shared.DSN, min_size=0, max_size=4) as pool:
        yield pool


@pytest.fixture
def users():
    with psycopg.connect(shared.DSN) as connection:
        ids = shared._create_users(
            connection, ("owner", False), ("admin", False), ("invitee", False)
        )
        connection.execute(
            "update auth.users set email_confirmed_at=now() where id=any(%s::uuid[])",
            (list(ids.values()),),
        )
        connection.commit()
        try:
            yield ids
        finally:
            shared._delete_users(connection, ids)


def _email(user_id: str) -> str:
    with psycopg.connect(shared.DSN) as db:
        return db.execute(
            "select lower(email) from auth.users where id=%s", (user_id,)
        ).fetchone()[0]


@pytest.fixture
def business(pool, users):  # noqa: ANN001
    """The owner's Business with an Admin who joined by invitation."""

    spaces, access = PostgresSpaceStore(pool), PostgresAccessStore(pool)
    space, _ = spaces.create(users["owner"], "Colmado")
    _, listed = access.give(
        space.id, users["owner"], _email(users["admin"]), BusinessRole.ADMIN
    )
    admin_grant = access.accept_invite(users["admin"], space.id, listed.invites[0].id)
    return access, space.id, admin_grant


def test_an_invite_dies_when_its_inviter_loses_the_role(business, users) -> None:  # noqa: ANN001
    access, space_id, admin_grant = business
    invitee = _email(users["invitee"])
    _, listed = access.give(space_id, users["admin"], invitee, BusinessRole.VIEWER)
    [invite] = listed.invites
    assert invite.state == "pending"
    assert [i["id"] for i in access.invitations_for(users["invitee"])] == [invite.id]
    assert access.admits_email(invitee)

    access.change_role(space_id, users["owner"], admin_grant, BusinessRole.VIEWER)

    assert access.invitations_for(users["invitee"]) == ()
    assert not access.admits_email(invitee)
    assert [i.state for i in access.list(space_id, users["owner"]).invites] == ["expired"]
    with pytest.raises(MembershipError, match="business_invite_not_available"):
        access.accept_invite(users["invitee"], space_id, invite.id)
    with pytest.raises(MembershipError, match="business_invite_not_available"):
        access.deliver_invitation(
            space_id, users["owner"], invite.id, lambda db, number: lambda: "accepted"
        )

    created, relisted = access.give(
        space_id, users["owner"], invitee, BusinessRole.VIEWER
    )

    assert created
    [fresh] = relisted.invites
    assert fresh.id != invite.id and fresh.state == "pending"
    assert [i["id"] for i in access.invitations_for(users["invitee"])] == [fresh.id]
    assert access.admits_email(invitee)
    access.accept_invite(users["invitee"], space_id, fresh.id)


def test_an_invite_for_owner_dies_when_its_inviter_stops_being_owner(pool, users) -> None:  # noqa: ANN001
    spaces, access = PostgresSpaceStore(pool), PostgresAccessStore(pool)
    space, _ = spaces.create(users["owner"], "Colmado")
    _, listed = access.give(
        space.id, users["owner"], _email(users["admin"]), BusinessRole.OWNER
    )
    second_owner = access.accept_invite(users["admin"], space.id, listed.invites[0].id)
    invitee = _email(users["invitee"])
    access.give(space.id, users["admin"], invitee, BusinessRole.OWNER)
    assert access.admits_email(invitee)

    access.change_role(space.id, users["owner"], second_owner, BusinessRole.ADMIN)

    assert not access.admits_email(invitee)
    assert access.invitations_for(users["invitee"]) == ()


def _sends(space_id: str) -> list[tuple[bool]]:
    with psycopg.connect(shared.DSN) as db:
        return db.execute(
            "select resend from argus_private.business_invite_sends where space_id=%s"
            " order by sent_at",
            (space_id,),
        ).fetchall()


def age_sends(space_id: str, interval: str) -> None:
    with psycopg.connect(shared.DSN) as db:
        db.execute(
            "update argus_private.business_invite_sends set sent_at=sent_at-%s::interval"
            " where space_id=%s",
            (interval, space_id),
        )


def test_reenviar_is_limited_by_cooldown_invite_cap_and_daily_cap(
    business, users, monkeypatch
) -> None:  # noqa: ANN001
    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_SENDS_PER_INVITE", "3")
    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_RESENDS_PER_DAY", "3")
    access, space_id, _ = business
    numbers: list[int] = []

    def send(number: int) -> str:
        numbers.append(number)
        return "accepted"

    def deliver(invite_id: str, *, resend: bool) -> str:
        return access.deliver_invitation(
            space_id, users["owner"], invite_id, lambda db, number: lambda: send(number), resend
        )

    _, listed = access.give(
        space_id, users["owner"], "uno@example.test", BusinessRole.VIEWER
    )
    [invite] = listed.invites
    assert deliver(invite.id, resend=False) == "accepted"
    assert deliver(invite.id, resend=False) == "accepted"
    assert numbers == [1]

    with pytest.raises(
        InviteSendRefused, match="business_invite_resend_cooldown"
    ) as cooling:
        deliver(invite.id, resend=True)
    assert 0 < cooling.value.retry_after_seconds <= 60
    [waiting] = access.list(space_id, users["owner"]).invites
    assert 0 < waiting.resend_wait_seconds <= 60
    assert waiting.expires_at == invite.expires_at

    for _ in range(2):
        age_sends(space_id, "2 minutes")
        assert deliver(invite.id, resend=True) == "accepted"
    assert numbers == [1, 2, 3]
    age_sends(space_id, "2 minutes")
    with pytest.raises(InviteSendRefused, match="business_invite_send_cap_reached"):
        deliver(invite.id, resend=True)
    [same] = access.list(space_id, users["owner"]).invites
    assert (same.id, same.expires_at) == (invite.id, invite.expires_at)
    assert same.resend_refusal == "business_invite_send_cap_reached"

    _, listed = access.give(
        space_id, users["owner"], "dos@example.test", BusinessRole.VIEWER
    )
    second = next(i for i in listed.invites if i.id != invite.id)
    assert deliver(second.id, resend=False) == "accepted"
    age_sends(space_id, "2 minutes")
    assert deliver(second.id, resend=True) == "accepted"
    age_sends(space_id, "2 minutes")
    with pytest.raises(InviteSendRefused, match="business_invite_daily_cap_reached"):
        deliver(second.id, resend=True)
    by_id = {i.id: i for i in access.list(space_id, users["owner"]).invites}
    assert by_id[invite.id].resend_refusal == "business_invite_send_cap_reached"
    assert by_id[second.id].resend_refusal == "business_invite_daily_cap_reached"
    assert _sends(space_id) == [(False,), (True,), (True,), (False,), (True,)]

    age_sends(space_id, "1 day")
    assert deliver(second.id, resend=True) == "accepted"


def _wait_for_two_on_the_business_row() -> None:
    """Activity is read outside any transaction: inside one, Postgres keeps the first answer."""

    deadline = time.monotonic() + 15
    with psycopg.connect(shared.DSN, autocommit=True) as watcher:
        while time.monotonic() < deadline:
            waiting = watcher.execute(
                "select count(*) from pg_stat_activity where wait_event_type='Lock'"
                " and query like 'select id from public.spaces where id=%'"
            ).fetchone()[0]
            if waiting == 2:
                return
            time.sleep(0.05)
    raise AssertionError("both resends must wait on the Business row before counting")


@pytest.mark.parametrize(
    ("limits", "same_invite", "refusal"),
    [
        pytest.param(
            {"CUADRAO_BUSINESS_INVITE_RESENDS_PER_DAY": "1"},
            False,
            "business_invite_daily_cap_reached",
            id="daily-cap-of-the-business",
        ),
        pytest.param(
            {"CUADRAO_BUSINESS_INVITE_SENDS_PER_INVITE": "2"},
            True,
            "business_invite_send_cap_reached",
            id="send-cap-of-one-invite",
        ),
        pytest.param({}, True, "business_invite_resend_cooldown", id="cooldown-of-one-invite"),
    ],
)
def test_two_resends_at_once_with_one_send_left_send_once(
    business, users, monkeypatch, limits, same_invite, refusal
) -> None:  # noqa: ANN001
    for name, value in limits.items():
        monkeypatch.setenv(name, value)
    access, space_id, _ = business
    emails = ["uno@example.test"] if same_invite else ["uno@example.test", "dos@example.test"]
    for email in emails:
        access.give(space_id, users["owner"], email, BusinessRole.VIEWER)
    invites = [i.id for i in access.list(space_id, users["owner"]).invites]
    for invite_id in invites:
        access.deliver_invitation(
            space_id, users["owner"], invite_id, lambda db, number: lambda: "accepted"
        )
    age_sends(space_id, "2 minutes")

    def resend(invite_id: str) -> str:
        try:
            return access.deliver_invitation(
                space_id, users["owner"], invite_id, lambda db, number: lambda: "accepted", True
            )
        except InviteSendRefused as refused:
            return refused.code

    with ThreadPoolExecutor(2) as threads, psycopg.connect(shared.DSN) as holder:
        with holder.transaction():
            holder.execute("select id from public.spaces where id=%s for update", (space_id,))
            racing = [threads.submit(resend, invite_id) for invite_id in (invites * 2)[:2]]
            _wait_for_two_on_the_business_row()
        outcomes = sorted(future.result(timeout=30) for future in racing)

    assert outcomes == sorted(["accepted", refusal])
    assert _sends(space_id).count((True,)) == 1


def test_the_send_log_is_closed_to_signed_in_people(business, users) -> None:  # noqa: ANN001
    access, space_id, _ = business
    _, listed = access.give(
        space_id, users["owner"], "uno@example.test", BusinessRole.VIEWER
    )
    access.deliver_invitation(
        space_id, users["owner"], listed.invites[0].id, lambda db, number: lambda: "accepted"
    )
    assert _sends(space_id) == [(False,)]

    with psycopg.connect(shared.DSN) as db, db.cursor() as cursor:
        shared._set_authenticated_claims(
            cursor, user_id=users["owner"], is_anonymous=False
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute("select 1 from argus_private.business_invite_sends")


@pytest.mark.parametrize("action", ["resend", "revoke", "accept"])
def test_waiting_invitation_does_not_hold_the_business(business, users, monkeypatch, action):
    from smtplib import SMTPDataError
    from threading import Event
    from types import SimpleNamespace

    from argus.api import business_invite_delivery

    access, space_id, _ = business
    owner = users["owner"]
    _, listing = access.give(
        space_id, owner, _email(users["invitee"]), BusinessRole.VIEWER, "waiting"
    )
    [invite] = listing.invites
    monkeypatch.setattr(business_invite_delivery, "business_access", lambda: access)
    monkeypatch.setattr(business_invite_delivery, "invitations_available", lambda: True)
    waiting, release = Event(), Event()
    sent = []

    def send(**kwargs):
        sent.append(kwargs["send_number"])
        if kwargs["send_number"] == 1:
            waiting.set()
            assert release.wait(10)
            raise SMTPDataError(550, b"synthetic")

    monkeypatch.setattr(business_invite_delivery, "send_invite_email", send)

    def deliver(resend=False):
        return business_invite_delivery.deliver_invite(
            SimpleNamespace(), listing, invite, space_id, owner, resend=resend
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(deliver)
        try:
            assert waiting.wait(5)
            replay = executor.submit(deliver)
            assert replay.result(timeout=2) == "uncertain"
            if action == "resend":
                age_sends(space_id, "61 seconds")
                newer = executor.submit(deliver, True)
                assert newer.result(timeout=2) == "accepted"
            elif action == "revoke":
                revoke = executor.submit(access.revoke_invite, space_id, owner, invite.id)
                assert revoke.result(timeout=2)
            else:
                accepted = executor.submit(
                    access.accept_invite, users["invitee"], space_id, invite.id
                )
                assert accepted.result(timeout=2)
        finally:
            release.set()
        assert first.result(timeout=5) == "failed"
    outcome = access.invitation_command(space_id, owner, "waiting")
    if action == "resend":
        assert outcome["delivery"] == "accepted"
        assert sent == [1, 2]
        assert _sends(space_id) == [(False,), (True,)]
    else:
        assert outcome["state"] == ("revoked" if action == "revoke" else "accepted")
        assert outcome["delivery"] == "uncertain"
        assert sent == [1]
        with pytest.raises(MembershipError, match="business_invite_not_available"):
            deliver()
