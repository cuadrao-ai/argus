"""Every receipt that needs attention names its next step, and each step works."""

from __future__ import annotations

import pytest
from argus.api.documents import documents_service
from argus.api.ingestion import ingestion_hub
from argus.domain.ingestion.documents.failures import (
    ANSWER_CUT_OFF,
    NEVER_READ_AGAIN,
    READ_DEADLINE_PASSED,
)
from argus.domain.ingestion.documents.jobs import OUTCOME_UNKNOWN
from argus.domain.ingestion.documents.models import PreparationJob

from tests.business.receipt_stub import ReceiptStub, receipt_date, receipt_purchase
from tests.business.test_business_api import (  # noqa: F401
    Owner,
    alice,
    evidence,
    prepared,
)

UNREAD = ["account_id", "amount", "currency", "occurred_on"]
CONSENT = {"X-Extraction-Consent": "true"}
NEXT = ("status", "attention", "preparable", "enterable")


def _next(receipt: dict) -> tuple:
    return tuple(receipt[key] for key in NEXT)


def _job(alice: Owner, receipt_id: str) -> PreparationJob | None:  # noqa: F811
    person = alice.scope().person_id
    return documents_service().store.job(user_id=person, connection_id=receipt_id)


def _events(alice: Owner) -> list[tuple[str, str | None]]:  # noqa: F811
    scope = alice.scope()
    return sorted(
        (event["state"], event["activity_id"] and "expense")
        for event in ingestion_hub().sink.list(
            user_id=scope.person_id,
            states=("open", "accepting", "accepted", "dismissed"),
            scope=scope.owner,
        )
    )


def _enter_and_confirm(alice: Owner, receipt_id: str) -> dict:  # noqa: F811
    account = alice.account()
    fields = {
        "merchant": "Ferretería La Esquina",
        "occurred_on": receipt_date(),
        "amount": "3450.00",
        "currency": "DOP",
        "account_id": account,
    }
    entered = alice.resolve_receipt(receipt_id, 0, **fields)
    assert entered.status_code == 200, entered.text
    body = entered.json()
    assert (_next(body), body["missing_fields"]) == (
        ("review_ready", None, False, False),
        [],
    )
    replayed = alice.confirm(receipt_id, 0, "stale-entry")
    assert (replayed.status_code, replayed.json()["code"]) == (409, "stale_version")
    first = alice.confirm(receipt_id, body["version"], "by-hand").json()
    second = alice.confirm(receipt_id, body["version"], "other-tab").json()
    assert first["status"] == second["status"] == "confirmed"
    assert first["expense_id"] == second["expense_id"]
    [expense] = alice.get("/expenses", **{"from": receipt_date(), "to": receipt_date()}).json()["items"]
    assert (expense["id"], expense["receipt_id"], expense["amount"]) == (
        first["expense_id"],
        receipt_id,
        "3450.00",
    )
    return body


def test_a_read_past_its_deadline_has_its_own_reason_and_can_be_asked_again(
    alice: Owner,  # noqa: F811
    stub: ReceiptStub,
) -> None:
    stub.failure = READ_DEADLINE_PASSED
    receipt_id = prepared(alice)
    expired = alice.detail(receipt_id)
    assert (_next(expired), expired["error_code"]) == (
        ("needs_attention", "read_deadline_passed", True, True),
        READ_DEADLINE_PASSED,
    )
    assert alice.get("/updates").json()["items"][0]["attention"] == (
        "read_deadline_passed"
    )
    retried = alice.post(f"/receipts/{receipt_id}/prepare", **CONSENT)
    assert retried.status_code == 200, retried.text
    assert _next(alice.detail(receipt_id))[0] == "review_ready"


def test_a_cut_off_answer_has_its_own_reason_and_is_offered_no_other_read(
    alice: Owner,  # noqa: F811
    stub: ReceiptStub,
) -> None:
    stub.failure = ANSWER_CUT_OFF
    receipt_id = prepared(alice)
    cut_off = alice.detail(receipt_id)
    assert (_next(cut_off), cut_off["error_code"]) == (
        ("needs_attention", "answer_cut_off", False, True),
        ANSWER_CUT_OFF,
    )
    [listed] = alice.get("/receipts").json()["items"]
    assert _next(listed) == _next(cut_off)
    assert (listed["bandeja_group"]["label"], listed["activity"]["state"]) == (
        "cant_read",
        "read_failed",
    )
    assert alice.get("/updates").json()["items"][0]["attention"] == "answer_cut_off"
    assert stub.calls == [receipt_id]


