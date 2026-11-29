"""Retention and access rules on the existing milestone table."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

import pytest

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not DSN,
    reason="ARGUS_DISPOSABLE_DATABASE_URL is not configured",
)

psycopg = pytest.importorskip("psycopg")

MILESTONE = "first_result_completed"


def _connect():
    return psycopg.connect(DSN, autocommit=True)


def _expiry(days: int = 30) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def _claim(cursor, subject_key: str, *, milestone: str = MILESTONE, expires_at=None):
    cursor.execute(
        "select public.claim_guest_funnel_milestone(%s, %s, %s)",
        (subject_key, milestone, expires_at or _expiry()),
    )
    return cursor.fetchone()[0]


def _row_count(cursor, subject_key: str, *, milestone: str = MILESTONE) -> int:
    cursor.execute(
        "select count(*) from public.guest_funnel_milestones"
        " where subject_key = %s and milestone = %s",
        (subject_key, milestone),
    )
    return int(cursor.fetchone()[0])


@pytest.fixture
def subject_key():
    key = f"visitor:{os.urandom(16).hex()}"
    yield key
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            "delete from public.guest_funnel_milestones where subject_key = %s",
            (key,),
        )


def test_the_purge_drops_only_expired_claims(subject_key: str) -> None:
    expired_subject = f"{subject_key}-expired"
    lapsed = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    with _connect() as connection, connection.cursor() as cursor:
        assert _claim(cursor, subject_key) is True
        assert _claim(cursor, expired_subject, expires_at=lapsed) is True

        cursor.execute("select public.purge_expired_guest_funnel_milestones(now())")
        assert int(cursor.fetchone()[0]) >= 1

        assert _row_count(cursor, expired_subject) == 0
        assert _row_count(cursor, subject_key) == 1


GUEST_ROLE_DENIED_STATEMENTS = {
    "select": "select * from public.guest_funnel_milestones",
    "insert": (
        "insert into public.guest_funnel_milestones"
        " (subject_key, milestone, expires_at)"
        " values ('visitor:probe', 'first_result_completed', now())"
    ),
    "delete": "delete from public.guest_funnel_milestones",
    "claim": (
        "select public.claim_guest_funnel_milestone("
        "'visitor:probe', 'first_result_completed', now())"
    ),
    "purge": "select public.purge_expired_guest_funnel_milestones(now())",
}


@pytest.mark.parametrize("role", ["anon", "authenticated"])
@pytest.mark.parametrize("statement", sorted(GUEST_ROLE_DENIED_STATEMENTS))
def test_guest_roles_cannot_reach_funnel_claims(role: str, statement: str) -> None:
    """The table holds visitor digests and the claim decides what the funnel
    counts, so only service_role may reach either.

    One transaction per statement: `set local role` is scoped to a transaction,
    and a rollback would silently restore the connection's own role.
    """
    with psycopg.connect(DSN) as connection, connection.cursor() as cursor:
        cursor.execute(f"set local role {role}")
        cursor.execute(
            "select set_config('request.jwt.claims', %s, true)",
            (
                json.dumps(
                    {
                        "sub": "00000000-0000-0000-0000-0000000004f1",
                        "role": role,
                        "is_anonymous": role == "authenticated",
                    }
                ),
            ),
        )
        cursor.execute("select current_user")
        assert cursor.fetchone()[0] == role

        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute(GUEST_ROLE_DENIED_STATEMENTS[statement])
