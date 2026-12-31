"""The invite card's rules on the real table: one row per person decides every offer."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from argus.api import state
from argus.api.routers import personal_invitations
from argus.domain import resend_email
from argus.domain.personal_invitation_card import MAX_SHOWINGS, InvitationCards
from argus.domain.personal_invitations import InvitationRefused, PersonalInvitations
from psycopg_pool import ConnectionPool

from tests.test_financial_accounts_postgres import DSN, _create_users, _delete_users
from tests.test_personal_invitation_card import (  # noqa: F401
    HEADER,
    _file,
    export,
)

pytestmark = pytest.mark.skipif(not DSN, reason="Disposable Postgres required")

TABLE = "argus_private.personal_invitation_cards"
# Santo Domingo is four hours behind UTC all year.
JANUARY = datetime(2027, 1, 20, 15, 0, tzinfo=timezone.utc)
FEBRUARY = datetime(2027, 2, 3, 15, 0, tzinfo=timezone.utc)
#: Three calendar months after ``FEBRUARY``, to the second.
MAY = datetime(2027, 5, 3, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
def world():
    with psycopg.connect(DSN) as db, ConnectionPool(DSN, min_size=2, max_size=4) as pool:
        people = _create_users(db, ("person", False), ("other", False))
        yield SimpleNamespace(
            db=db, pool=pool, cards=InvitationCards(pool), people=people, **people
        )
        db.rollback()
        _delete_users(db, people)
        db.execute("delete from argus_private.business_invite_sends where invite_id is null")


def _row(world, person: str | None = None):
    world.db.rollback()
    return world.db.execute(
        f"select first_clean_month,shown_count,last_shown_at,closed_at from {TABLE}"
        " where person_id=%s",
        (person or world.person,),
    ).fetchone()


def _due(world) -> None:
    """The person's second month with a clean file: the card is due."""

    assert world.cards.offer(world.person, JANUARY) is False
    assert world.cards.offer(world.person, FEBRUARY) is True


def test_the_first_month_keeps_the_month_and_offers_nothing(world):
    assert world.cards.offer(world.person, JANUARY) is False
    assert world.cards.offer(world.person, JANUARY + timedelta(days=9)) is False

    assert _row(world) == (date(2027, 1, 1), 0, None, None)


def test_the_second_month_offers_the_card_and_counts_nothing(world):
    _due(world)

    assert world.cards.offer(world.person, FEBRUARY + timedelta(days=1)) is True
    assert _row(world) == (date(2027, 1, 1), 0, None, None)
    assert world.cards.offer(world.other, FEBRUARY) is False


def test_the_month_turns_at_midnight_in_santo_domingo(world):
    last_second = datetime(2027, 2, 1, 3, 59, 59, tzinfo=timezone.utc)

    assert world.cards.offer(world.person, last_second) is False
    assert _row(world)[0] == date(2027, 1, 1)
    assert world.cards.offer(world.person, last_second) is False
    assert world.cards.offer(world.person, last_second + timedelta(seconds=1)) is True


def test_a_showing_is_counted_once_and_the_next_waits_three_months(world):
    _due(world)

    world.cards.shown(world.person, FEBRUARY)
    world.cards.shown(world.person, FEBRUARY + timedelta(minutes=1))

    assert _row(world) == (date(2027, 1, 1), 1, FEBRUARY, None)
    assert world.cards.offer(world.person, MAY - timedelta(seconds=1)) is False
    assert world.cards.offer(world.person, MAY) is True


def test_the_card_shows_three_times_ever(world):
    assert world.cards.offer(world.person, JANUARY) is False
    showings = [FEBRUARY, MAY, MAY + timedelta(days=120)]
    assert len(showings) == MAX_SHOWINGS
    for moment in showings:
        assert world.cards.offer(world.person, moment) is True
        world.cards.shown(world.person, moment)

    later = showings[-1] + timedelta(days=400)
    assert world.cards.offer(world.person, later) is False
    world.cards.shown(world.person, later)
    assert _row(world)[1:3] == (MAX_SHOWINGS, showings[-1])


def test_a_showing_that_is_not_due_is_not_counted(world):
    assert world.cards.offer(world.person, JANUARY) is False

    world.cards.shown(world.person, JANUARY)
    world.cards.shown(world.other, FEBRUARY)

    assert _row(world) == (date(2027, 1, 1), 0, None, None)
    assert _row(world, world.other) is None


