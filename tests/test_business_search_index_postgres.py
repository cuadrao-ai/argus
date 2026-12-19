"""Over HTTP on the real app, Auth and Postgres: after each write a person or
a worker makes, the Business search index equals its projection, and a query
read from the index opens the records the grouped HTTP search presents. Typed
note text never enters it, a note on a record does, and no client role reads it."""

from __future__ import annotations

import threading
import time
from uuid import uuid4

import psycopg
import pytest
from argus.api.business_search_groups import GROUP_ROWS
from argus.domain.business import search_index
from argus.domain.business.search import parse
from psycopg import errors, sql

from tests import test_financial_accounts_postgres as shared
from tests.test_business_document_type_postgres import (  # noqa: F401
    API,
    CLIENT_RNC,
    PURCHASE_606,
    SALE_607,
    SUPPLIER_RNC,
    _account,
    _approve,
    _capture,
    _dossier,
    _facts,
    _headers,
    _own_rnc,
    _review,
    _upload,
    pytestmark,
    web,
)
from tests.test_business_search_groups_postgres import _groups

RECORDS = ("expenses", "ventas", "documents")
QUERIES = (
    "B0100000001",
    "b01-0000-0001",
    "199-99002-1",
    CLIENT_RNC,
    "1180",
    "1,180.00",
    "RD$1,180.00",
    "US$1,180.00",
    "2360",
    "1180.01",
    "práctica cliente",
    "PRACTICA",
    "documento.png",
    "documento",
    "expense",
    "nada-de-esto",
)


def _find(world, q: str, limit: int = 20) -> dict[str, search_index.Group]:  # noqa: ANN001
    with psycopg.connect(shared.DSN) as db:
        return search_index.find(db, world.alice.space_id, parse(q), limit=limit)


def _opened(found: dict[str, search_index.Group]) -> set[str]:
    return {hit.record_id for kind in RECORDS for hit in found[kind].rows}


def _opened_through_api(world, q: str) -> set[str]:  # noqa: ANN001
    """The records the grouped API opens, by activity or document id."""
    return {
        row["expense_id"] or row["id"]
        for kind, group in _groups(world, q).items()
        if kind in RECORDS
        for row in group["rows"]
    }


def _current(world, *queries: str) -> None:  # noqa: ANN001
    """The index holds what its owners hold now, for every Business, and it
    opens the records the grouped HTTP search presents."""

    with psycopg.connect(shared.DSN) as db:
        assert search_index.drift(db) == 0
    for q in (*QUERIES, *queries):
        found = _find(world, q, limit=GROUP_ROWS)
        opened = {
            hit.expense_id or hit.record_id
            for kind in RECORDS
            for hit in found[kind].rows
        }
        assert opened == _opened_through_api(world, q), q


def test_each_write_leaves_the_index_equal_to_its_owners(web) -> None:  # noqa: ANN001, F811
    _own_rnc(web)
    account = _account(web)
    _current(web)
    assert [hit.record_id for hit in _find(web, "caja")["accounts"].rows] == [account]

    receipt = _upload(web, SUPPLIER_RNC)
    bought = receipt["draft_id"]
    _current(web)
    [pending] = _find(web, "B0100000001")["documents"].rows
    assert (pending.record_id, pending.draft_id, pending.expense_id) == (
        receipt["id"],
        bought,
        None,
    )

    reviewed = _review(
        web,
        bought,
        {
            "facts": _facts("expense", "1180.00", "2026-09-03", account),
            "dgii": PURCHASE_606,
        },
    )
    assert reviewed.status_code == 200, reviewed.text
    _current(web)

    noted = web.client.put(
        f"{API}/business/drafts/{bought}/current-note",
        headers=_headers(web),
        json={
            "expected_version": _dossier(web, bought)["version"],
            "note": "Pagado con la tarjeta de Ramón",
        },
    )
    assert noted.status_code == 200, noted.text
    _current(web)
    [by_note] = _find(web, "ramon tarjeta")["documents"].rows
    assert (by_note.record_id, by_note.note_only) == (receipt["id"], True)
    [by_name] = _find(web, "práctica cliente")["documents"].rows
    assert by_name.note_only is False

    _approve(web, bought, "record_expense")
    _current(web)
    found = _find(web, "B0100000001")
    [expense] = found["expenses"].rows
    assert (expense.draft_id, expense.receipt_id) == (bought, receipt["id"])
    # The record opens its document, so the document is no second hit.
    assert (found["expenses"].total, found["documents"].total) == (1, 0)
    assert _opened(_find(web, "ramon")) == {expense.record_id}

    sale = _upload(web, CLIENT_RNC, "venta", occurred_on="2026-09-16", total="2360.00")
    sold = sale["draft_id"]
    reviewed = _review(
        web,
        sold,
        {"facts": _facts("income", "2360.00", "2026-09-16", account), "dgii": SALE_607},
    )
    assert reviewed.status_code == 200, reviewed.text
    _approve(web, sold, "record_income")
    _current(web)
    assert _find(web, "2,360.00")["ventas"].total == 1

    # An accepted record is edited, deleted and restored.
    edited = _review(
        web,
        bought,
        {"facts": {"counterparty": {"state": "known", "value": "Ferretería Ochoa"}}},
    )
    assert edited.status_code == 200, edited.text
    _current(web, "ferreteria ochoa")
    assert _opened(_find(web, "FERRETERIA")) == {expense.record_id}

    deleted = web.client.post(
        f"{API}/business/drafts/{bought}/delete", headers=_headers(web)
    )
    assert deleted.status_code == 200, deleted.text
    _current(web, "ferreteria ochoa")
    restored = web.client.post(
        f"{API}/business/drafts/{bought}/restore", headers=_headers(web)
    )
    assert restored.status_code == 200, restored.text
    _current(web, "ferreteria ochoa")
    assert _opened(_find(web, "FERRETERIA")) == {expense.record_id}


