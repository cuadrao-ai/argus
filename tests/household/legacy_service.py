"""Household application service: thin facade over the store."""

from __future__ import annotations

from .schemas import (
    CreateHouseholdRequest,
    HouseholdRecord,
    InvitationCreated,
)


class HouseholdService:
    def __init__(self, repository) -> None:  # noqa: ANN001
        self._repository = repository

    def create(self, *, user_id: str, request: CreateHouseholdRequest) -> HouseholdRecord:
        return self._repository.create_household(
            user_id=user_id, name=request.name, display_name=request.display_name
        )

    def get(self, *, user_id: str, household_id: str) -> HouseholdRecord:
        return self._repository.get_household(user_id=user_id, household_id=household_id)

    def invite(self, *, user_id: str, household_id: str) -> InvitationCreated:
        return self._repository.create_invitation(user_id=user_id, household_id=household_id)

    def accept(
        self,
        *,
        user_id: str,
        token: str | None = None,
        display_name: str = "Member",
        code: str | None = None,
    ):
        return self._repository.accept_invitation(
            user_id=user_id, token=token, display_name=display_name, code=code
        )

    def leave(self, *, user_id: str, household_id: str) -> None:
        self._repository.leave(user_id=user_id, household_id=household_id)

    def transfer_admin(
        self, *, user_id: str, household_id: str, new_admin_user_id: str
    ) -> HouseholdRecord:
        return self._repository.transfer_admin(
            admin_user_id=user_id,
            household_id=household_id,
            new_admin_user_id=new_admin_user_id,
        )

    def execute(self, *, actor, operation, key, body, household_id, action):
        from .commands import execute

        return execute(
            self._repository, actor=actor, operation=operation, key=key, body=body,
            household_id=household_id, action=action,
        )

    def replace_grants(self, *, user_id, household_id, account_id, recipients):
        return self._repository.replace_grants(
            user_id=user_id,
            household_id=household_id,
            account_id=account_id,
            recipients=recipients,
        )

    def transaction(self, actor, household_id):
        from contextlib import contextmanager

        @contextmanager
        def transaction():
            with self._repository.connection() as c, c.transaction():
                h = self._repository._require_member_row(
                    c, user_id=actor, household_id=household_id
                )
                yield c, h, {"id": h["membership_id"]}

        return transaction()
