import io
from email import policy
from email.message import EmailMessage
from pathlib import Path

import pytest
from argus.domain.ingestion.documents.config import DocumentExtractionSettings
from argus.domain.ingestion.documents.email_source import (
    MAX_EMAIL_BYTES,
    MAX_PARTS,
    parse_email,
)
from argus.domain.ingestion.documents.models import DocumentExtractionError
from argus.domain.ingestion.documents.preparation import prepare_document, validate_source
from PIL import Image

from tests.peak_memory import peak_memory


def png() -> bytes:
    stream = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(stream, format="PNG")
    return stream.getvalue()


def message(
    *attachments: tuple[bytes, str, str, str], body="Cash purchase DOP 150", html=False
):
    msg = EmailMessage()
    msg["From"] = "sender@example.test"
    msg["To"] = "inbox@example.test"
    msg.set_content(body, subtype="html" if html else "plain")
    for content, maintype, subtype, filename in attachments:
        msg.add_attachment(content, maintype=maintype, subtype=subtype, filename=filename)
    return msg.as_bytes()


def test_email_body_and_attachments_are_parsed_without_choosing_an_owner():
    parsed = parse_email(
        message((b"date,amount\n2026-10-09,150", "text", "csv", "receipt.csv"))
    )
    assert parsed.text == "Cash purchase DOP 150\n"
    assert [(p.filename, p.media_type) for p in parsed.attachments] == [
        ("receipt.csv", "text/csv")
    ]


def test_email_html_does_not_fetch_or_keep_scripts():
    parsed = parse_email(
        message(
            body='<p>Compra DOP 150</p><script>steal()</script><img src="http://localhost/private">',
            html=True,
        )
    )
    assert parsed.text == "Compra DOP 150"
    assert not parsed.attachments


def test_email_becomes_one_document_with_its_image_and_csv_pages():
    content = message(
        (png(), "image", "png", "recibo.png"), (b"a,b\n1,2\n", "text", "csv", "rows.csv")
    )
    validate_source(content, "message/rfc822")
    prepared = prepare_document(content, "message/rfc822")
    assert prepared.pages == 3
    assert len(prepared.images) == 1
    assert prepared.text.startswith("Page 1 (email message text):\nCash purchase DOP 150")
    assert "Attachment 'rows.csv', starting at page 3:" in prepared.text
    assert '["1", "2"]' in prepared.text


def test_email_without_text_body_still_counts_the_body_page():
    prepared = prepare_document(
        message((png(), "image", "png", "recibo.png"), body=" "), "message/rfc822"
    )
    assert prepared.pages == 2
    assert prepared.text is None


@pytest.mark.parametrize(
    "content,code",
    [
        pytest.param(
            message(
                (b"MZevil", "application", "octet-stream", "receipt.pdf.exe"), body=" "
            ),
            "unsupported_email_attachment",
            id="unsupported-attachment",
        ),
        pytest.param(
            message((b"not an image", "image", "png", "broken.png")),
            "invalid_document",
            id="broken-image",
        ),
        (b"", "document_empty"),
        (b"no headers at all", "invalid_document"),
    ],
)
def test_unsupported_or_broken_email_content_fails_before_capture(content, code):
    with pytest.raises(DocumentExtractionError, match=code):
        validate_source(content, "message/rfc822")


def test_email_attachments_honor_the_page_budget():
    content = message((png(), "image", "png", "a.png"), (png(), "image", "png", "b.png"))
    with pytest.raises(DocumentExtractionError, match="document_page_limit"):
        prepare_document(
            content, "message/rfc822", DocumentExtractionSettings(max_pages=2)
        )


