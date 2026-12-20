from __future__ import annotations

from uuid import uuid4

import pytest
from argus.domain.business.actions.approval import _money_request
from argus.domain.business.actions.dossier import blockers
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.dossier import AccountChoice, Blocker
from argus.domain.business.contracts.facts import BusinessFacts, FiscalFacts
from argus.domain.business.fact_blockers import account_blocker
from faker import Faker


def _known(value):
    return {
        "state": "known",
        "value": value,
        "origin": "owner_stated",
        "source_ids": [uuid4()],
    }


def _facts(kind: str = "income", funding: dict | None = None) -> BusinessFacts:
    return BusinessFacts.model_validate(
        {
            "kind": _known(kind),
            "amount": _known("5000"),
            "currency": {
                "state": "known",
                "value": "DOP",
                "origin": "default",
                "source_ids": [],
            },
            "occurred_on": _known("2026-10-09"),
            "funding": _known(
                funding or {"kind": "business_account", "account_id": uuid4()}
            ),
            "business_share": _known({"kind": "all"}),
        }
    )


def facts_account(facts: BusinessFacts) -> AccountChoice:
    return AccountChoice(
        id=facts.funding.value.account_id, nickname=None, type="cash", currency="DOP"
    )


def _blockers(facts: BusinessFacts, account_type: str = "cash", currency: str = "DOP"):
    account = (
        (
            AccountChoice(
                id=facts.funding.value.account_id,
                nickname=None,
                type=account_type,
                currency=currency,
            ),
        )
        if facts.funding.state == "known"
        and facts.funding.value.kind == "business_account"
        else ()
    )
    return blockers(facts, account)


def test_income_draft_refuses_owner_funds_and_a_partial_share() -> None:
    ready = _facts()
    assert _blockers(ready) == []
    assert _blockers(_facts("expense")) == []
    assert {
        (item.code, item.field)
        for item in _blockers(_facts("income", {"kind": "owner_funds"}))
    } == {("business_funding_unsupported", "funding")}
    partial = ready.model_dump(mode="json")
    partial["business_share"] = _known({"kind": "partial", "amount": "100"})
    assert any(
        item.code == "business_allocation_unsupported"
        for item in _blockers(BusinessFacts.model_validate(partial))
    )
    missing = ready.model_dump(mode="json")
    missing["amount"] = {"state": "unknown", "value": None}
    assert any(
        item.field == "amount"
        for item in _blockers(BusinessFacts.model_validate(missing))
    )
    assert any(
        item.code == "activity_kind_unsupported"
        for item in _blockers(_facts("loan_received"))
    )
    categorized = ready.model_dump(mode="json")
    categorized["category_id"] = _known("groceries")
    assert {
        (item.code, item.field)
        for item in _blockers(BusinessFacts.model_validate(categorized))
    } == {("business_category_unsupported", "category_id")}


def test_income_readiness_requires_scoped_liquid_matching_currency_account() -> None:
    income = _facts()
    assert _blockers(income) == []
    for account_type in ("credit_card", "other_debt"):
        assert {(item.code, item.field) for item in _blockers(income, account_type)} == {
            ("account_ineligible", "funding")
        }
    assert {(item.code, item.field) for item in _blockers(income, currency="USD")} == {
        ("import_currency_mismatch", "funding")
    }
    assert {(item.code, item.field) for item in blockers(income, ())} == {
        ("business_record_not_found", "funding")
    }
    expense = _facts("expense")
    assert _blockers(expense, "credit_card") == []


def test_an_account_approval_cannot_record_on_holds_an_expense() -> None:
    expense = _facts("expense")
    account = facts_account(expense)

    assert account_blocker(expense, (account,)) is None
    assert account_blocker(expense, ()) == Blocker(
        code="business_record_not_found", field="funding"
    )
    assert account_blocker(
        expense, (account.model_copy(update={"currency": "USD"}),)
    ) == Blocker(code="import_currency_mismatch", field="funding")
    assert account_blocker(
        expense, (account.model_copy(update={"type": "other_debt"}),)
    ) is None


