"""The year check through the API: a read that came round again before the
upload stays out of Listos, the dossier offers the later date, and a person's
date ends it."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from argus.domain.business.ledger import business_day

from tests import test_business_listos_postgres as listos
from tests.test_business_listos_postgres import (
    _approve_many,
    _counts,
    _get,
    _group,
    _named,
    _read,
    _results,
    _review,
)

pytestmark = listos.pytestmark
people = listos.people
rig = listos.rig


def _dossier(rig, item: dict) -> dict:  # noqa: ANN001
    return _get(rig, f"/business/drafts/{item['draft_id']}/dossier")


def test_a_read_that_came_round_again_waits_for_a_person(rig) -> None:  # noqa: ANN001
    today = business_day(datetime.now(timezone.utc))
    uploaded = today.year
    receipt = _read(rig, {"occurred_on": date(uploaded - 2, 11, 4).isoformat()})
    last = date(uploaded, 11, 4)
    latest = last if last <= today else date(uploaded - 1, 11, 4)

    assert _group(rig, receipt) == ("attention", "check_details")
    assert _counts(rig) == (0, 1)
    item = _named(rig, receipt)
    dossier = _dossier(rig, item)
    assert (dossier["upload_year"], dossier["year_to_check"]) == (uploaded, True)
    assert dossier["year_suggestion"] == latest.isoformat()
    assert dossier["approval_available"] is True
    assert _results(_approve_many(rig, [item])) == [("refused", "not_listo")]

    stated = {"state": "known", "value": date(uploaded - 2, 11, 5).isoformat()}
    edited = _review(rig, item, {"facts": {"occurred_on": stated}})

    assert edited["facts"]["occurred_on"]["origin"] != "extracted"
    assert (edited["upload_year"], edited["year_to_check"]) == (uploaded, False)
    assert edited["year_suggestion"] is None
    assert _group(rig, receipt) == ("listo", None)


@pytest.mark.parametrize("days", [0, 15, 364])
def test_a_read_within_the_year_before_the_upload_is_listo(rig, days: int) -> None:  # noqa: ANN001
    today = business_day(datetime.now(timezone.utc))
    receipt = _read(rig, {"occurred_on": (today - timedelta(days=days)).isoformat()})

    dossier = _dossier(rig, _named(rig, receipt))
    assert (dossier["upload_year"], dossier["year_to_check"]) == (today.year, False)
    assert _group(rig, receipt) == ("listo", None)
