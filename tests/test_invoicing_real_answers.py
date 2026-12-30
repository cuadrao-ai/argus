"""What the client makes of the fiscal service's answers in their real shapes."""

from __future__ import annotations

import asyncio
import json
from signal import SIGKILL

import pytest
from argus.domain.business.invoicing import artifacts
from argus.domain.business.invoicing.artifacts import (
    verify_pdf,
    verify_pdf_text,
    verify_xml,
)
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
from lxml import etree
from pydantic import SecretStr

from tests.fiscal_wire_support import FiscalWire
from tests.invoice_issuance_support import printed_lines, signed_original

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
async def test_a_number_is_looked_for_only_in_the_company_that_sent_it():
    wire = FiscalWire()
    provider, (*scope, payload) = FiscalProvider(wire), request()
    await provider.create(*scope, payload)
    wire.strangers()
    assert await provider.find(*scope) == ()
    wire.decide("ACCEPTED")
    (doc,) = await provider.find(*scope)
    assert (doc.document_id, doc.legal) == (wire.sent[0].ident, "ACCEPTED")
    assert wire.calls == ["create", "find", "find", "read"]


@pytest.mark.asyncio
async def test_a_company_that_the_service_does_not_have_is_an_error_and_not_an_answer():
    *scope, _ = request()
    with pytest.raises(FiscalProviderError, match="not_found"):
        await FiscalProvider(FiscalWire()).find(*scope)


@pytest.mark.asyncio
async def test_a_full_page_is_not_an_answer():
    wire = FiscalWire()
    provider, (*scope, payload) = FiscalProvider(wire), request()
    await provider.create(*scope, payload)
    for _ in range(100):
        wire.another()
    with pytest.raises(FiscalProviderError, match="lookup_incomplete"):
        await provider.find(*scope)
    assert wire.calls == ["create", "find"]


@pytest.mark.asyncio
async def test_a_company_gets_its_certificate_from_answers_that_never_mention_it():
    wire = FiscalWire()
    provider = FiscalProvider(wire)
    upload = {"name": "Ejemplo SRL", "address": "Calle Uno 1"}, b"file", SecretStr("x")
    company = await provider.certificate(None, RNC, *upload)
    assert await provider.associated_companies(RNC) == (company,)
    assert await provider.certificate(company, RNC, *upload) == company
    assert wire.calls == ["register", "companies", "company", "renew"]


@pytest.mark.asyncio
async def test_a_send_with_an_unsupported_certificate_is_surely_refused():
    wire = FiscalWire(unsupported=True)
    *scope, payload = request("E32")
    with pytest.raises(FiscalProviderError) as refusal:
        await FiscalProvider(wire).create(*scope, payload)
    assert (refusal.value.code, refusal.value.no_document) == (
        "certificate_invalid",
        True,
    )
    assert wire.held == []


@pytest.mark.asyncio
async def test_a_document_that_failed_says_why_and_is_in_no_list():
    wire = FiscalWire(unsupported=True)
    provider, (*scope, payload) = FiscalProvider(wire), request("E31")
    sent = await provider.create(*scope, payload)
    seen = []
    for status in ("REGISTERED", "TO_SEND", "FAILED"):
        wire.decide(None, status)
        doc = await provider.get(*scope, sent.document_id)
        assert (doc.processing, doc.legal) == (status, "unreported")
        seen.append((doc.sequence_consumed, doc.reason_codes))
    assert seen == [(False, ()), (True, ()), (False, ("certificate_invalid",))]
    assert await provider.find(*scope) == ()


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


@pytest.mark.parametrize(
    ("printed", "instead"),
    [(f"RNC {RNC}", "RNC 130000002"), ("RD$", "")],
    ids=["another issuer", "no pesos"],
)
def test_a_page_of_another_issuer_or_with_no_pesos_is_not_the_original(printed, instead):
    *_, payload = request()
    case = ArtifactIdentity(RNC, payload["idDoc"]["encf"], payload)
    text = "\n".join(printed_lines(payload))
    assert printed in text
    with pytest.raises(ValueError, match="invoice_pdf_identity"):
        verify_pdf_text(text.replace(printed, instead), case)


@pytest.mark.asyncio
async def test_a_page_check_that_is_given_up_leaves_no_process(monkeypatch, tmp_path):
    reader = tmp_path / "pdftotext"
    reader.write_text("#!/bin/sh\nexec sleep 5\n")
    reader.chmod(0o755)
    monkeypatch.setattr(artifacts.shutil, "which", lambda name: str(reader))
    started, start = [], asyncio.create_subprocess_exec

    async def noted(*args, **kwargs):
        started.append(await start(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(asyncio, "create_subprocess_exec", noted)
    *_, payload = request()
    case = ArtifactIdentity(RNC, payload["idDoc"]["encf"], payload)
    check = asyncio.create_task(verify_pdf(b"%PDF-1.4", case))
    while not (started or check.done()):
        await asyncio.sleep(0.01)
    check.cancel()
    with pytest.raises(asyncio.CancelledError):
        await check
    (process,) = started
    assert process.returncode == -SIGKILL


BUYER = "131111222"
REFERENCE = b"<NumeroFacturaInterna>REF0001</NumeroFacturaInterna>"
#: What a signed original says, what it says instead, and why it is refused.
OTHER_ORIGINALS = {
    "another total": (b"1180.00", b"1180.01", "invoice_xml_total"),
    "another buyer": (BUYER.encode(), b"131111223", "invoice_xml_buyer"),
    "another reference": (b"REF0001", b"REF0002", "invoice_xml_reference"),
    "no reference": (REFERENCE, b"", "invoice_xml_identity"),
    "two references": (REFERENCE, REFERENCE * 2, "invoice_xml_identity"),
    "another currency": (
        b"</Encabezado>",
        b"<OtraMoneda/></Encabezado>",
        "invoice_xml_currency",
    ),
}


@pytest.mark.parametrize(
    ("said", "instead", "code"), OTHER_ORIGINALS.values(), ids=OTHER_ORIGINALS
)
def test_a_signed_original_must_say_what_was_sent(said, instead, code):
    *_, payload = request()
    payload["buyer"] = {"rnc": BUYER}
    case = ArtifactIdentity(RNC, payload["idDoc"]["encf"], payload)
    xml = signed_original(RNC, payload)
    verify_xml(etree.fromstring(xml), case)
    assert xml.count(said) == 1
    with pytest.raises(ValueError, match=code):
        verify_xml(etree.fromstring(xml.replace(said, instead)), case)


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
