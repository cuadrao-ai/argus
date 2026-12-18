"""A receipt read as mixed splits Servicios and Bienes from its own lines
when they add up; when they do not, both sides stay blank for a person
(#2690, part b)."""

from uuid import UUID, uuid4

import pytest
from argus.domain.business.amount_inheritance import (
    inherit_amounts,
    inheritance_overrides,
)
from argus.domain.business.contracts.facts import BusinessFacts, Known, ReceiptLine
from argus.domain.business.dgii_validation import FiscalRecord, record_issues
from argus.domain.business.purchase_review import line_split, mixed_lines
from argus.domain.business.receipt_amounts import read_lines
from argus.domain.ingestion.documents.models import ReceiptDetails

from tests.business.split_cases import DAY, RNC, declared, following, receipt, sides

SOURCE = UUID(int=1)
LINKS = ["services_amount", "goods_amount"]


def with_lines(facts: BusinessFacts, *lines: tuple[str, str, str | None]) -> BusinessFacts:
    """``facts`` with the receipt's lines as (kind, amount, ITBIS rate)."""

    value = tuple(ReceiptLine(kind=kind, amount=amount, itbis_rate=rate) for kind, amount, rate in lines)
    return facts.model_copy(
        update={"lines": Known(value=value, origin="extracted", source_ids=(SOURCE,))}
    )


#: The reader called the receipt mixed.
READ_MIXED = following("mixed")


def shown(facts: BusinessFacts, category: str = "09") -> dict:
    return sides(facts, declared(facts, category=category, payment_method="01"), (), READ_MIXED)


def asked(facts: BusinessFacts) -> bool:
    """Whether the lines could not split the receipt: both sides are blank."""

    result = shown(facts)
    return (result["services_amount"], result["goods_amount"], result["billed"]) == (None, None, "0.00")


#: 900 before ITBIS, 162 of ITBIS: 300 of labor and 600 of parts.
NET_900 = receipt("1062.00", "162.00")
MIXED = with_lines(NET_900, ("service", "300.00", "18"), ("good", "600.00", "18"))


@pytest.mark.parametrize("category", ["09", "02"])
def test_labeled_lines_that_add_up_split_the_net(category):
    assert shown(MIXED, category) == {
        "services_amount": "300.00",
        "goods_amount": "600.00",
        "links": {
            "services_amount": ["receipt_lines", "300.00", True, ["goods_amount"]],
            "goods_amount": ["receipt_lines", "600.00", True, ["services_amount"]],
        },
        "billed": "900.00",
    }


def test_the_split_shows_before_anyone_answers_the_tipo_de_gasto():
    from argus.domain.business.purchase_review import declaration_from_facts

    fresh = sides(MIXED, declaration_from_facts(MIXED, None), None, READ_MIXED)
    assert (fresh["services_amount"], fresh["goods_amount"]) == ("300.00", "600.00")


def test_lines_that_do_not_add_up_split_nothing():
    off = with_lines(NET_900, ("service", "300.00", "18"), ("good", "599.99", "18"))
    assert asked(off)


def test_lines_printed_with_itbis_reconcile_before_itbis():
    # 354.00 of labor at 18% is 300.00 before ITBIS; the exempt parts are 600.00.
    facts = with_lines(receipt("954.00", "54.00"), ("service", "354.00", "18"), ("good", "600.00", "exento"))
    result = shown(facts)
    assert (result["services_amount"], result["goods_amount"], result["billed"]) == (
        "300.00", "600.00", "900.00",
    )
    assert result["links"]["goods_amount"][0] == "receipt_lines"


def test_lines_printed_with_itbis_and_a_missing_rate_split_by_share():
    # With a rate missing the exact split is unknown. The lines add up to the
    # total, so each kind takes its share of the net: 354 of 954 of 900.00.
    facts = with_lines(receipt("954.00", "54.00"), ("service", "354.00", "18"), ("good", "600.00", None))
    result = shown(facts)
    assert (result["services_amount"], result["goods_amount"], result["billed"]) == (
        "333.96", "566.04", "900.00",
    )


def test_lines_with_itbis_round_once_and_still_add_up_to_the_net():
    # 100.00 and 50.00 at 18% are 84.745... and 42.372... before ITBIS: 127.12 in all.
    facts = with_lines(receipt("150.00", "22.88"), ("service", "100.00", "18"), ("good", "50.00", "18"))
    result = shown(facts)
    assert (result["services_amount"], result["goods_amount"], result["billed"]) == (
        "84.75", "42.37", "127.12",
    )


@pytest.mark.parametrize(
    ("total", "tax", "service", "good", "expected"),
    [
        ("15.13", "0.00", "10.125", "5.005", ("10.13", "5.00", "15.13")),
        ("20.00", "3.50", "5.00", "15.00", ("4.13", "12.37", "16.50")),
    ],
    ids=["lines before ITBIS", "share of lines including ITBIS"],
)
def test_half_cent_services_round_up_and_leave_the_remainder_to_goods(
    total, tax, service, good, expected
):
    facts = with_lines(receipt(total, tax), ("service", service, None), ("good", good, None))
    result = shown(facts)
    assert (result["services_amount"], result["goods_amount"], result["billed"]) == expected


