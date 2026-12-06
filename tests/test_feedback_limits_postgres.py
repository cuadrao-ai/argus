"""Real-Postgres proofs for the feedback allowances and the search type (#2744).

Skip-gated: set ``ARGUS_DISPOSABLE_DATABASE_URL`` plus
``ARGUS_LOCAL_SUPABASE_URL`` and ``ARGUS_LOCAL_SUPABASE_SERVICE_ROLE_KEY`` to a
throwaway local Supabase with every ``supabase/migrations`` file applied.
"""

from __future__ import annotations

import os
import uuid

import pytest
from argus.api.feedback_context import SearchFeedbackContext
from argus.api.routers.feedback import (
    ACCOUNT_DELETION_ALLOWANCE,
    FEEDBACK_ALLOWANCE,
    Allowance,
)
from argus.domain.supabase_gateway import QuotaExceededError
from faker import Faker

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()
LOCAL_URL = os.getenv("ARGUS_LOCAL_SUPABASE_URL", "").strip()
LOCAL_SERVICE_KEY = os.getenv("ARGUS_LOCAL_SUPABASE_SERVICE_ROLE_KEY", "").strip()

pytestmark = pytest.mark.skipif(
    not (DSN and LOCAL_URL and LOCAL_SERVICE_KEY),
    reason="disposable local Supabase is not configured",
)
psycopg = pytest.importorskip("psycopg")
fake = Faker("es")


def _connect():
    return psycopg.connect(DSN, autocommit=True)


@pytest.fixture
def user_id() -> str:
    person = str(uuid.uuid4())
    email = f"feedback-{person[:8]}@argus.local"
    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            "insert into auth.users (id, email) values (%s, %s)", (person, email)
        )
        cursor.execute(
            "insert into public.profiles (id, email) values (%s, %s)", (person, email)
        )
    return person


def _gateway():
    from argus.domain.supabase_gateway import SupabaseGateway

    from supabase import create_client

    return SupabaseGateway(client=create_client(LOCAL_URL, LOCAL_SERVICE_KEY))


def _spend(gateway, user: str, allowance: Allowance) -> None:  # noqa: ANN001
    gateway.check_and_increment_usage_limits(
        user_id=user, resource=allowance.resource, limits=list(allowance.limits)
    )


def test_feedback_and_the_deletion_fallback_spend_separate_allowances(
    user_id: str,
) -> None:
    gateway = _gateway()

    for _ in range(5):
        _spend(gateway, user_id, FEEDBACK_ALLOWANCE)
    with pytest.raises(QuotaExceededError, match=r"feedback \(hour\)"):
        _spend(gateway, user_id, FEEDBACK_ALLOWANCE)
    for _ in range(20):
        _spend(gateway, user_id, ACCOUNT_DELETION_ALLOWANCE)
    with pytest.raises(QuotaExceededError, match=r"account_deletion_requests \(hour\)"):
        _spend(gateway, user_id, ACCOUNT_DELETION_ALLOWANCE)

    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            "select resource, period, used_count, limit_count from public.usage_counters"
            " where user_id = %s",
            (user_id,),
        )
        rows = {
            (resource, period): (used, limit)
            for resource, period, used, limit in cursor.fetchall()
        }
    assert rows == {
        ("feedback", "day"): (5, 20),
        ("feedback", "hour"): (5, 5),
        ("account_deletion_requests", "day"): (20, 50),
        ("account_deletion_requests", "hour"): (20, 20),
    }


def test_search_feedback_is_saved_under_its_own_type(user_id: str) -> None:
    context = SearchFeedbackContext(
        business_id=uuid.uuid4(),
        query=fake.word(),
        scope="inbox",
        topic="missing",
        records=[{"kind": "receipts", "id": uuid.uuid4()}],
    ).model_dump(mode="json", exclude_none=True)

    _gateway().create_feedback(
        user_id=user_id, feedback_type="search", message=fake.sentence(), context=context
    )

    with _connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            "select type, context from public.feedback where user_id = %s", (user_id,)
        )
        assert cursor.fetchall() == [("search", context)]
