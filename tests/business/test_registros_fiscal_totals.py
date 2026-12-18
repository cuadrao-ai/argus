"""Fiscal summary amounts keep the table's scope and the fiscal source's truth."""

from dataclasses import replace
from decimal import Decimal

import pytest
from argus.domain.business.reporting_query import Purchase606, ReportFilters

from tests.business.test_business_reporting_query import record, run


def purchase(identifier="purchase", **changes):
    """A 606 purchase whose Servicios and Bienes add up to its net, unless the
    caller states another ``net_amount``."""
    values = dict(
        dgii_606=Purchase606(expense_type=None, payment_form=None),
        itbis_amount="18.00",
        goods_amount="70.00",
        services_amount="30.00",
    ) | changes
    return balanced(record(identifier, **values), **changes)


def balanced(row, **changes):
    sides = [side for side in (row.goods_amount, row.services_amount) if side is not None]
    if "net_amount" in changes or not sides:
        return row
    return row.model_copy(update={"net_amount": str(sum(map(Decimal, sides)))})


def totals(answer):
    return {(item.currency, item.kind, item.basis): item for item in answer.fiscal_totals}


def test_partial_coverage_distinguishes_missing_zero_and_entered_values():
    answer = run(
        [
            purchase("entered", goods_amount="12.34", services_amount="7.89"),
            purchase("zero", goods_amount="0.00", services_amount=None),
            purchase(
                "missing", goods_amount=None, services_amount=None, itbis_amount=None
            ),
        ]
    )
    result = totals(answer)
    goods = result["DOP", "expense", "goods"]
    assert (goods.applicable_count, goods.populated_count) == (3, 2)
    assert (goods.known_amount_minor, goods.known_amount) == (1234, "12.34")
    assert (goods.unknown_count, goods.amount_minor, goods.amount, goods.complete) == (
        1,
        None,
        None,
        False,
    )
    services = result["DOP", "expense", "services"]
    assert (services.applicable_count, services.populated_count) == (3, 1)
    assert services.known_amount_minor == 789
    tax = result["DOP", "expense", "itbis"]
    assert (tax.known_amount_minor, tax.populated_count, tax.applicable_count) == (
        3600,
        2,
        3,
    )


def test_missing_is_not_a_complete_zero():
    missing = totals(run([purchase(goods_amount=None, net_amount="100.00")]))[
        "DOP", "expense", "goods"
    ]
    zero = totals(run([purchase(goods_amount="0")]))["DOP", "expense", "goods"]
    assert (missing.populated_count, missing.amount_minor, missing.complete) == (
        0,
        None,
        False,
    )
    assert (zero.populated_count, zero.amount_minor, zero.complete) == (1, 0, True)
    assert run([]).fiscal_totals == ()


@pytest.mark.parametrize(
    "filters",
    [
        ReportFilters(currencies=("DOP",)),
        ReportFilters(record_families=("purchase",)),
        ReportFilters(review_stages=("needs_fiscal_data",)),
        ReportFilters(counterparties=("chosen",)),
        ReportFilters(currencies=("DOP",), amount_min="100", amount_max="100"),
        ReportFilters(
            period={"kind": "custom", "from_date": "2026-10-01", "to_date": "2026-10-31"}
        ),
    ],
)
def test_every_total_uses_all_filtered_table_records_before_paging(filters):
    from datetime import date

    rows = [
        purchase(
            f"chosen-{i:02}",
            counterparty="chosen",
            counterparty_key="chosen",
            stage="needs_fiscal_data",
        )
        for i in range(30)
    ]
    rows.append(
        record(
            "outside",
            currency="USD",
            family="sale",
            report_date=date(2026, 9, 1),
            counterparty="outside",
            gross_amount="999",
            itbis_amount="999",
        )
    )
    first, second = run(rows, filters), run(rows, filters, page=2)
    assert first.matching_count == 30
    assert len(first.items) == 25 and len(second.items) == 5
    assert first.fiscal_totals == second.fiscal_totals
    goods = totals(first)["DOP", "expense", "goods"]
    assert (goods.amount_minor, goods.populated_count, goods.applicable_count) == (
        210000,
        30,
        30,
    )
    assert set(totals(first)) == {
        ("DOP", "expense", metric) for metric in ("itbis", "goods", "services")
    }


