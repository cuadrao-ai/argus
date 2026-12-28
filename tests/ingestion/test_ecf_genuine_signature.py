"""A genuine e-CF passes the check of its own signature, and nothing else does.

Every file here is signed over canonical text written by hand (see
``hand_signed_ecf``), in the shape that signing services deliver."""

from __future__ import annotations

import re
from datetime import date, datetime, timezone

import pytest
from argus.domain.business.contracts.checks import EcfCheck
from argus.domain.ingestion.documents.ecf_checks import ecf_checks, read_ecf
from argus.domain.ingestion.documents.models import ReceiptDetails

from tests.ecf_signing_support import (
    C14N,
    ENVELOPED,
    EXCLUSIVE_C14N,
    RNC,
    SIGNED_AT,
    fake_certificate,
    fake_key,
    hand_signed_ecf,
)

NOW = datetime(2026, 10, 12, 20, 0, tzinfo=timezone.utc)
C14N_COMMENTS = C14N + "#WithComments"
EXCLUSIVE_COMMENTS = EXCLUSIVE_C14N + "WithComments"
FORMS = (C14N, C14N_COMMENTS, EXCLUSIVE_C14N, EXCLUSIVE_COMMENTS)
UNUSED_NAMES = (
    ' xmlns:xsd="http://www.w3.org/2001/XMLSchema"'
    ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
)
DEFAULT_NAME = ' xmlns="https://dgii.gov.do/ecf/v1"'
NOTE = b"<!-- nota -->"
PERSON = "IDCDO-99999999999"
KEY = fake_key()


def body(rnc: str = RNC, total: str = "1180.00") -> str:
    return (
        "<Encabezado><IdDoc><TipoeCF>32</TipoeCF><eNCF>E320000001234</eNCF></IdDoc>"
        f"<Emisor><RNCEmisor>{rnc}</RNCEmisor>"
        "<RazonSocialEmisor>Café &amp; Compañía SRL</RazonSocialEmisor>"
        "<FechaEmision>09-10-2026</FechaEmision></Emisor>"
        "<Totales><MontoGravadoTotal>1000.00</MontoGravadoTotal>"
        f"<TotalITBIS>180.00</TotalITBIS><MontoTotal>{total}</MontoTotal></Totales>"
        "</Encabezado><DetallesItems><Item><MontoItem>1000.00</MontoItem></Item>"
        f"</DetallesItems><FechaHoraFirma>{SIGNED_AT}</FechaHoraFirma>"
    )


def signed(text: str | None = None, *, serial: str | None = RNC, **shape) -> bytes:
    return hand_signed_ecf(
        text or body(), key=KEY, certificate=fake_certificate(KEY, rnc=serial), **shape
    )


def checks(xml: bytes) -> dict[str, EcfCheck]:
    read = ReceiptDetails(
        total="1180.00",
        itbis="180.00",
        rnc=RNC,
        ecf="E320000001234",
        occurred_on=date(2026, 10, 9),
    )
    return {check.name: check for check in ecf_checks(read_ecf(xml), read, NOW).checks}


def outcome(xml: bytes, name: str = "signature_integrity") -> tuple[str, str | None]:
    check = checks(xml)[name]
    return check.state, check.code


def short(algorithm: str | None) -> str:
    return (algorithm or "none").rsplit("/", 1)[-1]


def swapped(xml: bytes, old: bytes, new: bytes) -> bytes:
    assert xml.count(old) == 1
    return xml.replace(old, new)


def signature_value(xml: bytes) -> bytes:
    return re.search(rb"SignatureValue>([^<]+)<", xml).group(1)


@pytest.mark.parametrize("prefix", ["", "ds:"], ids=["unprefixed", "prefixed"])
@pytest.mark.parametrize("own", [None, *FORMS], ids=short)
@pytest.mark.parametrize("c14n", FORMS, ids=short)
def test_a_genuine_file_passes_in_every_canonical_form(c14n, own, prefix):
    xml = signed(
        c14n=c14n,
        transforms=(ENVELOPED, own) if own else (ENVELOPED,),
        prefix=prefix,
        names=UNUSED_NAMES,
    )
    assert outcome(xml) == ("verified", None)
    # A reference to the whole document never covers its comments.
    assert outcome(swapped(xml, b"</Encabezado>", NOTE + b"</Encabezado>")) == (
        "verified",
        None,
    )


