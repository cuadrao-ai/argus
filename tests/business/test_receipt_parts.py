from uuid import UUID

import pytest
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    BusinessResolution,
    Known,
    ReceiptLine,
)
from argus.domain.business.document_type import direction, kind_disagrees
from argus.domain.business.purchase_review import line_split
from argus.domain.business.receipt_parts import PartRead, fill_parts

FIRST = UUID(int=1)
SECOND = UUID(int=2)
MEMBER = UUID(int=3)


def amount(value: str, source: UUID, origin="extracted") -> Known:
    return Known(value=value, origin=origin, source_ids=(source,))


@pytest.mark.parametrize(
    ("left", "right", "expected", "sources", "mismatches"),
    [
        (None, "100", "100", (SECOND,), ()),
        ("100", "100", "100", (FIRST, SECOND), ()),
        ("100", "200", None, (FIRST, SECOND), ("amount",)),
    ],
)
def test_fill_amount_from_two_readings(left, right, expected, sources, mismatches):
    first = BusinessFacts(amount=amount(left, FIRST)) if left else BusinessFacts()
    second = BusinessFacts(amount=amount(right, SECOND))
    filled = fill_parts((PartRead(first, "recibo"), PartRead(second, "recibo")))
    assert filled.facts.amount.value == expected
    assert filled.facts.amount.source_ids == sources
    assert filled.mismatched_fields == mismatches


def test_conflicting_printed_lines_stay_on_the_originals_only():
    def reading(source: UUID, goods: str, services: str) -> PartRead:
        lines = (
            ReceiptLine(kind="good", amount=goods),
            ReceiptLine(kind="service", amount=services),
        )
        return PartRead(
            BusinessFacts(
                lines=Known(value=lines, source_ids=(source,), origin="extracted")
            ),
            "recibo",
        )

    reads = (reading(FIRST, "40", "60"), reading(SECOND, "75", "25"))
    joined = fill_parts(reads)
    assert joined.facts.lines.value is None
    assert joined.facts.lines.source_ids == (FIRST, SECOND)
    assert line_split(joined.facts, "100") is None
    assert joined.mismatched_fields == ()
    assert [line_split(part.facts, "100") for part in reads] == [
        ("60.00", "40.00"),
        ("25.00", "75.00"),
    ]


def test_fill_never_overwrites_a_person_set_value():
    first = BusinessFacts(amount=amount("100", FIRST))
    second = BusinessFacts(amount=amount("200", SECOND))
    person = BusinessFacts(amount=amount("125", MEMBER, "member_set"))
    filled = fill_parts(
        (PartRead(first, "recibo"), PartRead(second, "recibo")), person=person
    )
    assert filled.facts.amount.value == "125"
    assert filled.facts.amount.source_ids == (MEMBER,)
    assert filled.mismatched_fields == ()


@pytest.mark.parametrize(
    ("left", "right", "expected", "mismatches"),
    [
        (None, "venta", "venta", ()),
        ("venta", "venta", "venta", ()),
        ("recibo", "venta", None, ("document_type",)),
    ],
)
def test_fill_direction_has_the_same_rule(left, right, expected, mismatches):
    filled = fill_parts(
        (PartRead(BusinessFacts(), left), PartRead(BusinessFacts(), right))
    )
    assert filled.document_type == expected
    assert filled.mismatched_fields == mismatches


def test_direction_resolution_keeps_a_person_set_choice():
    person = BusinessFacts(
        kind=Known(value="income", origin="member_set", source_ids=(MEMBER,))
    )
    filled = fill_parts(
        (PartRead(BusinessFacts(), "recibo"), PartRead(BusinessFacts(), "venta")),
        person=person,
    )
    assert filled.document_type == "venta"
    assert filled.mismatched_fields == ()


def test_stored_blank_direction_never_defaults_to_a_purchase():
    resolution = BusinessResolution(
        document_type=None,
        facts=BusinessFacts(
            kind=Known(value="income", origin="extracted", source_ids=(FIRST,))
        ),
        part_mismatches=("document_type",),
    )
    assert resolution.model_dump()["document_type"] is None
    assert direction(resolution.document_type) is None
    assert not kind_disagrees(resolution.document_type, resolution.facts)


def test_registros_does_not_turn_a_missing_direction_into_a_purchase():
    import json
    from dataclasses import replace

    from argus.domain.business.reporting_projection import project

    from tests.business.test_net_reporting import (
        RecordedRecord,
        ReportRow,
        practice_records,
    )

    base = practice_records()[0]
    row = RecordedRecord(
        row=ReportRow(
            base.activity_id, 1, base.occurred_on, "expense", "DOP", 128000, "known"
        ),
        activity_json=json.dumps({"amount": "1280.00"}),
        approved=replace(base, document_type=None),
        settlement=None,
        sources=(),
    )
    assert project(row, None, {}, None).family is None