def test_currencies_and_families_stay_separate_and_sales_have_no_purchase_coverage():
    answer = run(
        [
            purchase("dop"),
            purchase("usd", currency="USD", goods_amount="999999999.99"),
            record("sale", family="sale", itbis_amount="5.67"),
            purchase(
                "sin-comprobante", dgii_606=None, goods_amount=None, services_amount=None
            ),
        ]
    )
    result = totals(answer)
    assert result["DOP", "expense", "goods"].amount_minor == 7000
    assert result["USD", "expense", "goods"].amount_minor == 99999999999
    assert result["DOP", "expense", "goods"].applicable_count == 1
    assert result["DOP", "income", "itbis"].amount_minor == 567
    assert ("DOP", "income", "goods") not in result
    assert ("DOP", "income", "services") not in result
    assert {
        item.basis
        for item in run([record("sale", family="sale", itbis_amount="0")]).fiscal_totals
    } == {"itbis"}


@pytest.mark.parametrize(
    "effect,expected,unknown,unsupported",
    [
        ("known", 5400, 0, 0),
        ("unknown", 7000, 1, 0),
        ("unsupported", 7000, 0, 1),
    ],
)
def test_credit_sign_and_incomplete_adjustments_follow_existing_document_totals(
    effect, expected, unknown, unsupported
):
    answer = run(
        [
            purchase(),
            purchase(
                "credit",
                document_kind="credit_note",
                adjustment_effect=effect,
                goods_amount="16",
                gross_amount="20",
            ),
        ]
    )
    goods = totals(answer)["DOP", "expense", "goods"]
    assert goods.known_amount_minor == expected
    assert (goods.unknown_count, goods.unsupported_count) == (unknown, unsupported)
    assert goods.populated_count == goods.applicable_count == 2
    assert goods.complete is (effect == "known")
    gross = next(item for item in answer.totals if item.basis == "document_family_amount")
    assert gross.complete == goods.complete
    if effect == "known":
        assert gross.amount == "80.00"
        assert goods.amount == "54.00"


def test_personal_admission_and_unknown_currency_follow_existing_totals():
    answer = run(
        [
            purchase("excluded", personal=True),
            purchase("included", personal=True, include_606=True),
            purchase("unknown", currency=None),
        ]
    )
    result = totals(answer)
    assert result["DOP", "expense", "goods"].applicable_count == 1
    unknown = result[None, "expense", "goods"]
    assert (unknown.populated_count, unknown.applicable_count) == (1, 1)
    assert unknown.amount is None and unknown.known_amount is None
    assert not unknown.complete
    assert answer.excluded_personal.expense == 1


def test_fiscal_changes_change_fingerprint_without_changing_gross_total():
    before = run([purchase(net_amount="100.00")])
    after = run(
        [purchase(goods_amount="79.13", services_amount="20.87", net_amount="100.00")]
    )
    assert before.fingerprint != after.fingerprint
    assert before.totals == after.totals
    assert Decimal(totals(after)["DOP", "expense", "goods"].amount) == Decimal("79.13")


