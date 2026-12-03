"""The rows that say a person or a Business has a picture, in Postgres and in memory."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, Protocol

from psycopg_pool import ConnectionPool

from argus.domain.postgres_connection import BorrowedConnection
from argus.domain.profile_images.appearance import PersonChoice

Kind = Literal["person", "business"]

TABLES: dict[Kind, tuple[str, str]] = {
    "person": ("public.profile_photos", "user_id"),
    "business": ("public.business_logos", "space_id"),
}


@dataclass(frozen=True)
class StoredImage:
    sha256: str
    updated_at: datetime


class ProfileImageStore(Protocol):
    def person_choices(self, ids: Sequence[str]) -> dict[str, PersonChoice]: ...

    def get_many(self, kind: Kind, ids: Sequence[str]) -> dict[str, StoredImage]: ...

    def all_rows(self, kind: Kind) -> dict[str, StoredImage]:
        """Every subject of this kind that has a picture."""
        ...

    def save(self, kind: Kind, subject_id: str, sha256: str) -> StoredImage:
        """The subject's row, inserted or replaced."""
        ...

    def delete(self, kind: Kind, subject_id: str) -> bool: ...

    def locked(
        self, kind: Kind, subject_id: str
    ) -> AbstractContextManager[ProfileImageStore]:
        """A store that this block alone holds the subject through, on every
        server. What the block writes through it commits together when the
        block ends, and then the next holder goes on."""
        ...


class PostgresProfileImageStore:
    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def person_choices(self, ids: Sequence[str]) -> dict[str, PersonChoice]:
        if not ids:
            return {}
        with self._pool.connection() as connection:
            rows = connection.execute(
                "select id::text, appearance_kind, avatar_theme from public.profiles"
                " where id = any(%s::uuid[])",
                (list(ids),),
            ).fetchall()
        return {user_id: (kind, theme) for user_id, kind, theme in rows}

    def get_many(self, kind: Kind, ids: Sequence[str]) -> dict[str, StoredImage]:
        if not ids:
            return {}
        table, key = TABLES[kind]
        with self._pool.connection() as connection:
            rows = connection.execute(
                f"select {key}::text, sha256, updated_at from {table}"
                f" where {key} = any(%s::uuid[])",
                (list(ids),),
            ).fetchall()
        return {row[0]: StoredImage(row[1], row[2]) for row in rows}

    def all_rows(self, kind: Kind) -> dict[str, StoredImage]:
        table, key = TABLES[kind]
        with self._pool.connection() as connection:
            rows = connection.execute(
                f"select {key}::text, sha256, updated_at from {table}"
            ).fetchall()
        return {row[0]: StoredImage(row[1], row[2]) for row in rows}

    def save(self, kind: Kind, subject_id: str, sha256: str) -> StoredImage:
        table, key = TABLES[kind]
        with self._pool.connection() as connection:
            row = connection.execute(
                f"insert into {table} ({key}, sha256) values (%s, %s)"
                f" on conflict ({key}) do update"
                " set sha256 = excluded.sha256, updated_at = now()"
                " returning sha256, updated_at",
                (subject_id, sha256),
            ).fetchone()
            if kind == "person":
                connection.execute(
                    "update public.profiles set appearance_kind = 'photo' where id = %s",
                    (subject_id,),
                )
        return StoredImage(row[0], row[1])

    def delete(self, kind: Kind, subject_id: str) -> bool:
        table, key = TABLES[kind]
        with self._pool.connection() as connection:
            row = connection.execute(
                f"delete from {table} where {key} = %s returning 1", (subject_id,)
            ).fetchone()
            if kind == "person":
                connection.execute(
                    "update public.profiles set appearance_kind = 'color' where id = %s",
                    (subject_id,),
                )
        return row is not None

    @contextmanager
    def locked(self, kind: Kind, subject_id: str) -> Iterator[ProfileImageStore]:
        # Inside a caller's transaction this is a savepoint, and the lock
        # stays until that transaction ends.
        with self._pool.connection() as connection, connection.transaction():
            connection.execute(
                "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"profile_image:{kind}:{subject_id}",),
            )
            yield PostgresProfileImageStore(BorrowedConnection(connection))


class InMemoryProfileImageStore:
    def __init__(
        self,
        read_choices: Callable[[Sequence[str]], dict[str, PersonChoice]] | None = None,
    ) -> None:
        self._read_choices = read_choices
        self._rows: dict[tuple[Kind, str], StoredImage] = {}
        self._lock = threading.Lock()
        self._writing = threading.RLock()

    def person_choices(self, ids: Sequence[str]) -> dict[str, PersonChoice]:
        return self._read_choices(ids) if self._read_choices is not None else {}

    def get_many(self, kind: Kind, ids: Sequence[str]) -> dict[str, StoredImage]:
        with self._lock:
            return {
                subject_id: self._rows[(kind, subject_id)]
                for subject_id in ids
                if (kind, subject_id) in self._rows
            }

    def all_rows(self, kind: Kind) -> dict[str, StoredImage]:
        with self._lock:
            return {
                subject_id: row
                for (row_kind, subject_id), row in self._rows.items()
                if row_kind == kind
            }

    def save(self, kind: Kind, subject_id: str, sha256: str) -> StoredImage:
        with self._lock:
            row = StoredImage(sha256, datetime.now(timezone.utc))
            self._rows[(kind, subject_id)] = row
            return row

    def delete(self, kind: Kind, subject_id: str) -> bool:
        with self._lock:
            return self._rows.pop((kind, subject_id), None) is not None

    @contextmanager
    def locked(self, kind: Kind, subject_id: str) -> Iterator[ProfileImageStore]:
        # One process holds every row, so one lock in it is every server's.
        with self._writing:
            yield self