def test_typed_note_text_never_enters_the_index(web, typed_notes_on) -> None:  # noqa: ANN001, F811
    """A typed note is no document, so it has no row while it waits. Accepted,
    its record is found by its facts, never by the words that were typed."""

    _own_rnc(web)
    account = _account(web)
    captured = _capture(web, {"text": "Compré tornillos zafiro por 450"})
    assert captured.status_code == 200, captured.text
    draft = captured.json()["draft_id"]
    _current(web, "zafiro", "450")
    assert _opened(_find(web, "zafiro")) == set()
    assert _opened(_find(web, "tornillos")) == set()

    reviewed = _review(
        web,
        draft,
        {
            "facts": {
                **_facts("expense", "450.00", "2026-09-04", account),
                "counterparty": {"state": "known", "value": "Tornillería Duarte"},
            },
            "dgii": {
                **PURCHASE_606,
                "declaration": {**PURCHASE_606["declaration"], "goods_amount": "270.00"},
            },
        },
    )
    assert reviewed.status_code == 200, reviewed.text
    _approve(web, draft, "record_expense")
    _current(web, "zafiro", "450", "duarte")
    [record] = _find(web, "tornilleria duarte")["expenses"].rows
    assert (record.draft_id, record.receipt_id) == (draft, None)
    assert _opened(_find(web, "450")) == {record.record_id}
    assert _opened(_find(web, "zafiro")) == set()
    assert _opened(_find(web, "tornillos")) == set()
    with psycopg.connect(shared.DSN) as db:
        [stored] = db.execute(
            "select folded, note from public.business_search_index"
            " where space_id = %s and kind = 'expenses'",
            (web.alice.space_id,),
        ).fetchall()
    assert "zafiro" not in stored[0] and stored[1] is None


def test_no_client_role_reads_the_index_and_a_business_reads_only_its_own(
    web,  # noqa: ANN001, F811
) -> None:
    _account(web)
    assert _find(web, "caja")["accounts"].total == 1
    with psycopg.connect(shared.DSN) as db:
        other = uuid4()
        assert search_index.find(db, other, parse("caja"))["accounts"].total == 0
        secured, policies = db.execute(
            "select c.relrowsecurity,"
            " (select count(*) from pg_policies p where p.schemaname = 'public'"
            "  and p.tablename = c.relname)"
            " from pg_class c where c.oid = 'public.business_search_index'::regclass"
        ).fetchone()
        assert (secured, policies) == (True, 0)
        for role in ("anon", "authenticated"):
            for statement in (
                "select 1 from public.business_search_index limit 1",
                "delete from public.business_search_index",
                "select 1 from argus_private.business_search_projection limit 1",
            ):
                with pytest.raises(errors.InsufficientPrivilege), db.transaction():
                    db.execute(sql.SQL("set local role {}").format(sql.Identifier(role)))
                    db.execute(statement)


