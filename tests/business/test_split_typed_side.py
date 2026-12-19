"""A person types Servicios or Bienes on a mixed receipt: the other side is
the rest of the net and stays linked, so the 606 adds up (#2690, part a)."""

from uuid import uuid4

import pytest
from argus.domain.business.amount_inheritance import (
    inherit_amounts,
    inheritance_overrides,
)
from argus.domain.business.dgii_validation import FiscalRecord, record_issues

from tests.business.split_cases import (
    DAY,
    RNC,
    declared,
    following,
    known,
    receipt,
    sides,
)

#: 900 before ITBIS, 162 of ITBIS.
NET_900 = receipt("1062.00", "162.00")
DISCOUNTED = receipt("1062.00", "162.00", subtotal="1000.00", discount="100.00")


def typed(facts, side, previous=(), **amounts):
    """The declaration and overrides after a person types ``amounts`` in Datos
    fiscales, on a receipt whose suggested side is ``side``."""

    linked = following(side)
    shown = inherit_amounts(
        facts, declared(facts, category="02", payment_method="01"), previous, linked
    )
    edited = shown.model_copy(update=amounts)
    return edited, inheritance_overrides(
        facts, shown, edited, previous, written=tuple(amounts), linked=linked
    )


def issues(facts, declaration, overrides) -> list[dict]:
    """What the 606 checks say of the approved record."""

    record = FiscalRecord(
        activity_id=str(uuid4()),
        activity_revision=1,
        draft_id=str(uuid4()),
        approved_revision=1,
        occurred_on=DAY,
        amount=facts.amount.value,
        currency="DOP",
        kind="expense",
        document_type="recibo",
        facts=facts,
        declaration=inherit_amounts(facts, declaration, overrides),
        source_ids=(str(uuid4()),),
        fiscal_overrides=overrides,
    )
    found = record_issues(record, {}, filer_identity=RNC)
    return [{name: item[name] for name in ("code", "field")} for item in found]


def test_typing_servicios_leaves_the_rest_of_the_net_on_bienes_linked():
    edited, overrides = typed(NET_900, "goods", services_amount="200.00")

    assert overrides == ("services_amount",)
    assert sides(NET_900, edited, overrides) == {
        "services_amount": "200.00",
        "goods_amount": "700.00",
        "links": {
            "services_amount": ["net_amount", None, False, ["goods_amount"]],
            "goods_amount": ["net_amount_remainder", "700.00", True, ["services_amount"]],
        },
        "billed": "900.00",
    }
    assert issues(NET_900, edited, overrides) == []


def test_typing_bienes_leaves_the_rest_of_the_net_on_servicios_linked():
    edited, overrides = typed(NET_900, "services", goods_amount="250.50")

    shown = sides(NET_900, edited, overrides)
    assert (shown["services_amount"], shown["goods_amount"]) == ("649.50", "250.50")
    assert shown["links"]["services_amount"] == [
        "net_amount_remainder", "649.50", True, ["goods_amount"],
    ]
    assert issues(NET_900, edited, overrides) == []


def test_restoring_the_typed_side_puts_both_back_on_the_suggested_side():
    edited, overrides = typed(NET_900, "goods", services_amount="200.00")
    goods = following("goods")

    restored = inheritance_overrides(
        NET_900, edited, None, overrides, restore=("services_amount", "goods_amount"), linked=goods
    )

    assert restored == ()
    shown = sides(NET_900, edited, restored, goods)
    assert (shown["services_amount"], shown["goods_amount"]) == (None, "900.00")
    assert shown == sides(NET_900, declared(NET_900, category="02"), (), goods)


def test_typing_more_than_the_net_leaves_the_other_side_blank_for_the_606_check():
    edited, overrides = typed(NET_900, "goods", services_amount="950.00")

    shown = sides(NET_900, edited, overrides)
    assert (shown["services_amount"], shown["goods_amount"]) == ("950.00", None)
    assert shown["links"]["goods_amount"] == [
        "net_amount_remainder", None, True, ["services_amount"],
    ]
    assert issues(NET_900, edited, overrides) == [
        {"code": "fiscal_split_over_net", "field": "billed_amount"}
    ]


def test_typing_the_whole_net_leaves_the_other_side_at_zero_and_valid():
    edited, overrides = typed(NET_900, "goods", services_amount="900.00")

    shown = sides(NET_900, edited, overrides)
    assert shown["goods_amount"] == "0.00"
    assert shown["links"]["goods_amount"] == [
        "net_amount_remainder", "0.00", True, ["services_amount"],
    ]
    assert shown["billed"] == "900.00"
    assert issues(NET_900, edited, overrides) == []


def test_the_rest_is_of_the_net_after_the_discount():
    edited, overrides = typed(DISCOUNTED, "goods", services_amount="200.00")

    shown = sides(DISCOUNTED, edited, overrides)
    assert (shown["services_amount"], shown["goods_amount"], shown["billed"]) == (
        "200.00", "700.00", "900.00",
    )
    assert issues(DISCOUNTED, edited, overrides) == []


def test_the_linked_side_follows_a_corrected_net():
    edited, overrides = typed(NET_900, "goods", services_amount="200.00")
    corrected = receipt("1062.00", "162.00", subtotal="880.00")

    assert sides(corrected, edited, overrides)["goods_amount"] == "680.00"


def test_typing_the_other_side_links_the_first_one_again():
    edited, overrides = typed(NET_900, "goods", services_amount="200.00")
    both = edited.model_copy(update={"goods_amount": "500.00"})
    held = inheritance_overrides(
        NET_900, inherit_amounts(NET_900, edited, overrides), both, overrides,
        written=("goods_amount",),
    )

    assert held == ("goods_amount",)
    shown = sides(NET_900, both, held)
    assert (shown["services_amount"], shown["goods_amount"]) == ("400.00", "500.00")
    assert [shown["links"][side][2] for side in ("services_amount", "goods_amount")] == [True, False]
    assert issues(NET_900, both, held) == []


@pytest.mark.parametrize(
    ("cleared", "expected"),
    [("services_amount", (None, "900.00")), ("goods_amount", (None, None))],
    ids=["the blank side", "the side with the net"],
)
def test_a_cleared_side_moves_nothing_to_the_other(cleared, expected):
    edited, overrides = typed(NET_900, "goods", **{cleared: None})

    shown = sides(NET_900, edited, overrides, following("goods"))
    assert (shown["services_amount"], shown["goods_amount"]) == expected
    other = next(side for side in shown["links"] if side != cleared)
    assert shown["links"][other][0] == "net_amount"


def test_a_long_net_keeps_every_place_until_the_money_boundary():
    long = NET_900.model_copy(update={"net_amount": known("900.005")})
    edited, overrides = typed(long, "goods", services_amount="200.00")

    shown = sides(long, edited, overrides)
    assert shown["links"]["goods_amount"][1] == "700.005"
    assert shown["goods_amount"] == "700.01"
