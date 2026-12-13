"""Plan or load the registry on the verified operator-job connection."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

import psycopg

from scripts.ops import dgii_rnc_import as registry

_COPY_CHUNK = 1 << 20
_COLUMNS = "rnc, name, trade_name, status, file_date, activity, start_date, regime"
_LOCK = 7_340_118_221_606


def refresh(
    connection: psycopg.Connection,
    csv_zip: Path,
    txt_zip: Path,
    *,
    apply: bool,
) -> None:
    config = registry._config_from_env()
    live = registry._sql_ident(config.live_table)
    load = registry._sql_ident(config.load_table)
    swap = registry._sql_ident(config.swap_function)
    minimum = registry._require_min_rows(config.min_rows)
    connection.execute("SET search_path TO pg_catalog")
    connection.execute("SET client_encoding TO UTF8")
    connection.execute(
        "SELECT set_config('statement_timeout', %s, false)",
        (registry._statement_timeout(config.statement_timeout),),
    )
    with _locked(connection), ExitStack() as spill:
        with connection.transaction():
            connection.execute("SET TRANSACTION READ ONLY")
            _check_schema(connection, live, load, swap)
            _check_headroom(_sizes(connection, live, load), config)
            result = spill.enter_context(
                registry.checked_registry(
                    csv_zip,
                    txt_zip,
                    config,
                    previous_names=lambda: _previous_names(connection, live),
                )
            )
        rows = registry._kept_count(result)
        if not apply:
            sys.stdout.write(
                f"check-only: would publish {rows} registry rows; nothing changed\n"
            )
            return
        if result.spill_path is None:
            raise registry.RncImportError("the registry copy file is absent")
        # Commit the truncate so stale storage is freed before copying, as the
        # headroom check assumes. The session lock also covers the later swap.
        connection.execute(f"TRUNCATE {load}")
        _copy(connection, load, Path(result.spill_path))
        with connection.transaction():
            row = connection.execute(f"SELECT {swap}(%s)", (minimum,)).fetchone()
            count = row[0] if row and isinstance(row[0], int) else 0
            registry.require_swap_count(count, config)
            if count != rows:
                raise registry.RncImportError(
                    "published row count differs from the input"
                )
        database_bytes, live_bytes, load_bytes = _sizes(connection, live, load)
        sys.stdout.write(
            f"swap_rows={count}\ndatabase_bytes_after={database_bytes}\n"
            f"relation_bytes {live}={live_bytes}\nrelation_bytes {load}={load_bytes}\n"
        )


@contextmanager
def _locked(connection: psycopg.Connection) -> Iterator[None]:
    if not connection.autocommit:
        raise registry.RncImportError("the registry needs an autocommit session")
    # Held until the operator connection closes, even if the apply fails.
    if connection.execute("SELECT pg_try_advisory_lock(%s)", (_LOCK,)).fetchone() != (
        True,
    ):
        raise registry.RncImportError("a registry refresh is already running")
    try:
        yield
    finally:
        if not connection.broken:
            connection.execute("SELECT pg_advisory_unlock(%s)", (_LOCK,))


def _check_schema(
    connection: psycopg.Connection, live: str, load: str, swap: str
) -> None:
    grants = connection.execute(
        "SELECT has_table_privilege(to_regclass(%s), 'SELECT'), "
        "has_table_privilege(to_regclass(%s), 'INSERT'), "
        "has_table_privilege(to_regclass(%s), 'TRUNCATE'), "
        "has_function_privilege(to_regprocedure(%s), 'EXECUTE')",
        (live, load, load, f"{swap}(integer)"),
    ).fetchone()
    if grants != (True, True, True, True):
        raise registry.RncImportError("the registry schema or loader grants are missing")
    # Check the same columns the loader will use without reading any rows.
    # Access to them is covered by the table-level checks above where needed.
    connection.execute(f"SELECT {_COLUMNS} FROM {live} LIMIT 0")
    # The COPY target requires INSERT, not SELECT, rights.
    exists = connection.execute(
        "SELECT count(*) FROM pg_attribute "
        "WHERE attrelid = to_regclass(%s) AND NOT attisdropped AND attname = ANY(%s)",
        (load, _COLUMNS.split(", ")),
    ).fetchone()
    if exists != (len(_COLUMNS.split(", ")),):
        raise registry.RncImportError("the registry copy columns are missing")


def _sizes(connection: psycopg.Connection, live: str, load: str) -> tuple[int, int, int]:
    row = connection.execute(
        "SELECT pg_database_size(current_database()), "
        "pg_total_relation_size(%s::regclass), pg_total_relation_size(%s::regclass)",
        (live, load),
    ).fetchone()
    assert row is not None
    return row


def _check_headroom(sizes: tuple[int, int, int], config: registry.LoadConfig) -> None:
    database, live, stale_load = sizes
    settled = database - stale_load
    peak = registry.require_load_headroom(settled, live, config)
    sys.stdout.write(
        f"database_bytes={database}\nlive_relation_bytes={live}\n"
        f"load_relation_bytes={stale_load}\nheadroom_bytes={peak - settled}\n"
        f"peak_bytes={peak}\n"
    )


def _previous_names(connection: psycopg.Connection, live: str) -> dict[str, str]:
    with connection.cursor("registry_previous_names") as cursor:
        cursor.execute(f"SELECT rnc, trade_name FROM {live} WHERE trade_name IS NOT NULL")
        return dict(cursor)


def _copy(connection: psycopg.Connection, table: str, payload: Path) -> None:
    with connection.cursor() as cursor, payload.open("rb") as source:
        with cursor.copy(f"COPY {table} ({_COLUMNS}) FROM STDIN") as copy:
            while chunk := source.read(_COPY_CHUNK):
                copy.write(chunk)
