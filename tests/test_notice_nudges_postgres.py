"""A write that changes a person's notices nudges that person's topic (#2913).

A nudge is a row the trigger's send stores in the writer's own transaction, so
these tests count rows. The disposable database may have no push schema, or one
that stores nothing while no client is connected. So the counting runs in a
scratch database: the watched tables as the catalog describes them, a stand-in
send with the real signature, and this migration's own file.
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
SEND = "to_regprocedure('realtime.send(jsonb,text,text,boolean)')"
WATCHED = (
    "select tgrelid from pg_trigger where tgfoid='argus_private.nudge_notices'::regproc"
)
TABLES = (
    "select format('create table public.%I (%s)', c.relname, string_agg("
    "format('%I %s', a.attname, format_type(a.atttypid, a.atttypmod)), ', '"
    " order by a.attnum)) from pg_attribute a join pg_class c on c.oid=a.attrelid"
    f" where a.attnum>0 and not a.attisdropped and c.oid in ({WATCHED})"
    " group by c.relname"
)
# The indexes that the writers' upserts name. One on an expression needs a function.
INDEXES = (
    "select pg_get_indexdef(indexrelid) from pg_index"
    f" where indisunique and indexprs is null and indrelid in ({WATCHED})"
)
ACCOUNTS = """
create schema argus_private;
create schema auth;
create table auth.users (id uuid, email text);
create function auth.uid() returns uuid language sql stable as
$$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
grant usage on schema auth to anon, authenticated;
"""
# The push schema as far as a nudge uses it. Clients get every table right, so
# only the listening rule decides what they reach.
PUSH = """
create schema realtime;
create table realtime.messages (
    topic text not null, extension text not null, payload jsonb,
    event text, private boolean);
alter table realtime.messages enable row level security;
grant usage on schema realtime to anon, authenticated;
grant select, insert on realtime.messages to anon, authenticated;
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
    "(id,user_id,sender_link_id,provider_message_key,connection_id,state,reason,held_at)"
    " values(%s,%s,%s,%s,%s,'held','no_match',%s) on conflict(provider_message_key) do nothing"
)
INVITE = (
    "insert into public.business_access_invites"
    "(id,space_id,issuer_id,email,requested_role,expires_at,recipient_id)"
    " values(%s,%s,%s,%s,'editor',clock_timestamp()+interval '7 days',%s)"
)
GRANT = (
    "insert into public.business_client_grants"
    "(id,space_id,grantee_id,issuer_id,capabilities,business_role)"
    " values(%s,%s,%s,%s,array['read','prepare','approve'],'admin')"
)
INVITES = "update public.business_access_invites set "
GRANTS = "update public.business_client_grants set "
FILES = "update public.whatsapp_held_files set "
SPACES = "update public.spaces set "
NOW = datetime.now(timezone.utc)


def email(person: str) -> str:
    return f"{person}@example.test"


def topic(person: str) -> str:
    return f"notices:{person}"


def held(sender: str, at: datetime = NOW) -> tuple[object, ...]:
    """One waiting file's row. Its first value is the file's id."""

    return (str(uuid4()), sender, uuid4(), secrets.token_bytes(32), uuid4(), at)


def person(db: psycopg.Connection, address: str | None = None) -> str:
    made = str(uuid4())
    db.execute(
        "insert into auth.users(id,email) values(%s,%s)", (made, address or email(made))
    )
    return made


class Lent:
    """A pool that lends a store the test's own connection and transaction."""

    def __init__(self, db: psycopg.Connection) -> None:
        self.db = db

    @contextmanager
    def connection(self) -> Iterator[psycopg.Connection]:
        yield self.db


