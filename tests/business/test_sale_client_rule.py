"""The one rule that names a document's other party: whichever side is not
the Business. The type says which side the Business is on; the counterparty is
the other one."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
from argus.domain.business.contracts.facts import BusinessFacts, FiscalFacts
from argus.domain.business.dgii_line import line_review
from argus.domain.business.document_type import (
    Counterparty,
    Party,
    counterparty,
    qr_counterparty_tax_id,
    resolved_document_type,
)
from argus.domain.business.fiscal_identity import rnc_check_digit_ok
from argus.domain.business.rnc_registry import RncRecord, Verification
from argus.domain.ingestion.documents import extractor
from argus.domain.ingestion.documents.dgii_qr import (
    fill_from_qr,
    parse_dgii_url,
    record_qr_checks,
    with_qr,
)
from argus.domain.ingestion.documents.models import ReceiptDetails
from loguru import logger

from tests.business.sale_client_support import (
    BUSINESS_RNC,
    CLIENT_RNC,
    OTHER_CLIENT_RNC,
    OTHER_SUPPLIER_RNC,
    SUPPLIER_RNC,
)
from tests.dgii.test_606_review_and_rnc import MapRegistry, one
from tests.dgii.test_packet import practice_records
from tests.dgii_qr_support import URL


@pytest.fixture
def logged():
    lines: list[str] = []
    sink = logger.add(lines.append, format="{message}")
    yield lines
    logger.remove(sink)


def test_the_synthetic_rncs_carry_valid_check_digits():
    for number in (
        BUSINESS_RNC,
        SUPPLIER_RNC,
        OTHER_SUPPLIER_RNC,
        CLIENT_RNC,
        OTHER_CLIENT_RNC,
    ):
        assert rnc_check_digit_ok(number), number
    assert len({BUSINESS_RNC, SUPPLIER_RNC, CLIENT_RNC}) == 3


@pytest.mark.parametrize(
    ("issuer", "buyer", "own", "expected"),
    [
        (BUSINESS_RNC, CLIENT_RNC, BUSINESS_RNC, ("venta", True)),
        (BUSINESS_RNC, None, BUSINESS_RNC, ("venta", True)),
        (SUPPLIER_RNC, BUSINESS_RNC, BUSINESS_RNC, ("recibo", True)),
        (
            SUPPLIER_RNC,
            f"{BUSINESS_RNC[:3]}-{BUSINESS_RNC[3:8]}-{BUSINESS_RNC[8]}",
            BUSINESS_RNC,
            ("recibo", True),
        ),
        (None, BUSINESS_RNC, BUSINESS_RNC, ("recibo", True)),
        (SUPPLIER_RNC, CLIENT_RNC, BUSINESS_RNC, ("recibo", True)),
        (SUPPLIER_RNC, None, BUSINESS_RNC, ("recibo", True)),
        (None, CLIENT_RNC, BUSINESS_RNC, ("recibo", False)),
        (None, None, BUSINESS_RNC, ("recibo", False)),
        (BUSINESS_RNC, CLIENT_RNC, None, ("recibo", True)),
    ],
)
def test_the_type_checks_both_sides_for_the_business(issuer, buyer, own, expected):
    assert resolved_document_type(None, issuer, own, buyer_tax_id=buyer) == expected


@pytest.mark.parametrize("named", ["recibo", "venta"])
def test_a_named_type_still_wins_over_both_sides(named):
    assert resolved_document_type(
        named, BUSINESS_RNC, BUSINESS_RNC, buyer_tax_id=BUSINESS_RNC
    ) == (named, False)


def _other(document_type, issuer, buyer):
    return counterparty(
        document_type, issuer=issuer, buyer=buyer, business_tax_id=BUSINESS_RNC
    )


def test_a_sale_names_the_client_and_a_purchase_names_the_issuer(faker, logged):
    me = Party(faker.company(), BUSINESS_RNC)
    client = Party(faker.company(), CLIENT_RNC)
    assert _other("venta", me, client) == Counterparty("buyer", client.name)
    assert logged == ["business_sale_client_counterparty name=True rnc=True\n"]
    supplier = Party(faker.company(), SUPPLIER_RNC)
    assert _other("recibo", supplier, me) == Counterparty("issuer", supplier.name)
    assert _other("recibo", supplier, Party()) == Counterparty("issuer", supplier.name)
    assert len(logged) == 1


def test_a_sale_with_a_client_rnc_and_no_printed_name_has_no_name(faker, logged):
    me = Party(faker.company(), BUSINESS_RNC)
    assert _other("venta", me, Party(None, CLIENT_RNC)) == Counterparty("buyer", None)
    assert logged == ["business_sale_client_counterparty name=False rnc=True\n"]


@pytest.mark.parametrize(
    "tax_id", [None, BUSINESS_RNC], ids=["nothing printed", "the Business itself"]
)
def test_a_sale_never_names_the_business_as_its_own_client(faker, logged, tax_id):
    me = Party(faker.company(), BUSINESS_RNC)
    buyer = Party(faker.company() if tax_id else None, tax_id)
    assert _other("venta", me, buyer) == Counterparty("buyer", None)
    [line] = logged
    assert line.startswith("business_sale_client_missing ")
    assert BUSINESS_RNC not in line and me.name not in line


@pytest.mark.parametrize(
    "buyer_rnc", [None, BUSINESS_RNC], ids=["no buyer", "the Business is the buyer"]
)
def test_a_named_sale_that_shows_no_other_buyer_names_its_issuer_as_before(
    faker, logged, buyer_rnc
):
    """A person picked Venta and the Business is not the issuer: with no
    client printed the record keeps the party it kept before."""

    other = Party(faker.company(), SUPPLIER_RNC)
    found = _other("venta", other, Party(None, buyer_rnc))
    assert found == Counterparty("issuer", other.name)
    [line] = logged
    assert line.startswith("business_sale_client_fallback_issuer ")


def test_a_named_sale_with_a_printed_client_names_the_client(faker):
    client = Party(faker.company(), CLIENT_RNC)
    for issuer in (Party(faker.company(), None), Party(faker.company(), SUPPLIER_RNC)):
        assert _other("venta", issuer, client) == Counterparty("buyer", client.name)


QR = parse_dgii_url(URL)
SOURCE = str(uuid4())
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _extracted(value):
    return {
        "state": "known" if value else "unknown",
        "value": value,
        "origin": "extracted",
        "verified": False,
        "source_ids": [SOURCE],
    }


def _facts(rnc):
    data = BusinessFacts(fiscal=FiscalFacts()).model_dump(mode="json")
    data["fiscal"]["rnc"] = _extracted(rnc)
    return data


def test_the_qr_states_the_rnc_of_the_side_the_record_names():
    qr = QR.model_copy(update={"rnc_comprador": CLIENT_RNC})
    assert qr_counterparty_tax_id(qr, "buyer") == CLIENT_RNC
    assert qr_counterparty_tax_id(qr, "issuer") == qr.rnc_emisor
    assert qr_counterparty_tax_id(None, "buyer") is None


@pytest.mark.parametrize("printed", [OTHER_CLIENT_RNC, None])
def test_the_qr_buyer_wins_over_the_printed_buyer_on_a_sale(printed):
    qr = QR.model_copy(update={"rnc_comprador": CLIENT_RNC})
    filled = fill_from_qr(
        _facts(printed), qr, SOURCE, fill_amount=False, rnc_side="buyer"
    )
    rnc = filled["fiscal"]["rnc"]
    assert (rnc["value"], rnc["origin"]) == (CLIENT_RNC, "qr_decoded")


def test_a_sale_qr_with_no_buyer_never_puts_the_issuer_in_the_client_rnc():
    assert QR.rnc_comprador is None
    filled = fill_from_qr(
        _facts(CLIENT_RNC), QR, SOURCE, fill_amount=False, rnc_side="buyer"
    )
    rnc = filled["fiscal"]["rnc"]
    assert (rnc["value"], rnc["origin"]) == (CLIENT_RNC, "extracted")
    facts = BusinessFacts.model_validate(filled)
    saved = record_qr_checks(
        with_qr(None, QR, NOW),
        QR,
        facts,
        None,
        amount_is_total=True,
        rnc_side="buyer",
    )
    row = next(c for c in saved.checks if c.name == "qr_matches_read")
    assert "rnc" not in (row.read_vs_qr or {})
    assert row.state != "failed"


def test_a_sale_record_compares_its_client_rnc_with_the_qr_buyer():
    qr = QR.model_copy(update={"rnc_comprador": CLIENT_RNC})
    facts = BusinessFacts.model_validate(_facts(OTHER_CLIENT_RNC))
    held = facts.model_copy(
        update={
            "fiscal": facts.fiscal.model_copy(
                update={
                    "rnc": facts.fiscal.rnc.model_copy(update={"origin": "member_set"})
                }
            )
        }
    )
    saved = record_qr_checks(
        with_qr(None, qr, NOW),
        qr,
        held,
        None,
        amount_is_total=True,
        rnc_side="buyer",
    )
    row = next(c for c in saved.checks if c.name == "qr_matches_read")
    assert (row.state, row.code) == ("failed", "qr_differs")
    assert row.read_vs_qr["rnc"].model_dump() == {
        "read": OTHER_CLIENT_RNC,
        "qr": CLIENT_RNC,
    }


CLIENT_NAME = "DISTRIBUIDORA EJEMPLO SRL"


def _client_row(
    verification: Verification = "verificado", status: str = "ACTIVO"
) -> RncRecord:
    return RncRecord(
        CLIENT_RNC, CLIENT_NAME, None, status, date(2026, 10, 17), verification
    )


def _sale():
    record = next(r for r in practice_records() if r.document_type == "venta")
    rnc = record.facts.fiscal.rnc.model_copy(update={"value": CLIENT_RNC})
    return replace(
        record,
        facts=record.facts.model_copy(
            update={"fiscal": record.facts.fiscal.model_copy(update={"rnc": rnc})}
        ),
    )


@pytest.mark.parametrize(
    ("registry", "status", "warning"),
    [
        (MapRegistry({CLIENT_RNC: _client_row()}), "verificado", None),
        (
            MapRegistry({CLIENT_RNC: _client_row("no_activo", "SUSPENDIDO")}),
            "no_activo",
            "rnc_inactive",
        ),
        (MapRegistry({}), "sin_verificar", "rnc_unverified"),
    ],
    ids=["found active", "found inactive", "not found"],
)
def test_a_sale_line_gets_the_registry_check_a_purchase_line_gets(
    registry, status, warning
):
    sale = _sale()
    check, warnings = line_review(sale, registry)
    assert check["status"] == status
    assert check["line"] == sale.activity_id
    assert check["name"] == (None if status == "sin_verificar" else CLIENT_NAME)
    assert [item["code"] for item in warnings] == ([warning] if warning else [])
    manifest = one(sale, registry).manifest
    assert [row["status"] for row in manifest["rnc_checks"]] == [status]
    [line] = manifest["reconciliation"]
    assert line["rnc_check_status"] == status


def test_a_consumer_sale_with_no_client_rnc_is_not_warned_about():
    sale = next(
        r
        for r in practice_records()
        if r.document_type == "venta" and r.facts.fiscal.rnc.state == "unknown"
    )
    check, warnings = line_review(sale, MapRegistry({}))
    assert check["status"] == "sin_verificar"
    assert warnings == []


def test_the_reader_reads_the_client_name_beside_the_client_rnc(faker):
    name = faker.company()
    receipt = ReceiptDetails.model_validate(
        {"rnc": BUSINESS_RNC, "buyer_rnc": CLIENT_RNC, "buyer_name": name}
    )
    assert (receipt.buyer_name, receipt.buyer_rnc) == (name, CLIENT_RNC)
    assert ReceiptDetails().buyer_name is None
    described = ReceiptDetails.model_json_schema()["properties"]["buyer_name"][
        "description"
    ]
    assert "client or buyer" in described and "supplier" in described


def test_the_reader_instructions_name_the_client_name_rule():
    section = extractor._PROMPT.split("3. Supplier RNC and buyer RNC.")[1].split(
        "4. Fiscal number."
    )[0]
    assert "buyer_name is the name printed for the client or buyer" in section
    for label in ('"Cliente"', '"Razón social cliente"', '"Nombre cliente"'):
        assert label in section
    assert "A supplier name never goes in buyer_name" in section
