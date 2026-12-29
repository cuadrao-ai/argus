"""On real Postgres: a read of the Business's receipts takes every row on the
one connection its snapshot holds, on a pool that has no second connection to
lend, and after a delete, a restore and an accept it shows that write."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest
from argus.api.business import BusinessContext
from argus.api.business_drafts import (
    overview_with_drafts,
    search_receipt_facts,
    unread_backlog,
    updates_with_drafts,
)
from argus.api.business_receipt_activity import bandeja_days, counts_now
from argus.api.routers.business import list_receipts
from argus.domain.business.actions import BusinessActions
from argus.domain.business.contracts.actions import ApproveExpense
from argus.domain.ingestion.reconcile.service import ReconciliationService
from argus.domain.ingestion.reconcile.store_postgres import PostgresImportStore
from argus.domain.recording.money_service import MoneyService
from argus.domain.recording.postgres_repository import PostgresFinancialAccountRepository
from argus.domain.recording.service import FinancialAccountService
from psycopg_pool import ConnectionPool
from starlette.responses import Response

from tests import test_business_actions_postgres as shared
from tests import test_business_document_delete_postgres as deleting
from tests.business_accept_support import seen_gaps
from tests.test_business_list_version_postgres import _request
from tests.test_business_receipt_views_postgres import _web
from tests.test_financial_accounts_postgres import DSN

users = shared.users
actions = shared.actions
pytestmark = [shared.pytestmark, pytest.mark.owner_acts]
#: Seconds a borrow waits for the pool's one connection before it fails.
WAIT = 2.0
YEAR = (date(2026, 1, 1), date(2026, 12, 31))
#: Every read that takes the receipts of the Business, or the one named.
READS: dict[str, Callable[[BusinessContext, str], object]] = {
    "the whole list": lambda web, _: list_receipts(_request(), Response(), "all", None, web),
    "the inbox": lambda web, _: list_receipts(_request(), Response(), "inbox", None, web),
    "Inicio": lambda web, _: overview_with_drafts(web, *YEAR),
    "the counts": lambda web, _: counts_now(web),
    "the month close and the export preview": lambda web, _: bandeja_days(web),
    "the updates": lambda web, _: updates_with_drafts(web),
    "the receipts waiting for a read": lambda web, _: unread_backlog(web),
    "the search": lambda web, receipt: search_receipt_facts(web, {receipt}, set()),
}


@contextmanager
def one_connection(context) -> Iterator[BusinessContext]:  # noqa: ANN001
    """The same Business through a pool of one connection: a read that holds
    it and asks for another fails after ``WAIT`` seconds."""

    with ConnectionPool(DSN, min_size=1, max_size=1, timeout=WAIT) as pool:
        money = MoneyService(FinancialAccountService(PostgresFinancialAccountRepository(pool)))
        imports = ReconciliationService(
            PostgresImportStore(pool), money, lambda: datetime.now(timezone.utc)
        )
        yield _web(BusinessActions(pool, imports), context)


def _accept(service, context, draft) -> None:  # noqa: ANN001
    approved = service.approve(
        context,
        draft,
        ApproveExpense(
            action="record_expense",
            version=service.dossier(context, UUID(str(draft))).version,
            accept_gaps=seen_gaps(service, context, draft),
        ),
        str(uuid4()),
    )
    assert approved.outcome == "applied", approved


def _act(client, draft, action: str) -> None:  # noqa: ANN001
    answer = deleting._act(client, draft, action)
    assert answer.status_code == 200, (action, answer.text)


def test_each_read_holds_one_connection_and_shows_the_write_before_it(actions) -> None:  # noqa: ANN001
    service, context, receipt, draft, web = deleting._ready(actions)
    client = deleting._client(service, context)
    writes: dict[str, Callable[[], None]] = {
        "nothing": lambda: None,
        "delete": lambda: _act(client, draft, "delete"),
        "restore": lambda: _act(client, draft, "restore"),
        "accept": lambda: _accept(service, context, draft),
    }
    with one_connection(context) as alone:
        before = None
        for written, write in writes.items():
            write()
            for read in READS.values():
                read(alone, receipt)
            shown = counts_now(alone)
            assert shown == counts_now(web), written
            assert shown != before, written
            before = shown
