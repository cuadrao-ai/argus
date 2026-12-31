"""Account deletion finds and locks only the Business rows that name the person."""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from threading import Event
from uuid import UUID, uuid4

import psycopg
import pytest
from argus.domain.business import departures
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.custody_graph import (
    _READ_COLUMNS,
    AUTHORED_SOURCES,
    FAMILIES,
    PERSON_COLUMNS,
    PERSON_KEYS,
    Heir,
    PostgresBusinessCustodyGraph,
    _identity,
    businesses_naming,
    retained_dependencies,
)
from psycopg.errors import LockNotAvailable
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from tests import test_business_actions_postgres as actions_fixture
from tests import test_business_custody_graph_postgres as graph
from tests import test_financial_accounts_postgres as shared
from tests.account_deletion_census import sweep
from tests.invoice_issuance_support import Desk, set_up_issuer
from tests.tax_id_support import business_rnc
from tests.test_business_spaces_migration_postgres import connection, owned_space

users = graph.users
actions = graph.actions
prepared = graph.prepared
custody = graph.custody
pytestmark = [graph.pytestmark, pytest.mark.owner_acts]

#: Each one is named by the Businesses in its own way (``_seed``).
NAMED = (
    "founder",
    "successor",
    "former_owner",
    "member",
    "accountant",
    "removed_member",
    "web_author",
    "uploader",
    "past_issuer",
    "issuer",
    "invited",
    "pending_target",
    "past_target",
)
PEOPLE = (*NAMED, "neighbor", "nobody")
READ_MARKS = ("business_receipt_read_states", "business_receipt_document_read_states")
MAIL = ("business_close_mail_outbox", "business_transfer_mail_outbox")


def _grant(db, space, person, issuer, role, **extra):
    columns = {"space_id": space, "grantee_id": person, "issuer_id": issuer}
    columns |= {"business_role": role, **extra}
    db.execute(
        f"insert into public.business_client_grants({','.join(columns)})"
        f" values({','.join(['%s'] * len(columns))})",
        tuple(columns.values()),
    )


def _transfer(db, space, owner, target, status):
    return db.execute(
        "insert into public.business_ownership_transfers"
        "(space_id,owner_id,target_id,target_grant_id,idempotency_key,confirmation,status,resolved_at)"
        " values(%s,%s,%s,%s,%s,'Colmado',%s,case when %s='pending' then null else now() end)"
        " returning id",
        (space, owner, target, uuid4(), str(uuid4()), status, status),
    ).fetchone()[0]


def _web_source(db, space, person, authored="web"):
    db.execute(
        "insert into public.business_sources(space_id,kind,channel,source_key,text_content,received_at)"
        " values(%s,'web_action','web',%s,'Recibo sintético',now())",
        (space, f"{authored}:{person}:{uuid4()}"),
    )


def _seed_worked_in(db, custody, people):
    """The fixture's Business: its creator, and an accountant who captured,
    accepted and corrected there."""

    space, owner, accountant = custody["space"], custody["old"], people["accountant"]
    _work(db, custody, accountant)
    db.execute(
        "update public.financial_import_events set resolution=resolution||%s"
        " where id=(select min(id::text)::uuid from public.financial_import_events where owner_space_id=%s)",
        (Jsonb({"approval_receipt": {"actor_id": accountant, "key": "accept"}}), space),
    )
    _grant(db, space, people["member"], owner, "viewer")
    # The last one holds a mark in a Business that names them nowhere else.
    graph.seed_draft_seen_marks(
        db, space, accountant, people["member"], people["past_target"]
    )
    db.execute(
        "update public.business_ai_consents set revoked_at=now(),revoked_by=%s where space_id=%s",
        (owner, space),
    )
    record, activity = db.execute(
        "select m.record_id,m.activity_id::text from public.financial_activity_memberships m"
        " where m.user_id=%s order by m.record_id limit 1",
        (owner,),
    ).fetchone()
    db.execute(
        "insert into public.financial_record_revisions"
        "(record_id,user_id,revision,amount_minor,as_of,as_of_zone,recorded_by,details)"
        " values(%s,%s,2,25050,now(),'America/Santo_Domingo',%s,%s)",
        (
            record,
            owner,
            accountant,
            Jsonb({"reversal_of_activity_id": activity, "reversal_of_revision": 1}),
        ),
    )


