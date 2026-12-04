"""On real Postgres: a request proves the caller's Business authority once and
its reads trust that proof, while a write proves it again under row locks; a
grant with an end time is proved again before its transaction commits."""

from __future__ import annotations

from time import sleep

import pytest
from argus.domain.business.authority import ActionError, request_authority
from argus.domain.business.contracts.actions import ReviewDraft
from argus.domain.business.contracts.facts import BusinessFactPatch
from argus.domain.business.transactions import reading, transaction
from psycopg.errors import ReadOnlySqlTransaction

from tests import test_business_actions_postgres as actions_support
from tests import test_financial_accounts_postgres as shared

users = shared.users
actions = actions_support.actions
pytestmark = actions_support.pytestmark


def _set_grant(service, grant, assignment: str) -> None:  # noqa: ANN001
    with service.authority.pool.connection() as db:
        db.execute(
            f"update public.business_client_grants set {assignment} where id=%s",
            (grant,),
        )


def _review(service, context, draft, version: int):  # noqa: ANN001, ANN202
    return service.review(
        context,
        draft,
        ReviewDraft(
            version=version,
            facts=BusinessFactPatch(counterparty={"state": "known", "value": "Ferretería"}),
        ),
        f"review-{version}",
    )


def test_a_read_trusts_the_request_proof_and_a_write_proves_again(actions) -> None:  # noqa: ANN001
    service, context, grant = actions
    draft, version = actions_support.create(service, context)
    with request_authority():
        named = service.record_context(context).space_name
        _set_grant(service, grant, "revoked_at=now()")
        assert service.record_context(context).space_name == named
        assert _review(service, context, draft, version).outcome == "not_found"
        with pytest.raises(ActionError, match="business_record_not_found"):
            service.dossier(context, draft)
    with pytest.raises(ActionError, match="business_record_not_found"):
        service.record_context(context)


def test_a_new_request_proves_again(actions) -> None:  # noqa: ANN001
    service, context, grant = actions
    with request_authority():
        service.record_context(context)
    _set_grant(service, grant, "revoked_at=now()")
    with request_authority(), pytest.raises(
        ActionError, match="business_record_not_found"
    ):
        service.record_context(context)


def test_a_trusted_read_cannot_write(actions) -> None:  # noqa: ANN001
    service, context, _ = actions
    with request_authority():
        service.record_context(context)
        with pytest.raises(ReadOnlySqlTransaction), reading(
            service.authority, context
        ) as tx:
            tx.rows(
                "update public.spaces set name=name where id=%s", (context.actor.space_id,)
            )
        assert service.record_context(context).space_id == context.actor.space_id


def test_a_grant_that_ends_inside_a_write_stops_it_at_commit(actions) -> None:  # noqa: ANN001
    service, context, grant = actions
    _set_grant(service, grant, "expires_at=clock_timestamp() + interval '1 second'")
    with pytest.raises(ActionError, match="business_record_not_found"):
        with transaction(service.authority, context, "prepare"):
            sleep(1.2)
    _set_grant(service, grant, "expires_at=clock_timestamp() + interval '1 hour'")
    with transaction(service.authority, context, "prepare") as tx:
        assert tx.authorization.expires


def test_a_read_proves_a_grant_with_an_end_time_again(actions) -> None:  # noqa: ANN001
    service, context, grant = actions
    _set_grant(service, grant, "expires_at=clock_timestamp() + interval '1 second'")
    with request_authority():
        service.record_context(context)
        sleep(1.2)
        with pytest.raises(ActionError, match="business_record_not_found"):
            service.record_context(context)
