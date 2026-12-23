from __future__ import annotations

from datetime import date

import pytest
from argus.domain.business.contracts.invoicing import InvoiceDraft
from argus.domain.business.invoicing.validation import draft_errors
from argus.domain.calendar_date import calendar_date
from argus.domain.ingestion.reconcile.model import ReconcileError
from argus.domain.ingestion.reconcile.service import _clean_resolution

OTHER_ISO_FORMS = ("20261031", "2026-W44-6", "2026W446")


def test_calendar_date_reads_the_dashed_form() -> None:
    assert calendar_date("2026-10-31") == date(2026, 10, 31)


@pytest.mark.parametrize("value", [*OTHER_ISO_FORMS, "", "2026-02-30", None, 20261031])
def test_calendar_date_refuses_every_other_form(value: object) -> None:
    with pytest.raises(ValueError):
        calendar_date(value)


@pytest.mark.parametrize("value", OTHER_ISO_FORMS)
def test_typed_dates_keep_the_dashed_form(value: str) -> None:
    errors = draft_errors(InvoiceDraft(issued_on=value, due_on="2026-10-31"))
    assert errors["issued_on"] == "date"
    with pytest.raises(ReconcileError):
        _clean_resolution({"occurred_on": value})