def test_a_16_percent_line_reconciles_before_itbis():
    facts = with_lines(receipt("948.00", "148.00"), ("service", "348.00", "16"), ("good", "600.00", "18"))
    assert line_split(facts, "808.47") == ("300.00", "508.47")


def test_lines_net_of_the_discount_split_the_net_after_discount():
    discounted = receipt("1062.00", "162.00", subtotal="1000.00", discount="100.00")
    facts = with_lines(discounted, ("service", "300.00", "18"), ("good", "600.00", "18"))
    result = shown(facts)
    assert (result["services_amount"], result["goods_amount"], result["billed"]) == (
        "300.00", "600.00", "900.00",
    )


def test_a_discount_no_line_carries_splits_nothing():
    # The lines add up to the Subtotal, not to the net after the discount:
    # nothing says which kind the discount came off.
    discounted = receipt("1062.00", "162.00", subtotal="1000.00", discount="100.00")
    facts = with_lines(discounted, ("service", "400.00", "18"), ("good", "600.00", "18"))
    assert asked(facts)


def test_a_corrected_net_the_lines_no_longer_match_splits_nothing():
    corrected = MIXED.model_copy(update={"net_amount": Known(value="880", origin="member_set", source_ids=(SOURCE,))})
    assert asked(corrected)


def test_the_606_line_of_a_split_receipt_validates():
    declaration = inherit_amounts(
        MIXED, declared(MIXED, category="09", payment_method="01"), (), READ_MIXED
    )
    record = FiscalRecord(
        activity_id=str(uuid4()),
        activity_revision=1,
        draft_id=str(uuid4()),
        approved_revision=1,
        occurred_on=DAY,
        amount="1062.00",
        currency="DOP",
        kind="expense",
        document_type="recibo",
        facts=MIXED,
        declaration=declaration,
        source_ids=(str(uuid4()),),
        fiscal_overrides=(),
    )
    assert record_issues(record, {}, filer_identity=RNC) == []


def test_a_typed_side_over_the_lines_leaves_the_rest_of_the_net_linked():
    start = inherit_amounts(
        MIXED, declared(MIXED, category="09", payment_method="01"), (), READ_MIXED
    )
    edited = start.model_copy(update={"services_amount": "200.00"})
    overrides = inheritance_overrides(
        MIXED, start, edited, (), written=("services_amount",), linked=READ_MIXED
    )

    result = sides(MIXED, edited, overrides, READ_MIXED)
    assert (result["services_amount"], result["goods_amount"]) == ("200.00", "700.00")
    assert result["links"] == {
        "services_amount": ["receipt_lines", "300.00", False, ["goods_amount"]],
        "goods_amount": ["net_amount_remainder", "700.00", True, ["services_amount"]],
    }


def details(*items: dict) -> ReceiptDetails:
    return ReceiptDetails(items=[{"id": str(index), **item} for index, item in enumerate(items, 1)])


LABOR = {"description": "Mano de obra", "total": "300.00", "kind": "service", "itbis_rate": "18"}
PARTS = {"description": "Filtro de aceite", "total": "600.00", "kind": "good", "itbis_rate": "18"}


def test_a_mixed_read_keeps_its_lines_as_a_fact():
    fact = read_lines(details(LABOR, PARTS), SOURCE)
    assert (fact.origin, fact.source_ids) == ("extracted", (SOURCE,))
    assert [line.model_dump() for line in fact.value] == [
        {"kind": "service", "amount": "300", "itbis_rate": "18"},
        {"kind": "good", "amount": "600", "itbis_rate": "18"},
    ]


@pytest.mark.parametrize(
    "items",
    [
        (LABOR, {**PARTS, "kind": None}),
        (LABOR, {**PARTS, "total": None}),
        (LABOR, {**PARTS, "total": "1,600.00"}),
        (PARTS, {**PARTS, "description": "Bujías"}),
        (LABOR,),
        (),
    ],
    ids=["one unlabeled line", "a line with no amount", "an unreadable amount", "goods only", "one line", "no lines"],
)
def test_any_other_read_keeps_no_lines(items):
    fact = read_lines(details(*items), SOURCE)
    assert (fact.state, fact.value) == ("unknown", None)
    assert read_lines(None, SOURCE).state == "unknown"


def test_one_unlabeled_line_splits_nothing():
    facts = NET_900.model_copy(update={"lines": read_lines(details(LABOR, {**PARTS, "kind": None}), SOURCE)})
    assert asked(facts)
    assert mixed_lines([("service", "300", "18"), (None, "600", "18")]) is None
