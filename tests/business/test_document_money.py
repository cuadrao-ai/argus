"""One owner for what a document costs and credits, one totals path for Inicio
and Registros (#2865)."""

import json
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID

import pytest
from argus.domain.business.contracts.facts import BusinessFacts, FiscalFacts, Known
from argus.domain.business.dgii_line import qr_hold
from argus.domain.business.dgii_validation import FiscalRecord
from argus.domain.business.document_money import (
    DocumentMoney,
    before_itbis,
    creditable_itbis,
    itbis,
    money_totals,
    purchase_cost,
)
from argus.domain.business.month_close import (
    formato_totals,
    month_period,
    project_documents,
)
from argus.domain.business.reporting import ReportRow
from argus.domain.business.reporting_projection import project
from argus.domain.business.reporting_store import RecordedRecord
from faker import Faker

from tests.business.test_business_export import activity
from tests.business.test_business_reporting_query import run
from tests.business.test_ncf_type_witness import qr

fake = Faker("es_MX")
Faker.seed(2865)

DAY = date(2026, 10, 15)
MONTH = month_period("2026-10")


def number(code: str) -> str:
    return code + fake.numerify("#" * (8 if code.startswith("B") else 10))


def money(family="purchase", code="B01", **changes) -> DocumentMoney:
    net = fake.random_int(1_000, 900_000)
    tax = net * 18 // 100
    values = dict(
        family=family,
        currency="DOP",
        number=number(code) if code else None,
        sin_comprobante=code is None,
        credit=code is not None and code[1:] in ("04", "34"),
        total_minor=net + tax,
        net_minor=net,
        itbis_minor=tax,
    )
    return DocumentMoney(**(values | changes))


@pytest.mark.parametrize(
    ("family", "code", "costs_total"),
    [
        ("purchase", "B01", False),
        ("purchase", "E31", False),
        ("purchase", "B02", True),
        ("purchase", "E32", True),
        ("purchase", None, True),
        ("purchase", "B04", False),
        ("sale", "B01", False),
        ("sale", "B02", False),
    ],
    ids=[
        "B01",
        "E31",
        "B02",
        "E32",
        "sin-comprobante",
        "credit-note",
        "sale",
        "sale-B02",
    ],
)
def test_a_document_costs_and_credits_by_its_own_comprobante(family, code, costs_total):
    document = money(family, code)
    if family == "purchase":
        expected_cost = document.total_minor if costs_total else document.net_minor
        expected_credit = 0 if costs_total else document.itbis_minor
        assert (purchase_cost(document), creditable_itbis(document)) == (
            expected_cost,
            expected_credit,
        )
    else:
        expected_cost, expected_credit = document.net_minor, document.itbis_minor
    assert (before_itbis(document), itbis(document)) == (expected_cost, expected_credit)


def test_a_credit_note_subtracts_from_its_family_totals():
    original, credit = money(code="B01"), money(code="B04")
    totals = money_totals([original, credit], "net_amount")
    assert totals["DOP", "expense"].amount_minor == original.net_minor - credit.net_minor


def test_unknown_itbis_on_a_consumer_purchase_still_credits_a_known_zero():
    consumer = money(code="B02", itbis_minor=None)
    total = money_totals([consumer], "itbis")["DOP", "expense"]
    assert (total.amount_minor, total.complete) == (0, True)


def known(value):
    return Known(value=value, origin="extracted", source_ids=(UUID(int=3),))


def fiscal_record(index: int, kind: str, total: str, itbis_text: str, code: str | None):
    comprobante = (
        {"ncf": known(number(code)), "rnc": known(fake.numerify("1########"))}
        if code is not None
        else {}
    )
    fiscal = FiscalFacts(itbis=known(itbis_text), **comprobante)
    facts = BusinessFacts(
        amount=known(total),
        currency=known("DOP"),
        occurred_on=known(DAY),
        fiscal=fiscal,
        receipt_state=known("informal_receipt" if code is None else "fiscal_receipt"),
        counterparty=known(fake.company()),
    )
    return FiscalRecord(
        activity_id=str(UUID(int=index)),
        activity_revision=1,
        draft_id=str(UUID(int=index + 100)),
        approved_revision=1,
        occurred_on=DAY,
        amount=total,
        currency="DOP",
        kind=kind,
        document_type="venta" if kind == "income" else "recibo",
        facts=facts,
        declaration=None,
        source_ids=(),
    )


