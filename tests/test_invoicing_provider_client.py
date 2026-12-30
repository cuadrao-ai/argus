"""The transport accepts only company-bound fiscal answers; no network is used."""

import base64
import json
import socket
from dataclasses import asdict
from types import SimpleNamespace

import pytest
from argus.domain.business.invoicing import _provider_wire
from argus.domain.business.invoicing._provider_records import provider_error
from argus.domain.business.invoicing.config import (
    TEST_ORIGIN,
    TEST_STORAGE,
    ProviderAccess,
)
from argus.domain.business.invoicing.provider_client import (
    FiscalProvider,
    FiscalProviderError,
    emission_hint,
)
from pydantic import SecretStr

BIZ = "SYNTHETIC01"
RNC = "000000001"
NUMBER = "E310000000001"
DOC = "SYNTHETICDOC1"
BODY = {"idDoc": {"encf": NUMBER}, "sender": {"rnc": RNC}}
OURS = {"id": BIZ, "identification": RNC}


def answer(**extra):
    return {
        "id": DOC,
        "companyIdentification": RNC,
        "documentNumber": NUMBER,
        "status": "FINISHED",
        "legalStatus": "ACCEPTED",
        "sequenceConsumed": True,
        **extra,
    }


class Script:
    origin, storage = TEST_ORIGIN, TEST_STORAGE

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    async def request(self, method, url, *, json_body=None, authenticated=True):
        self.calls.append((method, url, json_body, authenticated))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        status, obj = response
        return status, "application/json", json.dumps(obj).encode()


@pytest.mark.asyncio
async def test_create_supplies_trusted_company_and_filters_fields():
    transport = Script((201, answer()))
    doc = await FiscalProvider(transport).create(BIZ, RNC, "E31", NUMBER, BODY)
    assert (doc.company_id, doc.issuer, doc.legal) == (BIZ, RNC, "ACCEPTED")
    assert transport.calls[0][2] == {**BODY, "company": {"id": BIZ}}
    assert "company" not in BODY


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "key", ["mail", "email", "e-mail", "recipientEmail", "SENDER_EMAIL"]
)
async def test_no_outbound_email_field_even_nested_before_network(key):
    transport = Script()
    with pytest.raises(FiscalProviderError, match="payload_disallowed"):
        await FiscalProvider(transport).create(
            BIZ, RNC, "E31", NUMBER, {**BODY, "items": [{key: "x"}]}
        )
    assert not transport.calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"id": "OTHER"},
        {"companyIdentification": "000000002"},
        {"documentNumber": "E310000000009"},
        {"type": "invoice"},
    ],
)
async def test_read_requires_same_company_document_number_and_type(overrides):
    transport = Script((200, answer(**overrides)))
    with pytest.raises(FiscalProviderError, match="identity_mismatch"):
        await FiscalProvider(transport).get(BIZ, RNC, "E31", NUMBER, DOC)
    assert transport.calls[0][1].endswith("/fiscal-invoices/" + DOC + "/idCompany/" + BIZ)


