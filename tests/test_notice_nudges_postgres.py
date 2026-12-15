"""A write that changes a person's notices nudges that person's topic (#2913).

A nudge is a row the trigger's send stores in the writer's own transaction, so
these tests count rows. Where the push schema exists they read its real table.
Where it does not, a stand-in with the same signature lasts for one test.
"""

from __future__ import annotations

import json
import secrets
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from argus.domain.business.notifications.store import (
    PostgresNotificationStore,
    put,
    resolve,
)
from psycopg import sql

from tests import test_financial_accounts_postgres as shared
from tests.test_business_spaces_migration_postgres import owned_space

pytestmark = pytest.mark.skipif(not shared.DSN, reason="Disposable database required")

MIGRATION = (
    Path(__file__).parents[1] / "supabase/migrations/20261215170632_notice_nudges.sql"
)
# What a nudge needs of the push schema: a send that stores one row.
STAND_IN = """
create schema realtime;
create table realtime.messages (
    topic text not null, extension text not null, payload jsonb,
    event text, private boolean);
create function realtime.send(
    payload jsonb, event text, topic text, private boolean default true)
returns void language sql as
$$ insert into realtime.messages values ($3, 'broadcast', $1, $2, $4) $$;
"""
SEND_FAILS = """
create or replace function realtime.send(
    payload jsonb, event text, topic text, private boolean default true)
returns void language plpgsql as
$$ begin raise exception 'push is down'; end $$;
"""
HOLD = (
    "insert into public.whatsapp_held_files"
    "(id,user_id,sender_link_id,provider_message_key,connection_id,reason,held_at)"
    " values(%s,%s,%s,%s,%s,'no_match',%s) on conflict(provider_message_key) do nothing"
)
INVITE = (
    "insert into public.business_access_invites"
    "(id,space_id,issuer_id,email,requested_role,expires_at,recipient_id)"
    " values(%s,%s,%s,%s,'editor',clock_timestamp()+interval '7 days',%s)"
)
INVITES = "update public.business_access_invites set "
GRANTS = "update public.business_client_grants set "
FILES = "update public.whatsapp_held_files set "
NOW = datetime.now(timezone.utc)


def email(person: str) -> str:
    return f"{person}@example.test"


def topic(person: str) -> str:
    return f"notices:{person}"


def held(sender: str, at: datetime = NOW) -> tuple[object, ...]:
    """One waiting file's row. Its first value is the file's id."""

    return (str(uuid4()), sender, uuid4(), secrets.token_bytes(32), uuid4(), at)


class Bell:
    """One transaction that is rolled back, and the people made in it."""

    def __init__(self, db: psycopg.Connection, stand_in: bool) -> None:
        self.db = db
        self.stand_in = stand_in
        self.people: list[str] = []

    def person(self, address: str | None = None) -> str:
        person = str(uuid4())
        self.db.execute(
            "insert into auth.users(id,email) values(%s,%s)",
            (person, address or email(person)),
        )
        self.people.append(person)
        return person

    def sent(self) -> Counter[str]:
        """How many messages the topic of each person holds."""

        return Counter(
            dict(
                self.db.execute(
                    "select substr(topic,9),count(*) from realtime.messages"
                    " where topic=any(%s) group by 1",
                    ([topic(person) for person in self.people],),
                ).fetchall()
            )
        )

    def nudged(self, statement: str, *values: object) -> dict[str, int]:
        """Who one statement nudged, and how many times."""

        return self.nudged_by(lambda: self.db.execute(statement, values))

    def nudged_by(self, write: Callable[[], object]) -> dict[str, int]:
        before = self.sent()
        write()
        return dict(self.sent() - before)

    @contextmanager
    def connection(self) -> Iterator[psycopg.Connection]:
        """A store that takes the bell as its pool writes in this transaction."""

        yield self.db


@pytest.fixture
def bell() -> Iterator[Bell]:
    with psycopg.connect(shared.DSN) as db, db.transaction(force_rollback=True):
        refusals: list[str] = []
        db.add_notice_handler(lambda notice: refusals.append(notice.message_primary))
        stand_in = db.execute(
            "select to_regprocedure('realtime.send(jsonb,text,text,boolean)') is null"
        ).fetchone()[0]
        if stand_in:
            db.execute(STAND_IN)
        probe = f"probe:{uuid4()}"
        db.execute("select realtime.send('{}'::jsonb,'changed',%s,true)", (probe,))
        stored = db.execute(
            "select count(*) from realtime.messages where topic=%s", (probe,)
        ).fetchone()[0]
        assert stored == 1, f"the push schema here stores no message: {refusals}"
        yield Bell(db, stand_in)


@contextmanager
def client(db: psycopg.Connection, role: str, person: str) -> Iterator[None]:
    with db.transaction(force_rollback=True):
        db.execute(sql.SQL("set local role {}").format(sql.Identifier(role)))
        db.execute("select set_config('request.jwt.claim.sub',%s,true)", (person,))
        db.execute(
            "select set_config('request.jwt.claims',%s,true)",
            (json.dumps({"sub": person, "role": role}),),
        )
        yield