def test_nested_message_attachments_are_noted_and_never_opened():
    outer = EmailMessage()
    outer["From"] = "sender@example.test"
    outer.set_content("Forwarded")
    inner = EmailMessage()
    inner["From"] = "other@example.test"
    inner.set_content("Inner")
    outer.add_attachment(inner)
    parsed = parse_email(outer.as_bytes())
    assert parsed.text == "Forwarded\n" and not parsed.attachments
    assert [(p.media_type, p.reason) for p in parsed.skipped] == [
        ("message/rfc822", "unsupported")
    ]
    blank = EmailMessage()
    blank["From"] = "sender@example.test"
    blank.set_content(" ")
    blank.add_attachment(inner)
    with pytest.raises(DocumentExtractionError, match="unsupported_email_attachment"):
        prepare_document(blank.as_bytes(), "message/rfc822")


def test_unsupported_and_inline_parts_are_noted_and_never_block_the_readable_parts():
    msg = EmailMessage()
    msg["From"] = "sender@example.test"
    msg.set_content("Factura adjunta")
    msg.add_attachment(png(), maintype="image", subtype="png", filename="recibo.png")
    msg.add_attachment(b"GIF89a", maintype="image", subtype="gif", filename="logo.gif")
    msg.add_attachment(
        b"sig", maintype="application", subtype="pkcs7-signature", filename="smime.p7s"
    )
    msg.add_attachment(
        b"BEGIN:VCALENDAR", maintype="text", subtype="calendar", filename="invite.ics"
    )
    inline = EmailMessage()
    inline.set_content(
        png(),
        maintype="image",
        subtype="png",
        disposition="inline",
        cid="<logo@example.test>",
    )
    msg.attach(inline)
    parsed = parse_email(msg.as_bytes())
    assert [part.filename for part in parsed.attachments] == ["recibo.png"]
    assert sorted((part.filename, part.reason) for part in parsed.skipped) == [
        ("attachment", "inline"),
        ("invite.ics", "unsupported"),
        ("logo.gif", "unsupported"),
        ("smime.p7s", "unsupported"),
    ]
    validate_source(msg.as_bytes(), "message/rfc822")
    prepared = prepare_document(msg.as_bytes(), "message/rfc822")
    assert prepared.pages == 2 and len(prepared.images) == 1
    assert (
        "Parts not read: " in prepared.text
        and "logo.gif (image/gif, unsupported)" in prepared.text
    )


def test_html_body_is_used_only_without_plain_text_and_large_html_is_read_not_refused():
    msg = EmailMessage()
    msg["From"] = "sender@example.test"
    msg.set_content("Texto plano")
    msg.add_alternative("<p>HTML</p>" + "<p>relleno</p>" * 5000, subtype="html")
    parsed = parse_email(msg.as_bytes())
    assert parsed.text == "Texto plano\n"
    only_html = EmailMessage()
    only_html["From"] = "sender@example.test"
    only_html.set_content(
        "<p>Compra DOP 150</p>" + "<!-- " + "x" * (70 * 1024) + " -->", subtype="html"
    )
    assert parse_email(only_html.as_bytes()).text == "Compra DOP 150"


def test_a_hotel_ecf_email_reads_its_rendered_body_and_its_xml_attachment():
    fixture = Path(__file__).parents[1] / "document_extraction_fixtures" / "hotel-ecf.eml"
    content = fixture.read_bytes()
    validate_source(content, "message/rfc822")
    parsed = parse_email(content)
    assert "Total RD$" in parsed.text and "33254.91" in parsed.text
    assert [(p.filename, p.media_type) for p in parsed.attachments] == [
        ("factura-E320000001234.xml", "application/xml")
    ]
    assert not parsed.skipped
    prepared = prepare_document(content, "message/rfc822")
    assert (prepared.pages, prepared.images, prepared.document_currency) == (2, (), "DOP")
    assert prepared.text.startswith("Page 1 (email message text):")
    assert "Attachment 'factura-E320000001234.xml', starting at page 2:" in prepared.text
    assert "Total paid in DOP (MontoTotal): 33254.91" in prepared.text
    assert "e-NCF (eNCF): E320000001234" in prepared.text