def _seed_unread_upload(db, custody, people):
    """An upload that waits for its read. Its binding is the one trace of the
    person who issued the uploader's grant before the Business changed hands."""

    space, owner, uploader = custody["space"], custody["old"], people["uploader"]
    _grant(db, space, uploader, people["past_issuer"], "editor")
    upload = connection(db, owner, space)
    db.execute(
        "insert into public.financial_document_extractions(connection_id,user_id,draft,source_bytes)"
        " select %s,user_id,draft,%s from public.financial_document_extractions where connection_id=%s",
        (upload, b"synthetic original", custody["cid"]),
    )
    db.commit()
    custody["service"].capture_attachment_preparation(
        _acting(custody, uploader), UUID(upload), target=None
    )
    db.execute(
        "update public.business_client_grants set issuer_id=%s where space_id=%s and grantee_id=%s",
        (owner, space, uploader),
    )


def _seed_sent_invoice(custody, people):
    """The accountant sent it, under a grant that the creator gave."""

    desk = Desk(
        custody["pool"],
        business_rnc(),
        uuid4().hex,
        *(
            TrustedActor(
                actor_id=person, space_id=UUID(custody["space"]), actor_kind="member"
            )
            for person in (custody["old"], people["accountant"])
        ),
    )
    with (
        desk.pool.connection() as connected,
        connected.cursor(row_factory=dict_row) as db,
    ):
        set_up_issuer(db, custody["space"], desk.issuer, desk.company)
    assert desk.claim(desk.save(), desk.other)


def _seed_removed_member(db, custody, people):
    """Someone who worked in the Business and was then removed."""

    space, removed = custody["space"], people["removed_member"]
    _work(db, custody, removed)
    db.execute(
        "update public.business_client_grants set revoked_at=now() where space_id=%s and grantee_id=%s",
        (space, removed),
    )


def _work(db, custody, person):
    """A member saves one receipt through the app's own command."""

    _grant(db, custody["space"], person, custody["old"], "editor")
    db.commit()
    actions_fixture.create(custody["service"], _acting(custody, person))


def _acting(custody, person):
    return custody["service"].resolve_actor(
        TrustedActor(actor_id=person, actor_kind="member", space_id=custody["space"])
    )


def _seed_handed_over(db, people):
    """Created by one person, owned by a second, handed over to a third."""

    space = owned_space(db, people["founder"])
    former, successor = people["former_owner"], people["successor"]
    _grant(db, space, successor, former, "owner", historical_issuer_id=former)
    db.execute(
        "update public.spaces set current_owner_id=%s where id=%s", (successor, space)
    )
    _transfer(db, space, former, people["past_target"], "declined")
    accepted = _transfer(db, space, former, successor, "accepted")
    db.execute(
        "insert into public.business_transfer_mail_outbox"
        "(transfer_id,variant,recipient_id,owner_id,target_id,recipient_email,context)"
        " values(%s,'acceptedTarget',%s,%s,%s,'persona@example.test','{}')",
        (accepted, successor, former, successor),
    )
    db.execute(
        "insert into public.business_lifecycle_commands(space_id,owner_id,idempotency_key,action,result_name)"
        " values(%s,%s,'reopen','reopen','Colmado')",
        (space, former),
    )
    return space


