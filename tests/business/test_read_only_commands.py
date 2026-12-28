"""A person with only read access gets the refusal, and the database is never
asked to keep the command."""

from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4

import pytest
from argus.domain.business.actions import BusinessActions
from argus.domain.business.authority import ActionContext
from argus.domain.business.contracts.actions import (
    DecideFiscalInclusion,
    MarkPersonal,
    ReviewDraft,
)
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.roles import BusinessRole


class Database:
    """Answers the live grant and keeps every statement it is sent."""

    def __init__(self, role: BusinessRole) -> None:
        self.statements: list[str] = []
        self.actor = TrustedActor(actor_id=uuid4(), actor_kind="member", space_id=uuid4())
        self.grant = {
            "id": uuid4(),
            "owner_id": str(uuid4()),
            "name": "Taller Ensayo",
            "current_owner_id": str(uuid4()),
            "business_role": role.value,
            "country": "DO",
            "business_rnc": None,
            "issuer_id": uuid4(),
            "expires": False,
        }
        self.context = ActionContext(
            self.actor,
            self.grant["id"],
            self.grant["owner_id"],
            self.grant["name"],
            self.grant["current_owner_id"],
            role,
        )

    def connection(self):  # noqa: ANN201
        return nullcontext(self)

    def transaction(self):  # noqa: ANN201
        return nullcontext()

    def cursor(self, **_):  # noqa: ANN003, ANN201
        return nullcontext(self)

    def execute(self, statement: str, _params: tuple = ()):  # noqa: ANN201
        self.statements.append(statement)
        self._found = [self.grant] if "business_client_grants" in statement else []
        self.description = self._found or None
        return self

    def fetchone(self):  # noqa: ANN201
        return self._found[0] if self._found else None

    def fetchall(self):  # noqa: ANN201
        return self._found

    @property
    def stored(self) -> list[str]:
        return [s for s in self.statements if s.lstrip().startswith("insert into")]


COMMANDS = {
    "review": ReviewDraft.model_validate(
        {
            "version": 1,
            "facts": {"counterparty": {"state": "known", "value": "Ferretería"}},
        }
    ),
    "mark_personal": MarkPersonal(version=1, personal=True),
    "decide_606": DecideFiscalInclusion(version=1, include=True),
}


@pytest.mark.parametrize("command", COMMANDS)
def test_a_read_only_person_is_refused_before_anything_is_stored(command):
    database = Database(BusinessRole.VIEWER)
    service = BusinessActions(database, SimpleNamespace())
    result = getattr(service, command)(
        database.context, uuid4(), COMMANDS[command], str(uuid4())
    )
    assert (result.outcome, result.code) == (
        "permission_denied",
        "business_permission_denied",
    )
    assert database.stored == []