def test_an_xml_attachment_that_is_not_an_ecf_names_no_currency():
    content = message((b"<r><total>150</total></r>", "text", "xml", "datos.xml"))
    prepared = prepare_document(content, "message/rfc822")
    assert prepared.pages == 2 and prepared.document_currency is None
    assert "r/total: 150" in prepared.text


@pytest.mark.parametrize("entry", ["validate", "prepare", "envelope"])
@pytest.mark.parametrize("nested", [False, True])
def test_email_pixel_budget_precedes_image_decode(monkeypatch, entry, nested):
    from argus.domain.ingestion.documents import preparation
    from argus.domain.ingestion.email_intake.envelope import parse_envelope

    monkeypatch.setattr(preparation, "MAX_PIXELS", 2 * 40 * 40 - 1)
    msg = EmailMessage()
    msg["From"] = "sender@example.test"
    msg.set_content("Receipt attached")
    msg.add_attachment(png(), maintype="image", subtype="png", filename="first.png")
    msg.add_attachment(png(), maintype="image", subtype="png", filename="second.png")
    if nested:
        outer = EmailMessage()
        outer["From"] = "sender@example.test"
        outer.make_mixed()
        outer.attach(msg)
        msg = outer
    decode = []
    original = preparation._image

    def track(*args):
        decode.append(True)
        return original(*args)

    monkeypatch.setattr(preparation, "_image", track)
    reader = {
        "validate": lambda raw: validate_source(raw, "message/rfc822"),
        "prepare": lambda raw: prepare_document(raw, "message/rfc822"),
        "envelope": parse_envelope,
    }[entry]
    with pytest.raises(DocumentExtractionError, match="document_email_limit"):
        reader(msg.as_bytes())
    assert not decode


@pytest.mark.parametrize("entry", ["validate", "prepare", "envelope"])
def test_email_pixel_budget_accepts_exact_boundary(monkeypatch, entry):
    from argus.domain.ingestion.documents import preparation
    from argus.domain.ingestion.email_intake.envelope import parse_envelope

    monkeypatch.setattr(preparation, "MAX_PIXELS", 2 * 40 * 40)
    raw = message((png(), "image", "png", "one.png"), (png(), "image", "png", "two.png"))
    reader = {
        "validate": lambda raw: validate_source(raw, "message/rfc822"),
        "prepare": lambda raw: prepare_document(raw, "message/rfc822"),
        "envelope": parse_envelope,
    }[entry]
    reader(raw)


def test_email_inline_image_also_uses_received_message_budget(monkeypatch):
    from argus.domain.ingestion.documents import preparation
    from argus.domain.ingestion.email_intake.envelope import parse_envelope

    monkeypatch.setattr(preparation, "MAX_PIXELS", 2 * 40 * 40 - 1)
    msg = EmailMessage()
    msg["From"] = "sender@example.test"
    msg.set_content("Receipt attached")
    for name in ("receipt.png", "inline.png"):
        msg.add_attachment(png(), maintype="image", subtype="png", filename=name)
    msg.get_payload()[-1].replace_header("Content-Disposition", "inline")
    with pytest.raises(DocumentExtractionError, match="document_email_limit"):
        parse_envelope(msg.as_bytes())


HEADERS = b"From: sender@example.test\r\nSubject: Factura\r\nMIME-Version: 1.0\r\n"
MIXED = b"Content-Type: multipart/mixed; boundary=part\r\n\r\n"
FORWARDED = b"--part\r\nContent-Type: message/rfc822\r\n\r\n"
LONG_VALUE = b"; name" * 5_000


