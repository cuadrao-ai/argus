"""Recent Business searches, kept per member and Business."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from threading import Lock
from typing import Protocol
from uuid import uuid4

from psycopg_pool import ConnectionPool

from argus.domain.financial_search import query_text

RECENTS = 10


@dataclass(frozen=True)
class Recent:
    id: str
    q: str
    searched_at: datetime


class SearchMemory(Protocol):
    def recents(self, space_id: str, user_id: str) -> list[Recent]: ...

    def remember(self, space_id: str, user_id: str, q: str) -> Recent: ...

    def forget(self, space_id: str, user_id: str, recent_id: str) -> bool: ...

    def forget_all(self, space_id: str, user_id: str) -> None: ...


class PostgresSearchMemory:
    def __init__(self, pool: ConnectionPool) -> None:
        self.pool = pool

    def recents(self, space_id: str, user_id: str) -> list[Recent]:
        with self.pool.connection() as connection:
            rows = connection.execute(
                "select id::text, query, searched_at from public.business_search_recents"
                " where space_id=%s and user_id=%s order by searched_at desc, id",
                (space_id, user_id),
            ).fetchall()
        return [Recent(*row) for row in rows]

    def remember(self, space_id: str, user_id: str, q: str) -> Recent:
        with self.pool.connection() as connection, connection.transaction():
            row = connection.execute(
                "insert into public.business_search_recents"
                " (space_id, user_id, query, query_key) values (%s, %s, %s, %s)"
                " on conflict (space_id, user_id, query_key) do update"
                " set query=excluded.query, searched_at=clock_timestamp()"
                " returning id::text, query, searched_at",
                (space_id, user_id, q, query_text(q)),
            ).fetchone()
            connection.execute(
                "delete from public.business_search_recents"
                " where space_id=%s and user_id=%s and id not in ("
                " select id from public.business_search_recents"
                " where space_id=%s and user_id=%s"
                " order by searched_at desc, id limit %s)",
                (space_id, user_id, space_id, user_id, RECENTS),
            )
        return Recent(*row)

    def forget(self, space_id: str, user_id: str, recent_id: str) -> bool:
        with self.pool.connection() as connection:
            deleted = connection.execute(
                "delete from public.business_search_recents"
                " where space_id=%s and user_id=%s and id=%s",
                (space_id, user_id, recent_id),
            )
        return deleted.rowcount == 1

    def forget_all(self, space_id: str, user_id: str) -> None:
        with self.pool.connection() as connection:
            connection.execute(
                "delete from public.business_search_recents"
                " where space_id=%s and user_id=%s",
                (space_id, user_id),
            )


class InMemorySearchMemory:
    def __init__(self) -> None:
        self._lock = Lock()
        self._recents: dict[tuple[str, str, str], Recent] = {}

    def recents(self, space_id: str, user_id: str) -> list[Recent]:
        with self._lock:
            mine = [
                recent
                for (space, user, _), recent in self._recents.items()
                if (space, user) == (space_id, user_id)
            ]
        return sorted(mine, key=lambda r: (-r.searched_at.timestamp(), r.id))

    def remember(self, space_id: str, user_id: str, q: str) -> Recent:
        now = datetime.now(timezone.utc)
        with self._lock:
            key = (space_id, user_id, query_text(q))
            current = self._recents.get(key)
            recent = (
                replace(current, q=q, searched_at=now)
                if current
                else Recent(str(uuid4()), q, now)
            )
            self._recents[key] = recent
            mine = sorted(
                (k for k in self._recents if k[:2] == (space_id, user_id)),
                key=lambda k: self._recents[k].searched_at,
                reverse=True,
            )
            for stale in mine[RECENTS:]:
                del self._recents[stale]
        return recent

    def forget(self, space_id: str, user_id: str, recent_id: str) -> bool:
        with self._lock:
            for key, recent in list(self._recents.items()):
                if key[:2] == (space_id, user_id) and recent.id == recent_id:
                    del self._recents[key]
                    return True
        return False

    def forget_all(self, space_id: str, user_id: str) -> None:
        with self._lock:
            for key in [k for k in self._recents if k[:2] == (space_id, user_id)]:
                del self._recents[key]
