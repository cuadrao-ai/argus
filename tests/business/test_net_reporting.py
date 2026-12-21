import json
from dataclasses import replace
from decimal import Decimal
from uuid import UUID

import pytest
from argus.domain.business.amount_inheritance import inherit_amounts
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    FiscalFacts,
    Known,
    Unknown,
)
from argus.domain.business.dgii_validation import FiscalRecord
from argus.domain.business.document_money import signed_before_itbis
from argus.domain.business.export import sheet_rows
from argus.domain.business.month_close import (
    money_of,
    project_documents,
    read_fiscal,
    to_minor,
)
from argus.domain.business.receipt_amounts import read_amount_facts
from argus.domain.business.reporting import ReportRow
from argus.domain.business.reporting_file import _table_cell
from argus.domain.business.reporting_preferences import Presentation
from argus.domain.business.reporting_projection import project
from argus.domain.business.reporting_store import RecordedRecord
from argus.domain.ingestion.documents.models import ReceiptDetails

from tests.business import month_rows
from tests.business.split_cases import DAY, declared, following
from tests.business.test_business_export import activity
from tests.business.test_business_reporting_query import record, run
from tests.business.test_month_close import document
from tests.dgii import test_606_rule_table as table
from tests.dgii.test_packet import packet, practice_records


def known(value):
    return Known(value=value, origin="extracted", source_ids=(UUID(int=3),))


def facts(**changes):
    return BusinessFacts(
        amount=known("1280"),
        legal_tip=known("100"),
        fiscal=FiscalFacts(itbis=known("180")),
        **changes,
    )


def test_month_close_uses_net_after_legal_tip_and_keeps_informal_cost_gross():
    def tipped(**changes) -> FiscalRecord:
        record = month_rows.approved(
            document(total_minor=128000, itbis_minor=18000, **changes)
        )
        tip = record.facts.model_copy(update={"legal_tip": known("100")})
        return replace(record, facts=tip)

    def figure(record: FiscalRecord, name: str) -> int:
        return month_rows.block(month_rows.inicio([record]))[name]

    purchase = tipped(role="receipt")
    assert figure(purchase, "expense_before_itbis_minor") == 100000
    informal = tipped(role="receipt", sin_comprobante=True, ncf=None)
    assert figure(informal, "expense_before_itbis_minor") == 128000
    assert figure(tipped(), "income_before_itbis_minor") == 100000


def test_report_totals_keep_net_known_state_separate_from_gross():
    answer = run(
        [
            record(
                "one",
                gross_amount="1280.00",
                net_amount="1000.00",
                net_amount_source="calculated",
            ),
            record("two", gross_amount="50.00", net_amount=None),
        ]
    )
    totals = {total.basis: total for total in answer.totals}
    assert totals["document_family_amount"].amount == "1330.00"
    net = totals["document_net_family_amount"]
    assert (net.known_amount, net.amount, net.unknown_count, net.complete) == (
        "1000.00",
        None,
        1,
        False,
    )


def test_report_net_credit_adjustment_is_negative():
    answer = run(
        [
            record("one", net_amount="1000.00"),
            record(
                "credit",
                net_amount="200.00",
                document_kind="credit_note",
                adjustment_effect="known",
            ),
        ]
    )
    net = next(
        total for total in answer.totals if total.basis == "document_net_family_amount"
    )
    assert net.amount == "800.00"


def test_file_column_uses_server_net_and_columns_are_adjacent():
    row = record(net_amount="1000.00", gross_amount="1280.00", itbis_amount="180")
    assert _table_cell(row, "net_amount", "es-419") == Decimal("1000")
    order = Presentation().order
    assert order[order.index("net_amount") : order.index("net_amount") + 3] == (
        "net_amount",
        "itbis_amount",
        "gross_amount",
    )
    assert "itbis_amount" not in Presentation().hidden


def test_read_subtotal_stays_authoritative_for_month_close_and_sheet():
    purchase_facts = facts(net_amount=known("990"))
    parts = read_fiscal(
        {"business": {"facts": purchase_facts.model_dump(mode="json")}}, "DOP"
    )
    assert parts.net_amount_minor == 99000
    saved = FiscalRecord(
        activity_id=str(UUID(int=1)),
        activity_revision=1,
        draft_id="draft",
        approved_revision=1,
        occurred_on=document().occurred_on,
        amount="1280.00",
        currency="DOP",
        kind="expense",
        document_type="recibo",
        facts=purchase_facts,
        declaration=None,
        source_ids=(),
    )
    [row] = sheet_rows(
        [
            {
                "activity_id": str(UUID(int=1)),
                "occurred_on": "2026-10-05",
                "amount": "1280.00",
                "currency": "DOP",
                "kind": "expense",
                "personal": "no",
            }
        ],
        [saved],
        [],
        {},
    )
    assert row["Subtotal"] == "990.00"
    assert row["Total"] == "1280.00"
    assert list(row)[list(row).index("Subtotal") : list(row).index("Subtotal") + 3] == [
        "Subtotal",
        "ITBIS",
        "Total",
    ]


