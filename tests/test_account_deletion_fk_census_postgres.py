"""Live census of the retained rows reached by an account delete."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

import psycopg
import pytest

from tests.account_deletion_census import PROTECTED_HISTORY, sweep, user_columns
from tests.account_deletion_fixtures import DSN
from tests.account_deletion_fixtures import lane as lane  # noqa: F401 - fixture
from tests.test_account_deletion_postgres import world  # noqa: F401
from tests.test_retired_research_objects_dropped_postgres import RETIRING_TABLES

pytestmark = pytest.mark.skipif(not DSN, reason="Disposable PostgreSQL required")


CENSUS_DOC = (
    Path(__file__).resolve().parents[1] / "docs/specs/lanes/account-deletion-fk-census.md"
)

REQUIRED_COLUMNS = {("public.financial_activity_memberships", "record_owner_id")}

# --------------------------------------------------------------------------- #
# Probe: delete A, lifting each blocker inside a rolled-back transaction.
# --------------------------------------------------------------------------- #


def _primary_keys(conn, table):  # noqa: ANN001
    return [
        r[0]
        for r in conn.execute(
            "select a.attname from pg_index i join pg_attribute a on a.attrelid=i.indrelid "
            "and a.attnum=any(i.indkey) where i.indrelid=%s::regclass and i.indisprimary "
            "order by array_position(i.indkey::int2[], a.attnum)",
            (table,),
        ).fetchall()
    ]


def _snapshot(conn, tables):  # noqa: ANN001
    result = {}
    for table, pk in tables.items():
        rows = {}
        for (row,) in conn.execute(f"select row_to_json(t)::jsonb from {table} t"):
            ident = (
                tuple(str(row[c]) for c in pk) if pk else json.dumps(row, sort_keys=True)
            )
            rows[ident] = row
        result[table] = rows
    return result


_FUNCTION = re.compile(r"function (?:\w+\.)?(\w+)\(")


def probe(conn, victim, keys):  # noqa: ANN001
    tables = {
        t: _primary_keys(conn, t)
        for t in {k.table for k in keys} | {k.referenced for k in keys}
        if not t.startswith("auth.")
    }
    by_name = {(k.table, k.name): k for k in keys}
    blockers, plain_error = [], None
    with conn.transaction(force_rollback=True):
        # Deferred keys would otherwise only fire at COMMIT, which never comes.
        conn.execute("set constraints all immediate")
        before = _snapshot(conn, tables)
        while True:
            try:
                with conn.transaction():
                    conn.execute("delete from auth.users where id=%s", (victim,))
                break
            except psycopg.errors.ForeignKeyViolation as error:
                diag = error.diag
                plain_error = plain_error or str(error).splitlines()[0]
                fk = by_name.get(
                    (f"{diag.schema_name}.{diag.table_name}", diag.constraint_name)
                )
                assert fk is not None, f"blocked by a key outside the sweep: {error}"
                blockers.append(("fk", fk))
                conn.execute(f'alter table {fk.table} drop constraint "{fk.name}"')
            except (
                psycopg.errors.CheckViolation,
                psycopg.errors.NotNullViolation,
            ) as error:
                # A SET NULL action can break a check or not-null rule on the
                # referencing row; a trigger can raise a check violation too.
                diag = error.diag
                plain_error = plain_error or str(error).splitlines()[0]
                if not diag.table_name or (
                    not diag.constraint_name and not diag.column_name
                ):
                    _lift_trigger(conn, error, blockers)
                    continue
                table = f"{diag.schema_name}.{diag.table_name}"
                cause = re.search(r'SET "(\w+)" = NULL', diag.context or "")
                if diag.constraint_name:
                    detail = pg_get_check(conn, table, diag.constraint_name)
                    blockers.append(
                        (
                            "check",
                            (
                                table,
                                diag.constraint_name,
                                detail,
                                cause and cause.group(1),
                            ),
                        )
                    )
                    conn.execute(
                        f'alter table {table} drop constraint "{diag.constraint_name}"'
                    )
                else:
                    blockers.append(
                        (
                            "not null",
                            (table, diag.column_name, "not null", diag.column_name),
                        )
                    )
                    conn.execute(
                        f'alter table {table} alter column "{diag.column_name}" drop not null'
                    )
            except psycopg.errors.RaiseException as error:
                plain_error = plain_error or str(error).splitlines()[0]
                _lift_trigger(conn, error, blockers)
        after = _snapshot(conn, tables)
    return plain_error, blockers, before, after


def pg_get_check(conn, table, name):  # noqa: ANN001
    return conn.execute(
        "select pg_get_constraintdef(oid) from pg_constraint where conrelid=%s::regclass and conname=%s",
        (table, name),
    ).fetchone()[0]


def _lift_trigger(conn, error, blockers):  # noqa: ANN001
    function = _FUNCTION.search(error.diag.context or "").group(1)
    triggers = conn.execute(
        "select t.tgrelid::regclass::text, t.tgname from pg_trigger t join pg_proc p "
        "on p.oid=t.tgfoid where p.proname=%s and not t.tgisinternal and t.tgenabled<>'D'",
        (function,),
    ).fetchall()
    assert triggers, error
    for table, name in triggers:
        blockers.append(("trigger", (table, name, function, str(error).splitlines()[0])))
        conn.execute(f'alter table {table} disable trigger "{name}"')


def _is_b_visible(row, markers):  # noqa: ANN001
    return any(str(v) in markers for v in row.values())


def outcomes(keys, before, after, markers, victim, own=frozenset()):  # noqa: ANN001
    removed = {
        t: {i: r for i, r in rows.items() if i not in after[t]}
        for t, rows in before.items()
    }
    changed = {
        t: {
            i: (r, after[t][i])
            for i, r in rows.items()
            if i in after[t] and after[t][i] != r
        }
        for t, rows in before.items()
    }
    removed["auth.users"] = {(victim,): {"id": victim}}
    per_key = {}
    for k in keys:
        gone = {
            tuple(str(r.get(c)) for c in k.referenced_columns)
            for r in removed.get(k.referenced, {}).values()
        }
        children = {
            i: r
            for i, r in before.get(k.table, {}).items()
            if tuple(str(r.get(c)) for c in k.columns) in gone
        }
        # Rows that point at one of A's rows even when that row was kept,
        # because a blocker held it or the probe never removed it.
        mine = {victim} | set(own)
        owned = {
            tuple(str(r.get(c)) for c in k.referenced_columns)
            for r in before.get(k.referenced, {}).values()
            if any(str(v) in mine for v in r.values())
        } | gone
        pinned = sum(
            1
            for r in before.get(k.table, {}).values()
            if tuple(str(r.get(c)) for c in k.columns) in owned
        )
        per_key[k] = dict(
            pinned=pinned,
            referencing=len(children),
            removed=sum(1 for i in children if i in removed[k.table]),
            nulled=sum(1 for i in children if i in changed[k.table]),
            survived=sum(
                1
                for i in children
                if i not in removed[k.table] and i not in changed[k.table]
            ),
            b_visible=sum(1 for r in children.values() if _is_b_visible(r, markers)),
        )
    per_table = {
        t: dict(
            removed=len(removed[t]),
            changed=len(changed[t]),
            b_visible_removed=sum(
                1 for r in removed[t].values() if _is_b_visible(r, markers)
            ),
            b_visible_changed=sum(
                1 for r, _ in changed[t].values() if _is_b_visible(r, markers)
            ),
            protected=t in PROTECTED_HISTORY,
        )
        for t in before
        if removed[t] or changed[t]
    }
    return per_key, per_table


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #


def _documented_rows():
    rows = set()
    for line in CENSUS_DOC.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 6 and cells[0].startswith("`") and cells[1].startswith("`"):
            table = cells[0].strip("`")
            referenced = cells[2].strip("`")
            rows.add(
                (
                    table if "." in table else "public." + table,
                    cells[1].strip("`").replace(" ", ""),
                    referenced if "." in referenced else "public." + referenced,
                    cells[3],
                    cells[4],
                    cells[5],
                )
            )
    return rows


def test_sweep_names_every_user_reference_and_the_census_document_matches_it():
    with psycopg.connect(DSN) as conn:
        keys = sweep(conn)
        columns = user_columns(conn, keys)
    assert keys, "the sweep found no foreign keys; are the migrations applied?"
    found = {(c.table, c.column): c for c in columns}
    missing = REQUIRED_COLUMNS - set(found)
    assert not missing, f"required user columns missing from the sweep: {missing}"
    for required in REQUIRED_COLUMNS:
        assert found[required].covered_by, f"{required} has no foreign key"
    in_db = {k.key for k in keys}
    documented = {
        row for row in _documented_rows()
        if row[0] not in RETIRING_TABLES and row[2] not in RETIRING_TABLES
    }
    stale = documented - in_db
    new = in_db - documented
    assert not stale and not new, (
        "docs/specs/lanes/account-deletion-fk-census.md is out of date with the "
        "schema. Run `python -m tests.account_deletion_census` against a migrated "
        "database and add or fix these rows, with a Lane 6 action for each.\n"
        f"Not in the schema any more: {sorted(stale)}\nNot in the census yet: {sorted(new)}"
    )
    unkeyed = {(c.table, c.column) for c in columns if not c.covered_by}
    documented_text = CENSUS_DOC.read_text(encoding="utf-8")
    for table, column in unkeyed:
        assert (
            f"`{table.removeprefix('public.')}.{column}`" in documented_text
        ), f"{table}.{column} holds a user id with no foreign key and is not in the census"


def test_deleting_a_sharing_user_reports_every_blocker_and_cascade(lane, world):  # noqa: F811
    with psycopg.connect(DSN) as conn:
        keys = sweep(conn)
        plain_error, blockers, before, after = probe(conn, world["a"], keys)
        assert conn.execute(
            "select 1 from auth.users where id=%s", (world["a"],)
        ).fetchone()
        assert {k.name for k in sweep(conn)} == {k.name for k in keys}
    per_key, per_table = outcomes(keys, before, after, {world["b"]}, world["a"])
    assert plain_error is not None and blockers
    assert all(item.blocks for kind, item in blockers if kind == "fk")
    deferred = {
        item.name for kind, item in blockers if kind == "fk" and item.initially_deferred
    }
    assert "financial_activity_original_record_revision" in deferred
    triggers = {item[1] for kind, item in blockers if kind == "trigger"}
    assert "retain_foreign_activity" in triggers
    assert all(per_key[item]["referencing"] for kind, item in blockers if kind == "fk")
    assert any(per_key[item]["b_visible"] for kind, item in blockers if kind == "fk")
    assert any(value["removed"] or value["changed"] for value in per_table.values())


def test_deleting_an_anonymous_account_cascades_its_usage():
    guest = str(uuid.uuid4())
    with psycopg.connect(DSN) as conn, conn.transaction(force_rollback=True):
        conn.execute("insert into auth.users(id,is_anonymous) values(%s,true)", (guest,))
        conn.execute("insert into public.profiles(id) values(%s)", (guest,))
        conn.execute(
            "insert into public.usage_counters(user_id,resource,period,period_start,period_end,used_count,limit_count)"
            " values(%s,'chat_messages','guest_session',now(),now()+interval '1 day',2,10)",
            (guest,),
        )
        conn.execute("delete from auth.users where id=%s", (guest,))
        assert conn.execute(
            "select count(*) from public.usage_counters where user_id=%s", (guest,)
        ).fetchone() == (0,)
        assert conn.execute("select 1 from public.profiles where id=%s", (guest,)).fetchone() is None
