"""Real PostgreSQL: when account deletion hands a retained Business to its
custodian, every row of that Business stays in the search index. A source writes
the index again only when a value the projection reads from it changes."""

from __future__ import annotations

import re

import psycopg
import pytest
from argus.domain.business import search_index
from argus.domain.business.custody_graph import PostgresBusinessCustodyGraph

from tests import test_financial_accounts_postgres as shared
from tests.test_business_custody_graph_postgres import (  # noqa: F401
    _closed_args,
    actions,
    custody,
    prepared,
    users,
)

pytestmark = [shared.pytestmark, pytest.mark.owner_acts]


def _rows(db, space: str) -> set[tuple[str, str]]:  # noqa: ANN001
    return {
        (kind, str(record))
        for kind, record in db.execute(
            "select kind, record_id from public.business_search_index where space_id = %s",
            (space,),
        )
    }


def test_a_retained_business_keeps_its_rows_through_the_custody_move(custody) -> None:  # noqa: ANN001, F811
    w = custody
    with w["pool"].connection() as db:
        assert search_index.drift(db, [w["space"]]) == 0
        records = {row for row in _rows(db, w["space"]) if row[0] != "email_deliveries"}
    assert {kind for kind, _ in records} == {"accounts", "expenses"}

    assert PostgresBusinessCustodyGraph(w["pool"]).detach(**_closed_args(w)).moved

    with w["pool"].connection() as db:
        assert search_index.drift(db, [w["space"]]) == 0
        # The move removes the email, so its file is a document again.
        assert _rows(db, w["space"]) == records | {("documents", str(w["cid"]))}


TYPED = "source_key='web:'||gen_random_uuid()||':nota'"
#: Each value the projection reads from a source, as a change to it alone.
READ = {
    "space_id": ("space_id=gen_random_uuid()",),
    "connection_id": ("connection_id=gen_random_uuid()",),
    "kind": ("kind='message'",),
    "source_key": (
        "source_key='supporting:'||connection_id",
        "source_key='attachment:'||connection_id",
    ),
}


def test_the_projection_reads_no_more_of_a_source_than_its_trigger_compares() -> None:
    with psycopg.connect(shared.DSN) as db:
        columns = db.execute(
            """
            select distinct a.attname::text
            from pg_rewrite w
            join pg_depend d on d.classid = 'pg_rewrite'::regclass and d.objid = w.oid
            join pg_attribute a on a.attrelid = d.refobjid and a.attnum = d.refobjsubid
            where w.ev_class = 'argus_private.business_search_projection'::regclass
                and d.refobjid = 'public.business_sources'::regclass
            """
        ).fetchall()
        [view] = db.execute(
            "select pg_get_viewdef('argus_private.business_search_projection'::regclass)"
        ).fetchone()
    assert {name for (name,) in columns} == {"id", *READ}
    uses = re.findall(r"source_key(.{0,20})", view)
    assert {re.sub(r"\W+", " ", use).split()[0] for use in uses} == {
        "attachment",
        "supporting",
    }


@pytest.fixture
def linked(custody):  # noqa: ANN001, ANN201, F811
    """A record's file under a typed key, where its row takes any one change."""

    w = custody
    with w["pool"].connection() as db:
        db.execute(
            "alter table public.business_sources disable trigger business_source_immutable"
        )
        for table, constraint in (
            ("business_sources", "business_sources_space_id_fkey"),
            ("business_sources", "business_sources_connection_id_space_id_fkey"),
            # Ties a source's kind to whether it has a file.
            ("business_sources", "business_sources_check1"),
            ("business_draft_sources", "business_draft_sources_source_id_space_id_fkey"),
            ("business_questions", "business_questions_answer_source_id_space_id_fkey"),
        ):
            db.execute(f"alter table public.{table} drop constraint {constraint}")
        [source, activity] = db.execute(
            "update public.financial_import_events e set state='accepted',activity_id="
            " (select record_id from public.business_search_index"
            "  where space_id=%(space)s and kind='expenses' order by record_id limit 1)"
            " from public.business_draft_sources l join public.business_sources s"
            "  on s.id=l.source_id where l.draft_id=e.id and s.connection_id=%(cid)s"
            " returning s.id,e.activity_id",
            {"space": w["space"], "cid": w["cid"]},
        ).fetchone()
        db.execute(f"update public.business_sources set {TYPED} where id=%s", (source,))
        yield db, source, activity
        db.rollback()


def _refreshed(linked, change: str) -> bool:  # noqa: ANN001
    """Whether the change wrote over a mark left on the record's search row."""

    db, source, activity = linked
    db.execute(
        "update public.business_search_index set folded='marca'"
        " where kind='expenses' and record_id=%s",
        (activity,),
    )
    changed = db.execute(
        f"update public.business_sources set {change} where id=%s", (source,)
    )
    assert changed.rowcount == 1
    [folded] = db.execute(
        "select folded from public.business_search_index"
        " where kind='expenses' and record_id=%s",
        (activity,),
    ).fetchone()
    return folded != "marca"


@pytest.mark.parametrize("change", [c for changes in READ.values() for c in changes])
def test_a_change_to_a_value_the_projection_reads_refreshes_the_record(  # noqa: ANN001
    linked, change
) -> None:
    assert _refreshed(linked, change)


def test_another_author_in_a_source_key_leaves_the_record_alone(linked) -> None:  # noqa: ANN001
    assert not _refreshed(linked, TYPED)