def test_projection_reads_export_itbis_and_keeps_hand_entered_purchase_amounts():
    from argus.domain.business.contracts.dgii import PurchaseReview
    from argus.domain.business.dgii_columns import PURCHASE_COLUMNS
    from argus.domain.business.dgii_export import line_values
    from argus.domain.business.purchase_review import apply_purchase
    from argus.domain.business.reporting_projection import project

    from tests.business.test_registros_notes import recorded
    from tests.dgii.test_606_review_and_rnc import purchase as fiscal_purchase

    approved = fiscal_purchase()
    approved = replace(
        approved,
        declaration=apply_purchase(
            approved.declaration,
            PurchaseReview(goods_amount="12.34", services_amount="56.78"),
        ),
    )
    row = project(recorded("Synthetic receipt", approved), None, {}, None)
    exported = dict(
        zip((name for name, _ in PURCHASE_COLUMNS), line_values(approved), strict=True)
    )
    assert Decimal(row.itbis_amount) == Decimal(exported["itbis"])
    assert row.goods_amount == exported["goods_amount"] == "12.34"
    assert row.services_amount == exported["services_amount"] == "56.78"
    result = totals(run([row]))
    assert Decimal(row.net_amount) != Decimal("12.34") + Decimal("56.78")
    for basis, typed in (("goods", "12.34"), ("services", "56.78")):
        side = result["DOP", "expense", basis]
        assert (side.populated_count, side.unknown_count) == (1, 1)
        assert side.amount_minor is None and not side.complete
        assert side.known_amount == typed
    assert row.gross_amount != str(
        Decimal(row.goods_amount)
        + Decimal(row.services_amount)
        + Decimal(row.itbis_amount)
    )


def test_projection_missing_declaration_is_applicable_but_sin_comprobante_is_not():
    from argus.domain.business.contracts.facts import Unknown
    from argus.domain.business.reporting_projection import project

    from tests.business.test_registros_notes import recorded
    from tests.dgii.test_606_review_and_rnc import purchase as fiscal_purchase

    approved = replace(fiscal_purchase(), declaration=None)
    row = project(recorded("Synthetic receipt", approved), None, {}, None)
    assert row.dgii_606 is not None
    total = totals(run([row]))["DOP", "expense", "goods"]
    assert (total.populated_count, total.applicable_count, total.amount_minor) == (
        0,
        1,
        None,
    )
    no_receipt = approved.facts.amount.model_copy(update={"value": "no_receipt"})
    facts = approved.facts.model_copy(
        update={
            "receipt_state": no_receipt,
            "fiscal": approved.facts.fiscal.model_copy(
                update={"ncf": Unknown(), "ecf": Unknown()}
            ),
        }
    )
    row = project(
        recorded("Synthetic entry", replace(approved, facts=facts)), None, {}, None
    )
    assert row.dgii_606 is None
    assert {item.basis for item in run([row]).fiscal_totals} == {"itbis"}


def test_projection_sales_take_export_tax_without_inventing_goods_or_services():
    from argus.domain.business.dgii_columns import SALES_COLUMNS
    from argus.domain.business.dgii_export import line_values
    from argus.domain.business.reporting_projection import project

    from tests.business.test_registros_notes import recorded
    from tests.dgii.test_packet import practice_records

    sale = next(item for item in practice_records() if item.declaration.form == "607")
    row = project(recorded("Synthetic sale", sale), None, {}, None)
    exported = dict(
        zip((name for name, _ in SALES_COLUMNS), line_values(sale), strict=True)
    )
    assert Decimal(row.itbis_amount) == Decimal(exported["itbis"])
    assert row.dgii_606 is row.goods_amount is row.services_amount is None
    assert {item.basis for item in run([row]).fiscal_totals} == {"itbis"}


@pytest.mark.parametrize("field", ["itbis", "goods", "services"])
@pytest.mark.parametrize(
    "currency,amount,expected",
    [
        ("DOP", "1.2300", 123),
        ("DOP", "1.234", 123),
        ("DOP", "1.245", 125),
        ("JPY", "100.00", 100),
        ("BHD", "1.234000", 1234),
        ("DOP", "0.0000", 0),
        ("JPY", "0.00", 0),
    ],
)
def test_fiscal_totals_round_to_cents_and_keep_the_read_precision(
    field, currency, amount, expected
):
    row = balanced(
        purchase(
            currency=currency,
            gross_amount="100",
            itbis_amount="2",
            goods_amount="2",
            services_amount="2",
        ).model_copy(update={field + "_amount": amount})
    )
    result = totals(run([row]))[currency, "expense", field]
    assert result.amount_minor == result.known_amount_minor == expected
    assert result.complete
    assert (result.populated_count, result.applicable_count) == (1, 1)
    assert result.unknown_count == result.unsupported_count == 0
    assert getattr(run([row]).items[0], field + "_amount") == amount