@pytest.mark.parametrize("reader", ["upload", "envelope"])
@pytest.mark.parametrize(
    "content",
    [
        pytest.param(
            HEADERS + b"Content-Type: text/plain" + LONG_VALUE + b"\r\n\r\nhi",
            id="long-type",
        ),
        pytest.param(
            HEADERS
            + MIXED
            + b"--part\r\nContent-Type: text/plain"
            + LONG_VALUE
            + b"\r\n\r\nhi",
            id="long-type-of-a-part",
        ),
        pytest.param(
            HEADERS
            + MIXED
            + (
                b"--part\r\nContent-Disposition: attachment"
                + b"; name" * 600
                + b"\r\n\r\nhi\r\n"
            )
            * 40,
            id="long-headers-over-several-parts",
        ),
        pytest.param(
            HEADERS
            + MIXED
            + (b"--part\r\nContent-Type: text/plain" + b";" * 3_900 + b"\r\n\r\nhi\r\n")
            * 8,
            id="separators",
        ),
        pytest.param(HEADERS + MIXED + b"--part\r\n\r\n" * 100_000, id="parts"),
        pytest.param(
            HEADERS
            + b"".join(
                b"Content-Type: multipart/mixed; boundary=b%d\r\n\r\n--b%d\r\n" % (n, n)
                for n in range(200)
            ),
            id="nested-parts",
        ),
        pytest.param(HEADERS + MIXED + b"--part\r\n" + b"a:\r\n" * 450_000, id="headers"),
        pytest.param(HEADERS + b"\r\n" + b"\r\n" * 1_100_000, id="lines"),
    ],
)
def test_a_message_is_refused_within_its_limits(content, reader):
    from argus.domain.ingestion.email_intake.envelope import parse_envelope

    read = {"upload": parse_email, "envelope": parse_envelope}[reader]

    def refused():
        with pytest.raises(DocumentExtractionError, match="document_email_limit"):
            read(content)

    assert peak_memory(refused) < 64 * 1024 * 1024


@pytest.mark.parametrize("name", [b"Content-Type", b"Content-Disposition"])
def test_a_header_that_cannot_be_read_refuses_the_message(name):
    from argus.domain.ingestion.email_intake.envelope import parse_envelope

    content = HEADERS + name + b": " + b"(" * 3_000 + b"\r\n\r\nhi"
    for read in (parse_email, parse_envelope):
        with pytest.raises(DocumentExtractionError, match="invalid_document"):
            read(content)


def _client_message(forwards=(), pictures=0, server_header_kb=0):
    """A message as a desktop mail program writes it."""

    msg = EmailMessage(policy=policy.SMTP)
    msg["From"] = "José Peña <jose@example.test>"
    msg["Subject"] = "Reenvío de facturas"
    for n in range(server_header_kb):
        msg[f"X-Server-Data-{n}"] = "A" * 990
    msg.set_content("Señores: adjunto las facturas.\n" * 20)
    msg.add_alternative("<p>Señores: adjunto las facturas.</p>", subtype="html")
    for forward in forwards:
        msg.add_attachment(forward)
    for n in range(pictures):
        name = f"image{n:03}.png"
        msg.add_attachment(b"x" * 80, maintype="image", subtype="png", filename=name)
        part = msg.get_payload()[-1]
        date = "Mon, 21 Dec 2026 10:00:00 GMT"
        part.replace_header(
            "Content-Disposition",
            f'inline; filename="{name}"; size=80; creation-date="{date}"; modification-date="{date}"',
        )
        part["Content-Description"] = name
        part["Content-ID"] = f"<{name}@01DB5A0E.7B3C2F10>"
    msg.add_attachment(
        b"%PDF-1.7", maintype="application", subtype="pdf", filename="factura ñ.pdf"
    )
    return msg


@pytest.mark.parametrize(
    "forwards,inside",
    [(59, {"pictures": 8}), (59, {"server_header_kb": 40}), (30, {"pictures": 60})],
)
def test_a_message_with_many_forwards_keeps_its_own_document(forwards, inside):
    from argus.domain.ingestion.email_intake.envelope import parse_envelope

    raw = _client_message([_client_message(**inside) for _ in range(forwards)]).as_bytes()
    parsed = parse_email(raw)
    assert [part.filename for part in parsed.attachments] == ["factura ñ.pdf"]
    assert [part.media_type for part in parsed.skipped] == ["message/rfc822"] * forwards
    kept = parse_envelope(_client_message([_client_message(**inside)] * 14).as_bytes())
    assert [part.error_code for part in kept.parts] == [
        "unsupported_email_attachment"
    ] * 14 + [None]


