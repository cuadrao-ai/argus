"""How a creator's move and a member's departure write many rows: in parts, all or none."""

from __future__ import annotations

from contextlib import contextmanager

import pytest
from argus.domain.business.custody_graph import (
    CASCADED,
    FAMILIES,
    ROWS_PER_STATEMENT,
    CustodyGraphError,
    PostgresBusinessCustodyGraph,
)
from psycopg import sql
from psycopg.errors import UniqueViolation

from tests import test_business_custody_graph_postgres as graph

users = graph.users
actions = graph.actions
prepared = graph.prepared
custody = graph.custody

pytestmark = graph.pytestmark

#: Either side of one full statement, and a third statement with one row.
ROW_COUNTS = (
    ROWS_PER_STATEMENT - 1,
    ROWS_PER_STATEMENT,
    ROWS_PER_STATEMENT + 1,
    2 * ROWS_PER_STATEMENT + 1,
)


def typed_notes(db, space, author, keys):
    """One typed note for each key, as the app stores them."""

    db.execute(
        "insert into public.business_sources"
        "(space_id,kind,channel,source_key,text_content,received_at)"
        " select %s,'message','web','capture:'||%s||':'||key,'Nota '||key,now()"
        " from unnest(%s::text[]) key",
        (space, author, list(map(str, keys))),
    )


def note_authors(db, space):
    return dict(
        db.execute(
            "select split_part(source_key,':',2),count(*) from public.business_sources"
            " where space_id=%s and source_key like 'capture:%%' group by 1",
            (space,),
        ).fetchall()
    )


def last_note(db, space, author):
    """The key of the note that a move writes last: it takes rows in stored order."""

    [key] = db.execute(
        "select split_part(source_key,':',3) from public.business_sources"
        " where space_id=%s and starts_with(source_key,%s) order by ctid desc limit 1",
        (space, f"capture:{author}:"),
    ).fetchone()
    return key


class NoteWrites:
    """A pool of one connection that counts the notes each statement wrote."""

    def __init__(self, db):
        self.db, self.counts = db, []

    @contextmanager
    def connection(self):
        yield self

    def transaction(self):
        return self.db.transaction()

    def execute(self, query, params=None):
        done = self.db.execute(query, params)
        if isinstance(query, sql.Composed) and query.as_string(self.db).startswith(
            'update public."business_sources"'
        ):
            self.counts.append(done.rowcount)
        return done


@pytest.mark.owner_acts
@pytest.mark.parametrize("count", ROW_COUNTS)
def test_the_move_writes_each_row_once_in_statements_of_limited_size(custody, count):
    w = custody
    with w["pool"].connection() as db:
        typed_notes(db, w["space"], w["old"], range(count))
    args = graph._closed_args(w)
    with w["pool"].connection() as db, db.transaction(force_rollback=True):
        writes = NoteWrites(db)
        assert PostgresBusinessCustodyGraph(writes).detach(**args).moved
        assert note_authors(db, w["space"]) == {
            args["reservation"].deleted_actor_id: count
        }
    assert sum(writes.counts) == count
    assert max(writes.counts) <= ROWS_PER_STATEMENT


@pytest.mark.owner_acts
def test_a_statement_that_fails_undoes_the_move_and_its_proofs(custody):
    w, count = custody, ROWS_PER_STATEMENT + 1
    with w["pool"].connection() as db:
        typed_notes(db, w["space"], w["old"], range(count))
        last = last_note(db, w["space"], w["old"])
    args = graph._closed_args(w)
    alias = args["reservation"].deleted_actor_id

    def stored():
        with w["pool"].connection() as db:
            scope = PostgresBusinessCustodyGraph._scope(
                db, w["space"], w["old"], lock=False
            )
            return {
                table: db.execute(
                    f"select xmin::text,to_jsonb(t) from public.{table} t where {predicate}"
                    " order by ctid",
                    scope,
                ).fetchall()
                for table, predicate in FAMILIES.items()
            }, db.execute(
                "select count(*) from argus_private.business_custody_changes"
                " where space_id=%s",
                (w["space"],),
            ).fetchone()

    writer = PostgresBusinessCustodyGraph(w["pool"])
    with w["pool"].connection() as db:
        # The last note would take a key that is already in use.
        typed_notes(db, w["space"], alias, [last])
    before = stored()
    with pytest.raises(UniqueViolation):
        writer.detach(**args)
    assert stored() == before
    assert before[1] == (0,)
    with w["pool"].connection() as db:
        db.execute("set local session_replication_role=replica")
        db.execute(
            "delete from public.business_sources where space_id=%s and source_key=%s",
            (w["space"], f"capture:{alias}:{last}"),
        )
    assert writer.detach(**args).moved
    with w["pool"].connection() as db:
        assert note_authors(db, w["space"]) == {alias: count}


