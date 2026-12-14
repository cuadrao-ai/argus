"""Bind nested operations to the account deletion connection."""

from contextlib import contextmanager
from contextvars import ContextVar

from psycopg_pool import ConnectionPool


class DeletionConnections:
    def __init__(self, pool: ConnectionPool) -> None:
        self.pool = pool
        self._current_connection = ContextVar("deletion_connection", default=None)

    @contextmanager
    def connection(self):
        current = self._current_connection.get()
        if current is not None:
            yield current
            return
        with self.pool.connection() as connection:
            token = self._current_connection.set(connection)
            try:
                yield connection
            finally:
                self._current_connection.reset(token)