def test_income_money_request_uses_receiving_business_account_only() -> None:
    facts = _facts()
    request = _money_request(facts, uuid4(), "income")
    assert request.kind == "income"
    assert request.account_id == str(facts.funding.value.account_id)
    assert request.amount == "5000"
    assert request.occurred_at.date().isoformat() == "2026-10-09"
    assert request.owner_funding is None
    assert request.source_id is None
    assert request.category_id is None
    assert request.preview_token is None
    with pytest.raises(ActionError, match="activity_kind_unsupported"):
        _money_request(facts, uuid4(), "expense")
    with pytest.raises(ActionError, match="business_funding_unsupported"):
        _money_request(_facts("income", {"kind": "owner_funds"}), uuid4(), "income")


def _unstated(kind: str, state: str) -> BusinessFacts:
    facts = _facts(kind).model_dump(mode="json")
    facts["funding"] = (
        {"state": state}
        if state == "unknown"
        else {"state": state, "origin": "owner_stated", "source_ids": [uuid4()]}
    )
    facts["business_share"] = {"state": "unknown"}
    return BusinessFacts.model_validate(facts)


@pytest.mark.parametrize("state", ["unknown", "owner_does_not_know"])
@pytest.mark.parametrize("kind", ["expense", "income"])
def test_a_purchase_or_a_sale_needs_no_funding_and_no_share(kind, state) -> None:
    facts = _unstated(kind, state)
    assert blockers(facts, ()) == []
    space = uuid4()
    request = _money_request(facts, space, kind)
    assert request.unstated_funding.owner_space_id == space
    assert request.unstated_funding.currency == "DOP"
    assert request.owner_funding is None
    assert request.account_id is None


@pytest.mark.parametrize("state", ["unknown", "owner_does_not_know"])
def test_a_refund_needs_funding(state) -> None:
    facts = _unstated("refund", state)
    assert [(item.code, item.field) for item in blockers(facts, ())] == [
        ("fact_required", "funding")
    ]
    with pytest.raises(ActionError, match="fact_required"):
        _money_request(facts, uuid4(), "refund")


@pytest.fixture
def unfunded_purchase(faker: Faker) -> BusinessFacts:
    facts = _unstated("expense", "unknown").model_dump(mode="json")
    facts["amount"] = _known(str(faker.pydecimal(left_digits=4, right_digits=2, positive=True)))
    facts["counterparty"] = _known(faker.company())
    return BusinessFacts.model_validate(facts)


@pytest.mark.parametrize(
    "ecf_prefix,ncf_prefix,needs_funding",
    [("E34", None, True), ("E34", "B01", True), ("E31", "B04", False)],
)
def test_approval_uses_the_ecf_before_the_ncf_for_credit_note_funding(
    unfunded_purchase: BusinessFacts,
    faker: Faker,
    ecf_prefix: str,
    ncf_prefix: str | None,
    needs_funding: bool,
) -> None:
    fiscal = {"ecf": _known(faker.numerify(ecf_prefix + "##########"))}
    if ncf_prefix is not None:
        fiscal["ncf"] = _known(faker.numerify(ncf_prefix + "########"))
    facts = unfunded_purchase.model_copy(update={"fiscal": FiscalFacts.model_validate(fiscal)})

    assert [(item.code, item.field) for item in blockers(facts, ())] == (
        [("fact_required", "funding")] if needs_funding else []
    )


@pytest.mark.parametrize("ncf_prefix,needs_funding", [("B04", True), ("B01", False)])
def test_approval_requires_funding_for_a_credit_note_even_when_kind_is_expense(
    unfunded_purchase: BusinessFacts,
    faker: Faker,
    ncf_prefix: str,
    needs_funding: bool,
) -> None:
    fiscal = FiscalFacts.model_validate(
        {"ncf": _known(faker.numerify(ncf_prefix + "########"))}
    )
    facts = unfunded_purchase.model_copy(update={"fiscal": fiscal})

    assert [(item.code, item.field) for item in blockers(facts, ())] == (
        [("fact_required", "funding")] if needs_funding else []
    )


def test_expense_money_request_keeps_owner_funds_path() -> None:
    facts = _facts("expense", {"kind": "owner_funds"})
    request = _money_request(facts, uuid4(), "expense")
    assert request.kind == "expense"
    assert request.account_id is None
    assert request.owner_funding is not None