def _seed_with_team(db, people):
    """An open Business with a removed member, an invitation and a pending transfer."""

    owner = people["successor"]
    space = owned_space(db, owner)
    _grant(db, space, people["removed_member"], people["issuer"], "editor")
    db.execute(
        "update public.business_client_grants set revoked_at=now() where space_id=%s and grantee_id=%s",
        (space, people["removed_member"]),
    )
    _web_source(db, space, people["removed_member"])
    _web_source(db, space, people["web_author"])
    _web_source(db, space, people["web_author"], "capture")
    _web_source(db, space, owner)
    for recipient, former_issuer, revoked in (
        (people["invited"], None, False),
        (None, people["issuer"], True),
    ):
        db.execute(
            "insert into public.business_access_invites"
            "(space_id,issuer_id,historical_issuer_id,email,recipient_id,revoked_at)"
            " values(%s,%s,%s,'persona@example.test',%s,case when %s then now() end)",
            (space, owner, former_issuer, recipient, revoked),
        )
    _grant(db, space, people["pending_target"], owner, "admin")
    _transfer(db, space, owner, people["pending_target"], "pending")
    db.execute(
        "insert into public.business_close_mail_outbox"
        "(kind,space_id,closed_at,owner_id,recipient_id,recipient_email,context)"
        " values('member_closed',%s,now(),%s,%s,'persona@example.test','{}')",
        (space, owner, people["removed_member"]),
    )
    return space


@pytest.fixture
def world(custody):
    with psycopg.connect(shared.DSN) as db:
        people = shared._create_users(db, *((name, False) for name in PEOPLE))
        try:
            _seed_worked_in(db, custody, people)
            handed_over = _seed_handed_over(db, people)
            team = _seed_with_team(db, people)
            neighbor = owned_space(db, people["neighbor"])
            _web_source(db, neighbor, people["neighbor"])
            _seed_unread_upload(db, custody, people)
            _seed_removed_member(db, custody, people)
            db.commit()
            _seed_sent_invoice(custody, people)
            yield {
                "people": {**people, "creator": custody["old"]},
                "worked_in": custody["space"],
                "handed_over": handed_over,
                "team": team,
                "neighbor": neighbor,
            }
        finally:
            db.rollback()
            # The Business outlives these people, and a sent invoice keeps its sender.
            db.execute(
                "delete from public.business_invoice_issues where space_id=%s",
                (custody["space"],),
            )
            shared._delete_users(db, people)


def _rows(db, tables=frozenset({*FAMILIES, *PERSON_COLUMNS})):
    """Every row that can name a person, whichever Business holds it."""

    return [
        (table, row)
        for table in sorted(tables)
        for (row,) in db.execute(
            f"select to_jsonb(t)-'source_bytes' from public.{table} t"
        ).fetchall()
    ]


def _marks(db, person):
    return [row for _, row in _rows(db, READ_MARKS) if row["person_id"] == person]


def _businesses_with(db, person):
    """The reference: every row of every Business, searched for the person's id."""

    found = set()
    for (space,) in db.execute("select id::text from public.spaces").fetchall():
        scope = PostgresBusinessCustodyGraph._scope(db, space, person, lock=False)
        for table, predicate in {**FAMILIES, "spaces": "id=%(s)s"}.items():
            for (row,) in db.execute(
                f"select to_jsonb(t)-'source_bytes' from public.{table} t where {predicate}",
                scope,
            ).fetchall():
                if person in json.dumps(row):
                    found.add(space)
    return found


class OneConnection:
    """Runs the departure step inside the test's own transaction."""

    def __init__(self, db):
        self.db = db

    @contextmanager
    def connection(self):
        yield self.db


@contextmanager
def _departed(db, person):
    """The rows as they stand after the person's departure, which is undone."""

    run, token = str(uuid4()), str(uuid4())
    with db.transaction(force_rollback=True):
        db.execute(
            "insert into argus_private.account_deletion_runs"
            "(id,subject_hash,user_id,analytics_distinct_id,status,claim_id,claimed_until)"
            " values(%s,%s,%s,'synthetic','started',%s,now()+interval '15 minutes')",
            (run, sha256(run.encode()).hexdigest(), person, token),
        )
        departures.PostgresBusinessDepartures(OneConnection(db)).detach(
            user_id=person, run_id=run, claim_id=token
        )
        yield run