@contextmanager
def scratch_database() -> Iterator[psycopg.Connection]:
    """An empty database with the watched tables' columns and plain unique
    indexes, the two client roles' way in, and no push schema."""

    name = f"notice_nudges_{uuid4().hex}"
    with psycopg.connect(shared.DSN, autocommit=True) as admin:
        copies = [*admin.execute(TABLES).fetchall(), *admin.execute(INDEXES).fetchall()]
        admin.execute(
            sql.SQL("create database {} template template0").format(sql.Identifier(name))
        )
        try:
            with psycopg.connect(shared.DSN, dbname=name, autocommit=True) as db:
                db.execute(ACCOUNTS)
                for (statement,) in copies:
                    db.execute(statement)
                yield db
        finally:
            admin.execute(sql.SQL("drop database {}").format(sql.Identifier(name)))


@pytest.fixture(scope="module")
def pushing() -> Iterator[psycopg.Connection]:
    """A database whose push schema was there when the migration ran."""

    with scratch_database() as db:
        db.execute(PUSH)
        db.execute(MIGRATION.read_text())
        with psycopg.connect(shared.DSN) as source:
            (current,) = source.execute(
                "select pg_get_functiondef('argus_private.nudge_notices()'::regprocedure)"
            ).fetchone()
        db.execute(current)
        yield db