@pytest.mark.parametrize("field", ["itbis", "goods", "services"])
@pytest.mark.parametrize(
    "currency,amount,scale",
    [("DOP", "9" * 36 + ".125", 100), ("JPY", "100.01", 1), ("BHD", "1.2345", 1000)],
)
def test_unsupported_fiscal_amounts_do_not_affect_other_records(
    field, currency, amount, scale
):
    rows = [
        balanced(
            purchase(
                "unrepresentable",
                currency=currency,
                gross_amount="100",
                itbis_amount="2",
                goods_amount="2",
                services_amount="2",
            ).model_copy(update={field + "_amount": amount})
        ),
        purchase(
            "healthy",
            counterparty="healthy",
            counterparty_key="healthy",
            currency=currency,
            gross_amount="100",
            itbis_amount="3",
            goods_amount="3",
            services_amount="3",
        ),
        purchase(
            "foreign",
            currency="USD",
            gross_amount="100",
            itbis_amount="4",
            goods_amount="4",
            services_amount="4",
        ),
    ]
    answer = run(rows)
    result = totals(answer)
    unsupported = result[currency, "expense", field]
    assert answer.matching_count == len(answer.items) == 3
    assert unsupported.known_amount_minor == 3 * scale
    assert (unsupported.unsupported_count, unsupported.unknown_count) == (1, 0)
    assert (unsupported.populated_count, unsupported.applicable_count) == (2, 2)
    assert not unsupported.complete
    assert unsupported.amount is unsupported.amount_minor is None
    for basis in {"itbis", "goods", "services"} - {field}:
        assert result[currency, "expense", basis].amount_minor == 5 * scale
    assert result["USD", "expense", field].amount_minor == 400
    assert all(
        total.complete
        for total in answer.totals
        if total.basis == "document_family_amount"
    )
    filtered = run(rows, ReportFilters(counterparties=("healthy",)))
    assert filtered.matching_count == 1
    assert totals(filtered)[currency, "expense", field].amount_minor == 3 * scale
    assert totals(filtered)[currency, "expense", field].unsupported_count == 0


@pytest.mark.parametrize("family,kind", [("purchase", "expense"), ("sale", "income")])
def test_itbis_precision_rules_apply_to_both_sales_and_purchases(family, kind):
    rows = [
        record(
            "exact",
            family=family,
            money_kind=kind,
            itbis_amount="1.2300",
            counterparty="exact",
            counterparty_key="exact",
        ),
        record(
            "rounded",
            family=family,
            money_kind=kind,
            itbis_amount="1.234",
            counterparty="rounded",
        ),
    ]
    all_rows = totals(run(rows))["DOP", kind, "itbis"]
    assert (all_rows.known_amount_minor, all_rows.unsupported_count) == (246, 0)
    exact = run(rows, ReportFilters(counterparties=("exact",)))
    assert exact.matching_count == 1
    assert totals(exact)["DOP", kind, "itbis"].amount_minor == 123


def sides(answer, currency="DOP"):
    result = totals(answer)
    return result[currency, "expense", "goods"], result[currency, "expense", "services"]


@pytest.mark.parametrize(
    "blank,typed",
    [("services_amount", "goods_amount"), ("goods_amount", "services_amount")],
)
def test_one_kind_purchase_that_adds_up_leaves_the_other_side_a_known_zero(blank, typed):
    answer = run(
        [
            purchase("mixed"),
            purchase("single", net_amount="45.00", **{typed: "45.00", blank: None}),
        ]
    )
    by_field = dict(zip(("goods_amount", "services_amount"), sides(answer), strict=True))
    mixed = {"goods_amount": 7000, "services_amount": 3000}
    assert by_field[blank].complete
    assert by_field[blank].amount_minor == mixed[blank]
    assert (by_field[blank].populated_count, by_field[blank].applicable_count) == (1, 2)
    assert by_field[blank].unknown_count == 0
    assert by_field[typed].complete
    assert by_field[typed].amount_minor == mixed[typed] + 4500


