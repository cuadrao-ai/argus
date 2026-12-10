"""Stored Household cleanup for account erasure, not a user-facing service."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

from psycopg_pool import ConnectionPool

from .repository import FinancialAccountLookup


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PostgresHouseholdRepository:
    def __init__(
        self,
        pool: ConnectionPool,
        accounts: FinancialAccountLookup,
        *,
        clock=_utcnow,  # noqa: ANN001
    ) -> None:
        self._pool = pool
        self._accounts = accounts
        self._clock = clock
        self._current_connection = ContextVar("household_connection", default=None)

    @contextmanager
    def connection(self):
        current = self._current_connection.get()
        if current is not None:
            yield current
            return
        with self._pool.connection() as connection:
            token = self._current_connection.set(connection)
            try:
                yield connection
            finally:
                self._current_connection.reset(token)

    def _close_locked(self, connection, *, household_id: str) -> None:  # noqa: ANN001
        now = self._clock()
        from .planning_retention import retain_membership
        from .planning_store import archive_owner

        for (member,) in connection.execute(
            "select user_id from public.household_members where household_id=%s and left_at is null order by user_id",
            (household_id,),
        ).fetchall():
            retain_membership(
                connection, household_id, str(member), now, self._accounts._repository
            )
        for (owner,) in connection.execute(
            "select distinct owner_user_id from public.household_plan_bindings where household_id=%s and departed_at is null and revoked_at is null order by owner_user_id",
            (household_id,),
        ).fetchall():
            archive_owner(
                connection, household_id, str(owner), now, self._accounts._repository
            )
        connection.execute(
            "update public.households set status = 'closed', closed_at = %s"
            " where id = %s and status = 'active'",
            (now, household_id),
        )
        connection.execute(
            "update public.household_members set left_at = %s"
            " where household_id = %s and left_at is null",
            (now, household_id),
        )
        connection.execute(
            "update public.household_invitations set revoked_at = %s"
            " where household_id = %s and revoked_at is null and accepted_at is null",
            (now, household_id),
        )
        connection.execute(
            "update public.household_account_grants set revoked_at = %s"
            " where household_id = %s and revoked_at is null",
            (now, household_id),
        )

    def _end_membership(
        self,
        connection,
        *,
        household_id: str,
        user_id: str,  # noqa: ANN001
    ) -> None:
        now = self._clock()
        from .planning_retention import retain_membership
        from .planning_store import archive_owner

        retain_membership(
            connection, household_id, user_id, now, self._accounts._repository
        )
        archive_owner(connection, household_id, user_id, now, self._accounts._repository)
        connection.execute(
            "update public.household_members set left_at = %s"
            " where household_id = %s and user_id = %s and left_at is null",
            (now, household_id, user_id),
        )
        connection.execute(
            "update public.household_account_grants set revoked_at = %s"
            " where household_id = %s and revoked_at is null and (owner_user_id = %s or recipient_membership_id in (select id from public.household_members where household_id=%s and user_id=%s))",
            (now, household_id, user_id, household_id, user_id),
        )