def test_a_waiting_file_nudges_its_sender_when_it_arrives_and_when_it_changes(
    bell: Bell,
) -> None:
    sender, other = bell.person(), bell.person()
    first, second, theirs = held(sender), held(sender), held(other)

    assert bell.nudged(HOLD, *first) == {sender: 1}
    assert bell.nudged(HOLD, *first) == {}
    assert bell.nudged(FILES + "reason='read_failed' where id=%s", first[0]) == {
        sender: 1
    }
    bell.db.execute(HOLD, second)
    bell.db.execute(HOLD, theirs)
    assert bell.nudged(
        FILES + "state='expired',settled_at=clock_timestamp() where id=any(%s::uuid[])",
        [first[0], second[0], theirs[0]],
    ) == {sender: 1, other: 1}
    assert bell.nudged(FILES + "reason='no_match' where id=%s", str(uuid4())) == {}


def test_reading_the_waiting_files_notice_nudges_the_reader(bell: Bell) -> None:
    reader = bell.person()
    older, newer = held(reader), held(reader, NOW + timedelta(minutes=1))
    bell.db.execute(HOLD, older)
    bell.db.execute(HOLD, newer)
    marks = PostgresNotificationStore(bell)

    def read(file: tuple[object, ...]) -> dict[str, int]:
        return bell.nudged_by(lambda: marks.read_held_file(reader, file[0], file[5]))

    assert read(older) == {reader: 1}
    assert read(newer) == {reader: 1}
    assert read(older) == {}


def test_an_invitation_nudges_the_person_it_is_addressed_to(bell: Bell) -> None:
    owner, invited = bell.person(), bell.person()
    capitals = bell.person(f"Persona.{uuid4()}@Example.Test")
    business = owned_space(bell.db, owner)
    by_email, by_account = str(uuid4()), str(uuid4())

    assert bell.nudged(INVITE, by_email, business, owner, email(invited), None) == {
        invited: 1
    }
    assert bell.nudged(INVITES + "delivery_state='sending' where id=%s", by_email) == {}
    assert bell.nudged(
        INVITES + "revoked_at=clock_timestamp() where id=%s", by_email
    ) == {invited: 1}
    assert bell.nudged(INVITE, by_account, business, owner, email(invited), invited) == {
        invited: 1
    }
    assert bell.nudged(
        INVITES + "accepted_at=clock_timestamp() where id=%s", by_account
    ) == {invited: 1}
    stored = bell.db.execute(
        "select lower(email) from auth.users where id=%s", (capitals,)
    ).fetchone()[0]
    assert bell.nudged(INVITE, str(uuid4()), business, owner, stored, None) == {
        capitals: 1
    }
    nobody = email(str(uuid4()))
    assert bell.nudged(INVITE, str(uuid4()), business, owner, nobody, None) == {}


def test_closing_or_reopening_a_business_nudges_the_people_it_still_invites(
    bell: Bell,
) -> None:
    owner, invited, withdrawn = bell.person(), bell.person(), bell.person()
    business = owned_space(bell.db, owner)
    gone = str(uuid4())
    bell.db.execute(INVITE, (str(uuid4()), business, owner, email(invited), None))
    bell.db.execute(INVITE, (gone, business, owner, email(withdrawn), None))
    bell.db.execute(INVITES + "revoked_at=clock_timestamp() where id=%s", (gone,))
    spaces = "update public.spaces set "

    assert bell.nudged(spaces + "closed_at=clock_timestamp() where id=%s", business) == {
        invited: 1
    }
    assert bell.nudged(spaces + "closed_at=null where id=%s", business) == {invited: 1}
    assert (
        bell.nudged(
            spaces + "membership_revision=membership_revision+1 where id=%s", business
        )
        == {}
    )


def test_an_issuer_who_loses_the_right_nudges_the_people_they_invited(
    bell: Bell,
) -> None:
    owner, admin, invited, by_owner = (bell.person() for _ in range(4))
    business = owned_space(bell.db, owner)
    grant = bell.db.execute(
        "insert into public.business_client_grants"
        "(space_id,grantee_id,issuer_id,capabilities,business_role)"
        " values(%s,%s,%s,array['read','prepare','approve'],'admin') returning id::text",
        (business, admin, owner),
    ).fetchone()[0]
    bell.db.execute(INVITE, (str(uuid4()), business, admin, email(invited), None))
    bell.db.execute(INVITE, (str(uuid4()), business, owner, email(by_owner), None))

    assert bell.nudged(GRANTS + "business_role='viewer' where id=%s", grant) == {
        invited: 1
    }
    assert bell.nudged(GRANTS + "revoked_at=clock_timestamp() where id=%s", grant) == {
        invited: 1
    }
    assert (
        bell.nudged(GRANTS + "membership_version=membership_version where id=%s", grant)
        == {}
    )


