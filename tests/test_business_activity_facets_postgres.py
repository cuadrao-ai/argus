# ruff: noqa: F811
from __future__ import annotations

import pytest
from psycopg import Connection

from tests import test_financial_accounts_postgres as shared
from tests.test_business_activity_postgres import (
    _activity_http,
    receipt,
)
from tests.test_business_activity_postgres import (
    authority as authority,
)
from tests.test_business_activity_postgres import (
    business as business,
)
from tests.test_business_activity_postgres import (
    people as people,
)

pytestmark = pytest.mark.skipif(not shared.DSN, reason="Disposable database required")


def test_activity_filter_facets_follow_the_readers_catalog_visibility(
    people, business, authority
):
    with Connection.connect(shared.DSN) as db:
        for index in range(26):
            receipt(
                db,
                business,
                people["editor"],
                {"action": "review_draft"},
                seconds_ago=index,
            )
        db.commit()

    with _activity_http(business, authority) as (client, acting_as):
        acting_as(people["viewer"])
        page = client.get("/business/activity").json()
        assert set(page["areas"]) == {"documents", "records"}
        assert set(page["action_groups"]) == {
            "uploads",
            "reading",
            "reviews",
            "approvals",
            "edits",
            "files",
        }
        cursor = page["next_cursor"]
        assert cursor is not None
        following = client.get("/business/activity", params={"cursor": cursor}).json()
        assert following["areas"] == page["areas"]
        assert following["action_groups"] == page["action_groups"]
        assert following["actors"] is None
        filtered = client.get("/business/activity", params={"area": "documents"}).json()
        assert filtered["areas"] == page["areas"]
        assert filtered["action_groups"] == page["action_groups"]

        acting_as(people["owner"])
        page = client.get("/business/activity").json()
        assert "business" in page["areas"]
        assert {"access", "settings"} <= set(page["action_groups"])


def test_activity_invoicing_facets_follow_availability(
    people, business, authority, monkeypatch
):
    from argus.api.routers import business_activity
    from argus.domain.business.activity import catalog

    # Today no invoice events carry actors. Add a catalog entry for this test so
    # the switch is still proven when there is an invoicing value to offer.
    monkeypatch.setattr(
        catalog,
        "ACTIONS",
        {
            **catalog.ACTIONS,
            "fixture_invoice": catalog.ActionSpec("invoicing", "invoices"),
        },
    )
    with _activity_http(business, authority) as (client, acting_as):
        acting_as(people["viewer"])
        for available in (False, True):
            monkeypatch.setattr(
                business_activity, "invoicing_available", lambda _, value=available: value
            )
            page = client.get("/business/activity").json()
            assert ("invoicing" in page["areas"]) is available
            assert ("invoices" in page["action_groups"]) is available
