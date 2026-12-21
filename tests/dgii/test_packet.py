import json
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from argus.domain.business.contracts.dgii import FiscalReview, PurchaseDeclaration
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    FiscalFacts,
    Known,
    Unknown,
)
from argus.domain.business.dgii_export import fiscal_manifest
from argus.domain.business.dgii_validation import FiscalRecord
from pydantic import ValidationError


def practice_records():
    root = Path(__file__).parent / "fixtures"
    inputs = json.loads((root / "practice-inputs.json").read_text())["records"]
    oracle = {
        item["id"]: item
        for item in json.loads((root / "practice-oracle.json").read_text())["records"]
    }
    result = []
    for index, item in enumerate(inputs, 1):
        data = oracle[item["record_id"]]
        value = FiscalReview.model_validate(item["input"])
        if item["record_id"] == "P04":
            value = value.model_copy(
                update={
                    "declaration": value.declaration.model_copy(
                        update={"purchase_activity_id": UUID(int=1)}
                    )
                }
            )

        def known(value, source_index=index):
            return (
                Known(
                    value=value,
                    origin="member_set",
                    source_ids=(UUID(int=source_index + 100),),
                )
                if value is not None
                else Unknown()
            )

        kind = (
            "refund"
            if item["record_id"] == "P04"
            else "expense"
            if value.declaration.form == "606"
            else "income"
        )
        facts = BusinessFacts(
            kind=known(kind),
            amount=known(data["gross"]),
            currency=known("DOP"),
            occurred_on=known(date.fromisoformat(data["date"])),
            fiscal=FiscalFacts(
                rnc=known(value.fiscal.rnc),
                ncf=known(value.fiscal.ncf),
                itbis=known(value.fiscal.itbis),
            ),
        )
        result.append(
            FiscalRecord(
                str(UUID(int=index)),
                1,
                str(UUID(int=index + 10)),
                2,
                date.fromisoformat(data["date"]),
                data["gross"],
                "DOP",
                kind,
                "venta" if value.declaration.form == "607" else "recibo",
                facts,
                value.declaration,
                (str(UUID(int=index + 100)),),
            )
        )
    return tuple(result)


@dataclass(frozen=True)
class Packet:
    manifest: dict
    rows: dict[str, list[tuple[str, ...]]]


def packet(records=None, **changes):
    return Packet(
        *fiscal_manifest(
            practice_records() if records is None else records,
            **{
                "rnc": "199990013",
                "business_name": "Taller Ensayo",
                "start": date(2026, 9, 1),
                "end": date(2026, 9, 30),
                "captured_on": date(2026, 10, 18),
                **changes,
            },
        )
    )


def test_practice_annex_rows_and_economic_reconciliation():
    result = packet()
    assert result.manifest["issues"] == []
    assert result.manifest["forms"]["606"]["record_count"] == 3
    assert result.manifest["forms"]["607"]["record_count"] == 1
    assert result.manifest["forms"]["606"]["status"] == "prepared_candidate"
    purchase = result.rows["606"]
    assert len(purchase) == 3
    assert all(len(row) == 23 for row in purchase)
    note = purchase[-1]
    assert (note[3], note[4], note[9], note[10], note[14], note[22]) == (
        "B0400000001",
        "B0100000001",
        "100.00",
        "18.00",
        "18.00",
        "06",
    )
    assert Decimal(note[9]) > 0
    totals = result.manifest["totals_dop"]
    assert {
        name: totals[name]
        for name in (
            "purchase_invoice_gross",
            "purchase_credit_gross",
            "purchase_net_gross",
            "606_unsigned_base",
            "606_unsigned_itbis",
            "606_net_base",
            "itbis_por_adelantar",
            "itbis_facturado",
            "sales_gross",
        )
    } == {
        "purchase_invoice_gross": "2006.00",
        "purchase_credit_gross": "118.00",
        "purchase_net_gross": "1888.00",
        "606_unsigned_base": "1600.00",
        "606_unsigned_itbis": "288.00",
        "606_net_base": "1400.00",
        "itbis_por_adelantar": "252.00",
        "itbis_facturado": "450.00",
        "sales_gross": "2950.00",
    }
    assert result.manifest["consumption_summary"] == {
        "count": 1,
        "base": "500.00",
        "itbis": "90.00",
        "gross": "590.00",
    }
    assert result.manifest["official_validation"] == "NOT RUN"
    assert result.manifest["submitted"] is False


