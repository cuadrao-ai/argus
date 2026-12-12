"""Account lookup used by the stored Household cleanup path."""

from __future__ import annotations

from typing import TYPE_CHECKING

from argus.domain.owner_scope import PERSONAL

from .schemas import OwnedAccountRef

if TYPE_CHECKING:
    from psycopg import Connection


def _ref_from_stored(stored) -> OwnedAccountRef:  # noqa: ANN001
    facts = stored.account
    return OwnedAccountRef(
        id=facts.id,
        user_id=facts.user_id,
        type=facts.type,
        currency=facts.currency,
        nickname=facts.nickname,
        archived=facts.archived,
        ownership_share_bps=facts.ownership_share_bps,
    )


class FinancialAccountLookup:
    """Adapts a financial-account repository into OwnedAccountRef lookups."""

    def __init__(self, repository) -> None:  # noqa: ANN001
        self._repository = repository

    def owned_account(
        self, *, user_id: str, account_id: str, connection: Connection | None = None
    ) -> OwnedAccountRef | None:
        borrowed = {"connection": connection} if connection is not None else {}
        stored = self._repository.get_account(
            user_id=user_id, account_id=account_id, scope=PERSONAL, **borrowed
        )
        if stored is None:
            return None
        return _ref_from_stored(stored)

    def account_by_id(
        self, *, account_id: str, connection: Connection | None = None
    ) -> OwnedAccountRef | None:
        getter = getattr(self._repository, "get_any_account", None)
        if getter is None:
            return None
        borrowed = {"connection": connection} if connection is not None else {}
        stored = getter(account_id=account_id, **borrowed)
        if stored is None:
            return None
        return _ref_from_stored(stored)