@pytest.mark.asyncio
async def test_stamp_url_must_match_issuer_number_and_public_host():
    transport = Script(
        (200, answer(documentStampUrl="https://not-dgii.invalid/?encf=" + NUMBER))
    )
    with pytest.raises(FiscalProviderError, match="invalid_stamp"):
        await FiscalProvider(transport).get(BIZ, RNC, "E31", NUMBER, DOC)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("entries", "reason"),
    [
        (
            [{"codigo": 145, "valor": " El RNC\n no es   válido. "}],
            ("145", "El RNC no es válido."),
        ),
        (
            [{"codigo": 145, "valor": "uno"}, {"codigo": 2, "valor": "dos"}],
            ("145", "uno"),
        ),
        (
            [{"codigo": "<b>", "valor": "uno"}, {"codigo": 2, "valor": "dos"}],
            ("2", "dos"),
        ),
        ([{"codigo": 145, "valor": "a\x00b\ud800c"}], ("145", "abc")),
        ([{"codigo": 145, "valor": "x" * 200}], ("145", "x" * 200)),
        ([{"codigo": 145, "valor": "x" * 201}], ("145", "x" * 199 + "…")),
        ([{"codigo": 145, "valor": {"text": "uno"}}], ("145", "")),
        ([{"codigo": 145}], ("145", "")),
        ([{"valor": "sin código"}], None),
        (["145"], None),
        ({"codigo": 145, "valor": "uno"}, None),
        ([], None),
    ],
)
async def test_the_reason_of_the_authority_is_its_first_coded_sentence(entries, reason):
    transport = Script((200, answer(governmentResponse={"value": entries, "code": 2})))
    doc = await FiscalProvider(transport).get(BIZ, RNC, "E31", NUMBER, DOC)
    given = doc.authority_reason
    assert (given and (given.code, given.message)) == reason
    assert "uno" not in repr(doc)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("said", "reasons"),
    [
        ({"governmentResponse": {"error": "El CERTIFICADO."}}, ("certificate_invalid",)),
        ({"governmentResponse": {"error": "Otra causa."}}, ("processing_failed",)),
        ({"governmentResponse": {"error": ["certificado"]}}, ("processing_failed",)),
        ({"governmentResponse": None}, ("processing_failed",)),
        ({"error": {"code": "AP3012", "message": "Otra causa."}}, ("AP3012",)),
        ({"legalStatus": "REJECTED"}, ()),
    ],
)
async def test_a_failed_document_gives_a_reason_and_never_its_sentence(said, reasons):
    failed = answer(status="FAILED") | {"legalStatus": None} | said
    doc = await FiscalProvider(Script((200, failed))).get(BIZ, RNC, "E31", NUMBER, DOC)
    assert doc.reason_codes == reasons
    assert not any(word in str(asdict(doc)) for word in ("CERTIFICADO", "causa"))


@pytest.mark.asyncio
async def test_provider_diagnostic_is_bounded_and_never_confuses_http_error_with_legal_status():
    transport = Script(
        (400, {"errors": [{"code": "AEP2009", "message": "private info"}]})
    )
    with pytest.raises(FiscalProviderError) as exc:
        await FiscalProvider(transport).create(BIZ, RNC, "E31", NUMBER, BODY)
    assert exc.value.code == "temporary_authority_error"
    assert "private info" not in str(exc.value)
    assert len(transport.calls) == 1


@pytest.mark.asyncio
async def test_certificate_leaves_with_safe_fields_and_no_email():
    raw = b"not a real PKCS12"
    transport = Script((201, OURS))
    company_id = await FiscalProvider(transport).certificate(
        None,
        RNC,
        {"name": "Ejemplo", "address": "Prueba"},
        raw,
        SecretStr("fake-private"),
    )
    assert company_id == BIZ
    sent = transport.calls[0][2]
    assert sent["type"] == "associated"
    assert sent["certificate"]["content"] == base64.b64encode(raw).decode()
    assert not any("email" in key.lower() for key in sent)


@pytest.mark.asyncio
async def test_failed_cert_upload_exposes_only_safe_reason():
    transport = Script(
        (200, {"company": {"id": BIZ, "identification": RNC}}),
        (400, {"errors": [{"code": "AP1010", "message": "fake-private"}]}),
    )
    with pytest.raises(FiscalProviderError) as exc:
        await FiscalProvider(transport).certificate(
            BIZ, RNC, {}, b"PK", SecretStr("fake-private")
        )
    assert exc.value.code == "certificate_password"
    assert "fake-private" not in str(exc.value)


def test_callback_is_only_a_hint_never_the_legal_result():
    raw = json.dumps(answer(type="fiscalInvoice")).encode()
    hint = emission_hint(raw)
    assert (hint.issuer, hint.number, hint.kind, hint.document_id) == (
        RNC,
        NUMBER,
        "E31",
        DOC,
    )
    assert not hasattr(hint, "legal")
    assert emission_hint(b'{"message":"Test message"}') is None
    with pytest.raises(FiscalProviderError):
        emission_hint(json.dumps(answer(type="invoice")).encode())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw", "iso"),
    [
        ("08-12-2026 07:06:03", "2026-12-08T07:06:03-04:00"),
        ("2026-12-08T11:06:03Z", "2026-12-08T11:06:03+00:00"),
        ("2026-12-08T07:06:03", "2026-12-08T07:06:03-04:00"),
    ],
)
async def test_provider_signing_clock_not_machine_timezone(raw, iso):
    transport = Script((200, answer(signatureDate=raw)))
    doc = await FiscalProvider(transport).get(BIZ, RNC, "E31", NUMBER, DOC)
    assert doc.signed_at.isoformat() == iso


