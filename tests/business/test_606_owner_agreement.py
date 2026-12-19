"""Compare the existing 606 decisions before changing who owns them."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from argus.domain.business.dgii_export import fiscal_manifest, line_assessments
from argus.domain.business.reporting_projection import project, readiness

from tests.business.month_rows import recorded
from tests.dgii import test_606_rule_table as table
from tests.dgii.test_packet import practice_records

# The existing ITBIS ceiling fixture, with a linked credit using the same
# excess rate. All four decisions are applicable to the credit.
CREDIT_OVER_CAP = table.credit(itbis="30.00")
PRACTICE = practice_records()
FOREIGN = replace(table.record(), currency="USD")


CASES = (
    [
        pytest.param(PRACTICE, item, "199990013", date(2026, 10, 18), id=f"seed-{index}")
        for index, item in enumerate(PRACTICE)
        if item.declaration.form == "606"
    ]
    + [
        pytest.param(
            case.records,
            case.subject,
            table.FILER,
            table.TODAY,
            id=f"rule-{index}-{case.name}",
        )
        for index, case in enumerate(table.CASES)
    ]
    + [
        pytest.param(
            CREDIT_OVER_CAP,
            CREDIT_OVER_CAP[0],
            table.FILER,
            table.TODAY,
            id="linked-purchase-credit-over-itbis-cap",
        ),
        pytest.param(
            (FOREIGN,),
            FOREIGN,
            table.FILER,
            table.TODAY,
            id="foreign-currency-explicit-rate-hold",
        ),
    ]
)


def answers(records, subject, filer, captured_on):
    by_id = {item.activity_id: item for item in records}
    start, end = table.month_of(subject)
    manifest, _ = fiscal_manifest(
        records,
        rnc=filer,
        business_name="",
        start=start,
        end=end,
        captured_on=captured_on,
    )
    assessment = line_assessments(records, rnc=filer, captured_on=captured_on)
    bridge = next(
        item
        for item in manifest["reconciliation"]
        if item["activity_id"] == subject.activity_id
    )
    if bridge["disposition"] == "excluded":
        return {"disposition": "excluded", "reason": bridge["reason"]}
    # The fiscal fixtures include values above the ledger's storage limit.
    # Projection reads the approved gross, not this synthetic ledger amount.
    entry = replace(recorded(replace(subject, amount="0.00")), approved=subject)
    row = project(entry, None, by_id, filer)
    ready, reasons = readiness(row, assessment[subject.activity_id])
    credit = row.adjustment_effect
    return {
        "disposition": bridge["disposition"],
        "reason": bridge["reason"],
        "ready": ready,
        "named_reasons": [reason for reason in reasons if reason != "detail_missing"],
        "only_unnamed": reasons == ("detail_missing",),
        "stage": row.stage,
        "technical": row.technical_state,
        "credit": credit,
    }


BASELINE = json.loads(
    Path(__file__).with_name("fixtures").joinpath("606_owner_agreement.json").read_text()
)


@pytest.mark.parametrize(
    ("name", "inputs"), [pytest.param(case.id, case.values, id=case.id) for case in CASES]
)
def test_606_answers_keep_their_independent_baselines(name, inputs):
    assert answers(*inputs) == BASELINE[name]


def test_named_purchase_credit_reason_does_not_add_detail_missing():
    subject, original = table.credit(actual_refund=False)
    records = (subject, original)
    assessment = line_assessments(records, rnc=table.FILER, captured_on=table.TODAY)
    row = project(
        recorded(subject), None, {r.activity_id: r for r in records}, table.FILER
    )
    assert row.adjustment_effect == "unknown"
    assert readiness(row, assessment[subject.activity_id]) == (
        False,
        ("credit_note_reference",),
    )
