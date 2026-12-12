"""Clients cannot access retained device tokens; removal still erases them."""

import json
from datetime import datetime, timezone
from hashlib import sha256

import psycopg
import pytest
from argus.domain.ingestion.connections_postgres import PostgresConnectionRepository
from argus.domain.ingestion.shortcuts.store import (
    PostgresDeviceTokenStore,
    ShortcutsAdapter,
)
from argus.domain.owner_scope import PERSONAL
from psycopg_pool import ConnectionPool

from tests import test_financial_accounts_postgres as shared

users = shared.users
pytestmark = pytest.mark.skipif(not shared.DSN, reason="disposable database required")


@pytest.mark.parametrize("remove_parent", [False, True])
def test_clients_have_no_access_and_digests_follow_their_connection(
    users, faker, remove_parent
):
    now = datetime.now(timezone.utc)
    with ConnectionPool(shared.DSN, min_size=0, max_size=2) as pool:
        row = PostgresConnectionRepository(pool).create(
            user_id=users["owner"],
            source="shortcuts",
            external_ref=faker.uuid4(),
            label=None,
            now=now,
            scope=PERSONAL,
        )
    connection_id = row.id
    with psycopg.connect(shared.DSN) as connection:
        with connection.transaction():
            connection.execute(
                "insert into public.financial_shortcut_device_tokens (connection_id,user_id,token_sha256,created_at) values (%s,%s,%s,%s)",
                (
                    connection_id,
                    users["owner"],
                    sha256(faker.uuid4().encode()).digest(),
                    now,
                ),
            )
        for statement in (
            "select * from public.financial_shortcut_device_tokens",
            "delete from public.financial_shortcut_device_tokens",
            "update public.financial_shortcut_device_tokens set created_at = now()",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with connection.transaction(), connection.cursor() as cursor:
                    cursor.execute("set local role authenticated")
                    cursor.execute(
                        "select set_config('request.jwt.claims', %s, true)",
                        (json.dumps({"sub": users["owner"], "role": "authenticated"}),),
                    )
                    cursor.execute(statement)
        with connection.transaction(), connection.cursor() as cursor:
            if remove_parent:
                cursor.execute(
                    "delete from public.financial_source_connections where id=%s",
                    (connection_id,),
                )
            else:
                with ConnectionPool(shared.DSN, min_size=0, max_size=1) as pool:
                    ShortcutsAdapter(PostgresDeviceTokenStore(pool)).revoke(row, None)
            cursor.execute(
                "select count(*) from public.financial_shortcut_device_tokens where connection_id = %s",
                (connection_id,),
            )
            assert cursor.fetchone()[0] == 0
