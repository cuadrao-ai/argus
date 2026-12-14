"""One owner for what a document costs and credits (#2865), and one list of
accepted documents whose month money Inicio and Registros both count (#2876)."""

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    FiscalFacts,
    Known,
    WholeBusinessShare,
)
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
from argus.domain.business.month_close import Settlement
from argus.domain.business.reporting import ReportRow
from argus.domain.business.reporting_projection import project
from argus.domain.business.reporting_store import RecordedRecord
from faker import Faker

from tests.business import month_rows
from tests.business.test_ncf_type_witness import qr
from tests.dgii.test_packet import practice_records

fake = Faker("es_MX")
Faker.seed(2865)

DAY = date(2026, 10, 15)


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


def inicio(records) -> tuple[int, int]:
    """Inicio's month: its expense before ITBIS and its ITBIS paid."""

    dop = month_rows.block(month_rows.inicio(records))
    return dop["expense_before_itbis_minor"], dop["itbis_paid_minor"]


def registros(records) -> tuple[int, int]:
    """Registros' cards for the same month: the purchases' known amounts."""

    return month_rows.registros(records).get(("DOP", "expense"), (0, 0))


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


def typed(record: FiscalRecord, receipt_state: str | None = "no_receipt") -> RecordedRecord:
    """``record`` as a person typed it before typing was retired: no file and
    no fiscal number, its amount and ITBIS known."""

    fiscal = record.facts.fiscal.model_copy(
        update={"ncf": FiscalFacts().ncf, "ecf": FiscalFacts().ecf}
    )
    facts = record.facts.model_copy(
        update={
            "fiscal": fiscal,
            "receipt_state": known(receipt_state)
            if receipt_state
            else BusinessFacts().receipt_state,
        }
    )
    return replace(month_rows.recorded(replace(record, facts=facts)), sources=())


@pytest.mark.parametrize(
    ("receipt_state", "counted"),
    [("no_receipt", (1_180_00, 0)), (None, (1_000_00, 180_00))],
    ids=["no-receipt", "never-said"],
)
def test_a_typed_purchase_counts_its_net_and_its_itbis_together(receipt_state, counted):
    """One record counts whole: the rule that admits its ITBIS admits its
    amount before ITBIS. Sin comprobante, its ITBIS cannot be credited, so it
    costs its whole total."""

    record = typed(fiscal_record(1, "expense", "1180.00", "180.00", "B01"), receipt_state)
    [row] = month_rows.rows([record])[1]
    assert (row.date_basis, row.fiscal_number) == ("activity_effective", None)
    assert inicio([record]) == registros([record]) == counted
    assert month_rows.block(month_rows.inicio([record]))["documents_counted"] == 1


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


def renumbered(
    record: FiscalRecord, activity_id: str, number: str, **changes
) -> FiscalRecord:
    """A copy of ``record`` as another activity with another fiscal number,
    an e-NCF on ``ecf`` and a paper NCF on ``ncf``."""

    field = "ecf" if number.startswith("E") else "ncf"
    fiscal = record.facts.fiscal.model_copy(
        update={
            "ncf": FiscalFacts().ncf,
            field: record.facts.fiscal.ncf.model_copy(update={"value": number}),
        }
    )
    facts = record.facts.model_copy(update={"fiscal": fiscal})
    return replace(record, activity_id=activity_id, facts=facts, **changes)