def test_a_sales_line_takes_its_net_and_a_credit_note_its_sign():
    sale = document(total_minor=128000, itbis_minor=18000, net_amount_minor=100000)
    assert signed_before_itbis(money_of(sale)) == 100000
    assert signed_before_itbis(money_of(replace(sale, ncf="B0400000001"))) == -100000


def test_registros_projects_read_net_difference_and_fiscal_override_separately():
    base = practice_records()[0]
    supplied = facts(net_amount=known("990"))
    declaration = base.declaration.model_copy(update={"itbis": "200.00"})
    approved = replace(
        base, facts=supplied, declaration=declaration, fiscal_overrides=("itbis",)
    )
    recorded = RecordedRecord(
        row=ReportRow(
            base.activity_id, 1, base.occurred_on, "expense", "DOP", 128000, "known"
        ),
        activity_json=json.dumps({"amount": "1280.00"}),
        approved=approved,
        settlement=None,
        sources=(),
    )
    result = project(recorded, None, {}, None)
    assert (result.net_amount, result.net_amount_source) == ("990", "read")
    assert result.amounts_difference == "10.00"
    assert result.itbis_amount == "180"
    assert result.inheritance["itbis"].value == "180"
    assert result.inheritance["itbis"].inherited is False
    # Approved: the Fecha pago is the saved one, whatever the Forma de pago.
    dated = supplied.model_copy(update={"occurred_on": known(base.occurred_on)})
    cash = declaration.model_copy(update={"payment_method": "01", "paid_on": None})
    row = replace(recorded, approved=replace(approved, facts=dated, declaration=cash))
    assert "paid_on" not in project(row, None, {}, None).inheritance


def test_negative_calculated_net_is_signed_without_changing_gross_totals():
    answer = run([record(net_amount="-25.00", gross_amount="100.00")])
    totals = {total.basis: total for total in answer.totals}
    assert totals["document_net_family_amount"].amount == "-25.00"
    assert totals["document_family_amount"].amount == "100.00"


def test_legacy_activity_total_keeps_read_tip_when_fact_total_is_unknown():
    purchase_facts = facts().model_copy(update={"amount": Unknown()})
    saved = activity(amount="1280.00", amount_minor=128000)
    [projected] = project_documents(
        [saved],
        [
            {
                "activity_id": saved["activity_id"],
                "resolution": {
                    "business": {"facts": purchase_facts.model_dump(mode="json")}
                },
            }
        ],
        {},
        "space",
    )
    assert projected.net_amount_minor == 100000
    assert projected.total_minor == 128000


@pytest.mark.parametrize(
    ("raw", "rounded"),
    [
        ("170.425", "170.43"),
        ("-1.005", "-1.01"),
        ("1.00499999999999999999999999999", "1.00"),
    ],
)
def test_report_keeps_exact_subcent_net_and_counts_it_half_up(raw, rounded):
    answer = run([record(net_amount=raw)])
    net = next(t for t in answer.totals if t.basis == "document_net_family_amount")
    assert answer.items[0].net_amount == raw
    assert (net.amount, net.unsupported_count, net.complete) == (rounded, 0, True)


def test_month_close_rounds_to_the_currency_minor_unit():
    assert to_minor("15.125", "DOP") == 1513
    assert to_minor("15.5", "JPY") == 16
    assert to_minor("15.1245", "BHD") == 15125


def test_read_subtotal_rounds_the_same_in_bienes_registros_inicio_and_the_606():
    purchase = table.record(base="15.12", itbis="0.00", occurred=DAY)
    read = read_amount_facts(ReceiptDetails(subtotal="15.125"), table.SOURCE)
    facts = purchase.facts.model_copy(update=read)
    declaration = inherit_amounts(
        facts, declared(facts, category="09", payment_method="01"), (), following("goods")
    )
    records = (replace(purchase, facts=facts, declaration=declaration),)

    _, rows = month_rows.rows(records)
    report = run(rows)
    net = next(t for t in report.totals if t.basis == "document_net_family_amount")
    goods = next(t for t in report.fiscal_totals if t.basis == "goods")
    month = month_rows.block(month_rows.inicio(records, "2026-09"))
    [line] = packet(records).rows["606"]

    assert facts.net_amount.value == report.items[0].net_amount == "15.125"
    assert net.amount == goods.amount == month["expense_before_itbis"] == "15.13"
    assert line[7:10] == ("", "15.13", "15.13")