def test_mixed_purchase_that_adds_up_is_complete():
    goods, services = sides(run([purchase(net_amount="100.00")]))
    assert (goods.complete, goods.amount) == (True, "70.00")
    assert (services.complete, services.amount) == (True, "30.00")


@pytest.mark.parametrize(
    "goods_amount,services_amount,net_amount",
    [
        (None, None, "100.00"),
        (None, None, "0.00"),
        (None, None, None),
        ("40.00", None, "100.00"),
        (None, "40.00", "100.00"),
        ("40.00", "30.00", "100.00"),
        ("70.00", "30.00", None),
    ],
)
def test_purchase_that_does_not_add_up_leaves_both_sides_partial(
    goods_amount, services_amount, net_amount
):
    answer = run(
        [
            purchase("whole"),
            purchase(
                "open",
                goods_amount=goods_amount,
                services_amount=services_amount,
                net_amount=net_amount,
            ),
        ]
    )
    for side, whole, typed in zip(
        sides(answer), (7000, 3000), (goods_amount, services_amount), strict=True
    ):
        assert not side.complete
        assert side.amount_minor is side.amount is None
        assert (side.unknown_count, side.unsupported_count) == (1, 0)
        assert side.known_amount_minor == whole + int(Decimal(typed or 0) * 100)
    tax = totals(answer)["DOP", "expense", "itbis"]
    assert (tax.complete, tax.amount_minor) == (True, 3600)


def test_blank_side_of_a_credit_note_and_of_another_currency_follow_their_own_rules():
    answer = run(
        [
            purchase(),
            purchase(
                "credit",
                document_kind="credit_note",
                adjustment_effect="known",
                goods_amount="16",
                services_amount=None,
                gross_amount="20",
            ),
            purchase("usd", currency="USD", goods_amount=None, services_amount="9.00"),
            purchase(
                "unresolved",
                currency="EUR",
                document_kind="credit_note",
                adjustment_effect="unknown",
                goods_amount="5",
                services_amount=None,
            ),
        ]
    )
    goods, services = sides(answer)
    assert (goods.complete, goods.amount_minor) == (True, 5400)
    assert (services.complete, services.amount_minor) == (True, 3000)
    goods, services = sides(answer, "USD")
    assert (goods.complete, goods.amount_minor) == (True, 0)
    assert (services.complete, services.amount_minor) == (True, 900)
    goods, services = sides(answer, "EUR")
    assert not goods.complete and not services.complete
    assert goods.unknown_count == services.unknown_count == 1


def credit(identifier, effect, **changes):
    return purchase(
        identifier,
        document_kind="credit_note",
        adjustment_effect=effect,
        gross_amount="20",
        **changes,
    )


CARD_CASES = {
    "mixed": [purchase(net_amount="100.00")],
    "goods only": [purchase("one", goods_amount="45.00", services_amount=None)],
    "services only": [purchase("one", goods_amount=None, services_amount="45.00")],
    "both blank": [purchase("open", goods_amount=None, services_amount=None)],
    "blank, zero net": [
        purchase("open", goods_amount=None, services_amount=None, net_amount="0.00")
    ],
    "blank, no net": [
        purchase("open", goods_amount=None, services_amount=None, net_amount=None)
    ],
    "goods short": [
        purchase("open", goods_amount="40.00", services_amount=None, net_amount="100.00")
    ],
    "services short": [
        purchase("open", goods_amount=None, services_amount="40.00", net_amount="100.00")
    ],
    "both short": [
        purchase(
            "open", goods_amount="40.00", services_amount="30.00", net_amount="100.00"
        )
    ],
    "typed, no net": [purchase("open", net_amount=None)],
    "credits": [
        credit("known", "known", goods_amount="16", services_amount=None),
        credit("unknown", "unknown", goods_amount="16"),
        credit("unsupported", "unsupported", goods_amount="16"),
        credit(
            "short", "known", goods_amount="16", services_amount=None, net_amount="20"
        ),
    ],
    "currencies": [
        purchase("usd", currency="USD", goods_amount=None, services_amount="9.00"),
        purchase(
            "usd-short",
            currency="USD",
            goods_amount="4.00",
            services_amount=None,
            net_amount="9.00",
        ),
        purchase(
            "eur", currency="EUR", goods_amount="5", services_amount=None, net_amount="8"
        ),
        purchase("none", currency=None, goods_amount="5", services_amount=None),
    ],
}