def every_kind() -> list[RecordedRecord]:
    """One accepted document of every kind in September 2026, dated by its
    comprobante, one that arrived in September with an August comprobante,
    and a purchase typed with no file and no number."""

    purchase, _other, consumer, refund, sale, consumer_sale = practice_records()
    e31 = renumbered(purchase, str(UUID(int=31)), "E31" + fake.numerify("#" * 10))
    e34 = renumbered(
        refund,
        str(UUID(int=34)),
        "E34" + fake.numerify("#" * 10),
        declaration=refund.declaration.model_copy(
            update={
                "purchase_activity_id": UUID(e31.activity_id),
                "modified_ncf": e31.facts.fiscal.ecf.value,
            }
        ),
    )
    malformed = renumbered(purchase, str(UUID(int=41)), "B01-0001")
    owner = Known(
        value=WholeBusinessShare(kind="none"),
        origin="owner_stated",
        source_ids=(UUID(int=2876),),
    )
    personal = replace(
        renumbered(purchase, str(UUID(int=51)), "B01" + fake.numerify("#" * 8)),
        facts=purchase.facts.model_copy(update={"business_share": owner}),
    )
    dollars = replace(
        renumbered(sale, str(UUID(int=61)), "B01" + fake.numerify("#" * 8)),
        currency="USD",
        facts=sale.facts.model_copy(
            update={"currency": sale.facts.currency.model_copy(update={"value": "USD"})}
        ),
    )
    held = replace(
        renumbered(consumer, str(UUID(int=71)), "B02" + fake.numerify("#" * 8)),
        dgii_qr=qr("E31" + fake.numerify("#" * 10)),
    )
    august = replace(
        renumbered(purchase, str(UUID(int=81)), "B01" + fake.numerify("#" * 8)),
        facts=purchase.facts.model_copy(
            update={
                "occurred_on": purchase.facts.occurred_on.model_copy(
                    update={"value": date(2026, 8, 28)}
                )
            }
        ),
    )
    records = [
        purchase,
        e31,
        consumer,
        renumbered(consumer, str(UUID(int=32)), "E32" + fake.numerify("#" * 10)),
        malformed,
        refund,
        e34,
        sale,
        renumbered(sale, str(UUID(int=33)), "E31" + fake.numerify("#" * 10)),
        consumer_sale,
        personal,
        dollars,
        held,
        august,
    ]
    return [
        month_rows.recorded(
            record,
            Settlement("cobrado", record.occurred_on, "transferencia")
            if record.kind == "income"
            else None,
        )
        for record in records
    ] + [typed(replace(purchase, activity_id=str(UUID(int=91))))]


@pytest.mark.parametrize("month", ["2026-08", "2026-09"])
def test_inicio_counts_the_money_registros_counts_for_every_kind_of_document(month):
    """The invariant: one list of accepted documents, so the month's figures on
    Inicio are the Registros totals in each currency, whatever the kind, and
    each record counts whole."""

    records = every_kind()
    _held, rows = month_rows.rows(records)
    by_id = {row.linked_activity_ids[0]: row for row in rows}
    refunds = {str(UUID(int=4)), str(UUID(int=34))}
    assert {by_id[refund].adjustment_effect for refund in refunds} == {"known"}
    assert qr_hold(records[12].approved) is not None

    answer = month_rows.inicio(records, month)
    assert month_rows.inicio_figures(answer) == month_rows.registros(records, month)


def test_the_month_counts_every_accepted_document_by_its_comprobante_date():
    """An e-CF sale is income, a purchase accepted with a malformed number is
    an expense, a linked refund subtracts, a typed purchase counts whole, and a
    Personal purchase stays out. The August comprobante that arrived in
    September counts in August."""

    september = month_rows.inicio(every_kind(), "2026-09")
    dop, usd = month_rows.block(september), month_rows.block(september, "USD")
    # Income: B01, E31 and B02 sales. Expense: B01, E31 and the malformed
    # number at their net, the B02, E32 and QR-held B02 and the typed sin
    # comprobante purchase at their total, less the two refunds' net. ITBIS
    # paid: the three creditable purchases' ITBIS less the refunds'.
    assert (dop["income_before_itbis_minor"], dop["itbis_charged_minor"]) == (
        2000_00 + 2000_00 + 500_00,
        360_00 + 360_00 + 90_00,
    )
    assert (dop["expense_before_itbis_minor"], dop["itbis_paid_minor"]) == (
        3 * 1000_00 + 3 * 236_00 + 1180_00 - 2 * 100_00,
        3 * 180_00 - 2 * 18_00,
    )
    assert usd["income_before_itbis_minor"] == 2000_00
    assert dop["documents_counted"] == dop["documents_total"] == 10
    [august] = month_rows.inicio(every_kind(), "2026-08")["currencies"]
    assert (august["expense_before_itbis_minor"], august["documents_total"]) == (
        1000_00,
        1,
    )
