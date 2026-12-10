"""Revoke a retained device token on disconnect."""

from argus.domain.ingestion.connections import SourceConnection


class PostgresDeviceTokenStore:
    def __init__(self, pool) -> None:  # noqa: ANN001 - psycopg_pool.ConnectionPool
        self._pool = pool

    def delete(self, *, connection_id: str) -> None:
        with self._pool.connection() as conn:
            conn.execute(
                """delete from public.financial_shortcut_device_tokens
                where connection_id = %s::uuid""",
                (connection_id,),
            )


class ShortcutsAdapter:
    source = "shortcuts"

    def __init__(self, store: PostgresDeviceTokenStore | None) -> None:
        self._store = store

    def revoke(self, connection: SourceConnection, credential: str | None) -> None:
        if self._store is not None:
            self._store.delete(connection_id=connection.id)