def test_a_rebuild_repairs_the_index_and_repeats_to_the_same_rows(
    web,  # noqa: ANN001, F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts.ops import render_operator_job as jobs
    from tests.test_apply_approved_migrations import POOLER, REF, SHA

    account = _account(web)
    _upload(web, SUPPLIER_RNC)
    space = web.alice.space_id
    with psycopg.connect(shared.DSN) as db:
        db.execute(
            "delete from public.business_search_index where kind = 'accounts'"
            " and record_id = %s",
            (account,),
        )
        db.execute(
            "update public.business_search_index set folded = 'otra cosa'"
            " where space_id = %s and kind = 'documents'",
            (space,),
        )
        db.commit()
        assert search_index.drift(db, [space]) == 3
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("RENDER_GIT_COMMIT", SHA)
    monkeypatch.setenv("SUPABASE_URL", f"https://{REF}.supabase.co")
    monkeypatch.setenv("DATABASE_URL", f"postgres://postgres.{REF}:synthetic@{POOLER}:5432/postgres")
    monkeypatch.setenv("CUADRAO_MIGRATION_SSL_ROOT_CERT_PEM", "synthetic CA")
    monkeypatch.setattr(jobs, "_open_job_db", lambda *_: psycopg.connect(shared.DSN, autocommit=True))
    arguments = ["--build-sha", SHA, "rebuild-business-search-index"]
    assert jobs.main([*arguments, "--check-only", "--space", space]) == 1
    assert jobs.main([*arguments, "--space", space]) == 1
    with psycopg.connect(shared.DSN) as db:
        assert search_index.drift(db, [space]) == 3
    assert jobs.main([*arguments, "--apply", "--space", space]) == 0
    with psycopg.connect(shared.DSN) as db:
        assert search_index.drift(db) == 0
        first = db.execute(
            "select * from public.business_search_index where space_id = %s"
            " order by kind, record_id",
            (space,),
        ).fetchall()
    assert jobs.main([*arguments, "--apply", "--all"]) == 0
    assert jobs.main([*arguments, "--check-only", "--all"]) == 0
    with psycopg.connect(shared.DSN) as db:
        again = db.execute(
            "select * from public.business_search_index where space_id = %s"
            " order by kind, record_id",
            (space,),
        ).fetchall()
    assert again == first and len(first) == 2


def test_a_refresh_that_fails_never_refuses_the_write(web) -> None:  # noqa: ANN001, F811
    account = _account(web)
    with psycopg.connect(shared.DSN) as db:
        db.execute("alter table public.business_search_index rename to moved_away")
        changed = db.execute(
            "update public.financial_accounts set nickname = 'Otra caja' where id = %s",
            (account,),
        )
        assert changed.rowcount == 1
        db.rollback()
        assert search_index.drift(db) == 0


_RECORD_OF = (
    "(select m.record_id from public.financial_activity_memberships m"
    " where m.activity_id = %(activity)s limit 1)"
)


@pytest.mark.parametrize(
    "change",
    [
        "update public.financial_record_revisions set amount_minor = amount_minor + 100"
        f" where record_id = {_RECORD_OF}",
        "update public.financial_record_revisions set as_of = as_of - interval '40 days'"
        f" where record_id = {_RECORD_OF}",
        "update public.financial_record_revisions"
        " set details = details || '{\"category_id\": \"otro-gasto\"}'"
        f" where record_id = {_RECORD_OF}",
        "with twin as (insert into public.financial_accounts"
        " select (jsonb_populate_record(a, jsonb_build_object("
        "'id', gen_random_uuid(), 'currency', 'USD'))).*"
        " from public.financial_accounts a where a.id = %(account)s returning id)"
        " update public.financial_records set account_id = (select id from twin)"
        f" where id = {_RECORD_OF}",
        "update public.financial_accounts set currency = 'USD' where id = %(account)s",
        "update public.financial_accounts set owner_space_id = null where id = %(account)s",
    ],
    ids=[
        "amount", "date", "details", "record-account",
        "account-currency", "account-owner",
    ],
)  # fmt: skip
def test_a_change_to_a_saved_record_s_money_reaches_the_index(web, change) -> None:  # noqa: ANN001, F811
    _own_rnc(web)
    account = _account(web)
    bought = _upload(web, SUPPLIER_RNC)["draft_id"]
    reviewed = _review(
        web,
        bought,
        {
            "facts": _facts("expense", "1180.00", "2026-09-03", account),
            "dgii": PURCHASE_606,
        },
    )
    assert reviewed.status_code == 200, reviewed.text
    _approve(web, bought, "record_expense")
    [expense] = _find(web, "B0100000001")["expenses"].rows

    with psycopg.connect(shared.DSN) as db:
        before = db.execute(
            "select * from public.business_search_index where kind = 'expenses'"
            " and record_id = %s",
            (expense.record_id,),
        ).fetchone()
        db.execute("set local session_replication_role = origin")
        changed = db.execute(change, {"activity": expense.record_id, "account": account})
        assert changed.rowcount == 1
        after = db.execute(
            "select * from argus_private.business_search_projection"
            " where kind = 'expenses' and record_id = %s",
            (expense.record_id,),
        ).fetchone()
        assert after != before, "the change must move a fact the index holds"
        assert search_index.drift(db) == 0
        db.rollback()


def test_two_writers_of_one_record_leave_the_index_equal_to_its_owners(web) -> None:  # noqa: ANN001, F811
    """The second writer waits for the first before it reads the record, so
    it never writes back what the first one changed."""

    _own_rnc(web)
    account = _account(web)
    bought = _upload(web, SUPPLIER_RNC)["draft_id"]
    reviewed = _review(
        web,
        bought,
        {
            "facts": _facts("expense", "1180.00", "2026-09-03", account),
            "dgii": PURCHASE_606,
        },
    )
    assert reviewed.status_code == 200, reviewed.text
    _approve(web, bought, "record_expense")
    [expense] = _find(web, "B0100000001")["expenses"].rows

    with (
        psycopg.connect(shared.DSN) as first,
        psycopg.connect(shared.DSN) as second,
        psycopg.connect(shared.DSN, autocommit=True) as watcher,
    ):
        amount = first.execute(
            "update public.financial_record_revisions set amount_minor = amount_minor + 100"
            f" where record_id = {_RECORD_OF}",
            {"activity": expense.record_id},
        )
        assert amount.rowcount == 1
        waiting = second.info.backend_pid

        def change_currency() -> None:
            second.execute(
                "update public.financial_accounts set currency = 'USD' where id = %s",
                (account,),
            )
            second.commit()

        writer = threading.Thread(target=change_currency)
        writer.start()
        deadline = time.monotonic() + 20
        while (
            time.monotonic() < deadline
            and not watcher.execute(
                "select 1 from pg_stat_activity where pid = %s and wait_event_type = 'Lock'",
                (waiting,),
            ).fetchone()
        ):
            time.sleep(0.05)
        first.commit()
        writer.join(timeout=20)
        assert not writer.is_alive()
        assert search_index.drift(watcher, [web.alice.space_id]) == 0


def test_every_column_the_projection_reads_fires_its_table_s_trigger() -> None:
    """A change to any column the projection reads must reach the index. A
    primary key is left out: it names the row, so a new key is a new row."""

    with psycopg.connect(shared.DSN) as db:
        unwatched = db.execute(
            """
            with reads as (
                select distinct d.refobjid as tbl, d.refobjsubid as col
                from pg_rewrite w
                join pg_depend d
                    on d.classid = 'pg_rewrite'::regclass and d.objid = w.oid
                where w.ev_class = 'argus_private.business_search_projection'::regclass
                    and d.refclassid = 'pg_class'::regclass
                    and d.refobjid <> w.ev_class and d.refobjsubid > 0
            )
            select r.tbl::regclass::text, a.attname::text
            from reads r
            join pg_attribute a on a.attrelid = r.tbl and a.attnum = r.col
            where not exists (
                select 1 from pg_index i
                where i.indrelid = r.tbl and i.indisprimary
                    and r.col = any(i.indkey::int2[])
            ) and not exists (
                select 1 from pg_trigger t
                where t.tgrelid = r.tbl and not t.tgisinternal
                    and t.tgname like 'business\\_search\\_%'
                    and t.tgtype & 16 > 0
                    and (t.tgattr = ''::int2vector or r.col = any(t.tgattr::int2[]))
            )
            order by 1, 2
            """
        ).fetchall()
    assert unwatched == []
