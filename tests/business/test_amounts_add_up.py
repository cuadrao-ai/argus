"""One rule says a receipt's amounts add up: the dossier's Montos check, the
606 and the Servicios and Bienes cards all allow a cent. A receipt the dossier
calls whole is never Faltan datos for its amounts. Only a split mismatch
blocks the 606; a Total mismatch still warns in the dossier."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from argus.domain.business.contracts.facts import Known
from argus.domain.business.dgii_export import (
    fiscal_manifest,
    line_assessments,
    line_values,
)
from argus.domain.business.dgii_validation import FiscalRecord, billed_is_net
from argus.domain.business.reporting_file import RecordsExport, build_file
from argus.domain.business.review_flags import amounts_check

from tests.business import test_registros_fiscal_totals as cards
from tests.business.test_missing_reasons import judged
from tests.business.test_records_file import report, source
from tests.dgii import test_606_rule_table as table


def receipt(subtotal: str, servicios: str, itbis: str, gap: str = "0") -> FiscalRecord:
    """A purchase whose Total is Servicios plus ITBIS plus ``gap``, with the
    Subtotal as printed."""

    subject = table.record(base=servicios, itbis=itbis, extra_gross=gap)
    facts = subject.facts.model_copy(
        update={"net_amount": Known(value=subtotal, origin="extracted", source_ids=(table.SOURCE,))}
    )
    return replace(subject, facts=facts)


#: Receipts the dossier calls whole whose 606 check was exact.
WHOLE = {
    # A Subtotal printed with three decimals; Servicios rounds it to the cent.
    "three_decimal_subtotal": receipt("4237.184", "4237.18", "762.69"),
    # A Total one cent above Subtotal plus ITBIS.
    "one_cent_above": receipt("98412.37", "98412.37", "17714.23", gap="0.01"),
    "one_cent_below": receipt("5120.45", "5120.45", "921.68", gap="-0.01"),
    # Servicios rounds half a cent up, so the net is half a cent off and the
    # Total exactly a cent: both comparisons sit on the edge of the rule.
    "half_cent_subtotal": receipt("847.455", "847.46", "152.54", gap="-0.01"),
}


def line(servicios: str, itbis: str) -> tuple[str, ...]:
    return (
        table.SUPPLIER, "1", "02", "B0100000123", "", "20261005", "",
        servicios, "", servicios, itbis, "0.00", "", "", itbis, "", "",
        "0.00", "", "", "", "", "01",
    )


#: The 606 line each one writes, as the exact rule wrote it.
LINES = {
    "three_decimal_subtotal": line("4237.18", "762.69"),
    "one_cent_above": line("98412.37", "17714.23"),
    "one_cent_below": line("5120.45", "921.68"),
    "half_cent_subtotal": line("847.46", "152.54"),
}

#: Receipts whose amounts miss by more than a cent.
APART = {
    "two_cents_above": receipt("3310.40", "3310.40", "595.87", gap="0.02"),
    "two_cents_below": receipt("3310.40", "3310.40", "595.87", gap="-0.02"),
    "subtotal_two_cents_from_servicios": receipt("3310.42", "3310.40", "595.87"),
}


@pytest.mark.parametrize("name", WHOLE)
def test_a_receipt_the_dossier_calls_whole_is_ready(name):
    subject = WHOLE[name]

    row = judged((subject,))

    assert amounts_check(subject.facts, subject.declaration).state == "adds_up"
    assert (row.ready, row.missing, row.missing_fields) == (True, (), ())


@pytest.mark.parametrize("name", WHOLE)
def test_the_606_writes_the_same_line(name):
    subject = WHOLE[name]

    verdicts = line_assessments((subject,), rnc=table.FILER, captured_on=table.TODAY)

    assert verdicts[subject.activity_id].issues is None
    assert line_values(subject) == LINES[name]


@pytest.mark.parametrize("name", ("two_cents_above", "two_cents_below"))
def test_a_total_mismatch_is_warned_but_exports_the_saved_amounts(name):
    subject = APART[name]
    declaration = subject.declaration.model_copy(
        update={"services_amount": "2000.00", "goods_amount": "1310.40"}
    )
    subject = replace(subject, declaration=declaration)
    matching = replace(
        subject,
        amount="3906.27",
        facts=subject.facts.model_copy(update={"amount": table.known("3906.27")}),
    )
    choice = RecordsExport(
        report=report(period={"kind": "custom", "from_date": "2026-10-01", "to_date": "2026-10-31"}),
        mode="dgii",
        format="csv",
    )

    def export(record):
        dataset = source(judged((record,)), approved={record.activity_id: record})
        return build_file(dataset, choice)

    check = amounts_check(subject.facts, declaration)
    assert check.state == "difference"
    assert abs(Decimal(check.difference)) == Decimal("0.02")
    assert (row := judged((subject,))).ready
    assert row.missing == ()

    _, lines = fiscal_manifest(
        (subject,), rnc=table.FILER, business_name="", start=date(2026, 10, 1),
        end=date(2026, 10, 31), captured_on=table.TODAY,
    )
    [annex] = lines["606"]
    assert annex[7:11] == ("2000.00", "1310.40", "3310.40", "595.87")
    baseline, mismatch = export(matching), export(subject)
    assert baseline.row_count == mismatch.row_count == 1
    assert mismatch.content == baseline.content


def test_a_split_mismatch_over_a_cent_still_holds_the_line():
    subject = APART["subtotal_two_cents_from_servicios"]

    verdicts = line_assessments((subject,), rnc=table.FILER, captured_on=table.TODAY)

    assert verdicts[subject.activity_id].issues == (
        {
            "code": "fiscal_invoice_total_conflict",
            "activity_id": subject.activity_id,
            "field": "amount",
        },
    )
    assert judged((subject,)).ready is False


@pytest.mark.parametrize(
    ("net", "servicios", "complete"),
    [
        ("847.455", "847.46", True),
        ("4237.184", "4237.18", True),
        ("3310.42", "3310.40", False),
    ],
)
def test_the_bienes_card_counts_a_blank_side_as_zero_within_a_cent(net, servicios, complete):
    answer = cards.run(
        [cards.purchase(net_amount=net, services_amount=servicios, goods_amount=None)]
    )

    goods, _services = cards.sides(answer)

    assert (goods.complete, goods.unknown_count) == (complete, 0 if complete else 1)


@pytest.mark.parametrize(
    ("servicios", "bienes", "net", "agrees"),
    [
        ("4237.18", None, "4237.184", True),
        ("4237.18", None, "4237.19", True),
        (None, "4237.18", "4237.17", True),
        ("100.00", "37.18", "137.19", True),
        ("847.46", None, "847.455", True),
        ("4237.18", None, "4237.20", False),
        ("4237.18", None, "4237.16", False),
        ("4237.18", None, None, False),
    ],
)
def test_servicios_and_bienes_are_the_net_within_a_cent(servicios, bienes, net, agrees):
    assert billed_is_net(servicios, bienes, net) is agrees