def test_missing_rnc_produces_no_aplica():
    result = packet(rnc=None, start=date(2026, 10, 1), end=date(2026, 10, 17))
    assert {
        (form["status"], form["label"]) for form in result.manifest["forms"].values()
    } == {("no_aplica", "No aplica")}
    assert result.manifest["period_status"] == "DRY RUN"


@pytest.mark.parametrize(
    "field,column", [("itbis_cost", 13), ("itbis_proportionality", 12)]
)
def test_blank_optional_amount_stays_empty_and_valid(field, column):
    records = practice_records()
    first = replace(
        records[0],
        declaration=records[0].declaration.model_copy(update={field: None}),
    )
    result = packet((first, *records[1:]))
    assert result.manifest["forms"]["606"]["status"] == "prepared_candidate"
    assert result.rows["606"][0][column] == ""


def test_zero_optional_amount_prints_empty_and_required_itbis_stays_numeric():
    row = packet().rows["606"][0]
    assert row[7] == ""
    assert row[10] == "180.00"
    assert row[11] == "0.00"


def test_missing_itbis_blocks_the_annex_file():
    records = practice_records()
    first = records[0]
    fiscal = first.facts.fiscal.model_copy(update={"itbis": Unknown()})
    blocked = packet(
        (replace(first, facts=first.facts.model_copy(update={"fiscal": fiscal})),)
    )
    assert blocked.manifest["forms"]["606"]["status"] == "needs_review"
    assert any(issue["field"] == "itbis" for issue in blocked.manifest["issues"])


def test_duplicate_document_does_not_silently_claim_valid_second_expense():
    records = practice_records()
    duplicate = replace(records[0], activity_id=str(UUID(int=50)))
    result = packet((*records, duplicate))
    assert any(
        issue["code"] == "fiscal_duplicate_document"
        for issue in result.manifest["issues"]
    )
    assert result.manifest["forms"]["606"]["status"] == "needs_review"


def test_itbis_advance_is_billed_minus_cost_not_withholding():
    record = practice_records()[0]
    declaration = record.declaration.model_copy(
        update={"itbis_cost": "20.00", "itbis_withheld": "10.00"}
    )
    result = packet((replace(record, declaration=declaration),))
    assert result.rows["606"][0][14] == "160.00"


def test_credit_note_requires_actual_refund_original_and_tax_date():
    records = practice_records()
    credit = records[3]
    for update, code in [
        ({"actual_refund": False}, "fiscal_credit_settlement_required"),
        ({"modified_ncf": "B0100000099"}, "fiscal_credit_reference_conflict"),
    ]:
        result = packet(
            (
                *records[:3],
                replace(credit, declaration=credit.declaration.model_copy(update=update)),
                *records[4:],
            )
        )
        assert any(issue["code"] == code for issue in result.manifest["issues"])


@pytest.mark.parametrize("value", ["1.001", "1e2", "1,00", "-1", 1.1, "1|0", "1\n0"])
def test_money_and_identifiers_reject_unsafe_or_inexact_inputs(value):
    inputs = json.loads(
        (Path(__file__).parent / "fixtures/practice-inputs.json").read_text()
    )["records"][0]["input"]
    inputs["fiscal"]["itbis"] = value
    with pytest.raises(ValidationError):
        FiscalReview.model_validate(inputs)


