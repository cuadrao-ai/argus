"""Kept financial account read isolation."""

import json

import pytest

from tests.account_deletion_fixtures import DSN, account
from tests.account_deletion_fixtures import lane as lane

pytestmark = pytest.mark.skipif(not DSN, reason="Disposable PostgreSQL required")


def test_another_client_cannot_read_the_account(lane):  # noqa: F811
    _, records, (owner, member, _) = lane
    aid = account(records, owner)
    with records._pool.connection() as db, db.transaction(force_rollback=True):
        db.execute("set local role authenticated")
        db.execute(
            "select set_config('request.jwt.claims',%s,true)",
            (
                json.dumps(
                    {"sub": member, "role": "authenticated", "is_anonymous": False}
                ),
            ),
        )
        assert db.execute(
            "select count(*) from public.financial_accounts where id=%s", (aid,)
        ).fetchone() == (0,)