def _comparable(db, run):
    """The rows with each new random alias and clock reading named instead."""

    aliases = db.execute(
        "select space_id::text,actor_id::text from argus_private.business_departure_aliases"
        " where deletion_run_id=%s",
        (run,),
    ).fetchall()
    rows = []
    for table, row in _rows(db) + _rows(db, READ_MARKS):
        for key in ("revoked_at", "resolved_at"):
            if key in row:
                row[key] = row[key] is not None
        if any(alias in json.dumps(row.get("command")) for _, alias in aliases):
            row["input_hash"] = "of the rewritten command"
        text = json.dumps(row, sort_keys=True)
        for space, alias in aliases:
            text = text.replace(alias, f"alias in {space}")
            text = text.replace(
                sha256(alias.encode()).hexdigest(), f"alias sender in {space}"
            )
        rows.append((table, text))
    return sorted(rows)


def test_the_lookup_finds_every_business_that_names_the_person(world):
    with psycopg.connect(shared.DSN) as db:
        for name, person in world["people"].items():
            tables, spaces = businesses_naming(db, person)
            assert set(spaces) == _businesses_with(db, person), name
            assert bool(spaces) == (name != "nobody"), name
            naming = {table for table, row in _rows(db) if person in json.dumps(row)}
            assert tables <= naming, name
            assert set(retained_dependencies(db, person)) == naming, name


def test_the_seed_fills_every_declared_place(world):
    """So a new one is seeded here, and the departures below must rewrite it."""

    with psycopg.connect(shared.DSN) as db:
        people = list(world["people"].values())
        unmet = {
            f"{table}: {text}"
            for table, named in PERSON_COLUMNS.items()
            for text in named.texts
            if not any(
                db.execute(
                    f"select 1 from public.{table} t where {text} limit 1",
                    {"person": person},
                ).fetchone()
                for person in people
            )
        }
        empty = {
            f"{table}.{column}"
            for table, named in PERSON_COLUMNS.items()
            for column in named.columns
            if not db.execute(
                f"select 1 from public.{table} where {column}=any(%s::uuid[]) limit 1",
                (people,),
            ).fetchone()
        }
    assert not empty | unmet


@pytest.mark.parametrize("name", [*NAMED, "creator", "nobody"])
def test_departure_leaves_the_same_rows_as_a_pass_over_every_business(
    world, name, monkeypatch
):
    person = world["people"][name]
    with psycopg.connect(shared.DSN) as db:
        before, marks = _rows(db), _marks(db, person)
        created = {
            space
            for (space,) in db.execute(
                "select id::text from public.spaces where created_by=%s", (person,)
            )
        }
        with _departed(db, person) as run:
            scoped = _comparable(db, run)
            kept = [json.dumps(row, sort_keys=True) for _, row in _rows(db)]
            held = retained_dependencies(db, person)
            left = _marks(db, person)
            naming = {table for table, row in _rows(db) if person in json.dumps(row)}
        assert created or not naming
        everywhere = [r[0] for r in db.execute("select id::text from public.spaces")]
        monkeypatch.setattr(
            departures, "businesses_naming", lambda *_: (set(), everywhere)
        )
        with _departed(db, person) as run:
            assert scoped == _comparable(db, run)
    assert set(held) == naming
    assert left == [mark for mark in marks if mark["space_id"] in created]
    untouched = {
        json.dumps(row, sort_keys=True)
        for table, row in before
        if person not in json.dumps(row) and table != "spaces"
    }
    assert untouched <= set(kept)


def test_access_given_by_the_departed_person_passes_to_the_current_owner(world):
    people, space = world["people"], world["handed_over"]
    with psycopg.connect(shared.DSN) as db, _departed(db, people["former_owner"]) as run:
        given = db.execute(
            "select g.issuer_id::text,g.historical_issuer_id=a.actor_id"
            " from public.business_client_grants g"
            " join argus_private.business_departure_aliases a"
            "  on a.space_id=g.space_id and a.deletion_run_id=%s"
            " where g.space_id=%s and g.grantee_id=%s",
            (run, space, people["successor"]),
        ).fetchall()
    assert given == [(people["successor"], True)]