OFF = {"id": "OFF", "documentNumber": "E310000000003"}


@pytest.mark.asyncio
async def test_find_asks_the_company_once_and_confirms_every_candidate_there():
    rows = [answer(), OFF, answer(id="LAST"), answer(), *[OFF] * 95]
    transport = Script(
        (200, {"documents": rows}),
        (200, answer(legalStatus="REJECTED")),
        (200, answer(id="LAST")),
    )
    docs = await FiscalProvider(transport).find(BIZ, RNC, "E31", NUMBER)
    assert [(doc.document_id, doc.legal) for doc in docs] == [
        (DOC, "REJECTED"),
        ("LAST", "ACCEPTED"),
    ]
    documents = TEST_ORIGIN + "/fiscal-invoices"
    assert [(method, url) for method, url, _, _ in transport.calls] == [
        (
            "GET",
            f"{documents}/idCompany/{BIZ}?documentNumber={NUMBER}&limit=100&page=1",
        ),
        ("GET", f"{documents}/{DOC}/idCompany/{BIZ}"),
        ("GET", f"{documents}/LAST/idCompany/{BIZ}"),
    ]


LISTED = (200, {"documents": [answer()]})
NO_ANSWER = {
    "unknown shape": ([(200, {"data": []})], "invalid_provider_response"),
    "bare list": ([(200, [])], "invalid_provider_response"),
    "no row": ([(200, {"documents": [None]})], "invalid_provider_response"),
    "no id": ([(200, {"documents": [answer(id=None)]})], "invalid_provider_id"),
    "a full page": ([(200, {"documents": [OFF] * 100})], "lookup_incomplete"),
    "no such company": ([(404, {"code": "AP1002"})], "not_found"),
    "a listed document that is gone": ([LISTED, (404, {})], "not_found"),
    "a read that failed": ([LISTED, (503, {})], "transport_uncertain"),
    "another issuer": (
        [LISTED, (200, answer(companyIdentification="000000003"))],
        "identity_mismatch",
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize(("answers", "code"), NO_ANSWER.values(), ids=NO_ANSWER)
async def test_a_lookup_that_proves_nothing_is_never_read_as_none(answers, code):
    transport = Script(*answers)
    with pytest.raises(FiscalProviderError, match=code):
        await FiscalProvider(transport).find(BIZ, RNC, "E31", NUMBER)
    assert transport.responses == []


UNVERIFIED = {
    "another id": ({**OURS, "id": "OTHER"}, "identity_mismatch"),
    "another tax ID": ({**OURS, "identification": "000000002"}, "identity_mismatch"),
    "two companies": ({**OURS, "company": OURS}, "identity_mismatch"),
    "no company": ({"company": None}, "identity_mismatch"),
    "sends email": (
        {**OURS, "notificationByEmail": {"enabled": True}},
        "provider_delivery_enabled",
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize(("company", "code"), UNVERIFIED.values(), ids=UNVERIFIED)
async def test_no_certificate_leaves_for_a_company_that_is_not_verified(company, code):
    transport = Script((200, company))
    with pytest.raises(FiscalProviderError, match=code):
        await FiscalProvider(transport).certificate(
            BIZ, RNC, {}, b"unused", SecretStr("fake")
        )
    assert [(m, b) for m, _, b, _ in transport.calls] == [("GET", None)]


@pytest.mark.asyncio
@pytest.mark.parametrize(("company", "code"), UNVERIFIED.values(), ids=UNVERIFIED)
async def test_an_upload_counts_only_when_its_own_answer_shows_our_company(company, code):
    """The read before it showed the right one."""
    transport = Script((200, OURS), (200, company))
    with pytest.raises(FiscalProviderError, match=code):
        await FiscalProvider(transport).certificate(
            BIZ, RNC, {}, b"unused", SecretStr("fake")
        )
    assert [call[0] for call in transport.calls] == ["GET", "PATCH"]


@pytest.mark.asyncio
@pytest.mark.parametrize("wrong", ["another tax ID", "sends email"])
async def test_a_new_company_counts_only_when_its_answer_shows_our_tax_id(wrong):
    company, code = UNVERIFIED[wrong]
    with pytest.raises(FiscalProviderError, match=code):
        await FiscalProvider(Script((201, company))).certificate(
            None, RNC, {}, b"unused", SecretStr("fake")
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("wrapped", [False, True])
async def test_a_new_certificate_goes_to_the_verified_company(wrapped):
    """One read before it and none after it."""
    row = {**OURS, "notificationByEmail": {"enabled": False}}
    shown = (200, {"company": row} if wrapped else row)
    transport = Script(shown, shown)
    company_id = await FiscalProvider(transport).certificate(
        BIZ, RNC, {}, b"new file", SecretStr("fake")
    )
    assert company_id == BIZ
    company = f"{TEST_ORIGIN}/company/{BIZ}"
    assert [call[:2] for call in transport.calls] == [
        ("GET", company),
        ("PATCH", company),
    ]


def listed(ident, rnc="000000002", **extra):
    return {"id": ident, "identification": rnc, "type": "associated", **extra}


def page(*companies, to=None, **metadata):
    count = {"results_count": len(companies)}
    return (
        200,
        {
            "metadata": {"from": None, "to": to, **count, **metadata},
            "associatedCompanies": list(companies),
        },
    )


@pytest.mark.asyncio
async def test_every_company_of_a_tax_id_is_found_on_any_page():
    transport = Script(
        page(listed("ONE", RNC), listed("OURS", RNC, type="main"), to="CURSOR"),
        page(listed("TWO"), listed(BIZ, RNC)),
    )
    assert await FiscalProvider(transport).associated_companies(RNC) == ("ONE", BIZ)
    assert [(method, url.split("/")[-1]) for method, url, _, _ in transport.calls] == [
        ("GET", "associated?limit=100"),
        ("GET", "associated?limit=100&from=CURSOR"),
    ]


@pytest.mark.asyncio
async def test_no_company_is_an_answer_only_after_the_last_page():
    transport = Script(page(listed("ONE"), to="CURSOR"), page(listed("TWO")))
    assert await FiscalProvider(transport).associated_companies(RNC) == ()
    assert await FiscalProvider(Script(page())).associated_companies(RNC) == ()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answers", "code"),
    [
        ([(200, {"associatedCompanies": []})], "invalid_provider_response"),
        (
            [(200, {"metadata": {}, "associatedCompanies": []})],
            "invalid_provider_response",
        ),
        ([(200, {"metadata": {"to": None}})], "invalid_provider_response"),
        ([page({"id": "ONE"})], "invalid_provider_response"),
        ([page(listed("ONE"), results_count=2)], "lookup_incomplete"),
        ([page(to="AGAIN"), page(to="AGAIN")], "lookup_incomplete"),
        ([page(listed(BIZ, RNC), to="CURSOR"), (500, {})], "transport_uncertain"),
        ([(404, {})], "not_found"),
    ],
)
async def test_an_incomplete_company_list_is_never_read_as_none(answers, code):
    with pytest.raises(FiscalProviderError, match=code):
        await FiscalProvider(Script(*answers)).associated_companies(RNC)


@pytest.mark.asyncio
async def test_callback_rejects_conflicting_numbers_without_fetch():
    with pytest.raises(FiscalProviderError):
        emission_hint(json.dumps(answer(encf="E310000000009")).encode())


class ArtifactWire:
    origin, storage = TEST_ORIGIN, TEST_STORAGE

    def __init__(self, raw, status=200, mime="application/xml"):
        self.raw, self.status, self.mime = raw, status, mime
        self.calls = []

    async def request(self, method, url, *, authenticated=True, json_body=None):
        self.calls.append((method, url, authenticated))
        return self.status, self.mime, self.raw


def xml_url():
    return f"https://{TEST_STORAGE}/users/00000000-0000-4000-8000-000000000000/companies/COMPANY/fiscalInvoice/{DOC}.xml?signature=fake"


def xml_bytes(issuer=RNC):
    return f'<ECF><Encabezado><IdDoc><eNCF>{NUMBER}</eNCF></IdDoc><Emisor><RNCEmisor>{issuer}</RNCEmisor></Emisor></Encabezado><Signature xmlns="http://www.w3.org/2000/09/xmldsig#"/></ECF>'.encode()


async def doc_for_url(url):
    return await FiscalProvider(Script((200, answer(xml=url)))).get(
        BIZ, RNC, "E31", NUMBER, DOC
    )


@pytest.mark.asyncio
async def test_artifact_is_bounded_credential_free_and_scoped_to_validated_document():
    wire = ArtifactWire(xml_bytes())
    doc = await doc_for_url(xml_url())
    assert await FiscalProvider(wire).artifact(doc, "xml") == xml_bytes()
    assert wire.calls == [("GET", xml_url(), False)]
    assert "signature=fake" not in repr(doc)
    another_number = xml_bytes().replace(NUMBER.encode(), b"E310000000002")
    for other in (
        xml_bytes("000000002"),
        another_number,
        b"<!DOCTYPE ECF>" + xml_bytes(),
    ):
        with pytest.raises(FiscalProviderError, match="artifact_invalid"):
            await FiscalProvider(ArtifactWire(other)).artifact(doc, "xml")
    with pytest.raises(FiscalProviderError, match="artifact_unavailable"):
        await FiscalProvider(ArtifactWire(b"", 302)).artifact(doc, "xml")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "transform",
    [
        lambda x: x.replace("https://", "http://"),
        lambda x: x.replace("/users/", "/%2e%2e/users/"),
        lambda x: x.replace("https://", "https://user@"),
        lambda x: x.replace(f"/{DOC}.xml", "/OTHER.xml"),
        lambda x: x.replace("/fiscalInvoice/", "/invoice/"),
        lambda x: x + "#fragment",
    ],
)
async def test_artifact_refuses_wrong_origin_or_path_before_transport(transform):
    wire = ArtifactWire(b"")
    doc = await doc_for_url(transform(xml_url()))
    with pytest.raises(FiscalProviderError, match="artifact_destination_denied"):
        await FiscalProvider(wire).artifact(doc, "xml")
    assert not wire.calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data",
    [
        {"code": "AP1010", "message": "must not escape"},
        {"error": {"code": "AP1010", "message": "must not escape"}},
    ],
)
async def test_safe_documented_error_code_keeps_no_raw_diagnostic(data):
    with pytest.raises(FiscalProviderError) as exc:
        await FiscalProvider(Script((400, data))).certificate(
            None, RNC, {}, b"not written", SecretStr("fake")
        )
    assert str(exc.value) == "certificate_password"


@pytest.mark.parametrize(
    ("status", "body", "code", "no_document"),
    [
        (400, {"errors": [{"code": "AEP2009"}]}, "temporary_authority_error", True),
        (400, {"error": {"code": "AP3001"}}, "number_already_used", True),
        (400, {"code": "AP3011"}, "number_in_progress", True),
        (400, {"code": "AP9999"}, "provider_refused", True),
        (422, "not an object", "provider_refused", True),
        (404, {}, "not_found", True),
        (400, {"code": "AEP2006"}, "transport_uncertain", False),
        (
            400,
            {"errors": [{"code": "AP9999"}, {"code": "AEP2001"}]},
            "transport_uncertain",
            False,
        ),
        (
            400,
            {"errors": [{"code": "AP1001"}] * 16 + [{"code": "AP3009"}]},
            "certificate_invalid",
            False,
        ),
        (408, {}, "transport_uncertain", False),
        (409, {}, "transport_uncertain", False),
        (429, {}, "provider_refused", True),
        (500, {"code": "a@example.invalid"}, "transport_uncertain", False),
        (502, {"code": "AEP2009"}, "temporary_authority_error", False),
    ],
)
def test_only_a_known_refusal_says_that_no_document_exists(
    status, body, code, no_document
):
    error = provider_error(status, json.dumps(body).encode())
    assert (error.code, error.no_document) == (code, no_document)
    assert str(error) == code


#: What the public codes of the service do to a send: our own code for each, and
#: whether nothing was surely made. The codes for the shape of a field and for the
#: certification test are left out. No public list has AEP2018: an answer had it.
PUBLIC_CODES = [
    (400, "AP1001 AP1007 AEP2018", "certificate_invalid", True),
    (400, "AP1003", "certificate_required", True),
    (400, "AP1005 AP1013", "certificate_expired", True),
    (400, "AP1010", "certificate_password", True),
    (400, "AP1011 AP1012", "certificate_format", True),
    (400, "AP1016", "identity_mismatch", True),
    (404, "AP1002", "not_found", True),
    (400, "AP1004 AP1006 AP1008 AP1009 AP1014 AP1015", "provider_refused", True),
    (400, "AP3001", "number_already_used", True),
    (400, "AP3011", "number_in_progress", True),
    (400, "AP3002 AP3003 AP3004 AP3006 AP3007 AP3008", "provider_refused", True),
    (400, "AP3012 AP3013 AP3014 AP3015 AP3016", "provider_refused", True),
    (400, "AP9002 AP9003", "provider_refused", True),
    (400, "AEP2009", "temporary_authority_error", True),
    # These can come once the document is out, or say that there is one.
    (400, "AP3005 AP3010 AEP2003", "transport_uncertain", False),
    (404, "AP3009 AEP2001 AEP2002 AEP2008", "transport_uncertain", False),
    (401, "AEP2010", "transport_uncertain", False),
    (502, "AEP2004 AEP2005 AEP2011 AEP2012 AEP2013", "transport_uncertain", False),
    (504, "AEP2006 AEP2007", "transport_uncertain", False),
    (500, "EPR500", "transport_uncertain", False),
]


@pytest.mark.parametrize(("status", "codes", "ours", "no_document"), PUBLIC_CODES)
def test_each_public_code_says_whether_the_invoice_can_go_out_again(
    status, codes, ours, no_document
):
    for code in codes.split():
        error = provider_error(status, json.dumps({"errors": [{"code": code}]}).encode())
        assert (code, error.code, error.no_document) == (code, ours, no_document)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("connects", "code", "no_document"),
    [(False, "service_unreachable", True), (True, "transport_uncertain", False)],
)
async def test_a_lost_connection_is_unsure_only_once_the_request_was_written(
    monkeypatch, connects, code, no_document
):
    class Lost:
        def __enter__(self):
            if not connects:
                raise OSError
            return self

        def __exit__(self, *_):
            return False

        def settimeout(self, _):
            pass

        def sendall(self, _):
            raise OSError

        def close(self):
            pass

    tls = SimpleNamespace(
        load_default_certs=lambda: None, wrap_socket=lambda sock, **_: sock
    )
    monkeypatch.setattr(
        _provider_wire,
        "ssl",
        SimpleNamespace(SSLContext=lambda _: tls, PROTOCOL_TLS_CLIENT=None),
    )
    monkeypatch.setattr(
        _provider_wire,
        "socket",
        SimpleNamespace(
            getaddrinfo=lambda *_, **__: [(None, None, None, None, ("8.8.8.8", 443))],
            create_connection=lambda *_, **__: Lost(),
            SOCK_STREAM=socket.SOCK_STREAM,
        ),
    )
    transport = _provider_wire.HttpsTransport(
        ProviderAccess(TEST_ORIGIN, TEST_STORAGE, SecretStr("fake"))
    )
    with pytest.raises(FiscalProviderError) as error:
        await transport.request("GET", TEST_ORIGIN + "/company/" + BIZ)
    assert (error.value.code, error.value.no_document) == (code, no_document)


def test_a_callback_may_leave_out_the_issuer():
    body = answer()
    del body["companyIdentification"]
    hint = emission_hint(json.dumps(body).encode())
    assert (hint.issuer, hint.number, hint.document_id) == (None, NUMBER, DOC)


@pytest.mark.asyncio
async def test_no_email_field_leaves_with_a_certificate_either():
    transport = Script()
    with pytest.raises(FiscalProviderError, match="payload_disallowed"):
        await FiscalProvider(transport)._json("POST", "/company", {"replyEmail": "x"})
    assert not transport.calls
