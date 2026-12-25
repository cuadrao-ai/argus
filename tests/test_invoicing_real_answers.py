"""What the client makes of the fiscal service's answers in their real shapes."""

from __future__ import annotations

import json

import pytest
from argus.domain.business.invoicing.artifacts import verify_pdf_text
from argus.domain.business.invoicing.config import (
    LIVE_ORIGIN,
    TEST_ORIGIN,
    TEST_STORAGE,
)
from argus.domain.business.invoicing.issue_service import ArtifactIdentity
from argus.domain.business.invoicing.provider_client import (
    FiscalProvider,
    FiscalProviderError,
    emission_hint,
)

from tests.fiscal_wire_support import FiscalWire
from tests.invoice_issuance_support import printed_lines

COMPANY, RNC = "SYNTHETIC01", "130000001"
HOSTS = {
    "test service": (TEST_ORIGIN, TEST_STORAGE),
    "live service": (LIVE_ORIGIN, "originals.invalid"),
}


def request(kind: str = "E31", total: float = 1180.0, note: str = "") -> tuple:
    payload = {
        "config": {"pdf": {"type": "generic", "note": note}},
        "idDoc": {"encf": kind + "0000000007"},
        "sender": {"rnc": RNC, "internalInvoiceNumber": "REF0001"},
        "totals": {"totalAmount": total, "totalTaxedAmount": 1000, "itbisTotal": 180},
    }
    return COMPANY, RNC, kind, payload["idDoc"]["encf"], payload


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "total"),
    [("E32", 1180.0), ("E32", 250000.0), ("E31", 1180.0)],
    ids=["small consumer", "large consumer", "tax credit"],
)
@pytest.mark.parametrize("hosts", HOSTS.values(), ids=HOSTS)
async def test_every_answer_about_the_sent_document_is_understood(kind, total, hosts):
    wire = FiscalWire(hosts=hosts)
    provider, (*scope, payload) = FiscalProvider(wire), request(kind, total)
    doc = await provider.create(*scope, payload)
    (sent,) = wire.sent
    assert (doc.document_id, doc.issuer, doc.number) == (sent.ident, RNC, scope[-1])
    assert (doc.security_code, bool(doc.qr_url)) == (sent.security, True)
    for status, legal in (
        ("REGISTERED", None),
        ("TO_SEND", None),
        ("FINISHED", "ACCEPTED"),
    ):
        wire.decide(legal, status)
        doc = await provider.get(*scope, sent.ident)
        assert (doc.processing, doc.legal) == (status, legal or "unreported")
        assert (doc.document_id, doc.issuer) == (sent.ident, RNC)
    for original, raw in sent.originals.items():
        assert await provider.artifact(doc, original) == raw


@pytest.mark.asyncio
async def test_the_lookup_reads_only_the_documents_of_this_taxpayer_on_every_page():
    wire = FiscalWire()
    provider, (*scope, payload) = FiscalProvider(wire), request()
    await provider.create(*scope, payload)
    wire.decide("ACCEPTED")
    wire.strangers(30)
    (doc,) = await provider.find(*scope)
    assert (doc.document_id, doc.legal) == (wire.sent[0].ident, "ACCEPTED")
    assert wire.calls == ["create", "find", "find", "read"]


@pytest.mark.asyncio
async def test_a_lookup_that_never_ends_is_not_an_answer():
    wire = FiscalWire()
    provider, (*scope, payload) = FiscalProvider(wire), request()
    await provider.create(*scope, payload)
    wire.strangers(500)
    with pytest.raises(FiscalProviderError, match="lookup_incomplete"):
        await provider.find(*scope)
    assert wire.calls.count("find") == 20


def test_the_printed_total_is_found_on_the_line_of_the_service():
    *_, payload = request()
    case = ArtifactIdentity(RNC, payload["idDoc"]["encf"], payload)
    assert printed_lines(payload)[-1] == "Total factura   RD$1,180.00"
    verify_pdf_text("\n".join(printed_lines(payload)), case)


@pytest.mark.parametrize(
    "totals",
    [
        ("Total factura   RD$1,180.01",),
        ("Total factura   RD$1,000.00", "Pagado   RD$1,180.00"),
        ("Total factura   RD$1,180.00", "Total factura   RD$1,000.00"),
        ("Total factura   RD$1,180.00", "Total a pagar   RD$1,000.00"),
        ("Subtotal   RD$1,180.00",),
        ("Total ITBIS   RD$1,180.00",),
        ("Total factura anterior   RD$1,180.00",),
    ],
)
def test_another_amount_or_another_line_is_not_the_printed_total(totals):
    *_, payload = request()
    case = ArtifactIdentity(RNC, payload["idDoc"]["encf"], payload)
    text = "\n".join((*printed_lines(payload)[:-1], *totals))
    with pytest.raises(ValueError, match="invoice_pdf_identity"):
        verify_pdf_text(text, case)


def test_a_page_that_also_names_another_invoice_is_not_the_original():
    *_, payload = request()
    case = ArtifactIdentity(RNC, payload["idDoc"]["encf"], payload)
    page = (*printed_lines(payload), "e-NCF E310000000008")
    with pytest.raises(ValueError, match="invoice_pdf_identity"):
        verify_pdf_text("\n".join(page), case)


@pytest.mark.parametrize(
    "note",
    [
        "Total a pagar: 25,000.00",
        "Total a pagar: RD$1,180.00",
        "e-NCF: E310000000005",
        "Gracias por su compra\n\nNCF E310000000005\nTotal 2.500,00",
    ],
)
def test_what_a_person_writes_in_the_note_does_not_hide_the_originals(note):
    *_, payload = request(note=note)
    case = ArtifactIdentity(RNC, payload["idDoc"]["encf"], payload)
    page = printed_lines(payload)
    assert set(note.splitlines()) <= set(page)
    verify_pdf_text("\n".join(page), case)


@pytest.mark.parametrize(
    ("line", "instead"),
    [
        ("e-NCF E310000000007", "Referencia E310000000007"),
        ("Total factura   RD$1,180.00", "Pagado   RD$1,180.00"),
    ],
)
def test_a_note_never_says_what_the_page_itself_must_say(line, instead):
    *_, payload = request(note="NCF E310000000005\nTotal 2,500.00")
    case = ArtifactIdentity(RNC, payload["idDoc"]["encf"], payload)
    text = "\n".join(printed_lines(payload))
    assert line in text
    with pytest.raises(ValueError, match="invoice_pdf_identity"):
        verify_pdf_text(text.replace(line, instead), case)


NAMED = {"id": "DOC1", "documentNumber": "E310000000007", "companyIdentification": RNC}
UNUSABLE = {
    "empty": b"",
    "broken": b'{"id":',
    "not text": b"\xff\xfe",
    "too deep": b"[" * 20000,
    "null": b"null",
    "a list": b"[]",
    "no facts": b"{}",
    "a bad id": {"id": "a/b"},
    "no id": {"id": None},
    "a bad number": {"documentNumber": 7},
    "two numbers": {"encf": "E310000000008"},
    "a bad issuer": {"companyIdentification": "x"},
    "another type": {"type": "invoice"},
}


@pytest.mark.parametrize("body", UNUSABLE.values(), ids=UNUSABLE)
def test_a_callback_that_names_no_document_has_one_code(body):
    assert emission_hint(json.dumps(NAMED).encode()).document_id == "DOC1"
    raw = body if isinstance(body, bytes) else json.dumps({**NAMED, **body}).encode()
    with pytest.raises(FiscalProviderError) as error:
        emission_hint(raw)
    assert error.value.code == "invalid_callback"
