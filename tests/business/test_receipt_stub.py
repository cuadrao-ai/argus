"""The shared read stays acceptable as the upload clock crosses years."""

from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
from argus.domain import clock as new_york_clock
from argus.domain.business.accepted_dates import reader_date_reason
from argus.domain.business.bandeja_group import upload_year, year_to_check
from argus.domain.business.contracts.facts import BusinessFacts, Known
from argus.domain.clock import new_york_now, new_york_today
from argus.domain.ingestion.email_intake.budget import business_day

from tests.business.receipt_stub import ReceiptStub, receipt_date


@pytest.mark.parametrize(
    "instant",
    [
        "2027-01-02T12:00:00+00:00",
        "2027-01-01T03:59:59+00:00",
        "2027-01-01T04:00:00+00:00",
        "2028-02-29T12:00:00+00:00",
        "2037-01-02T12:00:00+00:00",
    ],
)
def test_shared_read_uses_the_upload_business_day(instant, freeze_new_york_clock):  # noqa: ANN001
    freeze_new_york_clock(datetime.fromisoformat(instant))
    uploaded_at = new_york_now().astimezone(timezone.utc)
    stub = ReceiptStub()
    issued = date.fromisoformat(stub.rows[0]["occurred_on"])
    facts = BusinessFacts(
        occurred_on=Known(
            value=issued,
            origin="extracted",
            source_ids=(uuid4(),),
        )
    )
    assert not year_to_check(facts, upload_year(uploaded_at))
    assert reader_date_reason(issued) is None
    assert issued == business_day(uploaded_at)
    assert stub.details["occurred_on"] == issued.isoformat()


def test_receipt_date_keeps_the_day_that_opened_the_read(monkeypatch):
    """A later read of today stays on the business day the receipt opened with.

    03:59:30 UTC is still November 24 in Santo Domingo. 04:00:30 UTC is the 25th.
    """

    instants = iter(
        (
            datetime(2026, 11, 25, 3, 59, 30, tzinfo=timezone.utc),
            datetime(2026, 11, 25, 4, 0, 30, tzinfo=timezone.utc),
        )
    )

    class _Moving(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            at = next(instants)
            return at.astimezone(tz) if tz is not None else at.replace(tzinfo=None)

    monkeypatch.setattr(new_york_clock, "datetime", _Moving)
    opened = receipt_date()
    assert receipt_date() == opened == "2026-11-24"


def test_receipt_date_is_the_santo_domingo_day_of_that_instant(freeze_new_york_clock):  # noqa: ANN001
    """04:00:30 UTC is November 25 in Santo Domingo and still the 24th in New York."""

    freeze_new_york_clock(datetime(2026, 11, 25, 4, 0, 30, tzinfo=timezone.utc))
    assert receipt_date() == "2026-11-25"
    assert new_york_today() == date(2026, 11, 24)
    assert receipt_date() == "2026-11-25"
