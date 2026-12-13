"""Every primitive against a worked example, and every no-answer as a typed outcome."""

from __future__ import annotations

import math

import pytest
from argus.domain.finance import Money, NoSolution, tvm
from argus.domain.finance.outcomes import solved
from faker import Faker

fake = Faker()


# --- Money --------------------------------------------------------------------


def test_money_carries_its_currency_and_refuses_to_mix() -> None:
    pesos = Money(1_000, "DOP")
    assert pesos + Money(500, "DOP") == Money(1_500, "DOP")
    assert pesos.scaled(2).amount == 2_000
    with pytest.raises(ValueError, match="one currency"):
        pesos + Money(1, "USD")
    with pytest.raises(ValueError, match="ISO 4217"):
        Money(1, "dollars")
    with pytest.raises(ValueError, match="finite"):
        Money(math.inf, "USD")


# --- Time value of money -----------------------------------------------------


def test_loan_payment_matches_the_published_mortgage_table() -> None:
    # A 200,000 loan at 6 percent over 30 years costs 1,199.10 a month.
    monthly = tvm.payment(200_000, 0.0, 0.06 / 12, 360)
    assert solved(monthly) == pytest.approx(-1_199.10, abs=0.005)


def test_savings_future_value_matches_the_annuity_formula() -> None:
    # 500 a month at 5 percent, compounded monthly, for ten years.
    ending = tvm.future_value(0.0, -500.0, 0.05 / 12, 120)
    assert ending == pytest.approx(77_641.14, abs=0.01)
    # Payments at the start of each period earn one more month.
    early = tvm.future_value(0.0, -500.0, 0.05 / 12, 120, timing=1)
    assert early == pytest.approx(77_641.14 * (1 + 0.05 / 12), abs=0.01)


def test_every_unknown_round_trips_through_the_same_balance() -> None:
    rate, periods, pv, pmt = 0.004, 48, -12_000.0, -150.0
    fv = tvm.future_value(pv, pmt, rate, periods)
    assert tvm.present_value(fv, pmt, rate, periods) == pytest.approx(pv)
    assert solved(tvm.payment(pv, fv, rate, periods)) == pytest.approx(pmt)
    assert solved(tvm.periods(pv, pmt, fv, rate)) == pytest.approx(periods)
    assert solved(tvm.rate(pv, pmt, fv, periods)) == pytest.approx(rate, abs=1e-9)


def test_zero_rate_is_a_known_input_not_a_missing_one() -> None:
    assert tvm.future_value(-1_000.0, -100.0, 0.0, 10) == pytest.approx(2_000.0)
    assert solved(tvm.periods(-1_000.0, -100.0, 2_000.0, 0.0)) == pytest.approx(10)
    assert solved(tvm.payment(-1_000.0, 2_000.0, 0.0, 10)) == pytest.approx(-100.0)


def test_rate_solves_the_doubling_question() -> None:
    doubling = solved(tvm.rate(-1_000.0, 0.0, 2_000.0, 10))
    assert doubling == pytest.approx(2 ** (1 / 10) - 1, abs=1e-9)


@pytest.mark.parametrize(
    ("payment", "expected_code"),
    [
        (-2_000.0, "payment_never_balances"),  # below the monthly interest of 2,100
        (0.0, "payment_never_balances"),
    ],
)
def test_a_payment_that_never_clears_a_loan_names_the_payment(
    payment: float, expected_code: str
) -> None:
    outcome = tvm.periods(180_000.0, payment, 0.0, 0.14 / 12)
    assert isinstance(outcome, NoSolution)
    assert outcome.field == "payment"
    assert outcome.code == expected_code


def test_no_rate_fits_when_the_flows_cannot_balance() -> None:
    # Money that goes in and never comes back has no rate; a loss has a negative one.
    outcome = tvm.rate(-1_000.0, 0.0, 0.0, 10)
    assert isinstance(outcome, NoSolution)
    assert (outcome.field, outcome.code) == ("rate", "no_rate_fits")
    assert solved(tvm.rate(-1_000.0, -100.0, 500.0, 10)) < 0
    assert isinstance(tvm.rate(-1_000.0, 0.0, 2_000.0, 0), NoSolution)


def test_paying_extra_shortens_the_loan_and_cuts_interest() -> None:
    balance, rate = 180_000.0, 0.14 / 12
    baseline = solved(tvm.periods(balance, -5_000.0, 0.0, rate))
    faster = solved(tvm.periods(balance, -6_000.0, 0.0, rate))
    assert faster < baseline
    schedule = tvm.amortization_schedule(balance, rate, 5_000.0, math.ceil(baseline))
    assert schedule[0].interest == pytest.approx(2_100.0)
    assert schedule[0].principal == pytest.approx(2_900.0)
    assert schedule[-1].balance == pytest.approx(0.0, abs=5_000.0)
    assert all(
        later.balance < earlier.balance
        for earlier, later in zip(schedule, schedule[1:], strict=False)
    )


def test_savings_path_ends_where_future_value_says() -> None:
    path = tvm.savings_path(0.0, 0.05 / 12, 500.0, 120)
    assert len(path) == 120
    assert path[-1] == pytest.approx(77_641.14, abs=0.01)


def test_solved_refuses_to_unwrap_a_no_solution() -> None:
    with pytest.raises(ValueError, match="rate"):
        solved(NoSolution(field="rate", code="no_rate_fits"))