def test_departure_locks_only_rows_that_name_the_person(world):
    person = world["people"]["removed_member"]
    named = (world["worked_in"], world["team"])
    with psycopg.connect(shared.DSN) as db, _departed(db, person):
        with psycopg.connect(shared.DSN) as other:
            for space in (world["neighbor"], world["handed_over"]):
                other.execute(
                    "select 1 from public.spaces where id=%s for update nowait", (space,)
                )
            for space in (*named, world["neighbor"], world["handed_over"]):
                scope = PostgresBusinessCustodyGraph._scope(
                    other, space, person, lock=False
                )
                for table, predicate in FAMILIES.items():
                    other.execute(
                        f"select 1 from public.{table} t where ({predicate})"
                        " and strpos(to_jsonb(t)::text,%(person)s)=0 for update nowait",
                        {**scope, "person": person},
                    )
            for space in named:
                with pytest.raises(LockNotAvailable), other.transaction():
                    other.execute(
                        "select 1 from public.spaces where id=%s for update nowait",
                        (space,),
                    )


def _empty_proofs():
    """An emptied proof table looks cheap to scan, until a move fills it."""

    with psycopg.connect(shared.DSN, autocommit=True) as db:
        db.execute("vacuum argus_private.business_custody_changes")


def _proof_reads(db):
    """How often this transaction scanned the proofs, looked one up and saved one."""

    return db.execute(
        "select seq_scan,idx_scan,n_tup_ins from pg_stat_xact_user_tables"
        " where relid='argus_private.business_custody_changes'::regclass"
    ).fetchone()


def test_a_departure_looks_up_each_proof_without_reading_the_others(world):
    _empty_proofs()
    person = world["people"]["accountant"]
    with psycopg.connect(shared.DSN) as db, _departed(db, person):
        scans, lookups, proofs = _proof_reads(db)
        [businesses] = db.execute(
            "select count(*) from argus_private.business_departure_aliases"
            " where departing_user_id=%s",
            (person,),
        ).fetchone()
    assert lookups >= proofs > businesses
    # Each Business's proofs are cleared together, before the commit.
    assert scans == businesses


def test_a_custody_move_looks_up_each_proof_without_reading_the_others(custody):
    move = graph._closed_args(custody)
    _empty_proofs()
    with psycopg.connect(shared.DSN) as db, db.transaction(force_rollback=True):
        PostgresBusinessCustodyGraph(OneConnection(db)).detach(**move)
        scans, lookups, proofs = _proof_reads(db)
    assert proofs > 1
    assert (scans, lookups > 1) == (1, True)


_SEEN = (
    "insert into public.business_receipt_document_read_states"
    "(space_id,person_id,draft_id,completion_cursor)"
    " select owner_space_id,%(person)s,id,repeat('b',64) from public.financial_import_events"
    " where owner_space_id=%(space)s order by id limit 1"
    " on conflict (space_id,person_id,draft_id) do update set seen_at=clock_timestamp()"
)
#: Work in flight in a Business as its member leaves: the lock it holds there,
#: as the app takes it, and then the row it writes about them.
_BUSINESS = "select 1 from public.spaces where id=%(space)s for "
_RECORD = (
    " from public.financial_import_events where owner_space_id=%(space)s"
    " and resolution#>>'{approval_receipt,actor_id}'=%(person)s"
)
IN_FLIGHT = {
    "a mark seen again": ("accountant", "worked_in", _BUSINESS + "share", _SEEN),
    "a first mark": ("uploader", "worked_in", _BUSINESS + "share", _SEEN),
    "a close notice": (
        "removed_member",
        "team",
        _BUSINESS + "update",
        "update public.business_close_mail_outbox set suppressed_at=clock_timestamp()"
        " where space_id=%(space)s and recipient_id=%(person)s",
    ),
    "a transfer notice": (
        "pending_target",
        "team",
        _BUSINESS + "update",
        "insert into public.business_transfer_mail_outbox"
        "(transfer_id,variant,recipient_id,owner_id,target_id,recipient_email,context)"
        " select id,'requested',target_id,owner_id,target_id,'persona@example.test','{}'"
        " from public.business_ownership_transfers"
        " where space_id=%(space)s and target_id=%(person)s",
    ),
}


