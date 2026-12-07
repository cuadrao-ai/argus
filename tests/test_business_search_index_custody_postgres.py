"""Real PostgreSQL: when account deletion hands a retained Business to its
custodian, every row of that Business stays in the search index."""

from __future__ import annotations

import pytest
from argus.domain.business import search_index
from argus.domain.business.custody_graph import PostgresBusinessCustodyGraph

from tests.test_business_custody_graph_postgres import (  # noqa: F401
    _closed_args,
    actions,
    custody,
    prepared,
    pytestmark,
    users,
)


def _rows(db, space: str) -> set[tuple[str, str]]:  # noqa: ANN001
    return {
        (kind, str(record))
        for kind, record in db.execute(
            "select kind, record_id from public.business_search_index where space_id = %s",
            (space,),
        )
    }


@pytest.mark.owner_acts
def test_a_retained_business_keeps_its_rows_through_the_custody_move(custody) -> None:  # noqa: ANN001, F811
    w = custody
    with w["pool"].connection() as db:
        assert search_index.drift(db, [w["space"]]) == 0
        records = {row for row in _rows(db, w["space"]) if row[0] != "email_deliveries"}
    assert {kind for kind, _ in records} == {"accounts", "expenses"}

    assert PostgresBusinessCustodyGraph(w["pool"]).detach(**_closed_args(w)).moved

    with w["pool"].connection() as db:
        assert search_index.drift(db, [w["space"]]) == 0
        # The move removes the email, so its file is a document again.
        assert _rows(db, w["space"]) == records | {("documents", str(w["cid"]))}
