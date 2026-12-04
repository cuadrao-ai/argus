"""Servicios or Bienes comes from what was bought: the last side a person
typed for the supplier, then the reader's kind of the receipt. The Tipo de
gasto never picks it, and with neither the side is missing (#2690)."""

from dataclasses import replace
from uuid import uuid4

import pytest
from argus.domain.business.amount_inheritance import (
    APPROVED,
    NO_SOURCES,
    inherit_amounts,
    links_of,
    saved_declaration,
)
from argus.domain.business.contracts.facts import BusinessFacts
from argus.domain.business.dgii_line import unanswered
from argus.domain.business.dgii_validation import FiscalRecord
from argus.domain.business.missing_reasons import REASONS
from argus.domain.business.purchase_review import read_side, saved_side

from tests.business.split_cases import DAY, declared, following, receipt, sides
from tests.business.test_split_from_lines import with_lines

EVERY_TIPO = ("01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11")
PLAIN = receipt()


def amounts(result: dict) -> tuple[str | None, str | None]:
    return result["services_amount"], result["goods_amount"]


def record(facts: BusinessFacts, declaration) -> FiscalRecord:
    return FiscalRecord(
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
        declaration=declaration,
        source_ids=(str(uuid4()),),
        fiscal_overrides=(),
    )


@pytest.mark.parametrize("category", [*EVERY_TIPO, None])
@pytest.mark.parametrize(
    ("side", "expected"),
    [("goods", (None, "1000.00")), ("services", ("1000.00", None))],
    ids=["a supermarket or fuel receipt is Bienes", "a phone bill is Servicios"],
)
def test_the_kind_bought_picks_the_side_under_every_tipo_de_gasto(category, side, expected):
    result = sides(PLAIN, declared(PLAIN, category=category), (), following(side))

    assert amounts(result) == expected
    assert {link[0] for link in result["links"].values()} == {"net_amount"}
    assert all(link[2] for link in result["links"].values())


@pytest.mark.parametrize("category", EVERY_TIPO)
def test_a_tipo_de_gasto_alone_picks_no_side_and_the_side_is_missing(category):
    declaration = declared(PLAIN, category=category, payment_method="01")
    result = sides(PLAIN, declaration, ())

    assert amounts(result) == (None, None)
    shown = inherit_amounts(PLAIN, declaration, ())
    assert unanswered(record(PLAIN, shown)) == ("billed_amount_zero",)
    assert REASONS["billed_amount_zero"].field == "billed_amount"


def test_a_side_with_an_amount_is_answered():
    declaration = declared(PLAIN, category="02", payment_method="01")
    shown = inherit_amounts(PLAIN, declaration, (), following("goods"))

    assert unanswered(record(PLAIN, shown)) == ()


@pytest.mark.parametrize(
    ("kind", "side"),
    [
        ("goods", "goods"),
        ("services", "services"),
        ("mixed", "mixed"),
        ("unknown", None),
        (None, None),
        ("anything else", None),
    ],
    ids=["goods", "services", "mixed", "unknown", "a read before the kind existed", "not a kind"],
)
def test_the_reader_kind_is_a_side_only_when_it_names_one(kind, side):
    assert read_side(kind) == side


#: 1,000 before ITBIS, 1,180 with it: 300 of labor and 700 of parts.
EXACT = with_lines(PLAIN, ("service", "300.00", None), ("good", "700.00", None))
#: The same purchase printed with its ITBIS inside each line and no rate.
WITH_ITBIS = with_lines(PLAIN, ("service", "354.00", None), ("good", "826.00", None))
#: Lines the photo cut: they add up to neither the net nor the total.
CUT = with_lines(PLAIN, ("service", "354.00", None), ("good", "400.00", None))


@pytest.mark.parametrize(
    ("facts", "expected", "source"),
    [
        (EXACT, ("300.00", "700.00"), "receipt_lines"),
        (WITH_ITBIS, ("300.00", "700.00"), "receipt_lines"),
        (CUT, (None, None), "net_amount"),
        (PLAIN, (None, None), "net_amount"),
    ],
    ids=["lines add up to the net", "lines add up to the total", "cut lines", "no lines"],
)
def test_a_mixed_receipt_splits_by_its_lines_or_is_asked(facts, expected, source):
    result = sides(facts, declared(facts, category="02"), (), following("mixed"))

    assert amounts(result) == expected
    assert {link[0] for link in result["links"].values()} == {source}