@pytest.mark.parametrize("c14n", FORMS, ids=short)
def test_a_changed_file_or_another_key_fails_in_every_canonical_form(c14n):
    xml = signed(c14n=c14n, transforms=(ENVELOPED, c14n), names=UNUSED_NAMES)
    raised = signed(
        body(total="9180.00"),
        c14n=c14n,
        transforms=(ENVELOPED, c14n),
        names=UNUSED_NAMES,
    )
    other = hand_signed_ecf(
        body(), key=fake_key(), certificate=fake_certificate(KEY), c14n=c14n
    )
    assert outcome(swapped(xml, b"1180.00", b"9180.00")) == (
        "failed",
        "digest_mismatch",
    )
    assert outcome(swapped(xml, "Café".encode(), b"Otra")) == (
        "failed",
        "digest_mismatch",
    )
    # The total and its digest agree, and the signature is still the first one.
    assert outcome(swapped(raised, signature_value(raised), signature_value(xml))) == (
        "failed",
        "signature_invalid",
    )
    assert outcome(other) == ("failed", "signature_invalid")


@pytest.mark.parametrize("c14n", FORMS, ids=short)
def test_a_comment_in_the_signed_part_counts_only_where_the_form_keeps_it(c14n):
    xml = signed(c14n=c14n, note=NOTE.decode())
    assert outcome(xml) == ("verified", None)
    kept = c14n in (C14N_COMMENTS, EXCLUSIVE_COMMENTS)
    assert outcome(swapped(xml, NOTE, b"")) == (
        ("failed", "signature_invalid") if kept else ("verified", None)
    )


@pytest.mark.parametrize("names", ["", DEFAULT_NAME], ids=["bare", "default"])
def test_what_stands_beside_the_root_does_not_break_a_genuine_file(names):
    xml = signed(names=names, c14n=EXCLUSIVE_C14N)
    assert outcome(xml) == ("verified", None)
    assert outcome(swapped(xml, b"<ECF", NOTE + b"<ECF")) == ("verified", None)
    assert outcome(xml + NOTE) == ("verified", None)
    # An instruction is part of the signed document, so taking it out changes it.
    leading = signed(names=names, c14n=EXCLUSIVE_C14N, leading="<?nota uno?>")
    assert outcome(leading) == ("verified", None)
    assert outcome(swapped(leading, b"<?nota uno?>", b"")) == (
        "failed",
        "digest_mismatch",
    )


def test_a_canonical_form_that_is_not_computed_is_not_called_a_failure():
    twice = signed(transforms=(ENVELOPED, EXCLUSIVE_C14N, C14N), names=UNUSED_NAMES)
    assert outcome(twice) == ("not_checked", "unsupported_transform")
    listed = swapped(
        signed(c14n=EXCLUSIVE_C14N, names=UNUSED_NAMES),
        b"/>\n<SignatureMethod",
        b'><InclusiveNamespaces xmlns="http://www.w3.org/2001/10/xml-exc-c14n#"'
        b' PrefixList="xsi"/></CanonicalizationMethod>\n<SignatureMethod',
    )
    assert outcome(listed) == ("not_checked", "unsupported_transform")


@pytest.mark.parametrize(
    "issuer,serial,expected",
    [
        (RNC, RNC, ("verified", None)),
        (RNC, "RNC 1-31-11122-2", ("verified", None)),
        ("99999999999", PERSON, ("verified", None)),
        (RNC, "101000000", ("failed", "subject_rnc_differs")),
        (RNC, "RNC-101000000", ("failed", "subject_rnc_differs")),
        (RNC, PERSON, ("not_checked", "subject_names_no_rnc")),
        (RNC, "999-9999999-9", ("not_checked", "subject_names_no_rnc")),
        (RNC, "PASUS-101000000", ("not_checked", "subject_names_no_rnc")),
        (RNC, None, ("not_checked", "no_subject_serial")),
    ],
)
def test_only_a_certificate_that_names_another_rnc_fails(issuer, serial, expected):
    assert outcome(signed(body(rnc=issuer), serial=serial), "subject_rnc") == expected


def test_a_genuine_file_that_a_person_signed_has_no_failed_check():
    """People sign for their company, with a certificate in their own name."""
    found = checks(signed(serial=PERSON))
    assert [check.name for check in found.values() if check.state == "failed"] == []
    assert found["signature_integrity"].state == "verified"
    # The number of the person is not part of the answer.
    assert found["subject_rnc"].detail == {}
