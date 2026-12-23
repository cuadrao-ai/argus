"""Temporary: shows that the sender access tests depend on the shared rule. Removed before review."""

from __future__ import annotations

import pytest
from argus.domain.business import authority
from argus.domain.ingestion.whatsapp import held, store_postgres

from tests import test_whatsapp_routing_rule_postgres as routing
from tests import test_whatsapp_sender_access_postgres as access
from tests.account_closure_support import (
    CLOSURES,
    close_account,
    closed_account,
    open_account,
)

actions, users, webhook = access.actions, access.users, access.webhook
sender, _route = routing.sender, routing._route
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


@pytest.mark.asyncio
async def test_the_waiting_file_tests_depend_on_the_rule(sender, monkeypatch) -> None:  # noqa: ANN001
    from workflows.held_recheck import HeldRecheck

    monkeypatch.setattr(held, "account_open_sql", lambda person: "true")
    message = await sender.send(buyer_rnc=sender.rnc(sender.first))
    close_account(sender.person, "banned")
    assert await sender.read(message) == "document_reading_not_allowed"
    worker = HeldRecheck(sender.world.documents)
    assert worker.run()["senders"] == 1
    open_account(sender.person, "banned")
    assert worker.run()["senders"] == 0
    assert sender.place(message) == "no_eligible_business"