def minor(text: str) -> int:
    return int(Decimal(text) * 100)


def inicio(records) -> tuple[int, int]:
    """The Inicio path: activities and their drafts, projected and counted."""

    activities = [
        activity(
            activity_id=record.activity_id,
            kind=record.kind,
            amount=record.amount,
            amount_minor=minor(record.amount),
            occurred_at=datetime(2026, 10, 15, 16, tzinfo=timezone.utc),
        )
        for record in records
    ]
    resolutions = [
        {
            "activity_id": record.activity_id,
            "resolution": {
                "business": {
                    "document_type": record.document_type,
                    "facts": record.facts.model_dump(mode="json"),
                }
            },
        }
        for record in records
    ]
    documents = project_documents(activities, resolutions, {}, "space")
    figures = formato_totals(documents, *MONTH)["DOP"]
    return figures.expense_before_itbis, figures.itbis_paid


def registros(records) -> tuple[int, int]:
    """The Registros path: the same records projected as rows and queried."""

    rows = [
        project(
            RecordedRecord(
                row=ReportRow(
                    record.activity_id,
                    1,
                    DAY,
                    record.kind,
                    "DOP",
                    minor(record.amount),
                    "known",
                ),
                activity_json=json.dumps({"amount": record.amount}),
                approved=record,
                settlement=None,
                sources=(),
            ),
            None,
            {},
            None,
        )
        for record in records
    ]
    answer = run(rows)
    [net] = [
        total
        for total in answer.totals
        if (total.basis, total.kind) == ("document_net_family_amount", "expense")
    ]
    [tax] = [
        total
        for total in answer.fiscal_totals
        if (total.basis, total.kind) == ("itbis", "expense")
    ]
    assert net.complete and tax.complete
    return net.amount_minor, tax.amount_minor


@pytest.fixture
def documents():
    """Every comprobante a purchase can carry, plus a sale, with Faker amounts."""

    def amounts():
        net = Decimal(fake.random_int(100_00, 90_000_00)) / 100
        tax = (net * Decimal("0.18")).quantize(Decimal("0.01"))
        return str(net + tax), str(tax)

    return [
        fiscal_record(index, kind, *amounts(), code)
        for index, (kind, code) in enumerate(
            [
                ("expense", "B01"),
                ("expense", "E31"),
                ("expense", "B02"),
                ("expense", "E32"),
                ("expense", None),
                ("income", "B01"),
            ],
            1,
        )
    ]


def test_inicio_and_registros_count_the_same_purchases_the_same(documents):
    assert inicio(documents) == registros(documents)


def test_a_consumer_purchase_costs_its_total_on_both_screens():
    records = [
        fiscal_record(1, "expense", "500.00", "76.27", "B02"),
        fiscal_record(2, "expense", "11800.00", "1800.00", "B01"),
    ]
    assert inicio(records) == registros(records) == (10_500_00, 1_800_00)


def test_a_sin_comprobante_purchase_credits_no_itbis_on_either_screen():
    record = fiscal_record(1, "expense", "1180.00", "180.00", None)
    assert inicio([record]) == registros([record]) == (1_180_00, 0)


def test_a_purchase_its_qr_holds_counts_like_any_other_held_record():
    """``dgii_line.qr_hold`` keeps the record off the 606 file, not out of the
    month's money: both screens count it by the number it was saved with."""

    record = fiscal_record(1, "expense", "500.00", "76.27", "B02")
    held = replace(record, dgii_qr=qr(number("E31")))
    assert qr_hold(held) is not None
    assert inicio([held]) == registros([held]) == registros([record])


def test_the_row_keeps_the_itbis_its_document_prints():
    record = fiscal_record(1, "expense", "500.00", "76.27", "B02")
    row = project(
        RecordedRecord(
            ReportRow(record.activity_id, 1, DAY, "expense", "DOP", 50000, "known"),
            json.dumps({"amount": record.amount}),
            record,
            None,
            (),
        ),
        None,
        {},
        None,
    )
    assert (row.net_amount, row.itbis_amount) == ("423.73", "76.27")
