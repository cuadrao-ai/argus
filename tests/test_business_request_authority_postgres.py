"""On real Postgres: a request proves the caller's Business authority once and
its reads trust that proof, the record's dossier among them, while a write
proves it again under row locks; a grant with an end time is proved again
before its transaction commits."""

from __future__ import annotations

from contextvars import copy_context
from time import sleep

import pytest
from argus.domain.business.authority import (
    ActionError,
    BusinessAuthority,
    request_authority,
)
from argus.domain.business.contracts.actions import ReviewDraft
from argus.domain.business.contracts.facts import BusinessFactPatch
from argus.domain.business.transactions import reading, transaction
from psycopg.errors import ReadOnlySqlTransaction
from psycopg_pool import ConnectionPool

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
        assert service.dossier(context, draft).space_name == named
    with pytest.raises(ActionError, match="business_record_not_found"):
        service.record_context(context)
    with pytest.raises(ActionError, match="business_record_not_found"):
        service.dossier(context, draft)


def test_a_new_request_proves_again(actions) -> None:  # noqa: ANN001
    service, context, grant = actions
    with request_authority():
        service.record_context(context)
    _set_grant(service, grant, "revoked_at=now()")
    with request_authority(), pytest.raises(
        ActionError, match="business_record_not_found"
    ):
        service.record_context(context)


def test_work_that_outlives_its_request_proves_authority_again(actions) -> None:  # noqa: ANN001
    """Work started in a request carries its context, as ``create_task``,
    ``to_thread`` and background tasks do. Once the request ends, that work
    proves authority again and keeps no proof it makes."""

    service, context, grant = actions
    with request_authority():
        service.record_context(context)
        leaked = copy_context()
    leaked.run(service.record_context, context)
    _set_grant(service, grant, "revoked_at=now()")
    with pytest.raises(ActionError, match="business_record_not_found"):
        leaked.run(service.record_context, context)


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


def test_a_trusted_read_leaves_no_read_only_state_on_its_connection(actions) -> None:  # noqa: ANN001
    """The database transaction is a read-only snapshot, never the pooled
    connection, so the next transaction on that same connection writes at the
    default isolation."""

    _, context, _ = actions
    update = "update public.spaces set name=name where id=%s"
    isolation = "show transaction_isolation"
    with ConnectionPool(shared.DSN, min_size=1, max_size=1) as pool:
        authority = BusinessAuthority(pool)
        with request_authority():
            with transaction(authority, context):
                pass
            with reading(authority, context) as tx:
                assert tx.rows("show transaction_read_only") == [
                    {"transaction_read_only": "on"}
                ]
                assert tx.rows(isolation) == [{"transaction_isolation": "repeatable read"}]
                assert tx.connection.read_only is None
                assert tx.connection.isolation_level is None
            with pytest.raises(ReadOnlySqlTransaction), reading(
                authority, context
            ) as tx:
                tx.rows(update, (context.actor.space_id,))
            with transaction(authority, context, "prepare") as tx:
                assert tx.rows("show transaction_read_only") == [
                    {"transaction_read_only": "off"}
                ]
                assert tx.rows(isolation) == [{"transaction_isolation": "read committed"}]
                tx.rows(update, (context.actor.space_id,))
        with pool.connection() as connection:
            assert connection.read_only is None
            assert connection.isolation_level is None
            assert connection.execute("show transaction_read_only").fetchone() == ("off",)
            assert connection.execute(isolation).fetchone() == ("read committed",)
