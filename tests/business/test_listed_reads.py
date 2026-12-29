"""A read of the whole Business takes of each stored reading what a listed row
uses. A reading that may still wait for its hand-off is listed whole, and a
listed read never stands in for the whole reading."""

from __future__ import annotations

import pytest
from argus.api.documents import documents_service
from argus.domain.business.actions.mutations import read_refusal
from argus.domain.ingestion.documents.models import ExtractionBatch, ListedRead
from pydantic import ValidationError

from tests.business.receipt_stub import ReceiptStub
from tests.business.test_business_api import (  # noqa: F401
    Owner,
    alice,
    prepared,
)

LISTED = {
    "receipt": {"merchant": "FERRETERIA LA ESQUINA SRL", "occurred_on": "2026-11-10"},
    "issues": [{"code": "incomplete_extraction"}],
    "entered_by": None,
}


def _stored(alice: Owner, receipt_id: str):  # noqa: ANN202, F811
    """The receipt's listed read beside its whole reading."""

    store, person = documents_service().store, alice.scope().person_id
    [(draft, listed)] = store.listed_reads(
        user_id=person, connection_ids=[receipt_id]
    ).values()
    return draft, listed, store.get(user_id=person, connection_id=receipt_id)


def test_a_read_with_no_error_is_listed_as_what_a_row_uses_of_it(
    alice: Owner,  # noqa: F811
) -> None:
    draft, listed, whole = _stored(alice, prepared(alice))
    assert draft.error_code is None
    assert listed == ListedRead.model_validate(
        {
            "receipt": {
                "merchant": whole.receipt.merchant,
                "occurred_on": whole.receipt.occurred_on,
            },
            "issues": [],
            "entered_by": None,
        }
    )
    assert whole.receipt.merchant and whole.receipt.occurred_on and not whole.issues
    assert alice.get("/receipts").json()["items"][0]["title"] == whole.receipt.merchant


def test_a_read_whose_draft_records_an_error_is_listed_whole(
    alice: Owner,  # noqa: F811
    stub: ReceiptStub,
) -> None:
    stub.readable = False
    draft, listed, whole = _stored(alice, prepared(alice))
    assert draft.error_code == "unreadable_document"
    assert isinstance(listed, ExtractionBatch) and listed == whole


def test_a_listed_read_does_not_answer_for_the_whole_reading() -> None:
    listed = ListedRead.model_validate(LISTED)
    with pytest.raises(AttributeError):
        read_refusal(listed)
    with pytest.raises(AttributeError):
        _ = listed.candidates


@pytest.mark.parametrize(
    "lacking",
    [
        {key: value for key, value in LISTED.items() if key != missing}
        for missing in LISTED
    ]
    + [
        {**LISTED, "receipt": {"merchant": "FERRETERIA LA ESQUINA SRL"}},
        {**LISTED, "receipt": {"occurred_on": "2026-11-10"}},
        {**LISTED, "issues": [{}]},
        {**LISTED, "receipt": {**LISTED["receipt"], "total": "3450.00"}},
    ],
)
def test_a_listed_read_that_lacks_what_a_row_uses_is_refused(lacking: dict) -> None:
    with pytest.raises(ValidationError):
        ListedRead.model_validate(lacking)
