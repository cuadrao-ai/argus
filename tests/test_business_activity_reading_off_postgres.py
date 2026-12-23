"""Actividad names who turned document reading off, and only a person's turn-off."""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

import pytest
from argus.domain.business.access import PostgresAccessStore
from argus.domain.business.activity import queries
from argus.domain.business.activity.queries import decode_cursor, read_activity
from argus.domain.business.contracts.activity import ActivityFilters
from argus.domain.business.departures import PostgresBusinessDepartures
from argus.domain.business.receipt_consent import SCOPE_VERSION
from argus.domain.business.roles import BusinessRole
from argus.domain.business.transfer import PostgresBusinessTransfer
from psycopg import Connection

from tests import test_business_activity_postgres as activity
from tests import test_financial_accounts_postgres as shared
from tests.business_reading_support import reading_setting
from tests.test_business_activity_filters_postgres import claimed_departure
from tests.test_business_activity_postgres import (
    _actions,
    _actor_id,
    _seen,
    reader,
    receipt,
    who,
)

pytestmark = pytest.mark.skipif(not shared.DSN, reason="Disposable database required")

people = activity.people
business = activity.business
authority = activity.authority

ON, OFF = "receipt_reading_enabled", "receipt_reading_disabled"
SETTINGS = ActivityFilters(groups=("settings",))


@pytest.fixture
def switch(people, business, authority):
    """Turn reading on or off as one person, the way the API does."""

    setting = reading_setting(authority.pool)

    def turn(person: str, enabled: bool, key: str | None = None) -> dict:
        shown = setting.status(business, people["owner"])
        return setting.set(
            business,
            people["owner"],
            actor_id=people[person],
            enabled=enabled,
            version=SCOPE_VERSION,
            disclosure_token=shown["disclosure_token"],
            idempotency_key=key,
        )

    return turn


@pytest.fixture
def listed(people, business, authority):
    """Every reading change the owner sees, newest first, with who made it."""

    def read(reader_name: str = "owner") -> list[tuple[str, str]]:
        page = _seen(authority, people[reader_name], business, SETTINGS)
        return [(item.action, who(item.actor)) for item in page.items]

    return read


@pytest.fixture
def named(people):
    with Connection.connect(shared.DSN) as db:
        for role, shown in (("owner", "Olga"), ("admin", "Aldo"), ("editor", "Edna")):
            activity.name(db, people[role], shown)
        db.commit()


@pytest.fixture
def grants(business, people):
    with Connection.connect(shared.DSN) as db:
        rows = db.execute(
            "select grantee_id::text, id::text from public.business_client_grants"
            " where space_id=%s",
            (business,),
        ).fetchall()
    held = dict(rows)
    return {role: held[person] for role, person in people.items() if person in held}


def _command_times(business: str) -> list[datetime]:
    with Connection.connect(shared.DSN) as db:
        rows = db.execute(
            "select created_at from public.business_receipt_consent_commands"
            " where space_id=%s order by created_at",
            (business,),
        ).fetchall()
    return [at for (at,) in rows]


@pytest.mark.parametrize(
    ("person", "shown"), [("owner", "Olga"), ("admin", "Aldo"), ("editor", "Edna")]
)
def test_the_person_who_turned_reading_off_is_named_at_that_time(
    people, business, authority, grants, named, switch, person, shown
):
    PostgresAccessStore(authority.pool).change_role(
        business, people["owner"], grants["editor"], BusinessRole.ADMIN
    )
    switch("admin", True)
    ended = switch(person, False)

    off, on = _seen(authority, people["owner"], business, SETTINGS).items
    assert (off.action, who(off.actor)) == (OFF, shown)
    assert (on.action, who(on.actor)) == (ON, "Aldo")
    assert off.occurred_at == ended["revoked_at"]
    assert (off.area, off.group, off.restricted) == (on.area, on.group, on.restricted)
    assert off.object is None


def test_turning_off_twice_or_replaying_the_key_lists_one_turn_off(
    business, named, switch, listed
):
    switch("admin", True)
    switch("owner", False, key="off-once")
    once = _command_times(business)
    switch("owner", False, key="off-once")
    assert _command_times(business) == once
    switch("admin", False)
    assert len(_command_times(business)) == len(once) + 1
    assert listed() == [(OFF, "Olga"), (ON, "Aldo")]


def test_turning_off_what_was_never_on_lists_nothing(named, switch, listed):
    switch("owner", False)
    assert listed() == []


def test_each_real_turn_off_lists_once(named, switch, listed):
    switch("owner", True)
    switch("admin", False)
    switch("admin", True)
    switch("owner", False)
    assert listed() == [(OFF, "Olga"), (ON, "Aldo"), (OFF, "Aldo"), (ON, "Olga")]


def test_a_role_change_that_ends_reading_names_no_one(
    people, business, authority, grants, named, switch, listed
):
    switch("admin", True)
    PostgresAccessStore(authority.pool).change_role(
        business, people["owner"], grants["admin"], BusinessRole.EDITOR
    )
    assert listed() == [(ON, "Aldo")]
    switch("owner", False)
    assert listed() == [(ON, "Aldo")]