def _write_once_waited_for(held, lock, write, params):
    """Hold the lock until another session waits for it, then write and commit."""

    with psycopg.connect(shared.DSN) as db:
        db.execute("set local lock_timeout='4s'")
        assert db.execute(lock, params).rowcount == 1
        held.set()
        deadline = time.monotonic() + 4
        while not db.execute(
            "select exists(select 1 from pg_locks where not granted"
            " and pg_backend_pid()=any(pg_blocking_pids(pid)))"
        ).fetchone()[0]:
            assert time.monotonic() < deadline, "the departure never waited"
            time.sleep(0.02)
        assert db.execute(write, params).rowcount == 1


@pytest.mark.parametrize("work", IN_FLIGHT)
def test_departure_waits_for_work_in_flight_and_leaves_none_of_it(world, work):
    name, business, lock, write = IN_FLIGHT[work]
    person = world["people"][name]
    params = {"space": world[business], "person": person}
    held = Event()
    with ThreadPoolExecutor(1) as executor, psycopg.connect(shared.DSN) as db:
        other = executor.submit(_write_once_waited_for, held, lock, write, params)
        assert held.wait(5)
        with _departed(db, person):
            other.result(5)
            left = _rows(db, (*READ_MARKS, *MAIL))
    assert not [table for table, row in left if person in json.dumps(row)]


def test_departure_keeps_what_a_colleague_writes_meanwhile(world):
    """The colleague holds only the record that the member approved."""

    person = world["people"]["accountant"]
    params = {"space": world["worked_in"], "person": person}
    held = Event()
    with ThreadPoolExecutor(1) as executor, psycopg.connect(shared.DSN) as db:
        other = executor.submit(
            _write_once_waited_for,
            held,
            "select 1" + _RECORD + " for update",
            "update public.financial_import_events"
            " set resolution=resolution||'{\"corrected\":true}'"
            " where id=(select id" + _RECORD + ")",
            params,
        )
        assert held.wait(5)
        with _departed(db, person):
            other.result(5)
            records = [row for _, row in _rows(db, ("financial_import_events",))]
    assert person not in json.dumps(records)
    assert [row["resolution"] for row in records if "corrected" in row["resolution"]]


@pytest.mark.parametrize("name", ["member", "removed_member"])
def test_the_final_check_still_reads_a_business_the_person_was_taken_out_of(world, name):
    """A name that arrives late inside a document. The departure leaves no other
    trace of the first person there than its alias."""

    person = world["people"][name]
    with psycopg.connect(shared.DSN) as db, _departed(db, person):
        assert retained_dependencies(db, person) == ()
        db.execute(
            "update public.financial_import_events set resolution=resolution||%s"
            " where owner_space_id=%s",
            (
                Jsonb({"approval_receipt": {"actor_id": person, "key": "accept"}}),
                world["worked_in"],
            ),
        )
        assert retained_dependencies(db, person) == ("financial_import_events",)


class Rows(list):
    def fetchall(self):
        return self


class Watched:
    """A connection that keeps what each statement returned."""

    def __init__(self, db):
        self.db, self.reads = db, []

    def execute(self, query, params=None):
        self.reads.append(Rows(self.db.execute(query, params).fetchall()))
        return self.reads[-1]


@pytest.mark.parametrize("custody", ["inline"], indirect=True)
def test_the_final_check_reads_only_rows_that_name_the_person(world):
    with psycopg.connect(shared.DSN) as db:
        nobody = Watched(db)
        assert retained_dependencies(nobody, world["people"]["nobody"]) == ()
        assert nobody.reads == [[]]
        for name in ("creator", "accountant", "removed_member"):
            person, watched = world["people"][name], Watched(db)
            assert retained_dependencies(watched, person)
            documents = [
                row[0]
                for read in watched.reads
                for row in read
                if isinstance(row[0], dict)
            ]
            assert documents
            assert all(person in json.dumps(row) for row in documents)
            assert not any("source_bytes" in row for row in documents)


# A column that names a person in a Business table, by its name or its key.
PERSON_NAME = re.compile(
    r"(^|_)(user|owner|actor|person|principal|grantee|issuer|recipient|target|custodian)_id$"
    r"|(^|_)by$"
)