@pytest.mark.owner_acts
def test_the_move_leaves_a_cascade_to_the_database(custody):
    w = custody
    with w["pool"].connection() as db:
        cascades = db.execute(
            "select distinct c.relname from pg_constraint k join pg_class c on c.oid=k.conrelid"
            " where k.contype='f' and k.confupdtype='c' and c.relname=any(%s)"
            " and c.relnamespace='public'::regnamespace",
            (list(FAMILIES),),
        ).fetchall()
    assert CASCADED == {table for (table,) in cascades}

    def readers(db):
        return db.execute(
            "select distinct r.user_id::text from public.conversation_read_states r"
            " join public.conversations c on c.id=r.conversation_id where c.owner_space_id=%s",
            (w["space"],),
        ).fetchall()

    args = graph._closed_args(w)
    with w["pool"].connection() as db:
        assert readers(db) == [(w["old"],)]
    assert PostgresBusinessCustodyGraph(w["pool"]).detach(**args).moved
    with w["pool"].connection() as db:
        assert readers(db) == [(args["reservation"].custodian_id,)]


@pytest.mark.owner_acts
def test_a_reversal_follows_its_record_to_the_custodian(custody):
    """The database derives who a reversal belongs to, so the move cannot write it."""

    w = custody
    with w["pool"].connection() as db:
        db.execute(
            "insert into public.financial_record_revisions"
            "(record_id,user_id,revision,amount_minor,as_of,as_of_zone,details)"
            " select record_id,user_id,2,25050,now(),'America/Santo_Domingo',"
            "  jsonb_build_object('reversal_of_activity_id',activity_id,'reversal_of_revision',1)"
            " from public.financial_activity_memberships where user_id=%s"
            " order by record_id limit 1",
            (w["old"],),
        )
    args = graph._closed_args(w)
    assert PostgresBusinessCustodyGraph(w["pool"]).detach(**args).moved
    with w["pool"].connection() as db:
        owners = db.execute(
            "select user_id::text,reversal_of_owner_id::text"
            " from public.financial_record_revisions"
            " where reversal_of_activity_id is not null and user_id=any(%s::uuid[])",
            ([w["old"], args["reservation"].custodian_id],),
        ).fetchall()
    assert owners == [(args["reservation"].custodian_id,) * 2]


@pytest.mark.owner_acts
def test_a_row_that_moved_after_it_was_read_stops_the_move(custody):
    w, count = custody, ROWS_PER_STATEMENT + 1
    with w["pool"].connection() as db:
        typed_notes(db, w["space"], w["old"], range(count))
    args = graph._closed_args(w)

    class WaitingNotesMove(NoteWrites):
        def execute(self, query, params=None):
            before = len(self.counts)
            done = super().execute(query, params)
            if (before, len(self.counts)) == (0, 1):
                self.db.execute("set local session_replication_role=replica")
                moved = self.db.execute(
                    "update public.business_sources set text_content=text_content"
                    " where space_id=%s and starts_with(source_key,%s)",
                    (w["space"], f"capture:{w['old']}:"),
                )
                assert moved.rowcount
                self.db.execute("set local session_replication_role=origin")
            return done

    with w["pool"].connection() as db, db.transaction(force_rollback=True):
        with pytest.raises(CustodyGraphError, match="business_custody_row_moved"):
            PostgresBusinessCustodyGraph(WaitingNotesMove(db)).detach(**args)
        assert note_authors(db, w["space"]) == {w["old"]: count}