@pytest.mark.parametrize("code", sorted(NEVER_READ_AGAIN))
def test_a_read_no_other_read_follows_refuses_a_request_to_read_the_file_again(
    alice: Owner,  # noqa: F811
    stub: ReceiptStub,
    code: str,
) -> None:
    stub.failure = code
    receipt_id = prepared(alice)
    ended, job = alice.detail(receipt_id), _job(alice, receipt_id)
    assert (ended["error_code"], ended["preparable"]) == (code, False)

    refused = alice.post(f"/receipts/{receipt_id}/prepare", **CONSENT)

    assert (refused.status_code, refused.json().get("code")) == (422, code)
    assert alice.reading(True).status_code == 200
    assert alice.upload().json()["id"] == receipt_id
    assert alice.detail(receipt_id) == ended
    assert _job(alice, receipt_id) == job, "no read was queued"
    assert stub.calls == [receipt_id]


@pytest.mark.parametrize(
    "code",
    ["extraction_provider_failed", "document_storage_unavailable", READ_DEADLINE_PASSED],
)
def test_a_read_that_may_succeed_next_time_is_read_again_on_request(
    alice: Owner,  # noqa: F811
    stub: ReceiptStub,
    code: str,
) -> None:
    stub.failure = code
    receipt_id = prepared(alice)
    job = _job(alice, receipt_id)
    assert alice.detail(receipt_id)["preparable"] is True

    retried = alice.post(f"/receipts/{receipt_id}/prepare", **CONSENT)

    assert retried.status_code == 200, retried.text
    assert _job(alice, receipt_id) != job, "the request queued a read"
    assert stub.calls == [receipt_id, receipt_id]


def test_a_failed_read_offers_a_consented_retry_and_entry_by_hand(
    alice: Owner,  # noqa: F811
    stub: ReceiptStub,
) -> None:
    stub.failure = "extraction_provider_failed"
    receipt_id = prepared(alice)
    failed = alice.detail(receipt_id)
    assert (_next(failed), failed["error_code"], failed["version"]) == (
        ("needs_attention", "ai_unavailable", True, True),
        "extraction_provider_failed",
        0,
    )
    [listed] = alice.get("/receipts").json()["items"]
    assert _next(listed) == _next(failed)
    assert alice.get("/updates").json()["items"][0]["attention"] == "ai_unavailable"
    refused = alice.post(f"/receipts/{receipt_id}/prepare")
    assert (refused.status_code, refused.json()["code"]) == (
        422,
        "document_extraction_consent_required",
    )
    assert stub.calls == [receipt_id]

    retried = alice.post(f"/receipts/{receipt_id}/prepare", **CONSENT)
    assert retried.status_code == 200, retried.text
    ready = alice.detail(receipt_id)
    assert (_next(ready), ready["evidence"]) == (
        ("review_ready", None, False, False),
        evidence(),
    )
    assert stub.calls == [receipt_id, receipt_id]


def test_an_unknown_outcome_is_retried_only_with_the_owners_consent(
    alice: Owner,  # noqa: F811
    stub: ReceiptStub,
) -> None:
    receipt_id = alice.upload(consent=False).json()["id"]
    documents, person = documents_service(), alice.scope().person_id
    draft = documents.store.draft(user_id=person, connection_id=receipt_id)
    documents._update(person, draft, status="needs_attention", error_code=OUTCOME_UNKNOWN)
    unknown = alice.detail(receipt_id)
    assert (_next(unknown), unknown["error_code"]) == (
        ("needs_attention", "outcome_unknown", True, True),
        OUTCOME_UNKNOWN,
    )
    alice.get("/receipts")
    alice.get("/overview", **{"from": receipt_date(), "to": receipt_date()})
    assert stub.calls == []

    assert alice.reading(True).status_code == 200
    assert stub.calls == []
    assert alice.post(f"/receipts/{receipt_id}/prepare", **CONSENT).status_code == 200
    assert _next(alice.detail(receipt_id)) == ("review_ready", None, False, False)
    assert stub.calls == [receipt_id]