#: Person columns the Auth delete settles through their own key: the row goes,
#: or it stays with the column empty.
SETTLED_BY_AUTH = {
    "argus_private.access_request_mail.recipient_user_id",
    "argus_private.business_invitation_commands.actor_id",
    "argus_private.business_invite_sends.personal_sender_id",
    "argus_private.business_report_view_commands.actor_id",
    "argus_private.business_saved_report_views.actor_id",
    "argus_private.business_workspace_commands.actor_id",
    "argus_private.document_read_turns.person_id",
    "argus_private.personal_invitation_cards.person_id",
    "argus_private.personal_invitations.sender_id",
    "public.business_bank_imports.imported_by",
    "public.business_bank_line_outcomes.created_by",
    "public.business_bank_line_outcomes.ended_by",
    "public.business_bank_suggestions.decided_by",
    "public.business_consent_acceptances.user_id",
    "public.business_dgii_export_lines.actor_id",
    "public.business_document_settlement_revisions.actor_id",
    "public.business_email_address_events.actor_id",
    "public.business_email_deliveries.principal_id",
    "public.business_email_routes.granted_by",
    "public.business_guide_dismissals.user_id",
    "public.business_notifications.recipient_user_id",
    "public.business_search_opens.user_id",
    "public.business_search_recents.user_id",
    "public.financial_document_extractions.read_person_id",
    "public.spaces.business_legal_name_confirmed_by",
    "public.whatsapp_inbound_messages.destination_owner_id",
}

SETTLED_ELSEWHERE = SETTLED_BY_AUTH | {
    # The run's own map, blanked once Auth no longer holds the person.
    "argus_private.business_custody_moves.departing_user_id",
    "argus_private.business_custody_reservations.custodian_id",
    "argus_private.business_custody_reservations.deleted_actor_id",
    "argus_private.business_departure_aliases.actor_id",
    "argus_private.business_departure_aliases.departing_user_id",
    # The departure step deletes the person's own marks by their id.
    "public.business_receipt_document_read_states.person_id",
    "public.business_receipt_read_states.person_id",
    # Phone consents go with the person's own link.
    "public.business_whatsapp_ai_consents.consenting_actor_id",
    "public.business_whatsapp_ai_consents.issuer_id",
    "public.business_whatsapp_ai_consents.owner_id",
    "public.business_whatsapp_ai_consents.revoked_by",
    # A record, not a person.
    "public.business_bank_line_outcomes.target_id",
}


def _person_columns(db):
    """Every column that names a person in a table a Business holds."""

    columns = db.execute(
        "select n.nspname||'.'||c.relname,a.attname::text from pg_attribute a"
        " join pg_class c on c.oid=a.attrelid and c.relkind in ('r','p')"
        " join pg_namespace n on n.oid=c.relnamespace and n.nspname in ('public','argus_private')"
        " where a.attnum>0 and not a.attisdropped and a.atttypid='uuid'::regtype"
    ).fetchall()
    held = {
        table
        for table, column in columns
        if column in {"space_id", "owner_space_id", "business_id", "destination_space_id"}
        or table.split(".")[1].startswith("business_")
        or table.split(".")[1] in {*FAMILIES, *PERSON_COLUMNS}
        or table in {
            "argus_private.access_request_mail",
            "argus_private.document_read_turns",
            "argus_private.personal_invitation_cards",
            "argus_private.personal_invitations",
        }
    }
    to_person = {
        (key.table, column)
        for key in sweep(db)
        if key.referenced in {"auth.users", "public.profiles"}
        for column in key.columns
    }
    return {
        (table, column)
        for table, column in columns
        if table in held and (PERSON_NAME.search(column) or (table, column) in to_person)
    }


def _covered(db):
    """The declared columns and every column a foreign key ties to one of them."""

    covered = {
        (f"public.{table}", column)
        for table, named in PERSON_COLUMNS.items()
        for column in named.columns
    }
    pairs = [
        ((key.table, column), (key.referenced, target))
        for key in sweep(db)
        for column, target in zip(key.columns, key.referenced_columns, strict=True)
    ]
    while more := {column for column, target in pairs if target in covered} - covered:
        covered |= more
    return covered