def test_two_tabs_that_draw_the_card_count_one_showing(world):
    _due(world)
    world.db.execute(f"select 1 from {TABLE} where person_id=%s for update", (world.person,))

    with ThreadPoolExecutor(max_workers=2) as tabs:
        writes = [tabs.submit(world.cards.shown, world.person, FEBRUARY) for _ in range(2)]
        # Both wait on the row, so the second decides from what the first left.
        deadline = monotonic() + 10
        try:
            while world.db.execute(
                "select count(*) from pg_stat_activity where wait_event_type='Lock'"
                " and pid<>pg_backend_pid() and query like %s",
                (f"%update {TABLE}%",),
            ).fetchone()[0] < 2:
                assert monotonic() < deadline, "the two writes never reached the row"
                sleep(0.05)
        finally:
            world.db.rollback()
        for write in writes:
            write.result(timeout=10)

    assert _row(world)[1:3] == (1, FEBRUARY)


def test_a_closed_card_never_returns(world):
    _due(world)

    world.cards.closed(world.person, FEBRUARY)
    world.cards.closed(world.person, MAY)

    assert _row(world) == (date(2027, 1, 1), 0, None, FEBRUARY)
    assert world.cards.offer(world.person, MAY + timedelta(days=400)) is False
    world.cards.shown(world.person, MAY)
    assert _row(world)[1] == 0


@pytest.mark.parametrize("accepted", [True, False])
def test_only_an_accepted_invitation_ends_the_card(world, accepted):
    _due(world)

    def transport(email: str, code: str) -> str:
        if not accepted:
            raise resend_email.MailNotAccepted("refused")
        return "accepted"

    send = PersonalInvitations(world.pool).send
    if accepted:
        send(world.person, f"{uuid4().hex}@example.test", uuid4(), transport)
    else:
        with pytest.raises(InvitationRefused):
            send(world.person, f"{uuid4().hex}@example.test", uuid4(), transport)

    assert world.cards.offer(world.person, FEBRUARY) is not accepted
    world.cards.shown(world.person, FEBRUARY)
    assert _row(world)[1] == (0 if accepted else 1)


def test_the_row_leaves_with_the_account(world):
    leaver = _create_users(world.db, ("leaver", False))
    world.cards.offer(leaver["leaver"], JANUARY)
    assert _row(world, leaver["leaver"]) is not None

    _delete_users(world.db, leaver)

    assert _row(world, leaver["leaver"]) is None


def test_no_client_role_reaches_the_table(world):
    secured, *reach = world.db.execute(
        "select c.relrowsecurity,"
        + ",".join(
            f"has_table_privilege('{role}',c.oid,'select,insert,update,delete')"
            for role in ("anon", "authenticated", "service_role")
        )
        + " from pg_class c where c.oid=%s::regclass",
        (TABLE,),
    ).fetchone()

    assert secured is True
    assert reach == [False, False, False]


@pytest.fixture
def real_cards(world, monkeypatch):
    monkeypatch.setenv("CUADRAO_PERSONAL_INVITATIONS_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", "false")
    monkeypatch.setattr(state, "DATABASE_URL", DSN)
    monkeypatch.setattr(personal_invitations, "business_pool", lambda _: world.pool)


def _exporter(world, export) -> str:  # noqa: F811
    world.people["exporter"] = export.person
    world.db.execute(
        "insert into auth.users (id,email,is_anonymous) values (%s,%s,false)",
        (export.person, f"exporter-{export.person}@example.test"),
    )
    world.db.commit()
    return export.person


def _earlier_month(world, person: str) -> None:
    world.db.execute(
        f"update {TABLE} set first_clean_month=first_clean_month-interval '1 month'"
        " where person_id=%s",
        (person,),
    )
    world.db.commit()


@pytest.mark.parametrize("form", ["606", "607"])
def test_an_export_answers_with_the_card_from_the_second_month(
    world, real_cards, export, form  # noqa: F811
):
    person = _exporter(world, export)

    first = export.run(_file(form=form))
    assert first.status_code == 200 and HEADER not in first.headers
    assert _row(world, person)[1:] == (0, None, None)

    _earlier_month(world, person)
    second = export.run(_file(form=form))

    assert (second.status_code, second.headers[HEADER]) == (200, form)
    assert _row(world, person)[1:] == (0, None, None)


def test_an_export_with_invitations_off_writes_nothing(
    world, real_cards, export, monkeypatch  # noqa: F811
):
    monkeypatch.setenv("CUADRAO_PERSONAL_INVITATIONS_ENABLED", "false")
    person = _exporter(world, export)

    answer = export.run(_file(form="606"))

    assert answer.status_code == 200 and HEADER not in answer.headers
    assert _row(world, person) is None


def test_an_export_still_delivers_its_file_when_the_database_is_away(
    world, real_cards, export, monkeypatch  # noqa: F811
):
    away = ConnectionPool(DSN, min_size=0, max_size=1, open=False)
    monkeypatch.setattr(personal_invitations, "business_pool", lambda _: away)

    answer = export.run(_file(form="606"))

    assert (answer.status_code, answer.content) == (200, b"a,b\n1,2\n")
    assert HEADER not in answer.headers