def test_year_boundary_requires_one_month_and_current_month_stays_dry_run():
    assert (
        packet(start=date(2026, 12, 1), end=date(2027, 1, 1)).manifest["forms"]["606"][
            "status"
        ]
        == "needs_review"
    )
    assert packet(captured_on=date(2026, 9, 30)).manifest["period_status"] == "DRY RUN"


@pytest.mark.parametrize(
    "changes",
    [
        {"end": date(2026, 9, 17)},
        {"captured_on": date(2026, 9, 30)},
    ],
    ids=["partial month", "month still open"],
)
def test_an_open_or_partial_month_prepares_from_what_is_there(changes):
    """Cuadrao may not hold the whole month: a form is prepared from the records
    it has, and the period stays a dry run instead of a blocking issue."""
    result = packet(**changes)
    assert result.manifest["period_status"] == "DRY RUN"
    assert all(issue["field"] != "period" for issue in result.manifest["issues"])
    assert result.manifest["forms"]["606"]["status"] == "prepared_candidate"
    assert result.manifest["reconciliation"]


def test_small_consumption_sale_is_summary_only_instead_of_no_operations():
    result = packet((practice_records()[-1],))
    assert result.manifest["forms"]["607"]["status"] == "summary_only"
    assert result.manifest["consumption_summary"]["count"] == 1
    empty = packet(())
    assert empty.manifest["forms"]["607"]["status"] == "no_operations"


def test_formatted_legacy_ids_share_identity_without_changing_source_facts():
    records = practice_records()
    first = records[0]
    fiscal = first.facts.fiscal.model_copy(
        update={
            "rnc": first.facts.fiscal.rnc.model_copy(update={"value": "199-99002-1"}),
            "ncf": first.facts.fiscal.ncf.model_copy(update={"value": "b0100000001"}),
        }
    )
    legacy = replace(first, facts=first.facts.model_copy(update={"fiscal": fiscal}))
    result = packet((legacy,))
    assert result.manifest["issues"] == []
    assert result.rows["606"][0][:4] == ("199990021", "1", "09", "B0100000001")
    assert legacy.facts.fiscal.rnc.value == "199-99002-1"
    duplicate = replace(first, activity_id=str(UUID(int=77)))
    blocked = packet((legacy, duplicate))
    assert (
        len(
            [
                issue
                for issue in blocked.manifest["issues"]
                if issue["code"] == "fiscal_duplicate_document"
            ]
        )
        == 2
    )


def test_legacy_tax_precision_is_reported_without_rounding():
    first = practice_records()[0]
    fiscal = first.facts.fiscal.model_copy(
        update={"itbis": first.facts.fiscal.itbis.model_copy(update={"value": "180.001"})}
    )
    result = packet(
        (replace(first, facts=first.facts.model_copy(update={"fiscal": fiscal})),)
    )
    assert result.manifest["forms"]["606"]["status"] == "needs_review"
    assert any(
        issue["code"] == "fiscal_amount_precision_or_limit"
        for issue in result.manifest["issues"]
    )


def period_records():
    root = Path(__file__).parent / "fixtures"
    payload = json.loads((root / "period-202609-records.json").read_text())
    records = []
    for index, item in enumerate(payload["records"], 1):
        value = FiscalReview.model_validate(item["input"])
        if item["refund_of"] is not None:
            value = value.model_copy(
                update={
                    "declaration": value.declaration.model_copy(
                        update={"purchase_activity_id": UUID(int=item["refund_of"] + 1)}
                    )
                }
            )

        def known(raw, source_index=index):
            return Known(
                value=raw,
                origin="member_set",
                source_ids=(UUID(int=source_index + 100),),
            )

        occurred = date.fromisoformat(item["occurred_on"])
        facts = BusinessFacts(
            kind=known(item["kind"]),
            amount=known(item["gross"]),
            currency=known("DOP"),
            occurred_on=known(occurred),
            fiscal=FiscalFacts(
                rnc=known(value.fiscal.rnc),
                ncf=known(value.fiscal.ncf),
                itbis=known(value.fiscal.itbis),
            ),
        )
        records.append(
            FiscalRecord(
                str(UUID(int=index)),
                1,
                str(UUID(int=index + 50)),
                2,
                occurred,
                item["gross"],
                "DOP",
                item["kind"],
                "venta" if value.declaration.form == "607" else "recibo",
                facts,
                value.declaration,
                (str(UUID(int=index + 100)),),
            )
        )
    return tuple(records), payload