def test_a_file_the_ai_cannot_open_is_entered_by_hand_without_a_retry(
    alice: Owner,  # noqa: F811
    stub: ReceiptStub,
) -> None:
    stub.failure = "encrypted_document"
    receipt_id = prepared(alice)
    assert _next(alice.detail(receipt_id)) == (
        "needs_attention",
        "unreadable",
        False,
        True,
    )
    _enter_and_confirm(alice, receipt_id)
    assert _events(alice) == [("accepted", "expense")]


def test_an_unreadable_read_is_finished_by_hand_and_keeps_what_was_read(
    alice: Owner,  # noqa: F811
    stub: ReceiptStub,
) -> None:
    stub.readable = False
    receipt_id = prepared(alice)
    read = alice.detail(receipt_id)
    assert (
        _next(read),
        read["error_code"],
        read["version"],
        read["missing_fields"],
        read["evidence"],
    ) == (
        ("needs_attention", "unreadable", False, True),
        "unreadable_document",
        0,
        UNREAD,
        evidence(),
    )
    entered = _enter_and_confirm(alice, receipt_id)
    assert entered["evidence"] == evidence()
    assert _events(alice) == [("accepted", "expense")]
    assert alice.post(f"/receipts/{receipt_id}/prepare", **CONSENT).status_code == 200
    assert stub.calls == [receipt_id]
    assert alice.detail(receipt_id)["status"] == "confirmed"
    assert len(alice.get("/expenses", **{"from": receipt_date(), "to": receipt_date()}).json()["items"]) == 1


def test_a_document_with_no_receipt_purchase_sets_the_reading_aside(
    alice: Owner,  # noqa: F811
    stub: ReceiptStub,
) -> None:
    stub.details = None
    receipt_id = prepared(alice)
    read = alice.detail(receipt_id)
    assert (_next(read), read["evidence"]) == (
        ("needs_attention", "no_purchase_found", False, True),
        None,
    )
    assert _events(alice) == [("open", None)]
    _enter_and_confirm(alice, receipt_id)
    assert _events(alice) == [("accepted", "expense"), ("dismissed", None)]


def test_receipt_details_with_no_purchase_row_say_no_purchase_was_found(
    alice: Owner,  # noqa: F811
    stub: ReceiptStub,
) -> None:
    stub.rows = []
    receipt_id = prepared(alice)
    read = alice.detail(receipt_id)
    assert _next(read) == ("needs_attention", "no_purchase_found", False, True)
    assert read["evidence"] is not None
    _enter_and_confirm(alice, receipt_id)
    assert _events(alice) == [("accepted", "expense")]


def test_several_purchases_are_set_aside_for_the_owners_one_purchase(
    alice: Owner,  # noqa: F811
    stub: ReceiptStub,
) -> None:
    stub.rows = [
        receipt_purchase(),
        {**receipt_purchase(), "row": 2, "evidence": "payment_notice", "amount": "100.00"},
    ]
    receipt_id = prepared(alice)
    assert _next(alice.detail(receipt_id)) == (
        "needs_attention",
        "several_purchases",
        False,
        True,
    )
    assert _events(alice) == [("open", None), ("open", None)]
    _enter_and_confirm(alice, receipt_id)
    assert _events(alice) == [
        ("accepted", "expense"),
        ("dismissed", None),
        ("dismissed", None),
    ]


def test_an_ambiguous_purchase_is_entered_by_hand(
    alice: Owner,  # noqa: F811
    stub: ReceiptStub,
) -> None:
    stub.rows = [{**receipt_purchase(), "amount": "3000.00"}]
    receipt_id = prepared(alice)
    read = alice.detail(receipt_id)
    assert (_next(read), read["evidence"]) == (
        ("needs_attention", "several_purchases", False, True),
        evidence(),
    )
    _enter_and_confirm(alice, receipt_id)
    assert _events(alice) == [("accepted", "expense")]
