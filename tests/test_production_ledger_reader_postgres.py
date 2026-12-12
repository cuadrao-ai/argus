"""Run the ledger privilege check against a fresh disposable PostgreSQL database."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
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


@pytest.fixture
def ledger_reader() -> (
    Iterator[tuple[psycopg.Connection, str, str, Callable[[], psycopg.Connection]]]
):
    suffix = uuid4().hex
    database = f"ledger_test_{suffix}"
    reader = f"ledger_reader_{suffix}"
    group = f"ledger_group_{suffix}"
    password = uuid4().hex

    def connect_reader() -> psycopg.Connection:
        return psycopg.connect(DSN, dbname=database, user=reader, password=password)

    with psycopg.connect(DSN, autocommit=True) as admin:
        admin.execute(
            sql.SQL("create database {} template template0").format(
                sql.Identifier(database)
            )
        )
        try:
            with psycopg.connect(DSN, dbname=database) as owner:
                owner.execute("create schema supabase_migrations")
                owner.execute(
                    "create table supabase_migrations.schema_migrations (version text)"
                )
                owner.execute("create schema extensions")
                owner.execute(
                    "create extension pg_stat_statements with schema extensions"
                )
                owner.execute("grant usage on schema extensions to public")
                owner.execute(
                    sql.SQL("create role {} login password {}").format(
                        sql.Identifier(reader), sql.Literal(password)
                    )
                )
                owner.execute(
                    sql.SQL(
                        "grant usage on schema supabase_migrations to {reader};"
                        "grant select on supabase_migrations.schema_migrations to {reader}"
                    ).format(reader=sql.Identifier(reader))
                )
                owner.commit()
                yield owner, reader, group, connect_reader
        finally:
            admin.execute(sql.SQL("drop database {}").format(sql.Identifier(database)))
            admin.execute(
                sql.SQL("drop role if exists {}, {}").format(
                    sql.Identifier(reader), sql.Identifier(group)
                )
            )


def test_ledger_reader_accepts_public_extension_view_select(
    ledger_reader: tuple[psycopg.Connection, str, str, Callable[[], psycopg.Connection]],
) -> None:
    _, _, _, connect_reader = ledger_reader
    with connect_reader() as connection, connection.cursor() as cursor:
        cursor.execute(
            "select current_user = session_user,"
            " has_table_privilege('extensions.pg_stat_statements', 'SELECT'),"
            " has_table_privilege('extensions.pg_stat_statements_info', 'SELECT')"
        )
        assert cursor.fetchone() == (True, True, True)
        _assert_ledger_reader_privileges(cursor)


# The installed views can belong to the extension owner, not the setup login.
# Use fixture-owned views at the same names for the extra-grant cases.
_OWNED_STATS_VIEWS = (
    "drop extension pg_stat_statements;"
    "create view extensions.pg_stat_statements as select 1 as query;"
    "create view extensions.pg_stat_statements_info as select 1 as dealloc;"
    "grant select on extensions.pg_stat_statements, extensions.pg_stat_statements_info to public;"
)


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
            "create role {group}; grant {group} to {reader}",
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
            _OWNED_STATS_VIEWS
            + "grant delete on extensions.pg_stat_statements to {reader}",
            "other object access",
            id="extension-view-write",
        ),
        pytest.param(
            _OWNED_STATS_VIEWS
            + "grant select on extensions.pg_stat_statements_info to {reader} with grant option",
            "other object access",
            id="extension-view-grant-option",
        ),
        pytest.param(
            _OWNED_STATS_VIEWS
            + "grant select (query) on extensions.pg_stat_statements to {reader} with grant option",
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
    ledger_reader: tuple[psycopg.Connection, str, str, Callable[[], psycopg.Connection]],
    grant: str,
    failed_checks: str,
) -> None:
    owner, reader, group, connect_reader = ledger_reader
    owner.execute(
        sql.SQL(grant).format(reader=sql.Identifier(reader), group=sql.Identifier(group))
    )
    owner.commit()
    with connect_reader() as connection, connection.cursor() as cursor:
        with pytest.raises(MigrationGateError) as error:
            _assert_ledger_reader_privileges(cursor)
    assert (
        str(error.value)
        == f"production ledger role is not proven least-privilege: {failed_checks}"
    )
