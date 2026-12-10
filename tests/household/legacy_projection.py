"""The only public projection of granted accounts and their linked activity."""

from typing import Any

from argus.domain.household.access import (
    HouseholdFinancialScope,
)
from argus.domain.recording.repository import StoredAccount
from argus.domain.recording.schemas import account_response


def account(scope: HouseholdFinancialScope, stored: StoredAccount) -> dict[str, Any]:
    access = scope.accounts[stored.account.id]
    body = account_response(stored).model_dump(mode="json")

    def redact(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "recorded_by":
                    value[key] = None
                elif "debt_account_id" in key and item not in scope.accounts:
                    value[key] = None
                else:
                    redact(item)
        elif isinstance(value, list):
            for item in value:
                redact(item)

    redact(body)
    return {
        "account": body,
        "owner_name": access.owner_name,
        "permission": access.permission,
        "is_owner": access.owner_id == scope.actor_id,
    }
