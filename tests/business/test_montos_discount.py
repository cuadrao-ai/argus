from dataclasses import replace
from uuid import UUID

import pytest
from argus.domain.business.actions.facts import reviewed_amount_facts
from argus.domain.business.amount_inheritance import inherit_amounts, inheritance_state
from argus.domain.business.contracts.dgii import PurchaseReview, SalePaymentSplit
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    FiscalFacts,
    Known,
    MontosReview,
    Unknown,
)
from argus.domain.business.dgii_columns import COLUMNS
from argus.domain.business.dgii_export import line_values
from argus.domain.business.dgii_validation import purchase_calculated, record_issues
from argus.domain.business.month_close import read_fiscal
from argus.domain.business.purchase_review import (
    apply_payment_split,
    apply_purchase,
    net_after_discount,
    net_amount,
)
from argus.domain.business.review_flags import amounts_check, review_flags

from tests.business.split_cases import following
from tests.dgii.test_packet import practice_records


def known(value: str) -> Known:
    return Known(value=value, origin="extracted", source_ids=(UUID(int=1),))


def receipt(
    total: str,
    itbis: str,
    subtotal: str | None = None,
    *,
    discount: str | None = None,
    tip: str | None = None,
    currency: str | None = "DOP",
) -> BusinessFacts:
    values = {
        "amount": known(total),
        "fiscal": FiscalFacts(itbis=known(itbis)),
        "currency": known(currency) if currency else Unknown(),
    }
    for name, value in (("net_amount", subtotal), ("discount", discount), ("legal_tip", tip)):
        if value is not None:
            values[name] = known(value)
    return BusinessFacts(**values)


def montos(facts: BusinessFacts, *, other_taxes: str | None = None, side: str = "goods") -> dict:
    """Everything Montos and the 606 line show for one receipt whose reader
    called it ``side``, as plain values."""

    linked = following(side)
    declaration = apply_purchase(None, PurchaseReview(category="09", other_taxes=other_taxes))
    net = net_amount(facts, declaration)
    flag = next((flag for flag in review_flags(facts, declaration=declaration) if flag.code == "amounts_mismatch"), None)
    derived = inherit_amounts(facts, declaration, None, linked)
    links = inheritance_state(facts, declaration, linked=linked)
    return {
        "subtotal": (net.amount, net.source, net.calculated),
        "check": amounts_check(facts, declaration).model_dump(),
        "flag": flag.model_dump() if flag else None,
        "services": derived.services_amount,
        "goods": derived.goods_amount,
        "linked": (links["services_amount"].value, links["goods_amount"].value),
        "billed": purchase_calculated(facts, derived, None).billed_amount,
    }


ADDS_UP = {"state": "adds_up", "difference": None}

# Board MontosCasos and the cases the 606 already covers: identical with or
# without the discount row.
MONTOS_CASOS = {
    "plain receipt": (
        receipt("4720", "720", "4000"), {},
        {"subtotal": ("4000", "read", "4000.00"), "check": ADDS_UP, "flag": None,
         "services": None, "goods": "4000.00", "linked": (None, "4000.00"), "billed": "4000.00"},
    ),
    "calculated subtotal": (
        receipt("4720", "720"), {},
        {"subtotal": ("4000.00", "calculated", "4000.00"), "check": ADDS_UP, "flag": None,
         "services": None, "goods": "4000.00", "linked": (None, "4000.00"), "billed": "4000.00"},
    ),
    "legal tip only": (
        receipt("1280", "180", "1000", tip="100"), {},
        {"subtotal": ("1000", "read", "1000.00"), "check": ADDS_UP, "flag": None,
         "services": None, "goods": "1000.00", "linked": (None, "1000.00"), "billed": "1000.00"},
    ),
    "other taxes": (
        receipt("122", "18", "100"), {"other_taxes": "4"},
        {"subtotal": ("100", "read", "100.00"), "check": ADDS_UP, "flag": None,
         "services": None, "goods": "100.00", "linked": (None, "100.00"), "billed": "100.00"},
    ),
    "difference": (
        receipt("4840", "720", "4000"), {},
        {"subtotal": ("4000", "read", "4120.00"), "check": {"state": "difference", "difference": "120.00"},
         "flag": {"code": "amounts_mismatch", "field": "amount", "confirm": False, "computed_sum": "4720.00",
                  "includes_extra_charges": False, "difference": "120.00"},
         "services": None, "goods": "4000.00", "linked": (None, "4000.00"), "billed": "4000.00"},
    ),
    "missing currency": (
        receipt("4720", "720", "4000", currency=None), {},
        {"subtotal": ("4000", "read", "4000.00"), "check": ADDS_UP, "flag": None,
         "services": None, "goods": "4000.00", "linked": (None, "4000.00"), "billed": "4000.00"},
    ),
}


@pytest.mark.parametrize(("facts", "declared", "expected"), MONTOS_CASOS.values(), ids=MONTOS_CASOS.keys())
def test_montos_casos_stay_identical(facts, declared, expected):
    assert montos(facts, **declared) == expected


def test_discount_only_adds_up_and_bills_the_net():
    assert montos(receipt("1062", "162", "1000", discount="100")) == {
        "subtotal": ("1000", "read", "1000.00"), "check": ADDS_UP, "flag": None,
        "services": None, "goods": "900.00", "linked": (None, "900.00"), "billed": "900.00",
    }


def test_discount_and_legal_tip_add_up_to_the_total():
    assert montos(receipt("1152", "162", "1000", discount="100", tip="90")) == {
        "subtotal": ("1000", "read", "1000.00"), "check": ADDS_UP, "flag": None,
        "services": None, "goods": "900.00", "linked": (None, "900.00"), "billed": "900.00",
    }


