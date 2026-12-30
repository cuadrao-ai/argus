"""An invoice sent by the real client to a service that answers in its real shapes."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from argus.domain.business.invoicing import artifacts, issue_service
from argus.domain.business.invoicing.certificate import forward_certificate
from argus.domain.business.invoicing.numbering import RangeInput, add_range
from argus.domain.business.invoicing.provider_client import (
    FiscalProvider,
    FiscalProviderError,
)
from argus.domain.business.invoicing.store import InvoiceError
from argus.domain.business.ledger import today
from psycopg.rows import dict_row

from tests import invoice_issuance_support as support
from tests import test_financial_accounts_postgres as shared
from tests.fiscal_wire_support import DECISIONS, Document, FiscalWire
from tests.invoice_issuance_support import (
    PASSWORD,
    certificate_file,
    invoice_draft,
    large_draft,
    printed_lines,
    signed_original,
    text_pdf,
)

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


def says_only(line: str, code: str, desk, wire, row) -> None:
    """A trace names the attempt and the code, and nothing about the invoice."""
    assert f"code={code} " in line and str(row["id"]) in line
    (sent, *_) = wire.sent
    reference = sent.payload["sender"]["internalInvoiceNumber"]
    for value in (desk.issuer, desk.company, sent.number, sent.ident, reference, "http"):
        assert value not in line


@pytest.mark.parametrize("terms", ["", "Total a pagar: 25,000.00"])
async def test_a_small_consumer_invoice_is_accepted_by_the_answer_to_its_send(
    desk, traces, terms
):
    wire = FiscalWire()
    saved, row = await issued(desk, wire, invoice_draft(terms=terms))
    (sent,) = wire.sent
    assert sent.payload["config"]["pdf"]["note"] == terms
    assert (row["state"], row["provider_document_id"]) == ("accepted", sent.ident)
    assert row["sequence_consumed"] and row["artifacts_ready"]
    printed = row["representation"]["verification"]
    assert printed["security_code"] == sent.security
    assert wire.calls == ["create", "xml", "pdf"] and traces == []
    # Where the service keeps a file is never saved or answered.
    answer = desk.store.invoice(desk.owner, None, saved.id).model_dump_json()
    read = desk.one(
        "select string_agg(evidence::text,'')"
        " from public.business_invoice_issue_observations where issue_id=%s",
        (row["id"],),
    )
    assert not [text for text in (answer, str(row), read) if wire.storage in text]


async def test_a_customer_uploads_its_certificate_and_gets_a_lost_invoice_back(
    desk, monkeypatch
):
    monkeypatch.setattr(issue_service, "ANSWER_TIME", timedelta(0))
    desk.without_certificate()
    wire, last_day = FiscalWire(lost=True), today() + timedelta(days=90)
    provider, file = FiscalProvider(wire), certificate_file(last_day)
    kept = await forward_certificate(
        desk.pool, desk.owner, None, provider, file, PASSWORD
    )
    assert kept.expires_on == last_day
    saved, row = await issued(desk, wire)
    assert row["state"] == "unknown"
    wire.strangers()
    row = await read_again(desk, wire, saved)
    assert (row["state"], row["company_id"]) == ("accepted", wire.sent[0].company)
    sent, settled = wire.calls[:3], wire.calls[3:]
    assert sent == ["companies", "register", "create"]
    assert settled == ["find", "read", "xml", "pdf"]


async def test_a_lost_answer_is_settled_by_its_own_document(desk, monkeypatch, traces):
    monkeypatch.setattr(issue_service, "ANSWER_TIME", timedelta(0))
    wire = FiscalWire(lost=True)
    saved, row = await issued(desk, wire)
    assert (row["state"], row["provider_document_id"]) == ("unknown", None)
    wire.another("REJECTED")
    wire.strangers()
    row = await read_again(desk, wire, saved)
    assert (row["state"], row["ever_unknown"]) == ("accepted", True)
    assert row["provider_document_id"] == wire.sent[0].ident and row["artifacts_ready"]
    assert wire.calls.count("create") == 1
    (line,) = traces
    says_only(line, "transport_uncertain", desk, wire, row)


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
    says_only(traces[-1], "number_accepted_twice", desk, wire, row)


async def test_an_invoice_refused_for_its_certificate_goes_out_with_the_next_one(desk):
    wire = FiscalWire(unsupported=True)
    saved, row = await issued(desk, wire)
    assert (row["state"], row["diagnostic"]) == ("not_sent", "certificate_invalid")
    wire.unsupported = False
    service = desk.service(FiscalProvider(wire))
    await service.issue(desk.owner, None, saved.id, desk.reviewed(saved))
    again = desk.latest(saved)
    assert (again["state"], again["number"]) == ("accepted", row["number"])


def another_type(desk, saved) -> None:
    with pytest.raises(InvoiceError, match="invoice_already_prepared"):
        desk.save(invoice_draft("E32"), saved)


def another_range(desk, _) -> None:
    fresh = RangeInput(
        kind="E31",
        authorization_number="NUEVA",
        first_number="E310000005001",
        last_number="E310000005050",
        expires_on=today() + timedelta(days=90),
    )
    with desk.pool.connection() as conn, conn.cursor(row_factory=dict_row) as db:
        db.execute(
            "update argus_private.business_invoice_ranges set expires_on=%s"
            " where space_id=%s and kind='E31'",
            (today() - timedelta(days=1), desk.owner.space_id),
        )
        add_range(db, desk.owner.space_id, desk.issuer, fresh)


def another_tax_id(desk, _) -> None:
    desk.change_tax_id()
    with desk.pool.connection() as db:
        db.execute(
            "update public.business_invoice_setup set certificate_rnc=%s where space_id=%s",
            (desk.issuer, desk.owner.space_id),
        )


@pytest.mark.parametrize("change", [another_type, another_range, another_tax_id])
async def test_nothing_sends_an_invoice_again_after_its_document_failed(desk, change):
    """Each of these changes would give it another number: two invoices for one sale."""
    wire = FiscalWire(unsupported=True)
    saved = desk.save(invoice_draft("E31"))
    reviewed, service = desk.reviewed(saved), desk.service(FiscalProvider(wire))
    await service.issue(desk.owner, None, saved.id, reviewed)
    wire.decide(None, "FAILED")
    failed = await read_again(desk, wire, saved)
    assert (failed["state"], failed["diagnostic"]) == ("unknown", "certificate_invalid")
    wire.unsupported = False
    change(desk, saved)
    with pytest.raises(InvoiceError, match="invoice_already_prepared"):
        desk.reviewed(saved)
    await service.issue(desk.owner, None, saved.id, reviewed)
    assert await read_again(desk, wire, saved) == failed
    assert wire.calls.count("create") == 1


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
    says_only(traces[-1], "invoice_xml_reference", desk, wire, row)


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


@pytest.mark.parametrize(
    ("legal", "status", "code"),
    [
        ("REJECTED", "FINISHED", 145),
        ("ACCEPTED_WITH_OBSERVATIONS", "FINISHED", 1385),
        ("REJECTED", "WAITING_RESPONSE", None),
        ("ACCEPTED", "FINISHED", None),
        (None, "TO_SEND", None),
    ],
)
async def test_the_invoice_shows_the_reason_that_the_authority_gave(
    desk, traces, legal, status, code
):
    """Its own words, only once it has decided, and never in our log."""
    wire = FiscalWire()
    saved, _ = await issued(desk, wire, invoice_draft("E31"))
    if legal != "REJECTED":
        # An earlier rejection that was still open is not the decision.
        wire.decide("REJECTED", "WAITING_RESPONSE")
        await read_again(desk, wire, saved)
    wire.decide(legal, status)
    await read_again(desk, wire, saved)
    if code == 145:
        # What the service says after the end changes nothing.
        wire.decide("ACCEPTED_WITH_OBSERVATIONS")
        await desk.service(FiscalProvider(wire)).callback(wire.sent[0].notice())
    shown = desk.store.invoice(desk.owner, None, saved.id).issuance.authority_reason
    if code is None:
        assert shown is None
    else:
        (given,) = DECISIONS[legal]["value"]
        assert (shown.code, shown.message) == (str(code), given["valor"])
        assert not any(given["valor"] in line for line in traces)


def rejection(*reasons: tuple[int, str]) -> dict:
    return {"value": [{"codigo": c, "valor": text} for c, text in reasons], "code": 2}


async def test_the_reason_is_shown_in_the_last_words_of_the_authority(desk, monkeypatch):
    wire = FiscalWire()
    saved, _ = await issued(desk, wire, invoice_draft("E31"))
    for words, status in (("Primera.", "WAITING_RESPONSE"), ("Última.", "FINISHED")):
        monkeypatch.setitem(DECISIONS, "REJECTED", rejection((145, words)))
        wire.decide("REJECTED", status)
        await read_again(desk, wire, saved)
    shown = desk.store.invoice(desk.owner, None, saved.id).issuance.authority_reason
    assert (shown.code, shown.message) == ("145", "Última.")


async def test_a_rejection_with_very_many_reasons_is_still_a_rejection(desk, monkeypatch):
    """What is kept of an answer has a limit, and so does its row."""
    reasons = [(code, "Rechazo de prueba.") for code in range(1, 901)]
    monkeypatch.setitem(DECISIONS, "REJECTED", rejection(*reasons))
    wire = FiscalWire()
    saved, _ = await issued(desk, wire, invoice_draft("E31"))
    wire.decide("REJECTED")
    row = await read_again(desk, wire, saved)
    assert (row["state"], row["diagnostic"]) == ("rejected", "1")


async def test_a_read_that_failed_leaves_its_code(desk, traces):
    wire = FiscalWire(down=("read",))
    saved, before = await issued(desk, wire, invoice_draft("E31"))
    assert await read_again(desk, wire, saved) == before
    (line,) = traces
    says_only(line, "transport_uncertain", desk, wire, before)


async def test_a_callback_whose_original_is_down_is_asked_for_again(desk, traces):
    wire = FiscalWire(lost=True, down=("xml",))
    saved, row = await issued(desk, wire)
    service, notice = desk.service(FiscalProvider(wire)), wire.sent[0].notice()
    with pytest.raises(FiscalProviderError, match="artifact_unavailable"):
        await service.callback(notice)
    says_only(traces[-1], "artifact_unavailable", desk, wire, row)
    assert desk.latest(saved) == row
    wire.down.clear()
    assert await service.callback(notice)
    row = desk.latest(saved)
    assert (row["state"], row["artifacts_ready"]) == ("accepted", True)


def no_total(document, _) -> None:
    document.originals["pdf"] = text_pdf(printed_lines(document.payload)[:-1])


def another_total(document, _) -> None:
    payload = {**document.payload, "totals": {"totalAmount": 1.5}}
    document.originals["pdf"] = text_pdf(printed_lines(payload))


def no_number_as_total(document, _) -> None:
    payload = {**document.payload, "totals": {"totalAmount": Decimal("sNaN")}}
    document.originals["xml"] = signed_original(document.issuer, payload)


def changed_after_it_was_signed(document, _) -> None:
    signed = document.originals["xml"]
    document.originals["xml"] = signed.replace(document.total.encode(), b"1.50")


def another_security_code(_, monkeypatch) -> None:
    monkeypatch.setattr(Document, "security", "AAAAAA")


def no_links(_, monkeypatch) -> None:
    monkeypatch.setattr(Document, "link", lambda self, kind: None)


def no_pdf_reader(_, monkeypatch) -> None:
    monkeypatch.setattr(artifacts.shutil, "which", lambda name: None)


@pytest.mark.parametrize(
    ("fault", "code"),
    [
        (no_total, "invoice_pdf_identity"),
        (another_total, "invoice_pdf_identity"),
        (no_number_as_total, "InvalidOperation"),
        (changed_after_it_was_signed, "invoice_xml_signature"),
        (another_security_code, "invoice_xml_security_code"),
        (no_links, "artifact_not_available"),
        (no_pdf_reader, "invoice_pdf_parser_unavailable"),
    ],
)
async def test_an_accepted_invoice_without_its_originals_says_why(
    desk, traces, monkeypatch, fault, code
):
    wire = FiscalWire()
    saved, _ = await issued(desk, wire, invoice_draft("E31"))
    fault(wire.sent[0], monkeypatch)
    wire.decide("ACCEPTED")
    row = await read_again(desk, wire, saved)
    assert (row["state"], row["artifacts_ready"]) == ("accepted", False)
    (line,) = traces
    says_only(line, code, desk, wire, row)