def test_a_transfer_that_ends_reading_names_no_one(
    people, business, authority, grants, named, switch, listed
):
    with Connection.connect(shared.DSN) as db:
        db.execute(
            "update auth.users set email_confirmed_at=now() where id=%s",
            (people["admin"],),
        )
        space_name = db.execute(
            "select name from public.spaces where id=%s", (business,)
        ).fetchone()[0]
        db.commit()
    switch("owner", True)
    transfers = PostgresBusinessTransfer(authority.pool)
    asked = transfers.request(
        owner_id=people["owner"],
        space_id=business,
        target_grant_id=grants["admin"],
        confirmation=space_name,
        idempotency_key="reading-off-transfer",
    )
    transfers.accept(actor_id=people["admin"], transfer_id=asked.id)
    assert listed("admin") == [(ON, "Olga")]
    switch("admin", False)
    assert listed("admin") == [(ON, "Olga")]


@pytest.mark.parametrize("enabled", [True, False])
def test_a_consent_whose_approver_lapsed_was_already_off(
    people, business, named, switch, listed, enabled
):
    """The stored consent stays open after its approver's access expires. The
    next command closes it, but reading was off before that person acted."""

    switch("admin", True)
    with Connection.connect(shared.DSN) as db:
        deadline = db.execute(
            "update public.business_client_grants"
            " set expires_at=clock_timestamp()+interval '200 milliseconds'"
            " where space_id=%s and grantee_id=%s returning expires_at",
            (business, people["admin"]),
        ).fetchone()[0]
        db.commit()
        db.execute("select pg_sleep_until(%s)", (deadline,))
    switch("owner", enabled)
    assert listed() == [(ON, "Olga")] * enabled + [(ON, "Aldo")]


def test_a_person_who_left_stays_a_former_member_on_their_turn_off(
    people, business, authority, named, switch, listed
):
    switch("owner", True)
    switch("admin", False)
    with Connection.connect(shared.DSN) as db:
        run, claim = claimed_departure(db, people["admin"])
        db.commit()
    try:
        PostgresBusinessDepartures(authority.pool).detach(
            user_id=people["admin"], run_id=run, claim_id=claim
        )
        assert listed() == [(OFF, "former"), (ON, "Olga")]
    finally:
        with Connection.connect(shared.DSN) as db:
            db.execute(
                "delete from argus_private.business_departure_aliases"
                " where deletion_run_id=%s",
                (run,),
            )
            db.execute(
                "delete from argus_private.account_deletion_runs where id=%s", (run,)
            )
            db.commit()


def test_a_turn_off_follows_the_filters_the_audience_and_the_pages(
    people, business, authority, named, switch
):
    with Connection.connect(shared.DSN) as db:
        receipt(
            db,
            business,
            people["editor"],
            {"action": "review_draft", "draft_id": str(uuid4())},
            seconds_ago=30,
        )
        db.commit()
    switch("owner", True)
    switch("admin", False)

    def seen(person="owner", **filters):
        return _seen(authority, people[person], business, ActivityFilters(**filters))

    whole = seen()
    assert OFF in _actions(whole)
    aldo = _actor_id(whole, "Aldo")
    assert _actions(seen(actors=(aldo,))) == [OFF]
    assert _actions(seen(areas=("business",), groups=("settings",))) == [OFF, ON]
    assert OFF not in _actions(seen(groups=("access",)))
    assert OFF not in _actions(seen(areas=("documents",)))
    for member in ("editor", "viewer"):
        assert _actions(seen(member)) == ["review_draft"]

    walked, before = [], None
    while True:
        page = read_activity(
            authority,
            reader(authority, people["owner"], business),
            limit=1,
            before=before,
        )
        walked += page.items
        if page.next_cursor is None:
            break
        before = decode_cursor(page.next_cursor, ActivityFilters())
    assert [item.id for item in walked] == [item.id for item in whole.items]


def _nodes(plan: dict) -> list[dict]:
    return [plan] + [node for child in plan.get("Plans", ()) for node in _nodes(child)]


def test_a_long_history_adds_no_work_to_the_turn_offs(people, business, switch):
    """The turn-offs read only this Business's few consents and commands,
    however long its ledger is, and the ledger is still read once."""

    for _ in range(3):
        switch("owner", True)
        switch("admin", False)
    params = {
        "space_id": business,
        "only": None,
        "hidden": [],
        "since": None,
        "until": None,
        "actors": None,
        "before_at": None,
        "before_id": None,
        "limit": 26,
    }
    with Connection.connect(shared.DSN) as db:
        receipt(db, business, people["owner"], {"action": "review_draft"})
        db.execute(
            """
            insert into public.business_action_receipts
                (space_id, actor_id, actor, idempotency_key, input_hash, command, outcome, created_at)
            select space_id, actor_id, actor, 'long-history-' || n, input_hash, command, outcome,
                   created_at - n * interval '1 second'
            from public.business_action_receipts, generate_series(1, 10000) as n
            where space_id = %s and command->>'action' = 'review_draft'
            """,
            (business,),
        )
        db.execute("analyze public.business_action_receipts")
        plan = db.execute(
            "explain (analyze, format json) " + queries._PAGE, params
        ).fetchone()[0][0]["Plan"]
        db.rollback()
    scans = [node for node in _nodes(plan) if "Relation Name" in node]
    ledger = [n for n in scans if n["Relation Name"] == "business_action_receipts"]
    assert [(n["Node Type"], n["Actual Loops"]) for n in ledger] == [("Index Scan", 1)]
    commands = [
        n for n in scans if n["Relation Name"] == "business_receipt_consent_commands"
    ]
    assert len(commands) == 1
    assert commands[0]["Actual Rows"] * commands[0]["Actual Loops"] <= 36