def test_a_share_split_rounds_servicios_once_and_bienes_is_the_rest():
    # 393.33 of 1,180.00 is 333.3305... of the 1,000.00 net.
    facts = with_lines(PLAIN, ("service", "393.33", None), ("good", "786.67", None))
    result = sides(facts, declared(facts), (), following("mixed"))

    assert amounts(result) == ("333.33", "666.67")
    assert result["billed"] == "1000.00"


@pytest.mark.parametrize("side", ["goods", "services"])
def test_lines_split_only_a_receipt_read_as_mixed(side):
    result = sides(EXACT, declared(EXACT), (), following(side))

    assert amounts(result) == ((None, "1000.00") if side == "goods" else ("1000.00", None))


def test_nothing_suggested_is_saved_on_an_open_draft():
    # The stored path reads no suggestion, so the draft keeps only typed sides.
    assert links_of("open") is NO_SOURCES
    assert amounts(sides(PLAIN, declared(PLAIN, category="02"), (), NO_SOURCES)) == (None, None)


def test_a_typed_side_holds_apart_from_the_suggested_one():
    typed = declared(PLAIN, category="02").model_copy(update={"services_amount": "200.00"})
    result = sides(PLAIN, typed, ("services_amount",), following("goods"))

    assert amounts(result) == ("200.00", "800.00")
    assert result["links"]["goods_amount"][0] == "net_amount_remainder"


@pytest.mark.parametrize(
    ("saved", "side"),
    [
        ({"goods_amount": "1000.00"}, "goods"),
        ({"services_amount": "1000.00"}, "services"),
        ({"services_amount": "300.00", "goods_amount": "700.00"}, "mixed"),
        ({"services_amount": "0.00", "goods_amount": "1000.00"}, "goods"),
        ({}, None),
    ],
)
def test_a_saved_declaration_states_its_own_side(saved, side):
    assert saved_side(declared(PLAIN).model_copy(update=saved)) == side


@pytest.mark.parametrize("state", ["accepting", "accepted"])
@pytest.mark.parametrize("category", EVERY_TIPO)
@pytest.mark.parametrize("overrides", [(), None], ids=["overrides recorded", "saved before overrides"])
@pytest.mark.parametrize(
    "saved",
    [
        {"goods_amount": "1000.00"},
        {"services_amount": "1000.00"},
        {"services_amount": "300.00", "goods_amount": "700.00"},
        {"goods_amount": "950.00"},
    ],
    ids=["bienes", "servicios", "both", "an amount that is not the net"],
)
def test_an_approved_record_keeps_its_saved_amounts(state, category, overrides, saved):
    facts = EXACT if len(saved) == 2 else PLAIN
    declaration = declared(facts, category=category, payment_method="01").model_copy(update=saved)
    linked = links_of(state)
    # A typed amount that is not the net was saved with both sides held apart.
    typed = "950.00" in saved.values() and overrides is not None
    held = ("goods_amount", "services_amount") if typed else overrides

    def both(shown) -> tuple[str | None, str | None]:
        return shown.services_amount, shown.goods_amount

    assert both(inherit_amounts(facts, declaration, held, linked)) == both(declaration)
    if state == "accepted":
        assert both(saved_declaration(facts, declaration, held, None)) == both(declaration)


def test_an_approved_side_follows_a_corrected_net_on_the_side_it_saved():
    saved = declared(PLAIN, category="02").model_copy(update={"goods_amount": "1000.00"})
    corrected = receipt("1298.00", "198.00")

    assert amounts(sides(corrected, saved, (), APPROVED)) == (None, "1100.00")


def test_an_approved_record_saved_blank_stays_blank_whatever_its_tipo_de_gasto():
    blank = declared(PLAIN, category="02", payment_method="01")

    assert amounts(sides(PLAIN, blank, (), APPROVED)) == (None, None)


@pytest.mark.parametrize(
    ("category", "expected"),
    [("02", ("1000.00", None)), ("09", (None, "1000.00"))],
)
def test_a_record_approved_before_overrides_keeps_the_fill_its_export_had(category, expected):
    blank = declared(PLAIN, category=category, payment_method="01")
    filled = saved_declaration(PLAIN, blank, None, None)

    assert (filled.services_amount, filled.goods_amount) == expected
    # An open draft of the same age gets no such fill.
    assert amounts(sides(PLAIN, blank, None, replace(NO_SOURCES))) == (None, None)