def test_a_calculated_subtotal_adds_the_discount_back():
    assert montos(receipt("1062", "162", discount="100")) == {
        "subtotal": ("1000.00", "calculated", "1000.00"), "check": ADDS_UP, "flag": None,
        "services": None, "goods": "900.00", "linked": (None, "900.00"), "billed": "900.00",
    }


def test_a_misread_discount_shows_the_difference():
    shown = montos(receipt("1062", "162", "1000", discount="190"))
    assert shown["check"] == {"state": "difference", "difference": "90.00"}
    assert shown["flag"] == {
        "code": "amounts_mismatch", "field": "amount", "confirm": False, "computed_sum": "972.00",
        "includes_extra_charges": True, "difference": "90.00",
    }
    assert (shown["goods"], shown["billed"]) == ("810.00", "810.00")


def test_a_discount_larger_than_the_subtotal_leaves_no_negative_base():
    shown = montos(receipt("10", "0", "100", discount="150"))
    assert (shown["services"], shown["goods"], shown["billed"]) == (None, None, "0.00")
    assert shown["linked"] == (None, None)


def test_an_ecf_with_net_amounts_and_no_discount_is_today():
    assert montos(receipt("1062", "162", "900")) == {
        "subtotal": ("900", "read", "900.00"), "check": ADDS_UP, "flag": None,
        "services": None, "goods": "900.00", "linked": (None, "900.00"), "billed": "900.00",
    }


@pytest.mark.parametrize(("side", "services", "goods"), [("services", "900.00", None), ("goods", None, "900.00")])
def test_the_net_goes_to_services_or_goods_by_what_was_bought(side, services, goods):
    shown = montos(receipt("1062", "162", "1000", discount="100"), side=side)
    assert (shown["services"], shown["goods"]) == (services, goods)


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        (receipt("1062", "162", "1000", discount="100"), "900.00"),
        (receipt("1062", "162", discount="100"), "900.00"),
        (receipt("1062", "162", "900"), "900"),
        (receipt("4720", "720"), "4000.00"),
    ],
)
def test_the_net_after_discount_is_the_subtotal_less_the_discount(facts, expected):
    assert net_after_discount(facts) == expected


def test_a_sale_bills_the_net_after_its_discount():
    facts = receipt("1062", "162", "1000", discount="100")
    declaration = inherit_amounts(facts, apply_payment_split(None, SalePaymentSplit()), None)
    assert declaration.billed_amount == "900.00"


@pytest.mark.parametrize(("side", "column"), [("services", "services_amount"), ("goods", "goods_amount")])
def test_the_606_line_takes_the_net_and_validates(side, column):
    base = next(item for item in practice_records() if item.declaration.form == "606")
    facts = base.facts.model_copy(update={
        "amount": known("1062"), "net_amount": known("1000"), "discount": known("100"), "legal_tip": Unknown(origin="matched"),
        "fiscal": base.facts.fiscal.model_copy(update={"itbis": known("162")}),
    })
    cleared = base.declaration.model_copy(update={
        "category": "02", "category_suggested": False, "services_amount": None, "goods_amount": None,
        "selective_tax": None, "other_taxes": None, "legal_tip": None, "itbis": None, "itbis_cost": None,
    })
    record = replace(base, amount="1062", facts=facts, declaration=inherit_amounts(facts, cleared, None, following(side)))
    assert record_issues(record, {}, filer_identity="199990013") == []
    columns = [name for name, _ in COLUMNS["606"]]
    assert line_values(record)[columns.index(column)] == "900.00"


@pytest.mark.parametrize("subtotal", ["1000", None])
def test_the_month_counts_the_net_after_discount(subtotal):
    facts = receipt("1062", "162", subtotal, discount="100")
    parts = read_fiscal({"business": {"facts": facts.model_dump(mode="json")}}, "DOP", total_minor=106200)
    assert parts.net_amount_minor == 90000


def test_correcting_the_discount_clears_the_difference():
    misread = receipt("1062", "162", "1000", discount="190")
    fixed = reviewed_amount_facts(
        misread, MontosReview(discount={"state": "known", "value": "100"}), (UUID(int=2),), origin="member_set"
    )
    assert (fixed.discount.value, fixed.discount.origin) == ("100", "member_set")
    assert amounts_check(fixed).model_dump() == ADDS_UP


LONG_DISCOUNT = "99.98500000000000000000000000000000001"


def test_a_long_discount_keeps_every_place_until_the_money_boundary():
    facts = receipt("1062.01499999999999999999999999999999999", "162", "1000", discount=LONG_DISCOUNT)
    assert net_after_discount(facts) == "900.01499999999999999999999999999999999"
    shown = montos(facts)
    assert (shown["check"], shown["goods"], shown["linked"], shown["billed"]) == (
        ADDS_UP, "900.01", (None, "900.01"), "900.01",
    )
    parts = read_fiscal({"business": {"facts": facts.model_dump(mode="json")}}, "DOP", total_minor=106201)
    assert parts.net_amount_minor == 90001


def test_a_calculated_subtotal_adds_a_long_discount_back_exactly():
    facts = receipt("1062", "162", discount=LONG_DISCOUNT)
    subtotal = net_amount(facts)
    assert (subtotal.amount, subtotal.source) == ("999.98500000000000000000000000000000001", "calculated")
    assert net_after_discount(facts) == "900.00000000000000000000000000000000000"
    assert amounts_check(facts).model_dump() == ADDS_UP