def period_packet():
    records, payload = period_records()
    return Packet(
        *fiscal_manifest(
            records,
            rnc=payload["filer_rnc"],
            business_name=payload["business_name"],
            start=date.fromisoformat(payload["start"]),
            end=date.fromisoformat(payload["end"]),
            captured_on=date.fromisoformat(payload["captured_on"]),
        )
    )


def test_seeded_month_rows_match_reference_lines():
    """Rows keep the order of the supplied records.

    The annex does not define a row order. The reference lines are that entry order.
    """
    root = Path(__file__).parent / "fixtures"
    result = period_packet()
    assert result.manifest["issues"] == []
    for form in ("606", "607"):
        assert result.manifest["forms"][form]["status"] == "prepared_candidate"
        reference = (root / f"period-202609-{form}.txt").read_text().splitlines()[1:]
        assert [tuple(line.split("|")) for line in reference] == result.rows[form]
    for number in ("B0100009876", "B0400000310"):
        fields = next(row for row in result.rows["606"] if number in row)
        assert (fields[6], fields[11], fields[17]) == ("", "0.00", "0.00")


@pytest.mark.parametrize(
    ("answer", "disposition", "reason"),
    [
        (None, "excluded", "personal"),
        (False, "excluded", "personal"),
        (True, "606", "included"),
    ],
)
def test_personal_purchase_enters_the_606_only_with_the_accountants_yes(
    answer, disposition, reason
):
    records = practice_records()
    business = packet()
    modified = {
        str(record.declaration.purchase_activity_id)
        for record in records
        if isinstance(record.declaration, PurchaseDeclaration)
    }
    [purchase] = [
        record
        for record, item in zip(records, business.manifest["reconciliation"], strict=True)
        if item["disposition"] == "606"
        and record.kind == "expense"
        and record.activity_id not in modified
    ]
    personal = tuple(
        replace(record, personal=True, include_606=answer)
        if record is purchase
        else record
        for record in records
    )
    result = packet(personal)
    [item] = [
        row
        for row in result.manifest["reconciliation"]
        if row["activity_id"] == purchase.activity_id
    ]
    assert (item["disposition"], item["reason"]) == (disposition, reason)
    assert result.manifest["issues"] == []
    excluded = disposition == "excluded"
    assert result.manifest["forms"]["606"]["record_count"] == 3 - excluded
    business_gross = Decimal(business.manifest["totals_dop"]["purchase_invoice_gross"])
    assert Decimal(result.manifest["totals_dop"]["purchase_invoice_gross"]) == (
        business_gross - Decimal(purchase.amount) if excluded else business_gross
    )


def test_a_personal_sale_stays_out_of_the_607_whatever_the_606_answer():
    records = practice_records()
    business = packet()
    [sale] = [
        record
        for record, item in zip(records, business.manifest["reconciliation"], strict=True)
        if item["disposition"] == "607"
    ]
    result = packet(
        tuple(
            replace(record, personal=True, include_606=True) if record is sale else record
            for record in records
        )
    )
    [item] = [
        row
        for row in result.manifest["reconciliation"]
        if row["activity_id"] == sale.activity_id
    ]
    assert (item["disposition"], item["reason"]) == ("excluded", "personal")
    assert result.manifest["forms"]["607"]["record_count"] == 0
    assert Decimal(result.manifest["totals_dop"]["sales_gross"]) == Decimal(
        business.manifest["totals_dop"]["sales_gross"]
    ) - Decimal(sale.amount)
