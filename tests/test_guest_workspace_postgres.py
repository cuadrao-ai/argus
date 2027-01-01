"""Anonymous identities retain no client access to private product rows."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()
pytestmark = pytest.mark.skipif(
    not DSN,
    reason="ARGUS_DISPOSABLE_DATABASE_URL is not configured",
)
psycopg = pytest.importorskip("psycopg")


def _connect(*, autocommit: bool = True):
    return psycopg.connect(DSN, autocommit=autocommit)


def _seed_identity(
    connection,
    *,
    anonymous: bool,
    email: str | None = None,
) -> str:
    user_id = str(uuid.uuid4())
    verified_email = email if not anonymous else None
    if not anonymous and verified_email is None:
        verified_email = f"registered-{user_id[:8]}@example.com"
    with connection.cursor() as cursor:
        cursor.execute(
            "insert into auth.users (id, email, is_anonymous) values (%s, %s, %s)",
            (user_id, verified_email, anonymous),
        )
        cursor.execute(
            "insert into public.profiles (id, email) values (%s, %s)",
            (user_id, verified_email),
        )
    return user_id


def _assert_table_read_denied(
    connection,
    *,
    table: str,
    user_id: str,
    is_anonymous: bool,
) -> None:
    denied_tables = {
        "feedback",
        "usage_counters",
    }
    assert table in denied_tables
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with connection.transaction():
            with connection.cursor() as cursor:
                cursor.execute("set local role authenticated")
                cursor.execute(
                    "select set_config('request.jwt.claims', %s, true)",
                    (
                        json.dumps(
                            {
                                "sub": user_id,
                                "role": "authenticated",
                                "is_anonymous": is_anonymous,
                            }
                        ),
                    ),
                )
                cursor.execute(f"select id::text from public.{table}")


def test_guest_profile_is_nullable_only_without_a_fake_email() -> None:
    with _connect() as connection:
        guest_id = _seed_identity(connection, anonymous=True)
        with connection.cursor() as cursor:
            cursor.execute(
                "select email from public.profiles where id = %s",
                (guest_id,),
            )
            assert cursor.fetchone()[0] is None

        fake_id = str(uuid.uuid4())
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into auth.users (id, email, is_anonymous)"
                " values (%s, null, true)",
                (fake_id,),
            )
        with pytest.raises(psycopg.errors.CheckViolation):
            with connection.cursor() as cursor:
                cursor.execute(
                    "insert into public.profiles (id, email)"
                    " values (%s, 'guest@placeholder.invalid')",
                    (fake_id,),
                )
        with connection.cursor() as cursor:
            cursor.execute(
                "delete from auth.users where id = any(%s::uuid[])",
                ([guest_id, fake_id],),
            )


def test_anonymous_account_cannot_read_private_product_rows() -> None:
    with _connect() as connection:
        guest_id = _seed_identity(connection, anonymous=True)
        created_at = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=8)
        with connection.cursor() as cursor:
            cursor.execute(
                "insert into public.feedback (user_id, type, message)"
                " values (%s, 'general', 'private feedback')",
                (guest_id,),
            )
            cursor.execute(
                "insert into public.usage_counters"
                " (user_id, resource, period, period_start, period_end,"
                "  used_count, limit_count)"
                " values (%s, 'chat_messages', 'guest_session', %s, %s, 1, 10)",
                (guest_id, created_at, created_at + timedelta(days=7)),
            )
        for table in (
            "feedback",
            "usage_counters",
        ):
            _assert_table_read_denied(
                connection,
                table=table,
                user_id=guest_id,
                is_anonymous=True,
            )

        with connection.cursor() as cursor:
            cursor.execute("delete from auth.users where id = %s", (guest_id,))