# Each card total as (known_amount, populated_count, applicable_count,
# unsupported_count, unknown_count). The first four are what the card showed
# before #2714; only unknown_count follows the rule that a purchase adds up.
WHOLE = {
    "goods": ("70.00", 1, 1, 0, 0),
    "itbis": ("18.00", 1, 1, 0, 0),
    "services": ("30.00", 1, 1, 0, 0),
}
OPEN = {
    "goods": ("70.00", 1, 2, 0, 1),
    "itbis": ("36.00", 2, 2, 0, 0),
    "services": ("30.00", 1, 2, 0, 1),
}
CARD_TOTALS = {
    "mixed": {
        "goods": ("140.00", 2, 2, 0, 0),
        "itbis": ("36.00", 2, 2, 0, 0),
        "services": ("60.00", 2, 2, 0, 0),
    },
    "goods only": {
        "goods": ("115.00", 2, 2, 0, 0),
        "itbis": ("36.00", 2, 2, 0, 0),
        "services": ("30.00", 1, 2, 0, 0),
    },
    "services only": {
        "goods": ("70.00", 1, 2, 0, 0),
        "itbis": ("36.00", 2, 2, 0, 0),
        "services": ("75.00", 2, 2, 0, 0),
    },
    "both blank": OPEN,
    "blank, zero net": OPEN,
    "blank, no net": OPEN,
    "goods short": OPEN | {"goods": ("110.00", 2, 2, 0, 1)},
    "services short": OPEN | {"services": ("70.00", 2, 2, 0, 1)},
    "both short": OPEN
    | {"goods": ("110.00", 2, 2, 0, 1), "services": ("60.00", 2, 2, 0, 1)},
    "typed, no net": OPEN
    | {"goods": ("140.00", 2, 2, 0, 1), "services": ("60.00", 2, 2, 0, 1)},
    "credits": {
        "goods": ("38.00", 5, 5, 1, 2),
        "itbis": ("-18.00", 5, 5, 1, 1),
        "services": ("30.00", 3, 5, 1, 2),
    },
    "currencies": {
        **WHOLE,
        ("EUR", "goods"): ("5.00", 1, 1, 0, 1),
        ("EUR", "itbis"): ("18.00", 1, 1, 0, 0),
        ("EUR", "services"): ("0.00", 0, 1, 0, 1),
        ("USD", "goods"): ("4.00", 1, 2, 0, 1),
        ("USD", "itbis"): ("36.00", 2, 2, 0, 0),
        ("USD", "services"): ("9.00", 1, 2, 0, 1),
        (None, "goods"): (None, 1, 1, 0, 1),
        (None, "itbis"): (None, 1, 1, 0, 1),
        (None, "services"): (None, 0, 1, 0, 1),
    },
}


@pytest.mark.parametrize("case", CARD_CASES)
def test_parcial_changes_only_completeness_never_a_typed_amount(case):
    answer = run([purchase("whole"), *CARD_CASES[case]])
    shown = {
        (total.currency, total.basis): (
            total.known_amount,
            total.populated_count,
            total.applicable_count,
            total.unsupported_count,
            total.unknown_count,
        )
        for total in answer.fiscal_totals
    }
    expected = {
        key if isinstance(key, tuple) else ("DOP", key): value
        for key, value in CARD_TOTALS[case].items()
    }
    assert shown == expected
    for total in answer.fiscal_totals:
        assert total.complete is (total.unknown_count == total.unsupported_count == 0)
        assert total.amount == (total.known_amount if total.complete else None)
