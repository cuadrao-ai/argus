"""Budget definitions own limits; Recording owns every actual amount."""

from typing import Any

from argus.domain.planning import model
from argus.domain.recording.errors import (
    AccountNotFound,
    RecordingInputError,
)
from argus.domain.recording.loop_schemas import CATEGORY_IDS
from argus.domain.recording.money_home import period
from argus.domain.recording.money_schemas import ELIGIBILITY
from argus.domain.recording.repository import StoredAccount


class BudgetScopeConflict(RecordingInputError):
    def __init__(self) -> None:
        super().__init__(
            "budget_scope_conflict",
            "An active budget already covers this scope and month.",
        )


def scope(item: dict[str, Any]) -> tuple:
    return (
        item["month"],
        item["currency"],
        tuple(item["account_ids"]),
        tuple(item["category_ids"]),
        item["include_uncategorized"],
    )


def validate(
    item: dict[str, Any], accounts: list[StoredAccount], state: dict[str, Any]
) -> None:
    item["name"] = item["name"].strip()
    if not item["name"]:
        model.fail("title_invalid", "Enter a name.")
    period(item["month"], state["selection"]["time_zone"])
    by_id = {a.account.id: a.account for a in accounts}
    for key in ("account_ids", "category_ids"):
        if len(item[key]) != len(set(item[key])):
            model.fail("budget_scope_duplicate", "Choose each scope member once.")
        item[key] = sorted(item[key])
    if not item["category_ids"] and not item["include_uncategorized"]:
        model.fail("budget_category_required", "Choose a category or Uncategorized.")
    if any(category not in CATEGORY_IDS for category in item["category_ids"]):
        model.fail("category_invalid", "Choose a supported expense category.")
    for aid in item["account_ids"]:
        account = by_id.get(aid)
        if account is None:
            raise AccountNotFound()
        if item["archived"]:
            continue
        if account.type not in ELIGIBILITY["expense"]:
            model.fail("account_ineligible", "Choose an account that supports expenses.")
        if account.currency != item["currency"]:
            model.fail("currency_mismatch", "Choose accounts in the budget currency.")
    if not item["archived"] and any(
        other["id"] != item["id"]
        and not other["archived"]
        and scope(other) == scope(item)
        for other in state["budgets"].values()
    ):
        raise BudgetScopeConflict()