def test_a_stored_notice_nudges_its_recipient_when_it_is_put_read_or_resolved(
    bell: Bell,
) -> None:
    owner, recipient = bell.person(), bell.person()
    business = owned_space(bell.db, owner)
    kind, waiting, unseen = "invitation_received", str(uuid4()), str(uuid4())
    marks = PostgresNotificationStore(bell)

    assert bell.nudged_by(lambda: put(bell.db, business, recipient, kind, waiting)) == {
        recipient: 1
    }
    assert bell.nudged_by(lambda: put(bell.db, business, recipient, kind, waiting)) == {}
    assert bell.nudged_by(
        lambda: marks.mark_read(recipient, kind, [(business, waiting)])
    ) == {recipient: 1}
    assert bell.nudged_by(
        lambda: marks.mark_read(recipient, kind, [(business, unseen)])
    ) == {recipient: 1}
    assert bell.nudged_by(lambda: resolve(bell.db, business, kind, waiting)) == {
        recipient: 1
    }


def test_a_nudge_is_an_empty_private_message_that_leaves_with_its_write(
    bell: Bell,
) -> None:
    sender = bell.person()

    with bell.db.transaction():
        assert bell.nudged(HOLD, *held(sender)) == {sender: 1}
        assert bell.db.execute(
            "select event,private,extension,payload-'id' from realtime.messages"
            " where topic=%s",
            (topic(sender),),
        ).fetchall() == [("changed", True, "broadcast", {})]
        raise psycopg.Rollback

    assert bell.sent() == Counter()


def test_only_the_signed_in_person_reads_the_messages_on_their_own_topic(
    bell: Bell,
) -> None:
    rule = bell.db.execute(
        "select cmd,roles::text[] from pg_policies where schemaname='realtime'"
        " and tablename='messages' and policyname='notices_own_topic'"
    ).fetchone()
    if bell.stand_in:
        # The migration found no messages table, so it made no rule.
        assert rule is None
        return
    assert rule == ("SELECT", ["authenticated"])
    one, other = bell.person(), bell.person()
    bell.db.execute(HOLD, held(one))
    bell.db.execute(HOLD, held(other))

    def heard(role: str, person: str) -> list[str]:
        try:
            with client(bell.db, role, person):
                return [
                    row[0]
                    for row in bell.db.execute(
                        "select topic from realtime.messages where topic=any(%s)",
                        ([topic(one), topic(other)],),
                    )
                ]
        except psycopg.errors.InsufficientPrivilege:
            return []

    assert heard("authenticated", one) == [topic(one)]
    assert heard("authenticated", other) == [topic(other)]
    assert heard("anon", one) == []
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        client(bell.db, "authenticated", one),
    ):
        bell.db.execute(
            "insert into realtime.messages(topic,extension) values(%s,'broadcast')",
            (topic(one),),
        )


@pytest.fixture
def without_push() -> Iterator[psycopg.Connection]:
    """An empty database with the watched tables' columns and no push schema."""

    name = f"notice_nudges_{uuid4().hex}"
    with psycopg.connect(shared.DSN, autocommit=True) as admin:
        watched = admin.execute(
            "select c.relname,string_agg(format('%I %s',a.attname,"
            "format_type(a.atttypid,a.atttypmod)),', ' order by a.attnum)"
            " from pg_attribute a join pg_class c on c.oid=a.attrelid"
            " where a.attnum>0 and not a.attisdropped and c.oid in ("
            "select tgrelid from pg_trigger"
            " where tgfoid='argus_private.nudge_notices'::regproc) group by c.relname"
        ).fetchall()
        admin.execute(
            sql.SQL("create database {} template template0").format(sql.Identifier(name))
        )
        try:
            with psycopg.connect(shared.DSN, dbname=name, autocommit=True) as db:
                db.execute(
                    "create schema auth; create schema argus_private;"
                    "create table auth.users (id uuid, email text);"
                )
                for table, columns in watched:
                    db.execute(
                        sql.SQL("create table public.{} ({})").format(
                            sql.Identifier(table), sql.SQL(columns)
                        )
                    )
                yield db
        finally:
            admin.execute(sql.SQL("drop database {}").format(sql.Identifier(name)))


def test_writes_go_on_where_the_push_schema_is_absent_or_its_send_fails(
    without_push: psycopg.Connection,
) -> None:
    db = without_push
    absent, sending, failing = (str(uuid4()) for _ in range(3))
    hold = "insert into public.whatsapp_held_files(user_id) values(%s)"

    db.execute(MIGRATION.read_text())
    warnings: list[str] = []
    db.add_notice_handler(lambda notice: warnings.append(notice.message_primary))
    db.execute(hold, (absent,))
    assert db.execute(
        "select to_regnamespace('realtime') is null,"
        "(select count(*) from pg_policies where policyname='notices_own_topic')"
    ).fetchone() == (True, 0)

    db.execute(STAND_IN)
    db.execute(hold, (sending,))
    db.execute(SEND_FAILS)
    db.execute(hold, (failing,))

    assert warnings == ["notice_nudge_not_sent: push is down"]
    assert [row[0] for row in db.execute("select topic from realtime.messages")] == [
        topic(sending)
    ]
    assert {
        str(row[0])
        for row in db.execute("select user_id from public.whatsapp_held_files")
    } == {absent, sending, failing}
