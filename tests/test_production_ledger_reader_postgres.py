"""Run the ledger privilege check against a fresh disposable PostgreSQL database."""

from __future__ import annotations

import os
from collections.abc import Iterator
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from scripts.ops.production_migration_gate import (
    MigrationGateError,
    _assert_ledger_reader_privileges,
)

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()
pytestmark = pytest.mark.skipif(
    not DSN, reason="ARGUS_DISPOSABLE_DATABASE_URL is not configured"
)


@pytest.fixture(scope="module")
def ledger_database() -> Iterator[psycopg.Connection]:
    name = f"ledger_test_{uuid4().hex}"
    database = sql.Identifier(name)
    with psycopg.connect(DSN, autocommit=True) as admin:
        admin.execute(sql.SQL("create database {} template template0").format(database))
        try:
            with psycopg.connect(DSN, dbname=name) as connection:
                connection.execute("create schema supabase_migrations")
                connection.execute(
                    "create table supabase_migrations.schema_migrations (version text)"
                )
                connection.execute("create schema extensions")
                connection.execute(
                    "create extension pg_stat_statements with schema extensions"
                )
                connection.execute("grant usage on schema extensions to public")
                connection.commit()
                yield connection
        finally:
            admin.execute(sql.SQL("drop database {}").format(database))


@pytest.fixture
def ledger_reader(
    ledger_database: psycopg.Connection,
) -> Iterator[tuple[psycopg.Connection, str]]:
    name = f"ledger_reader_{uuid4().hex}"
    with ledger_database.transaction(force_rollback=True):
        ledger_database.execute(
            sql.SQL("create role {} login").format(sql.Identifier(name))
        )
        ledger_database.execute(
            sql.SQL(
                "grant usage on schema supabase_migrations to {reader};"
                "grant select on supabase_migrations.schema_migrations to {reader}"
            ).format(reader=sql.Identifier(name))
        )
        yield ledger_database, name


def _as_reader(cursor: psycopg.Cursor, name: str) -> None:
    cursor.execute(sql.SQL("set session authorization {}").format(sql.Identifier(name)))


def test_ledger_reader_accepts_public_extension_view_select(
    ledger_reader: tuple[psycopg.Connection, str],
) -> None:
    connection, reader = ledger_reader
    with connection.cursor() as cursor:
        _as_reader(cursor, reader)
        cursor.execute(
            "select current_user = session_user,"
            " has_table_privilege('extensions.pg_stat_statements', 'SELECT'),"
            " has_table_privilege('extensions.pg_stat_statements_info', 'SELECT')"
        )
        assert cursor.fetchone() == (True, True, True)
        _assert_ledger_reader_privileges(cursor)


@pytest.mark.parametrize(
    ("grant", "failed_checks"),
    [
        pytest.param(
            "alter role {reader} createdb; revoke usage on schema supabase_migrations from {reader}",
            "role attributes, ledger grant",
            id="role-attributes-and-missing-ledger-usage",
        ),
        pytest.param(
            "revoke select on supabase_migrations.schema_migrations from {reader}",
            "ledger grant",
            id="missing-ledger-select",
        ),
        pytest.param(
            "grant pg_read_all_stats to {reader}",
            "memberships",
            id="role-membership",
        ),
        pytest.param(
            "create table public.other_table (n int); grant select on public.other_table to {reader}",
            "other object access",
            id="other-table-select",
        ),
        pytest.param(
            "create view public.pg_stat_statements as select 1 as n;"
            "grant select on public.pg_stat_statements to {reader}",
            "other object access",
            id="same-view-name-outside-extensions",
        ),
        pytest.param(
            "drop extension pg_stat_statements;"
            "create table extensions.pg_stat_statements (n int);"
            "grant select on extensions.pg_stat_statements to {reader}",
            "other object access",
            id="same-name-table-in-extensions",
        ),
        pytest.param(
            "grant delete on extensions.pg_stat_statements to {reader}",
            "other object access",
            id="extension-view-write",
        ),
        pytest.param(
            "grant select on extensions.pg_stat_statements_info to {reader} with grant option",
            "other object access",
            id="extension-view-grant-option",
        ),
        pytest.param(
            "grant select (query) on extensions.pg_stat_statements to {reader} with grant option",
            "other object access",
            id="extension-view-column-grant-option",
        ),
        pytest.param(
            "grant create on schema public to {reader}",
            "other object access",
            id="schema-create",
        ),
        pytest.param(
            "create function public.owner_probe() returns int language sql security definer"
            " as 'select 1'; revoke execute on function public.owner_probe() from public;"
            "grant execute on function public.owner_probe() to {reader}",
            "other object access",
            id="owner-function-direct",
        ),
        pytest.param(
            "create function public.owner_probe() returns int language sql security definer"
            " as 'select 1'; grant execute on function public.owner_probe() to public",
            "other object access",
            id="owner-function-public",
        ),
    ],
)
def test_ledger_reader_names_failed_checks(
    ledger_reader: tuple[psycopg.Connection, str],
    grant: str,
    failed_checks: str,
) -> None:
    connection, reader = ledger_reader
    connection.execute(sql.SQL(grant).format(reader=sql.Identifier(reader)))
    with connection.cursor() as cursor:
        _as_reader(cursor, reader)
        with pytest.raises(MigrationGateError) as error:
            _assert_ledger_reader_privileges(cursor)
    assert (
        str(error.value)
        == f"production ledger role is not proven least-privilege: {failed_checks}"
    )