@pytest.mark.parametrize(
    "forward",
    [
        pytest.param(b"Content-Description: " + b"palabra " * 600, id="long-header"),
        pytest.param(b"Content-Type: text/plain" + b"(" * 3_000, id="unreadable-header"),
        pytest.param(
            MIXED.strip().replace(b"=part", b"=inner")
            + b"\r\n\r\n"
            + b"--inner\r\n\r\n" * 100_000,
            id="parts",
        ),
    ],
)
def test_a_forwarded_message_never_costs_the_document_beside_it(forward):
    from argus.domain.ingestion.email_intake.envelope import parse_envelope

    raw = (
        HEADERS
        + MIXED
        + b'--part\r\nContent-Type: application/pdf; name="a.pdf"\r\n\r\n%PDF-1.7\r\n'
        + FORWARDED
        + forward
        + b"\r\n\r\nhola\r\n--part--\r\n"
    )
    assert peak_memory(lambda: parse_email(raw)) < 32 * 1024 * 1024
    assert [part.filename for part in parse_email(raw).attachments] == ["a.pdf"]
    assert [(p.filename, p.error_code) for p in parse_envelope(raw).parts] == [
        ("a.pdf", None),
        ("attachment", "unsupported_email_attachment"),
    ]


def test_a_long_message_with_forwards_and_full_size_attachments_is_read_whole():
    from argus.domain.ingestion.email_intake.envelope import parse_envelope

    pdf = b"%PDF-1.7\n" + bytes(range(256)) * 4_000
    names = [f"{'ñ' * 200} {n}.pdf" for n in range(5)]
    msg = EmailMessage()
    for n in range(60):
        msg["Received"] = f"from relay{n}.example.test by mx.example.test; " + "x" * 200
    msg["DKIM-Signature"] = "v=1; a=rsa-sha256; b=" + "A" * 700
    msg["From"] = "sender@example.test"
    msg["To"] = ", ".join(f"persona{n}@example.test" for n in range(1_000))
    msg["Subject"] = "Factura de diciembre " * 20
    msg.set_content("Total DOP 150\n" * 1_000)
    msg.add_alternative("<p>Total DOP 150</p>" * 1_000, subtype="html")
    for name in names:
        msg.add_attachment(pdf, maintype="application", subtype="pdf", filename=name)
    # A forwarded thread holds more parts than one message may have read from it.
    forwarded = EmailMessage()
    forwarded["From"] = "other@example.test"
    forwarded.set_content("Anexos")
    for n in range(2 * MAX_PARTS):
        forwarded.add_attachment(
            b"x", maintype="image", subtype="gif", filename=f"{n}.gif"
        )
    msg.add_attachment(forwarded)
    raw = msg.as_bytes()
    assert MAX_EMAIL_BYTES // 2 < len(raw) < MAX_EMAIL_BYTES

    parsed = parse_email(raw)
    assert [(part.filename, part.content) for part in parsed.attachments] == [
        (name, pdf) for name in names
    ]
    assert parsed.text.count("Total DOP 150") == 1_000
    assert [part.media_type for part in parsed.skipped] == ["message/rfc822"]
    envelope = parse_envelope(raw)
    assert [part.content for part in envelope.parts if not part.error_code] == [pdf] * 5
    assert envelope.subject == ("Factura de diciembre " * 20)[:320]


def test_a_long_subject_is_read_from_its_start():
    from argus.domain.ingestion.email_intake.envelope import parse_envelope

    raw = b"Subject:" + b" =?utf-8?q?Factura?=" * 3_000 + b"\nFrom: a@example.test\n\nhi"
    assert peak_memory(lambda: parse_envelope(raw)) < 8 * 1024 * 1024
    assert parse_envelope(raw).subject == ("Factura" * 60)[:320]
