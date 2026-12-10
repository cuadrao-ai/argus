"""Cleanup for saved sender rules."""

from __future__ import annotations

from psycopg_pool import ConnectionPool

_TABLE = "public.financial_source_gmail_senders"


class PostgresSenderRepository:
    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def delete(self, *, connection_id: str) -> None:
        with self._pool.connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"delete from {_TABLE} where connection_id = %s::uuid",
                    (connection_id,),
                )
