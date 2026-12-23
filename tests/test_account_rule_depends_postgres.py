"""Temporary: shows that the sender access tests depend on the shared rule. Removed before review."""

from __future__ import annotations

import pytest
from argus.domain.business import authority
from argus.domain.ingestion.whatsapp import store_postgres

from tests import test_whatsapp_sender_access_postgres as access
from tests.account_closure_support import CLOSURES, closed_account

actions, users, webhook = access.actions, access.users, access.webhook
reads_finish_inside_the_request = access.reads_finish_inside_the_request
pytestmark = access.pytestmark


@pytest.mark.asyncio
@pytest.mark.parametrize("fact", CLOSURES)
async def test_the_access_tests_depend_on_the_rule(webhook, monkeypatch, fact) -> None:  # noqa: ANN001
    monkeypatch.setattr(store_postgres, "WORKING_LINK", "l.status='active'")
    monkeypatch.setattr(authority, "account_open_sql", lambda person: f"{person}::uuid is not null")
    with closed_account(webhook.owner, fact):
        await access._send(webhook, "wamid.WITHOUT-RULE")
    record = access._record(webhook, "wamid.WITHOUT-RULE")
    print(fact, record.status, record.error_code)
    assert record.status == "captured"
