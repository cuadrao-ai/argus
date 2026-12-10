"""Existing sender rows remain isolated and erasable after setup is retired."""

import json
from datetime import datetime, timezone

import psycopg
import pytest
from argus.domain.ingestion.connections_postgres import PostgresConnectionRepository
from argus.domain.ingestion.gmail.senders_postgres import PostgresSenderRepository
from argus.domain.owner_scope import PERSONAL
from psycopg_pool import ConnectionPool

from tests import test_financial_accounts_postgres as shared

users = shared.users
pytestmark = pytest.mark.skipif(not shared.DSN, reason="disposable database required")


def test_clients_read_their_own_senders_and_never_write(users, faker):
    with ConnectionPool(shared.DSN, min_size=0, max_size=2) as pool:
        row = PostgresConnectionRepository(pool).create(
            user_id=users["owner"],
            scope=PERSONAL,
            source="gmail",
            external_ref=faker.uuid4(),
            label=None,
            now=datetime.now(timezone.utc),
        )
    with psycopg.connect(shared.DSN) as conn:
        for sender in ("one.example.test", "two.example.test"):
            conn.execute(
                "insert into public.financial_source_gmail_senders (connection_id, user_id, sender) values (%s,%s,%s)",
                (row.id, users["owner"], sender),
            )

    def as_user(cursor, user_id, anonymous=False):  # noqa: ANN001
        cursor.execute("set local role authenticated")
        cursor.execute(
            "select set_config('request.jwt.claims', %s, true)",
            (json.dumps({"sub": user_id, "role": "authenticated",
                         "is_anonymous": anonymous}),),
        )  # fmt: skip

    table = "public.financial_source_gmail_senders"
    with psycopg.connect(shared.DSN) as connection:
        for user, anonymous, expected in (
            (users["owner"], False, 2),
            (users["other"], False, 0),
            (users["owner"], True, 0),
        ):
            with connection.transaction(), connection.cursor() as cursor:
                as_user(cursor, user, anonymous)
                cursor.execute(
                    f"select count(*) from {table} where connection_id = %s", (row.id,)
                )
                assert cursor.fetchone()[0] == expected
        for statement in (
            f"insert into {table} (connection_id, user_id, sender) "
            f"values ('{row.id}', '{users['owner']}', 'evil.test')",
            f"update {table} set sender = 'evil.test'",
            f"delete from {table}",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with connection.transaction(), connection.cursor() as cursor:
                    as_user(cursor, users["owner"])
                    cursor.execute(statement)
        with pytest.raises(psycopg.errors.CheckViolation):
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    f"insert into {table} (connection_id, user_id, sender) "
                    "values (%s, %s, 'Has Space.test')",
                    (row.id, users["owner"]),
                )

    with ConnectionPool(shared.DSN, min_size=0, max_size=2) as pool:
        PostgresSenderRepository(pool).delete(connection_id=row.id)
        with pool.connection() as conn:
            assert conn.execute(
                "select count(*) from public.financial_source_gmail_senders where connection_id=%s",
                (row.id,),
            ).fetchone() == (0,)