def _undeclared(db):
    names = {f"{t}.{c}" for t, c in _person_columns(db) - _covered(db)}
    return names - SETTLED_ELSEWHERE


def test_every_person_column_leads_to_its_business():
    with psycopg.connect(shared.DSN) as db:
        assert not _undeclared(db), (
            "Declare each column in PERSON_COLUMNS (custody_graph.py), or list here"
            " what settles it when the person's account is deleted."
        )
        catalog = _person_columns(db)
        assert {
            (f"public.{table}", column)
            for table, named in PERSON_COLUMNS.items()
            for column in named.columns
        } <= catalog
        assert SETTLED_ELSEWHERE <= {f"{table}.{column}" for table, column in catalog}
        settled = {
            f"{key.table}.{column}"
            for key in sweep(db)
            if key.referenced == "auth.users" and key.on_delete in {"CASCADE", "SET NULL"}
            for column in key.columns
        }
        assert SETTLED_BY_AUTH <= settled


def test_a_new_person_column_is_reported():
    with psycopg.connect(shared.DSN) as db, db.transaction(force_rollback=True):
        db.execute(
            "create table public.business_example"
            "(space_id uuid,reviewer uuid references auth.users(id),reviewer_name text)"
        )
        db.execute("alter table public.business_turns add column approved_by uuid")
        assert _undeclared(db) == {
            "public.business_example.reviewer",
            "public.business_turns.approved_by",
        }


def test_the_final_check_reads_every_field_that_can_name_a_person():
    keys = {*PERSON_KEYS, "recorded_by", "source_path", "rebuilt_path"}
    with psycopg.connect(shared.DSN) as db:
        for table, read in _READ_COLUMNS.items():
            columns = db.execute(
                "select column_name,data_type from information_schema.columns"
                " where table_schema='public' and table_name=%s",
                (table,),
            ).fetchall()
            assert {
                name
                for name, kind in columns
                if (name in keys or kind in {"uuid", "json", "jsonb"})
                # The catalog test above proves these leave or clear at Auth deletion.
                and f"public.{table}.{name}" not in SETTLED_BY_AUTH
            } <= set(read)
            assert not {name for name, kind in columns if kind == "bytea"} & set(read)


def test_the_database_rewrites_the_same_fields_as_the_departure():
    """The guards compute each allowed row themselves, from their own two lists."""

    person, alias, custodian = (str(uuid4()) for _ in range(3))
    fields = {
        **dict.fromkeys([*PERSON_KEYS, "draft_id"], person),
        "display_name": "Ana",
        "issuer_display_name": "Ana",
    }
    documents = {
        "a field, at any depth": fields | {"nested": [fields, person]},
        "a key": {person: {"actor_id": person}, "actor_id": {person: "Ana"}},
        "inside a longer text": {"actor_id": f"web:{person}:key", "note": person + " "},
        "another letter case": {"actor_id": person.upper(), "list": [person.upper()]},
        "absent": {"actor_id": alias, "display_name": "Ana", "empty": [{}, [], None]},
    }
    with psycopg.connect(shared.DSN) as db:
        allowed = {
            shape: db.execute(
                "select argus_private.business_custody_identity_json(%s,%s,%s,%s)",
                (Jsonb(document), person, custodian, alias),
            ).fetchone()[0]
            for shape, document in documents.items()
        }
        authored = db.execute(
            "select kind from unnest(%s::text[]) kind"
            " where argus_private.business_source_author(kind||':'||%s||':key')=%s",
            ([*AUTHORED_SOURCES, "supporting", "attachment"], person, person),
        ).fetchall()
    heirs = {Heir.ALIAS: alias, Heir.CUSTODIAN: custodian}
    assert allowed == {
        shape: _identity(document, person, heirs) for shape, document in documents.items()
    }
    assert {shape for shape in documents if allowed[shape] != documents[shape]} == {
        "a field, at any depth",
        "a key",
    }
    assert allowed["a field, at any depth"]["nested"][0]["actor_id"] == alias
    assert {kind for (kind,) in authored} == set(AUTHORED_SOURCES)
