"""An invoice sent by the real client to a service that answers in its real shapes."""

from __future__ import annotations

from datetime import timedelta

import pytest
from argus.domain.business.invoicing import issue_service
from argus.domain.business.invoicing.provider_client import FiscalProvider

from tests import invoice_issuance_support as support
from tests import test_financial_accounts_postgres as shared
from tests.fiscal_wire_support import FiscalWire
from tests.invoice_issuance_support import invoice_draft, large_draft

desk = support.desk
traces = support.traces
users = shared.users
pytestmark = [
    pytest.mark.skipif(not shared.DSN, reason="Disposable database required"),
    pytest.mark.asyncio,
]


async def issued(desk, wire, draft=None):
    saved = desk.save(draft)
    service = desk.service(FiscalProvider(wire))
    await service.issue(desk.owner, None, saved.id, desk.reviewed(saved))
    return saved, desk.latest(saved)


async def read_again(desk, wire, saved):
    await desk.service(FiscalProvider(wire)).reconcile(desk.owner, None, saved.id)
    return desk.latest(saved)


def private(desk, wire) -> list[str]:
    (sent, *_) = wire.sent
    reference = sent.payload["sender"]["internalInvoiceNumber"]
    return [desk.issuer, desk.company, sent.number, sent.ident, reference, "http"]


async def test_a_small_consumer_invoice_is_accepted_by_the_answer_to_its_send(
    desk, traces
):
    wire = FiscalWire()
    _, row = await issued(desk, wire)
    (sent,) = wire.sent
    assert (row["state"], row["provider_document_id"]) == ("accepted", sent.ident)
    assert row["sequence_consumed"] and row["artifacts_ready"]
    printed = row["representation"]["verification"]
    assert printed["security_code"] == sent.security
    assert wire.calls == ["create", "xml", "pdf"] and traces == []


async def test_a_lost_answer_is_settled_by_its_own_document(desk, monkeypatch, traces):
    monkeypatch.setattr(issue_service, "ANSWER_TIME", timedelta(0))
    wire = FiscalWire(lost=True)
    saved, row = await issued(desk, wire)
    assert (row["state"], row["provider_document_id"]) == ("unknown", None)
    wire.another("REJECTED")
    wire.strangers(30)
    row = await read_again(desk, wire, saved)
    assert (row["state"], row["ever_unknown"]) == ("accepted", True)
    assert row["provider_document_id"] == wire.sent[0].ident and row["artifacts_ready"]
    assert wire.calls.count("create") == 1 and traces == []


@pytest.mark.parametrize("second", ["ACCEPTED", "ACCEPTED_WITH_OBSERVATIONS"])
async def test_two_accepted_documents_of_a_number_are_left_to_a_person(
    desk, monkeypatch, traces, second
):
    monkeypatch.setattr(issue_service, "ANSWER_TIME", timedelta(0))
    wire = FiscalWire(lost=True)
    saved, row = await issued(desk, wire)
    wire.another(second)
    row = await read_again(desk, wire, saved)
    assert (row["state"], row["diagnostic"]) == ("unknown", "awaiting_confirmation")
    assert row["provider_document_id"] is None
    (line,) = traces
    assert "code=number_accepted_twice" in line and str(row["id"]) in line
    assert not any(value in line for value in private(desk, wire))


async def test_a_document_that_is_not_ours_says_why_it_was_refused(
    desk, monkeypatch, traces
):
    monkeypatch.setattr(issue_service, "ANSWER_TIME", timedelta(0))
    wire = FiscalWire(lost=True)
    saved, _ = await issued(desk, wire)
    wire.another(internalInvoiceNumber="OTHER")
    wire.held.pop()
    row = await read_again(desk, wire, saved)
    assert (row["state"], row["provider_document_id"]) == ("unknown", None)
    (line,) = traces
    assert "code=invoice_xml_reference" in line
    assert not any(value in line for value in private(desk, wire))


@pytest.mark.parametrize(
    "draft", [invoice_draft("E31"), large_draft()], ids=["E31", "E32"]
)
@pytest.mark.parametrize(
    ("decision", "state", "used"),
    [("ACCEPTED", "accepted", True), ("REJECTED", "rejected", False)],
)
async def test_only_the_decision_says_whether_the_number_was_used(
    desk, traces, draft, decision, state, used
):
    """Before it, the service reports the number as free and then as used."""
    wire = FiscalWire()
    saved, row = await issued(desk, wire, draft)
    assert (row["state"], row["sequence_consumed"]) == ("waiting", None)
    for status in ("REGISTERED", "TO_SEND"):
        wire.decide(None, status)
        row = await read_again(desk, wire, saved)
        assert (row["state"], row["sequence_consumed"]) == ("waiting", None)
    wire.decide(decision)
    row = await read_again(desk, wire, saved)
    assert (row["state"], row["sequence_consumed"]) == (state, used)
    assert row["artifacts_ready"] is used and traces == []
    if not used:
        service = desk.service(FiscalProvider(wire))
        wire.decide(None, "TO_SEND")
        await service.callback(wire.sent[0].notice())
        assert desk.latest(saved)["sequence_consumed"] is False
        await service.issue(desk.owner, None, saved.id, desk.reviewed(saved))
        assert int(desk.latest(saved)["number"][3:]) == int(row["number"][3:]) + 1


async def test_a_read_that_failed_leaves_its_code(desk, traces):
    wire = FiscalWire(down=("read",))
    saved, before = await issued(desk, wire, invoice_draft("E31"))
    assert await read_again(desk, wire, saved) == before
    (line,) = traces
    assert "code=transport_uncertain" in line and str(before["id"]) in line
    assert not any(value in line for value in private(desk, wire))