class Bell:
    """One transaction in the scratch database. It is rolled back."""

    def __init__(self, db: psycopg.Connection) -> None:
        self.db = db
        self.marks = PostgresNotificationStore(Lent(db))

    def person(self, address: str | None = None) -> str:
        return person(self.db, address)

    def business(self) -> str:
        business = str(uuid4())
        self.db.execute(
            "insert into public.spaces(id,kind,name) values(%s,'business','Colmado')",
            (business,),
        )
        return business

    def sent(self) -> Counter[str]:
        """How many messages each person's topic holds."""

        return Counter(
            dict(
                self.db.execute(
                    "select substr(topic,9),count(*) from realtime.messages group by 1"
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


@pytest.fixture
def bell(pushing: psycopg.Connection) -> Iterator[Bell]:
    with pushing.transaction(force_rollback=True):
        yield Bell(pushing)


@contextmanager
def client(db: psycopg.Connection, role: str, signed_in: str) -> Iterator[None]:
    with db.transaction(force_rollback=True):
        db.execute(sql.SQL("set local role {}").format(sql.Identifier(role)))
        db.execute("select set_config('request.jwt.claim.sub',%s,true)", (signed_in,))
        db.execute(
            "select set_config('request.jwt.claims',%s,true)",
            (json.dumps({"sub": signed_in, "role": role}),),
        )
        yield


def test_a_waiting_file_nudges_its_sender_when_it_arrives_and_when_it_changes(
    bell: Bell,
) -> None:
    sender, other = bell.person(), bell.person()
    first, second, theirs = held(sender), held(sender), held(other)

    assert bell.nudged(HOLD, *first) == {sender: 1}
    assert bell.nudged(HOLD, *first) == {}
    assert bell.nudged(FILES + "reason='read_failed' where id=%s", first[0]) == {}
    bell.db.execute(HOLD, second)
    bell.db.execute(HOLD, theirs)
    assert bell.nudged(
        FILES + "state='expired',settled_at=clock_timestamp() where id=any(%s::uuid[])",
        [first[0], second[0], theirs[0]],
    ) == {sender: 1, other: 1}
    assert bell.nudged(FILES + "reason='no_match' where id=%s", str(uuid4())) == {}


def test_pending_insert_and_direct_assignment_do_not_nudge_but_waiting_changes_do(
    bell: Bell,
) -> None:
    sender = bell.person()
    first, second = held(sender), held(sender)
    adding = (
        "insert into public.whatsapp_held_files"
        "(id,user_id,sender_link_id,provider_message_key,connection_id,state)"
        " values(%s,%s,%s,%s,%s,'pending')"
    )
    assert bell.nudged(adding, *first[:5]) == {}
    assert bell.nudged(adding, *second[:5]) == {}
    assert bell.nudged(
        FILES + "state='assigned',reason='matched',settled_at=%s where id=%s",
        NOW, second[0],
    ) == {}
    assert bell.nudged(
        FILES + "state='held',reason='held_read_cap',held_at=%s where id=%s",
        NOW, first[0],
    ) == {sender: 1}
    assert bell.nudged(
        FILES + "state='pending',reason=null,held_at=null where id=%s", first[0]
    ) == {sender: 1}
    assert bell.nudged(
        FILES + "state='held',reason='no_match',held_at=%s where id=%s", NOW, first[0]
    ) == {sender: 1}
    assert bell.nudged(
        FILES + "state='assigned',settled_at=%s where id=%s", NOW, first[0]
    ) == {sender: 1}


def test_reading_the_waiting_files_notice_nudges_the_reader(bell: Bell) -> None:
    reader = bell.person()
    older, newer = held(reader), held(reader, NOW + timedelta(minutes=1))
    bell.db.execute(HOLD, older)
    bell.db.execute(HOLD, newer)

    def read(file: tuple[object, ...]) -> dict[str, int]:
        return bell.nudged_by(lambda: bell.marks.read_held_file(reader, file[0], file[5]))

    assert read(older) == {reader: 1}
    assert read(newer) == {reader: 1}
    assert read(older) == {}


def test_an_invitation_nudges_the_person_it_is_addressed_to(bell: Bell) -> None:
    owner, invited = bell.person(), bell.person()
    capitals = bell.person(f"Persona.{uuid4()}@Example.Test")
    business = bell.business()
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
    lowered = bell.db.execute(
        "select lower(email) from auth.users where id=%s", (capitals,)
    ).fetchone()[0]
    assert bell.nudged(INVITE, str(uuid4()), business, owner, lowered, None) == {
        capitals: 1
    }
    nobody = email(str(uuid4()))
    assert bell.nudged(INVITE, str(uuid4()), business, owner, nobody, None) == {}


def test_closing_or_reopening_a_business_nudges_the_people_it_still_invites(
    bell: Bell,
) -> None:
    owner, invited, withdrawn = bell.person(), bell.person(), bell.person()
    business, gone = bell.business(), str(uuid4())
    bell.db.execute(INVITE, (str(uuid4()), business, owner, email(invited), None))
    bell.db.execute(INVITE, (gone, business, owner, email(withdrawn), None))
    bell.db.execute(INVITES + "revoked_at=clock_timestamp() where id=%s", (gone,))

    assert bell.nudged(SPACES + "closed_at=clock_timestamp() where id=%s", business) == {
        invited: 1
    }
    assert bell.nudged(SPACES + "closed_at=null where id=%s", business) == {invited: 1}
    assert (
        bell.nudged(
            SPACES + "membership_revision=membership_revision+1 where id=%s", business
        )
        == {}
    )


def test_an_issuer_who_loses_the_right_nudges_the_people_they_invited(
    bell: Bell,
) -> None:
    owner, admin, invited, by_owner = (bell.person() for _ in range(4))
    business, grant = bell.business(), str(uuid4())
    bell.db.execute(GRANT, (grant, business, admin, owner))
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
    recipient, business = bell.person(), bell.business()
    kind, waiting, unseen = "invitation_received", str(uuid4()), str(uuid4())

    assert bell.nudged_by(lambda: put(bell.db, business, recipient, kind, waiting)) == {
        recipient: 1
    }
    assert bell.nudged_by(lambda: put(bell.db, business, recipient, kind, waiting)) == {}
    assert bell.nudged_by(
        lambda: bell.marks.mark_read(recipient, kind, [(business, waiting)])
    ) == {recipient: 1}
    assert bell.nudged_by(
        lambda: bell.marks.mark_read(recipient, kind, [(business, unseen)])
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
            "select topic,event,private,extension,payload from realtime.messages"
        ).fetchall() == [(topic(sender), "changed", True, "broadcast", {})]
        raise psycopg.Rollback

    assert bell.sent() == Counter()


def test_only_the_signed_in_person_reads_the_messages_on_their_own_topic(
    bell: Bell,
) -> None:
    one, other = bell.person(), bell.person()
    bell.db.execute(HOLD, held(one))
    bell.db.execute(HOLD, held(other))
    bell.db.execute(
        "insert into realtime.messages(topic,extension) values(%s,'presence')",
        (topic(one),),
    )

    def heard(role: str, signed_in: str) -> list[tuple[str, str]]:
        with client(bell.db, role, signed_in):
            return bell.db.execute(
                "select topic,extension from realtime.messages"
            ).fetchall()

    assert heard("authenticated", one) == [(topic(one), "broadcast")]
    assert heard("authenticated", other) == [(topic(other), "broadcast")]
    assert heard("anon", one) == []
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        client(bell.db, "authenticated", one),
    ):
        bell.db.execute(
            "insert into realtime.messages(topic,extension) values(%s,'broadcast')",
            (topic(one),),
        )


def test_writes_go_on_where_the_push_schema_is_absent_or_its_send_fails() -> None:
    absent, sending, failing = (str(uuid4()) for _ in range(3))
    warnings: list[str] = []

    with scratch_database() as db:
        db.execute(MIGRATION.read_text())
        db.add_notice_handler(lambda notice: warnings.append(notice.message_primary))
        db.execute(HOLD, held(absent))
        no_schema = db.execute("select to_regnamespace('realtime') is null").fetchone()
        db.execute(PUSH)
        db.execute(HOLD, held(sending))
        db.execute(SEND_FAILS)
        db.execute(HOLD, held(failing))
        rules = db.execute("select count(*) from pg_policies").fetchone()
        heard = db.execute("select topic from realtime.messages").fetchall()
        stored = db.execute("select user_id from public.whatsapp_held_files").fetchall()

    assert no_schema == (True,)
    assert rules == (0,)
    assert warnings == ["notice_nudge_not_sent: push is down"]
    assert heard == [(topic(sending),)]
    assert {str(row[0]) for row in stored} == {absent, sending, failing}


def test_the_function_reads_the_real_tables_without_an_error() -> None:
    """One write for each watched table, on the disposable database's own
    tables. A nudge that the function cannot work out raises its warning."""

    raised: list[str] = []
    with psycopg.connect(shared.DSN) as db, db.transaction(force_rollback=True):
        db.add_notice_handler(lambda notice: raised.append(notice.message_primary))
        if db.execute(f"select {SEND} is null").fetchone()[0]:
            db.execute(PUSH)
        owner, admin, invited = person(db), person(db), person(db)
        business, grant, invite = owned_space(db, owner), str(uuid4()), str(uuid4())
        file = held(invited)
        db.execute(GRANT, (grant, business, admin, owner))
        db.execute(INVITE, (invite, business, admin, email(invited), None))
        db.execute(HOLD, file)
        PostgresNotificationStore(Lent(db)).read_held_file(invited, file[0], file[5])
        put(db, business, invited, "invitation_received", invite)
        db.execute(GRANTS + "business_role='viewer' where id=%s", (grant,))
        db.execute(INVITES + "revoked_at=clock_timestamp() where id=%s", (invite,))
        db.execute(SPACES + "closed_at=clock_timestamp() where id=%s", (business,))

    assert [text for text in raised if text.startswith("notice_nudge_not_sent")] == []


def test_the_listening_rule_and_the_send_exist_wherever_the_messages_table_does() -> None:
    with psycopg.connect(shared.DSN) as db:
        table, send, rule = db.execute(
            f"select to_regclass('realtime.messages') is not null,{SEND} is not null,"
            "exists(select 1 from pg_policies where schemaname='realtime'"
            " and tablename='messages' and policyname='notices_own_topic'"
            " and cmd='SELECT' and roles::text[]=array['authenticated'])"
        ).fetchone()

    assert (send, rule) == (table, table)
